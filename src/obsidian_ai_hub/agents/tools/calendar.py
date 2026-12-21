"""Calendar and reminder agent tools."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from langchain_core.tools import tool

from obsidian_ai_hub.calendar.hitl import register_calendar_event_approval
from obsidian_ai_hub.planner.apple import (
    fetch_calendar_events,
    fetch_incomplete_reminders,
)
from obsidian_ai_hub.reminders.hitl import register_reminder_approval

from .common import EXPECTED_TOOL_EXCEPTIONS
from .schemas import (
    CalendarCreateProposalInput,
    CalendarReadInput,
    ReminderCreateProposalInput,
    RemindersReadInput,
)

logger = logging.getLogger(__name__)

_RECURRING_TZ = ZoneInfo("Asia/Tokyo")


def _recurring_to_calendar_events(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert recurring expand items (kind==event) to calendar event dicts."""
    out: List[Dict[str, Any]] = []
    for item in items:
        if item.get("kind") != "event":
            continue
        title = str(item.get("title") or "")
        if not title:
            continue
        if item.get("all_day"):
            # all-day: midnight JST on that date
            d = item.get("date")
            if not isinstance(d, date):
                continue
            start_iso = datetime.combine(d, time.min).replace(tzinfo=_RECURRING_TZ).isoformat()
            end_iso = datetime.combine(d, time.min).replace(tzinfo=_RECURRING_TZ).isoformat()
            out.append(
                {
                    "title": title,
                    "all_day": True,
                    "start": start_iso,
                    "end": end_iso,
                    "source": "recurring",
                }
            )
        else:
            start_iso = item.get("start_time")
            if not start_iso:
                continue
            out.append(
                {
                    "title": title,
                    "start": start_iso,
                    "end": item.get("end_time") or "",
                    "all_day": False,
                    "source": "recurring",
                }
            )
    return out


