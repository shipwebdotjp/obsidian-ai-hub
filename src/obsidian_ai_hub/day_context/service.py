"""Build day timelines and around-a-moment context snapshots.

Rules (see docs/task-agent/secretary-step0-plan.md):
- Confirmed planner entries win over activity segments covering the
  same time; overlapping segments are dropped.
- Remaining segments are grouped per category (gap over 30 minutes
  between segment end and next start starts a new block; block
  boundaries are the segment boundaries themselves).
- Sessions are auxiliary: they fill in metadata, never replace actuals.
- Nothing is persisted and no LLM is called.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from obsidian_ai_hub.day_context import sources
from obsidian_ai_hub.day_context.models import (
    JST,
    ContextSnapshot,
    DayTimeline,
    TimelineEvent,
    clip_text,
)
from obsidian_ai_hub.utils.daily_note_context import CONTEXT_MARKER

SESSION_GAP_MINUTES = 30
# Fallback only when a segment has no usable end (should not happen for
# stored segments); block boundaries otherwise come from the segments.
BLOCK_FALLBACK_MINUTES = 15

DEFAULT_BEFORE_MINUTES = 60
DEFAULT_LOOKAHEAD_MINUTES = 120
MAX_BEFORE_MINUTES = 240
MAX_LOOKAHEAD_MINUTES = 240
MAX_ITEMS_LIMIT = 30
CONTEXT_LINE_LIMIT = 200

_KIND_RANK = {"actual": 0, "session": 1, "planned": 2}


def _validate_int(name: str, value: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _coerce_day(value: object) -> date:
    if value is None:
        return datetime.now(JST).date()
    if isinstance(value, datetime):
        return sources.require_dt(value).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = date.fromisoformat(text[:10])
        except ValueError:
            raise ValueError(f"Invalid date: {value!r}") from None
        if len(text) != 10:
            raise ValueError(f"Invalid date: {value!r}")
        return parsed
    raise ValueError(f"Invalid date: {value!r}")


def _sort_events(events: list[TimelineEvent]) -> list[TimelineEvent]:
    return sorted(
        events,
        key=lambda event: (
            event.start_at,
            event.end_at or event.start_at,
            _KIND_RANK.get(event.kind, 3),
            event.title,
        ),
    )


def _truncate(
    events: list[TimelineEvent], max_items: int
) -> tuple[list[TimelineEvent], bool]:
    if len(events) <= max_items:
        return events, False
    return events[:max_items], True


def _truncate_around(
    events: list[TimelineEvent], target: datetime, max_items: int
) -> tuple[list[TimelineEvent], bool]:
    """Keep upcoming/ongoing plans and the latest past events.

    A memo background needs the most recent actual work and the next plan,
    which sit at the tail of chronological order; truncating from the
    earliest event would drop exactly those.
    """
    if len(events) <= max_items:
        return events, False
    planned = [event for event in events if event.kind == "planned"]
    actuals = [event for event in events if event.kind == "actual"]
    sessions = [event for event in events if event.kind == "session"]
    keep_planned = planned[:max_items]
    remaining = max_items - len(keep_planned)
    keep_actuals = actuals[-remaining:] if remaining > 0 else []
    remaining -= len(keep_actuals)
    keep_sessions = sessions[-remaining:] if remaining > 0 else []
    return _sort_events(keep_actuals + keep_sessions + keep_planned), True


def _overlaps_any(
    start: datetime, end: datetime, intervals: list[tuple[datetime, datetime]]
) -> bool:
    return any(start < other_end and other_start < end for other_start, other_end in intervals)


def _activity_blocks(
    observations: list[dict],
    recorded_intervals: list[tuple[datetime, datetime]],
    *,
    cap_end: datetime | None,
) -> list[TimelineEvent]:
    kept = [
        obs
        for obs in observations
        if not _overlaps_any(obs["occurred_at"], obs.get("end_at") or obs["occurred_at"], recorded_intervals)
    ]
    by_key: dict[str, list[dict]] = {}
    for obs in kept:
        key = obs.get("category_id") or obs.get("category") or obs.get("app_name") or "その他"
        by_key.setdefault(str(key), []).append(obs)

    blocks = []
    for samples in by_key.values():
        samples.sort(key=lambda item: item["occurred_at"])
        groups: list[list[dict]] = []
        current: list[dict] = []
        last_end: datetime | None = None
        for sample in samples:
            occurred = sample["occurred_at"]
            if last_end is not None and occurred - last_end > timedelta(minutes=SESSION_GAP_MINUTES):
                groups.append(current)
                current = []
            current.append(sample)
            last_end = sample.get("end_at") or occurred
        if current:
            groups.append(current)

        for group in groups:
            raw_start = group[0]["occurred_at"]
            raw_end = group[-1].get("end_at") or group[-1]["occurred_at"]
            start_at = raw_start.replace(second=0, microsecond=0)
            end_at = raw_end.replace(second=0, microsecond=0)
            if raw_end <= raw_start:
                end_at = start_at + timedelta(minutes=BLOCK_FALLBACK_MINUTES)
            elif end_at <= start_at:
                # Sub-minute segment inside one clock minute: keep a
                # truthful 1-minute boundary instead of the fallback span.
                end_at = start_at + timedelta(minutes=1)
            if cap_end is not None:
                end_at = min(end_at, cap_end)
            summary = next(
                (
                    str(sample.get("summary") or "")
                    for sample in reversed(group)
                    if str(sample.get("summary") or "").strip()
                ),
                "",
            )
            category = next(
                (
                    sample.get("category")
                    for sample in reversed(group)
                    if sample.get("category")
                ),
                None,
            )
            project_name = next(
                (
                    sample.get("project_name")
                    for sample in reversed(group)
                    if sample.get("project_name")
                ),
                None,
            )
            title = (
                category
                or group[-1].get("app_name")
                or (summary[:40] if summary else "活動")
            )
            blocks.append(
                TimelineEvent(
                    start_at=start_at,
                    end_at=end_at,
                    source="activity",
                    kind="actual",
                    title=str(title),
                    detail=summary,
                    category=category,
                    project_name=project_name,
                    ref_id=group[-1].get("activity_id"),
                )
            )
    return blocks


def _recorded_intervals(events: list[TimelineEvent]) -> list[tuple[datetime, datetime]]:
    return [
        (event.start_at, event.end_at or event.start_at)
        for event in events
        if event.kind == "actual" and event.source == "time_entry"
    ]


def _build_day_timeline_obj(day: date, max_items: int) -> DayTimeline:
    window_start = datetime.combine(day, time.min, tzinfo=JST)
    window_end = window_start + timedelta(days=1)

    recorded = sources.recorded_entry_events(window_start, window_end)
    observations = sources.activity_observations(window_start, window_end - timedelta(seconds=1))
    blocks = _activity_blocks(
        observations, _recorded_intervals(recorded), cap_end=window_end
    )
    planned = sources.planned_events(window_start, window_end)
    daily = sources.daily_schedule_events(day)
    sessions = sources.agent_session_events(window_start, window_end) + sources.coding_session_events(
        window_start, window_end
    )

    events, truncated = _truncate(
        _sort_events(recorded + blocks + planned + daily + sessions), max_items
    )
    return DayTimeline(day=day, events=events, truncated=truncated)


def build_day_timeline(day: object = None, *, max_items: int = 30) -> dict:
    """Return one JST day's timeline as plain data (tool/CLI friendly)."""
    _validate_int("max_items", max_items, 1, MAX_ITEMS_LIMIT)
    return _build_day_timeline_obj(_coerce_day(day), max_items).to_dict()


