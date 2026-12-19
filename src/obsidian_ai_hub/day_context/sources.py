"""Readers for the existing records that feed a day-context timeline.

Each reader returns normalized JST-aware events (activity observations are
returned raw for aggregation in the service layer). Screen contents are
never read: no window titles, screenshots, clipboard text, or message
bodies leave these functions.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta

from obsidian_ai_hub.activity import segment_store as activity_store
from obsidian_ai_hub.day_context.models import JST, UTC, TimelineEvent
from obsidian_ai_hub.planner import time_entries, time_plans
from obsidian_ai_hub.utils import extracter, reader

logger = logging.getLogger(__name__)

_SCHEDULE_LINE_RE = re.compile(
    r"^-\s+(?P<title>.+?)\s+(?P<start>\d{2}:\d{2})(?:~(?P<end>\d{2}:\d{2}))?\s*$"
)
_SCHEDULE_HEADER = "## 📅 今日の予定"


def parse_dt(
    value: object, *, default_tz=JST
) -> datetime | None:
    """Parse a stored timestamp to JST-aware; None when unparseable.

    Naive values take *default_tz* (activity logs and schedules are JST;
    agent sessions are UTC — see each store's convention).
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=JST)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(JST)


def require_dt(value: object, *, default_tz=JST, label: str = "datetime") -> datetime:
    """Parse a caller-supplied timestamp, raising ValueError when invalid."""
    parsed = parse_dt(value, default_tz=default_tz)
    if parsed is None:
        raise ValueError(f"Invalid {label}: {value!r}")
    return parsed


def _date_span(start_at: datetime, end_at: datetime) -> list[date]:
    days = []
    current = (start_at - timedelta(days=1)).date()
    last = (end_at + timedelta(days=1)).date()
    while current <= last:
        days.append(current)
        current += timedelta(days=1)
    return days


def activity_observations(start_at: datetime, end_at: datetime) -> list[dict]:
    """Activity segments overlapping [start_at, end_at]."""
    observations: list[dict] = []
    days = _date_span(start_at, end_at)
    if not days:
        return observations
    for row in activity_store.get_segments_by_range(days[0], days[-1]):
        seg_start = parse_dt(row.get("start_at"))
        seg_end = parse_dt(row.get("end_at"))
        if seg_start is None or seg_end is None or seg_end <= seg_start:
            continue
        if seg_end <= start_at or seg_start > end_at:
            continue
        observations.append(
            {
                "occurred_at": seg_start,
                "start_at": seg_start,
                "end_at": seg_end,
                "duration_seconds": row.get("duration_seconds"),
                "activity_id": row.get("segment_id"),
                "app_name": row.get("primary_app_name"),
                "category": row.get("category"),
                "category_id": row.get("category_id"),
                "summary": row.get("summary"),
                "project_name": row.get("project_name"),
            }
        )
    observations.sort(key=lambda item: item["occurred_at"])
    return observations


def _entry_event(row: dict) -> TimelineEvent | None:
    start_at = parse_dt(row.get("start_at"))
    end_at = parse_dt(row.get("end_at"))
    if start_at is None:
        return None
    return TimelineEvent(
        start_at=start_at,
        end_at=end_at,
        source="time_entry",
        kind="actual",
        title=str(row.get("title") or ""),
        detail=str(row.get("note") or ""),
        category=row.get("category"),
        ref_id=row.get("entry_id"),
    )


def recorded_entry_events(start_at: datetime, end_at: datetime) -> list[TimelineEvent]:
    """Confirmed planner time entries overlapping [start_at, end_at]."""
    rows = time_entries.list_entries(
        start_at.date() - timedelta(days=1),
        end_at.date() + timedelta(days=1),
        statuses=("recorded",),
    )
    events = []
    for row in rows:
        event = _entry_event(row)
        if event is None:
            continue
        event_end = event.end_at or event.start_at
        if event.start_at < end_at and event_end > start_at:
            events.append(event)
    return events


def planned_events(start_at: datetime, end_at: datetime) -> list[TimelineEvent]:
    """Planner future plans overlapping [start_at, end_at]."""
    rows = time_plans.list_plans(
        start_at.date(),
        end_at.date() + timedelta(days=1),
        statuses=("planned",),
    )
    events = []
    for row in rows:
        event_start = parse_dt(row.get("start_at"))
        event_end = parse_dt(row.get("end_at"))
        if event_start is None:
            continue
        if event_start < end_at and (event_end or event_start) > start_at:
            events.append(
                TimelineEvent(
                    start_at=event_start,
                    end_at=event_end,
                    source="plan",
                    kind="planned",
                    title=str(row.get("title") or ""),
                    detail=str(row.get("note") or ""),
                    category=row.get("category"),
                    ref_id=row.get("plan_id"),
                )
            )
    return events


def daily_schedule_events(day: date) -> list[TimelineEvent]:
    """Timed lines from the daily note's schedule section written that morning.

    Only lines whose trailing ``HH:MM`` (or ``HH:MM~HH:MM``) can be parsed
    are returned; all-day lines carry no usable time.
    """
    path = reader.get_daily_note_path(day)
    if not path.exists():
        return []
    try:
        note = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        logger.exception("Failed to read daily note for schedule context: %s", path)
        return []

    section = extracter.get_subheader_view(note, _SCHEDULE_HEADER)
    events = []
    for line in section.splitlines():
        match = _SCHEDULE_LINE_RE.match(line.strip())
        if not match:
            continue
        try:
            start_at = datetime.combine(
                day,
                datetime.strptime(match.group("start"), "%H:%M").time(),
                tzinfo=JST,
            )
            end_at = None
            if match.group("end"):
                end_at = datetime.combine(
                    day,
                    datetime.strptime(match.group("end"), "%H:%M").time(),
                    tzinfo=JST,
                )
        except ValueError:
            continue
        events.append(
            TimelineEvent(
                start_at=start_at,
                end_at=end_at,
                source="daily_schedule",
                kind="planned",
                title=match.group("title").strip(),
            )
        )
    return events


def agent_session_events(start_at: datetime, end_at: datetime) -> list[TimelineEvent]:
    """Agent sessions active in the window (metadata only)."""
    from obsidian_ai_hub.agents import store as agent_store

    events = []
    for row in agent_store.list_sessions_in_window(start_at, end_at):
        started = parse_dt(row.get("started_at"), default_tz=UTC)
        if started is None:
            continue
        updated = parse_dt(row.get("updated_at"), default_tz=UTC)
        title = row.get("session_title") or row.get("agent_name") or "セッション"
        events.append(
            TimelineEvent(
                start_at=started,
                end_at=updated,
                source="agent_session",
                kind="session",
                title=str(title),
                detail=str(row.get("agent_name") or ""),
                ref_id=row.get("session_id"),
            )
        )
    return events


def coding_session_events(start_at: datetime, end_at: datetime) -> list[TimelineEvent]:
    """Coding sessions active in the window (metadata only)."""
    from obsidian_ai_hub.coding import store as coding_store

    events = []
    for row in coding_store.list_sessions_in_window(start_at, end_at):
        started = parse_dt(row.get("started_at"))
        if started is None:
            continue
        updated = parse_dt(row.get("updated_at"))
        events.append(
            TimelineEvent(
                start_at=started,
                end_at=updated,
                source="coding_session",
                kind="session",
                title=str(row.get("session_title") or "セッション"),
                detail=str(row.get("project_name") or ""),
                project_name=row.get("project_name"),
                ref_id=row.get("session_id"),
            )
        )
    return events
