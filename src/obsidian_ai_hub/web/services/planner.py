"""Planner web service functions.

Composes the Planner screen's four layers: Apple events/reminders (external,
never persisted), recurring config expansion (config is the source of truth),
Inbox calendar/reminder items still awaiting human approval (existing HITL
flow), and AI proposals (planner_proposals). Also exposes proposal CRUD,
reject, promote, and on-demand generation.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime
from typing import Optional

from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.planner import (
    activity_candidates,
    apple,
    categories as category_store,
    promote as promote_service,
    recurring,
    store,
    suggest,
    time_entries,
    time_plans,
    time_templates,
)
from obsidian_ai_hub.planner.time_entries import PlannerTimeEntryConflict

logger = logging.getLogger(__name__)

CALENDAR_HANDLER = "calendar.add_approved_event"
REMINDER_HANDLER = "reminders.add_approved_reminder"


def _category_map() -> dict[str, dict]:
    return {
        row["category_id"]: row
        for row in category_store.list_categories(include_archived=True)
    }


def _attach_category(
    record: Optional[dict], by_id: Optional[dict[str, dict]] = None
) -> Optional[dict]:
    if record is None:
        return None
    category_id = record.get("category_id")
    category = None
    if category_id:
        category = (by_id or {}).get(category_id)
        if category is None:
            category = category_store.get_category(category_id)
    enriched = dict(record)
    if category is not None:
        enriched["category_id"] = category["category_id"]
        enriched["category"] = category["name"]
        enriched["category_color"] = category["color"]
    else:
        enriched["category_color"] = None
    return enriched


def _normalize_dt(value: Optional[str]) -> Optional[str]:
    """Normalize external datetimes to JST without failing the whole timeline."""
    try:
        return time_entries.normalize_optional_datetime(value)
    except ValueError:
        logger.warning("Invalid planner datetime: %r", value)
        return value


def _apple_source_ref(
    event: dict, normalized_start: Optional[str], normalized_end: Optional[str]
) -> str:
    """Build a stable reference for an Apple event.

    A non-recurring event is keyed by EventKit's identifier so editing its
    time keeps the same reference. Recurring occurrences share the series
    identifier, so the occurrence start is appended. Missing identifiers fall
    back to a content hash; editing such an event creates a new reference.
    """
    identifier = str(event.get("event_identifier") or "").strip()
    if not identifier:
        basis = "|".join(
            [
                str(event.get("title") or ""),
                normalized_start or "",
                normalized_end or "",
            ]
        )
        digest = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]
        identifier = f"fallback_{digest}"
    if event.get("recurring") and normalized_start:
        return f"apple:{identifier}:{normalized_start}"
    return f"apple:{identifier}"


def _parse_checkpoint(run: dict) -> tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Extract (start_time, end_time, location, due_date) from a HITL checkpoint."""
    checkpoint_raw = run.get("checkpoint")
    if not checkpoint_raw:
        return None, None, None, None
    try:
        checkpoint = json.loads(checkpoint_raw)
    except (TypeError, ValueError):
        return None, None, None, None

    if checkpoint.get("type") == "calendar_event":
        event = checkpoint.get("event") or {}
        return (
            event.get("start_time"),
            event.get("end_time"),
            event.get("location"),
            None,
        )
    if checkpoint.get("type") == "reminder":
        reminder = checkpoint.get("reminder") or {}
        return None, None, None, reminder.get("due_date")
    return None, None, None, None


def _list_pending_inbox() -> list[dict]:
    try:
        runs, _ = hitl_store.list_runs(status="pending_user", limit=100)
    except Exception:
        logger.exception("Failed to list pending HITL runs for planner")
        return []

    items: list[dict] = []
    for run in runs:
        handler = run.get("handler") or ""
        if handler not in (CALENDAR_HANDLER, REMINDER_HANDLER):
            continue
        title = run.get("title") or ""
        if not title:
            continue
        start_time, end_time, location, due_date = _parse_checkpoint(run)
        items.append(
            {
                "run_id": run["run_id"],
                "handler": handler,
                "title": title,
                "kind": "calendar" if handler == CALENDAR_HANDLER else "reminder",
                "start_time": start_time,
                "end_time": end_time,
                "location": location,
                "due_date": due_date,
            }
        )
    return items


