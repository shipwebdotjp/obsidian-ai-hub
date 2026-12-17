"""Data models for day-context timelines and snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
UTC = timezone.utc

_DETAIL_LIMIT = 160
_TITLE_LIMIT = 120


def clip_text(value: object, limit: int) -> str:
    """Collapse whitespace and truncate to *limit* characters."""
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class TimelineEvent:
    """One item on a day timeline or context snapshot."""

    start_at: datetime
    end_at: datetime | None
    source: str
    kind: str
    title: str
    detail: str = ""
    category: str | None = None
    project_name: str | None = None
    ref_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "start_at": self.start_at.isoformat(timespec="seconds"),
            "end_at": (
                self.end_at.isoformat(timespec="seconds") if self.end_at else None
            ),
            "source": self.source,
            "kind": self.kind,
            "title": clip_text(self.title, _TITLE_LIMIT),
            "detail": clip_text(self.detail, _DETAIL_LIMIT),
            "category": self.category,
            "project_name": self.project_name,
            "ref_id": self.ref_id,
        }


@dataclass
class DayTimeline:
    day: date
    events: list[TimelineEvent] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict:
        return {
            "date": self.day.isoformat(),
            "events": [event.to_dict() for event in self.events],
            "truncated": self.truncated,
        }


@dataclass
class ContextSnapshot:
    target_at: datetime
    window_start: datetime
    window_end: datetime
    events: list[TimelineEvent] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict:
        return {
            "target_at": self.target_at.isoformat(timespec="seconds"),
            "window_start": self.window_start.isoformat(timespec="seconds"),
            "window_end": self.window_end.isoformat(timespec="seconds"),
            "events": [event.to_dict() for event in self.events],
            "truncated": self.truncated,
        }