def _recurring_to_reminders(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert recurring expand items (kind==task) to reminder dicts."""
    out: List[Dict[str, Any]] = []
    for item in items:
        if item.get("kind") != "task":
            continue
        title = str(item.get("title") or "")
        if not title:
            continue
        if item.get("all_day"):
            d = item.get("date")
            if not isinstance(d, date):
                continue
            # date-only for all-day tasks
            out.append({"title": title, "due": d.isoformat(), "source": "recurring"})
        else:
            # timed task: use start_time as due
            due = item.get("start_time")
            if not due:
                continue
            out.append({"title": title, "due": due, "source": "recurring"})
    return out


def _normalize_calendar_events(events: List[Any]) -> List[Any]:
    """Normalize Apple events to the P2 output contract.

    The Apple layer never sets ``source``; recurring items already carry
    ``source="recurring"``. Missing ``source`` is filled with ``"apple"`` so
    every event declares title/start/end/all_day/source. Types are left
    untouched: a provider regression surfaces as a strict contract violation
    instead of being silently coerced.
    """
    out: List[Dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            # Keep the malformed element as-is so strict validation fails
            # instead of laundering it into a valid-looking phantom event.
            out.append(event)
            continue
        normalized = dict(event)
        if normalized.get("source") is None:
            normalized["source"] = "apple"
        out.append(normalized)
    return out


def _normalize_reminders(reminders: List[Any]) -> List[Any]:
    """Normalize Apple reminders to the P2 output contract (fill source)."""
    out: List[Dict[str, Any]] = []
    for reminder in reminders:
        if not isinstance(reminder, dict):
            # Keep the malformed element as-is so strict validation fails.
            out.append(reminder)
            continue
        normalized = dict(reminder)
        if normalized.get("source") is None:
            normalized["source"] = "apple"
        out.append(normalized)
    return out


@tool(args_schema=CalendarReadInput)
def calendar_read(
    start_date: str, end_date: str, calendar_name: Optional[str] = None
) -> str:
    """Fetch Apple Calendar and recurring config events within a start and end date range (YYYY-MM-DD). Use current date from system prompt for relative dates."""
    try:
        s_date = date.fromisoformat(start_date)
        e_date = date.fromisoformat(end_date)
        apple_status = "ok"
        apple_error: Optional[str] = None
        try:
            events = fetch_calendar_events(
                s_date, e_date, calendar_name=calendar_name
            )
        except ImportError as exc:
            # Not on macOS / EventKit unavailable: partial result stays
            # observable in lenient mode; strict nodes fail on the status.
            logger.warning("calendar_read Apple fetch unavailable, continuing with recurring only: %s", exc)
            events = []
            apple_status = "unavailable"
            apple_error = str(exc)
        except Exception as exc:
            # Apple fetch may fail; degrade to empty but still include recurring
            logger.warning("calendar_read Apple fetch failed, continuing with recurring only: %s", exc)
            events = []
            apple_status = "error"
            apple_error = str(exc)
        recurring_status = "ok"
        recurring_error: Optional[str] = None
        # Merge recurring config events (kind==event) for the same range
        try:
            from obsidian_ai_hub.planner.recurring import expand_recurring

            recurring_items = expand_recurring(s_date, e_date)
            recurring_events = _recurring_to_calendar_events(recurring_items)
            if recurring_events:
                # Append and sort by start time (all-day first by midnight)
                events = list(events) + recurring_events
                try:
                    events.sort(key=lambda e: e.get("start") or "")
                except Exception as exc:
                    logger.warning("calendar_read event sort failed: %s", exc)
        except Exception as rexc:
            logger.warning("calendar_read recurring merge failed: %s", rexc)
            recurring_status = "error"
            recurring_error = str(rexc)

        payload: Dict[str, Any] = {
            "events": _normalize_calendar_events(list(events)),
            "apple_status": apple_status,
            "recurring_status": recurring_status,
        }
        if apple_error is not None:
            payload["apple_error"] = apple_error
        if recurring_error is not None:
            payload["recurring_error"] = recurring_error
        return json.dumps(payload, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("calendar_read failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


@tool(args_schema=RemindersReadInput)
def reminders_read(start_date: str, end_date: str) -> str:
    """Fetch incomplete Apple Reminders and recurring config tasks due within a start and end date range (YYYY-MM-DD). Use current date from system prompt for relative dates."""
    try:
        s_date = date.fromisoformat(start_date)
        e_date = date.fromisoformat(end_date)
        apple_status = "ok"
        apple_error: Optional[str] = None
        try:
            reminders = fetch_incomplete_reminders(s_date, e_date)
        except ImportError as exc:
            logger.warning("reminders_read Apple fetch unavailable, continuing with recurring only: %s", exc)
            reminders = []
            apple_status = "unavailable"
            apple_error = str(exc)
        except Exception as exc:
            logger.warning("reminders_read Apple fetch failed, continuing with recurring only: %s", exc)
            reminders = []
            apple_status = "error"
            apple_error = str(exc)
        recurring_status = "ok"
        recurring_error: Optional[str] = None
        # Merge recurring config tasks (kind==task) for the same range
        try:
            from obsidian_ai_hub.planner.recurring import expand_recurring

            recurring_items = expand_recurring(s_date, e_date)
            recurring_reminders = _recurring_to_reminders(recurring_items)
            if recurring_reminders:
                reminders = list(reminders) + recurring_reminders
                try:
                    reminders.sort(key=lambda r: r.get("due") or "")
                except Exception as exc:
                    logger.warning("reminders_read reminder sort failed: %s", exc)
        except Exception as rexc:
            logger.warning("reminders_read recurring merge failed: %s", rexc)
            recurring_status = "error"
            recurring_error = str(rexc)

        payload = {
            "reminders": _normalize_reminders(list(reminders)),
            "apple_status": apple_status,
            "recurring_status": recurring_status,
        }
        if apple_error is not None:
            payload["apple_error"] = apple_error
        if recurring_error is not None:
            payload["recurring_error"] = recurring_error
        return json.dumps(payload, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("reminders_read failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


@tool(args_schema=CalendarCreateProposalInput)
def calendar_create_proposal(
    title: str,
    start_time: str,
    end_time: Optional[str] = None,
    location: Optional[str] = None,
    content: Optional[str] = None,
) -> str:
    """Create a proposal for adding a calendar event.

    IMPORTANT: This tool does NOT write directly to Apple Calendar.
    It registers a Human-In-The-Loop (HITL) approval run.
    """
    event = {
        "title": title,
        "start_time": start_time,
        "end_time": end_time,
        "location": location,
    }
    raw_content = content or title
    try:
        hitl_run_id = register_calendar_event_approval(raw_content, event)
        if not hitl_run_id:
            return json.dumps(
                {"error": "Failed to register HITL calendar proposal"},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "status": "proposed",
                "hitl_run_id": hitl_run_id,
                "message": f"カレンダー登録の承認リクエスト（HITL）を作成しました (ID: {hitl_run_id})",
                "event": event,
            },
            ensure_ascii=False,
        )
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("calendar_create_proposal failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


@tool(args_schema=ReminderCreateProposalInput)
def reminder_create_proposal(
    title: str, due_date: Optional[str] = None, content: Optional[str] = None
) -> str:
    """Create a proposal for adding a reminder.

    IMPORTANT: This tool does NOT write directly to Apple Reminders.
    It registers a Human-In-The-Loop (HITL) approval run.
    """
    reminder = {
        "title": title,
        "due_date": due_date,
    }
    raw_content = content or title
    try:
        hitl_run_id = register_reminder_approval(raw_content, reminder)
        if not hitl_run_id:
            return json.dumps(
                {"error": "Failed to register HITL reminder proposal"},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "status": "proposed",
                "hitl_run_id": hitl_run_id,
                "message": f"リマインダー登録の承認リクエスト（HITL）を作成しました (ID: {hitl_run_id})",
                "reminder": reminder,
            },
            ensure_ascii=False,
        )
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("reminder_create_proposal failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