def get_planner_timeline(start_date: date, end_date: date) -> dict:
    external = apple.get_external_data(start_date, end_date)
    category_by_id = _category_map()

    recurring_items = recurring.expand_recurring(start_date, end_date)
    entries = time_entries.list_entries(
        start_date, end_date, statuses=("recorded", "skipped")
    )
    recurring_statuses = {
        entry["source_ref"]: entry["status"]
        for entry in entries
        if entry["source"] == "recurring" and entry.get("source_ref")
    }
    recorded_entries = [entry for entry in entries if entry["status"] == "recorded"]
    recorded_apple = {
        entry["source_ref"]: entry
        for entry in recorded_entries
        if entry["source"] == "apple" and entry.get("source_ref")
    }

    apple_events = []
    for ev in external.get("calendar_events", []) or []:
        start_time = _normalize_dt(ev.get("start"))
        end_time = _normalize_dt(ev.get("end"))
        source_ref = _apple_source_ref(ev, start_time, end_time)
        recorded = recorded_apple.get(source_ref)
        apple_events.append(
            {
                "title": ev.get("title") or "",
                "start_time": start_time,
                "end_time": end_time,
                "location": None,
                "all_day": bool(ev.get("all_day")),
                "source_ref": source_ref,
                "status": "recorded" if recorded else "planned",
                "entry_id": recorded["entry_id"] if recorded else None,
            }
        )

    apple_reminders = [
        {
            "title": r.get("title") or "",
            "due_date": _normalize_dt(r.get("due")),
        }
        for r in (external.get("reminders", []) or [])
    ]

    recurring_events = []
    for item in recurring_items:
        item_date = item["date"]
        source_ref = item.get("source_ref") or (
            f"legacy:{item_date.isoformat()}:{item['title']}"
        )
        recurring_events.append(
            {
                "title": item["title"],
                "date": item_date.isoformat(),
                "category": item["category"],
                "rule_id": item.get("rule_id") or "legacy",
                "source_ref": source_ref,
                "auto_record": bool(item.get("auto_record", True)),
                "status": recurring_statuses.get(source_ref, "planned"),
                "start_time": _normalize_dt(item.get("start_time")),
                "end_time": _normalize_dt(item.get("end_time")),
                "all_day": item.get("all_day", True),
            }
        )

    inbox_pending = []
    for item in _list_pending_inbox():
        inbox_pending.append(
            {
                **item,
                "start_time": _normalize_dt(item.get("start_time")),
                "end_time": _normalize_dt(item.get("end_time")),
                "due_date": _normalize_dt(item.get("due_date")),
            }
        )

    proposals = []
    for proposal in store.list_proposals(status="proposed"):
        proposals.append(
            {
                **proposal,
                "start_time": _normalize_dt(proposal.get("start_time")),
                "end_time": _normalize_dt(proposal.get("end_time")),
                "due_date": _normalize_dt(proposal.get("due_date")),
            }
        )

    return {
        "categories": list(category_by_id.values()),
        "apple_events": apple_events,
        "apple_reminders": apple_reminders,
        "apple_error": external.get("error"),
        "recurring_events": recurring_events,
        "inbox_pending": inbox_pending,
        "ai_proposals": proposals,
        "activity_candidates": [
            _attach_category(candidate, category_by_id)
            for candidate in activity_candidates.list_activity_candidates(
                start_date, end_date
            )
        ],
        "provisional_activities": activity_candidates.list_provisional_activities(
            start_date, end_date
        ),
        "time_entries": [
            _attach_category(entry, category_by_id) for entry in recorded_entries
        ],
        "daily_totals": time_entries.compute_daily_totals(
            recorded_entries, start_date=start_date, end_date=end_date
        ),
        "time_templates": [
            _attach_category(template, category_by_id)
            for template in time_templates.list_templates()
        ],
        "time_plans": [
            _attach_category(plan, category_by_id)
            for plan in time_plans.list_plans(start_date, end_date)
        ],
    }


def create_planner_time_entry(payload: dict) -> dict:
    entry, overlaps = time_entries.create_manual_entry(
        title=payload["title"],
        start_at=payload["start_at"],
        end_at=payload["end_at"],
        category_id=payload.get("category_id"),
        note=payload.get("note"),
    )
    return {"entry": _attach_category(entry), "overlaps": overlaps}


def confirm_planner_apple_event(payload: dict) -> dict:
    source_ref = (payload.get("source_ref") or "").strip()
    entry, overlaps = time_entries.confirm_apple_entry(
        source_ref=source_ref,
        title=payload["title"],
        start_at=payload["start_at"],
        end_at=payload["end_at"],
        category_id=payload.get("category_id"),
        note=payload.get("note"),
    )
    return {"entry": _attach_category(entry), "overlaps": overlaps}