def build_context_snapshot(
    target_at: object,
    *,
    before_minutes: int = DEFAULT_BEFORE_MINUTES,
    lookahead_minutes: int = DEFAULT_LOOKAHEAD_MINUTES,
    max_items: int = MAX_ITEMS_LIMIT,
) -> ContextSnapshot:
    """Build the snapshot object around a moment (used for memo context)."""
    _validate_int("before_minutes", before_minutes, 1, MAX_BEFORE_MINUTES)
    _validate_int("lookahead_minutes", lookahead_minutes, 0, MAX_LOOKAHEAD_MINUTES)
    _validate_int("max_items", max_items, 1, MAX_ITEMS_LIMIT)

    target = sources.require_dt(target_at, label="target_at")
    window_start = target - timedelta(minutes=before_minutes)
    window_end = target + timedelta(minutes=lookahead_minutes)

    recorded = sources.recorded_entry_events(window_start, target)
    observations = sources.activity_observations(window_start, target)
    blocks = _activity_blocks(observations, _recorded_intervals(recorded), cap_end=None)
    sessions = sources.agent_session_events(window_start, target) + sources.coding_session_events(
        window_start, target
    )

    planned = sources.planned_events(window_start, window_end)
    planned = [
        event
        for event in planned
        if event.start_at <= window_end
        and (event.end_at or event.start_at) > target
    ]
    daily: list[TimelineEvent] = []
    cursor = window_start.date()
    while cursor <= window_end.date():
        daily.extend(
            event
            for event in sources.daily_schedule_events(cursor)
            if event.start_at <= window_end
            and (event.end_at or event.start_at) > target
        )
        cursor += timedelta(days=1)

    events, truncated = _truncate_around(
        _sort_events(recorded + blocks + sessions + planned + daily),
        target,
        max_items,
    )
    return ContextSnapshot(
        target_at=target,
        window_start=window_start,
        window_end=window_end,
        events=events,
        truncated=truncated,
    )