def update_planner_time_entry(entry_id: str, payload: dict) -> dict:
    entry, overlaps = time_entries.update_entry(entry_id, payload)
    return {"entry": _attach_category(entry), "overlaps": overlaps}


def delete_planner_time_entry(entry_id: str) -> None:
    entry = time_entries.get_entry(entry_id)
    if entry is None:
        raise LookupError(f"Time entry not found: {entry_id}")
    if entry["source"] == "plan":
        time_plans.delete_plan_record(entry_id)
        return
    time_entries.delete_manual_entry(entry_id)


def skip_planner_time_entry(payload: dict) -> dict:
    source = payload.get("source")
    source_ref = (payload.get("source_ref") or "").strip()
    if not source_ref:
        raise ValueError("source_ref is required")

    if source == "activity":
        entry = time_entries.find_entry_by_source_ref("activity", source_ref)
        if entry is None:
            raise LookupError(f"Activity entry not found: {source_ref}")
        return _attach_category(time_entries.skip_entry(entry["entry_id"]))

    if source != "recurring":
        raise ValueError(f"Unsupported skip source: {source}")

    try:
        occurrence_date = date.fromisoformat(source_ref.rsplit(":", 1)[1])
    except (IndexError, ValueError) as exc:
        raise ValueError(f"Invalid recurring source_ref: {source_ref}") from exc

    items = recurring.expand_recurring(occurrence_date, occurrence_date)
    item = next(
        (candidate for candidate in items if candidate.get("source_ref") == source_ref),
        None,
    )
    if item is None:
        raise LookupError(f"Recurring occurrence not found: {source_ref}")
    if item.get("all_day") or not item.get("start_time") or not item.get("end_time"):
        raise ValueError("Recurring occurrence has no time range")

    return _attach_category(
        time_entries.upsert_skipped_recurring(
            source_ref=source_ref,
            title=item["title"],
            start_at=item["start_time"],
            end_at=item["end_time"],
            category_id=None,
        )
    )


def confirm_planner_activity_candidate(candidate_id: str, payload: dict) -> dict:
    candidate = activity_candidates.find_candidate(candidate_id)
    if candidate is None:
        if time_entries.find_entry_by_source_ref("activity", candidate_id):
            raise PlannerTimeEntryConflict(
                "This activity candidate was already handled"
            )
        raise LookupError(f"Activity candidate not found: {candidate_id}")

    payload_category_id = payload.get("category_id")
    if payload_category_id is None:
        payload_category_id = candidate.get("category_id")
    if candidate.get("category_id") is None:
        if not (
            isinstance(payload_category_id, str) and payload_category_id.strip()
        ):
            raise ValueError(
                "category_id is required when confirming an unknown activity candidate"
            )
        if not (
            isinstance(payload.get("title"), str)
            and payload["title"].strip()
        ):
            raise ValueError(
                "title is required when confirming an unknown activity candidate"
            )
    entry, overlaps = time_entries.create_activity_entry(
        candidate_id=candidate_id,
        candidate_date=candidate["date"],
        title=payload.get("title") or candidate["title"],
        start_at=payload.get("start_at") or candidate["start_at"],
        end_at=payload.get("end_at") or candidate["end_at"],
        category_id=payload_category_id,
        note=payload.get("note"),
    )
    return {"entry": _attach_category(entry), "overlaps": overlaps}


def dismiss_planner_activity_candidate(candidate_id: str) -> dict:
    candidate = activity_candidates.find_candidate(candidate_id)
    if candidate is None:
        existing = time_entries.find_entry_by_source_ref("activity", candidate_id)
        if existing is not None:
            raise PlannerTimeEntryConflict(
                "This activity candidate was already handled"
            )
        raise LookupError(f"Activity candidate not found: {candidate_id}")

    return _attach_category(
        time_entries.upsert_skipped_activity(
            candidate_id=candidate_id,
            title=candidate["title"],
            start_at=candidate["start_at"],
            end_at=candidate["end_at"],
            category_id=candidate.get("category_id"),
        )
    )


def restore_planner_time_entry(entry_id: str) -> dict:
    entry, deleted = time_entries.restore_entry(entry_id)
    return {"entry": _attach_category(entry), "deleted": deleted}


def list_planner_time_templates(include_archived: bool = False) -> dict:
    category_by_id = _category_map()
    return {
        "templates": [
            _attach_category(template, category_by_id)
            for template in time_templates.list_templates(
                include_archived=include_archived
            )
        ]
    }


def create_planner_time_template(payload: dict) -> dict:
    created = time_templates.create_template(
        title=payload["title"],
        category_id=payload.get("category_id"),
        default_duration_min=payload.get("default_duration_min", 30),
        color=payload.get("color"),
        sort_order=payload.get("sort_order"),
    )
    return _attach_category(created)


def update_planner_time_template(template_id: str, payload: dict) -> dict:
    return _attach_category(time_templates.update_template(template_id, payload))


def delete_planner_time_template(template_id: str) -> None:
    time_templates.delete_template(template_id)


def create_planner_time_plan(payload: dict) -> dict:
    created = time_plans.create_plan(
        title=payload["title"],
        start_at=payload["start_at"],
        end_at=payload["end_at"],
        category_id=payload.get("category_id"),
        note=payload.get("note"),
    )
    return _attach_category(created)


def update_planner_time_plan(plan_id: str, payload: dict) -> dict:
    return _attach_category(time_plans.update_plan(plan_id, payload))


def confirm_planner_time_plan(plan_id: str, payload: dict) -> dict:
    plan, entry, overlaps = time_plans.confirm_plan(plan_id, payload)
    return {
        "plan": _attach_category(plan),
        "entry": _attach_category(entry),
        "overlaps": overlaps,
    }


def skip_planner_time_plan(plan_id: str) -> dict:
    return _attach_category(time_plans.skip_plan(plan_id))


def delete_planner_time_plan(plan_id: str) -> None:
    time_plans.delete_plan(plan_id)


def list_planner_categories(*, include_archived: bool = True) -> dict:
    return {
        "categories": category_store.list_categories(
            include_archived=include_archived
        )
    }


def create_planner_category(payload: dict) -> dict:
    return category_store.create_category(
        name=payload["name"], color=payload.get("color")
    )


def update_planner_category(category_id: str, payload: dict) -> dict:
    return category_store.update_category(category_id, payload)


def reorder_planner_categories(payload: dict) -> dict:
    return {
        "categories": category_store.reorder_categories(payload["category_ids"])
    }


def delete_planner_category(category_id: str) -> None:
    category_store.archive_category(category_id)


def list_planner_proposals(
    *,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], int]:
    items = store.list_proposals(status=status, kind=kind)
    total = len(items)
    return items[offset : offset + limit], total


def get_planner_proposal(proposal_id: str) -> Optional[dict]:
    return store.get_proposal(proposal_id)


def update_planner_proposal(proposal_id: str, payload: dict) -> dict:
    return store.update_proposal_fields(
        proposal_id,
        kind=payload.get("kind"),
        title=payload.get("title"),
        start_time=validate_iso_datetime(payload.get("start_time")),
        end_time=validate_iso_datetime(payload.get("end_time")),
        location=payload.get("location"),
        due_date=validate_iso_datetime(payload.get("due_date")),
        rationale=payload.get("rationale"),
    )


def reject_planner_proposal(
    proposal_id: str,
    reason: Optional[str] = None,
    comment: Optional[str] = None,
) -> dict:
    proposal = store.get_proposal(proposal_id)
    if proposal is None:
        raise LookupError(f"Proposal not found: {proposal_id}")
    changed = store.reject_proposal(proposal_id, reason=reason, comment=comment)
    if not changed:
        raise ValueError(f"Proposal {proposal_id} is not 'proposed'")
    updated = store.get_proposal(proposal_id)
    if updated is None:
        raise RuntimeError(f"Proposal {proposal_id} vanished after rejection")
    return updated


def delete_planner_proposal(proposal_id: str) -> None:
    """Physically delete a still-proposed AI proposal.

    Raises LookupError when the proposal does not exist and ValueError when it
    has already been promoted, rejected, or expired. In both failure cases the
    row is left untouched.
    """
    if store.delete_proposed_proposal(proposal_id):
        return
    if store.get_proposal(proposal_id) is None:
        raise LookupError(f"Proposal not found: {proposal_id}")
    raise ValueError(f"Proposal {proposal_id} is not 'proposed'")


def promote_planner_proposal(proposal_id: str) -> dict:
    return promote_service.promote_proposal(proposal_id)


def generate_planner_proposals() -> list[dict]:
    return suggest.generate_proposals(source="manual")


def validate_iso_datetime(value: Optional[str]) -> Optional[str]:
    if value is None or not value.strip():
        return None
    try:
        datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(f"Invalid ISO datetime: {value}")
    return value.strip()