def build_context_around(
    target_at: object,
    *,
    before_minutes: int = DEFAULT_BEFORE_MINUTES,
    lookahead_minutes: int = DEFAULT_LOOKAHEAD_MINUTES,
    max_items: int = MAX_ITEMS_LIMIT,
) -> dict:
    """Return the snapshot around a moment as plain data."""
    return build_context_snapshot(
        target_at,
        before_minutes=before_minutes,
        lookahead_minutes=lookahead_minutes,
        max_items=max_items,
    ).to_dict()


def _coerce_event_dicts(snapshot: object) -> tuple[datetime | None, list[dict]]:
    if isinstance(snapshot, ContextSnapshot):
        target = snapshot.target_at
        return target, [event.to_dict() for event in snapshot.events]
    if isinstance(snapshot, dict):
        raw_target = snapshot.get("target_at")
        target = sources.parse_dt(raw_target) if raw_target else None
        return target, list(snapshot.get("events") or [])
    if isinstance(snapshot, (list, tuple)):
        return None, [event.to_dict() if isinstance(event, TimelineEvent) else dict(event) for event in snapshot]
    raise ValueError(f"Unsupported snapshot type: {type(snapshot).__name__}")


def _event_start(event: dict) -> datetime | None:
    return sources.parse_dt(event.get("start_at"))


def _format_range(start_at: datetime, end_at: datetime | None, *, cap: datetime | None) -> str:
    shown_end = end_at
    if shown_end is not None and cap is not None and shown_end > cap:
        shown_end = cap
    start_text = start_at.strftime("%H:%M")
    if shown_end is None or shown_end <= start_at:
        return start_text
    return f"{start_text}〜{shown_end.strftime('%H:%M')}"


def format_context_line(snapshot: object) -> str | None:
    """Render the one-line memo background, or None when nothing is meaningful."""
    target, raw_events = _coerce_event_dicts(snapshot)
    events = []
    for raw in raw_events:
        start_at = _event_start(raw)
        if start_at is None:
            continue
        events.append((start_at, sources.parse_dt(raw.get("end_at")), raw))

    actuals = [
        item for item in events if item[2].get("kind") == "actual"
    ]
    actuals.sort(key=lambda item: item[0])
    past_actuals = [
        item for item in actuals if target is None or item[0] <= target
    ]
    parts: list[str] = []
    if past_actuals:
        start_at, end_at, raw = past_actuals[-1]
        # Activity blocks are titled by category, which is often generic;
        # their summary says what was actually being done.
        detail = clip_text(raw.get("detail") or "", 60)
        if raw.get("source") == "activity" and detail:
            title = detail
        else:
            title = clip_text(raw.get("title") or "", 60)
        project_name = raw.get("project_name")
        if project_name and str(project_name) not in title:
            title = f"{title}（{project_name}）"
        if title:
            parts.append(f"{_format_range(start_at, end_at, cap=target)} {title}")

    planned = [item for item in events if item[2].get("kind") == "planned"]
    planned.sort(key=lambda item: item[0])
    chosen_planned = None
    ongoing = False
    if target is not None:
        for start_at, end_at, raw in planned:
            if start_at <= target and (end_at is None or target < end_at):
                chosen_planned = (start_at, end_at, raw)
                ongoing = True
                break
        if chosen_planned is None:
            future = [item for item in planned if item[0] > target]
            if future:
                chosen_planned = future[0]
    elif planned:
        chosen_planned = planned[0]

    if chosen_planned is not None:
        start_at, end_at, raw = chosen_planned
        title = clip_text(raw.get("title") or "", 60)
        if title:
            if ongoing:
                parts.append(
                    f"予定中 {_format_range(start_at, end_at, cap=None)} {title}"
                )
            else:
                parts.append(f"予定 {_format_range(start_at, end_at, cap=None)} {title}")

    if not parts:
        return None
    line = f"{CONTEXT_MARKER} 背景(AI): {'／'.join(parts)}"
    if len(line) > CONTEXT_LINE_LIMIT:
        line = line[: CONTEXT_LINE_LIMIT - 1].rstrip() + "…"
    return line
