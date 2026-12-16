"""Offline analysis for the activity-log shadow pilot.

The pilot sampler writes raw, date-partitioned JSONL. This module turns those
observations into intervals and sessions, then compares them with the
planner's recorded time entries (``manual`` / ``recurring``) and with the
current 15-minute ``activity_logs`` baseline.

It is read-only with respect to the application database.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean, median
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity.categories import LIFE_CATEGORIES

logger = logging.getLogger(__name__)

JST = ZoneInfo("Asia/Tokyo")
ENGAGED_STATES = ("active_input", "passive_engaged")
DEFAULT_ACTIVE_IDLE_SECONDS = 60.0
DEFAULT_MAX_GAP_SECONDS = 120.0
DEFAULT_SESSION_GAP_SECONDS = 300.0
DEFAULT_MIN_SESSION_SECONDS = 60.0
DEFAULT_BASELINE_GAP_MINUTES = 30
DEFAULT_BASELINE_TAIL_MINUTES = 15
MIN_COMPARISON_OVERLAP_SECONDS = 300.0
UNDECLARED_RATIO = 0.1
LIFE_CATEGORIES_FOLDED = frozenset(item.casefold() for item in LIFE_CATEGORIES)

AWAY_APPS = {"loginwindow", "screensaverengine", "screenlocker"}
PASSIVE_APPS = {
    "books",
    "facetime",
    "google meet",
    "iina",
    "microsoft teams",
    "music",
    "podcasts",
    "preview",
    "quicktime player",
    "tv",
    "vlc",
    "webex",
    "zoom.us",
}
PASSIVE_TITLE_PATTERNS = (
    "abema",
    "disney+",
    "hulu",
    "netflix",
    "prime video",
    "spotify",
    "tver",
    "u-next",
    "youtube",
)


@dataclass(frozen=True)
class Sample:
    sampled_at: datetime
    app_name: str | None = None
    window_title: str | None = None
    window_id: int | None = None
    idle_seconds: float | None = None
    is_locked: bool = False
    input_event_count: int | None = None
    sampled_at_unix: float | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "Sample":
        if not isinstance(payload, dict):
            raise ValueError("sample payload must be an object")
        sampled_at = parse_datetime(payload.get("sampled_at"))
        idle_raw = payload.get("idle_seconds")
        idle_seconds = float(idle_raw) if idle_raw is not None else None
        window_id = payload.get("window_id")
        input_count = payload.get("input_event_count")
        unix = payload.get("sampled_at_unix")
        return cls(
            sampled_at=sampled_at,
            app_name=_optional_text(payload.get("app_name")),
            window_title=_optional_text(payload.get("window_title")),
            window_id=int(window_id) if isinstance(window_id, (int, float)) else None,
            idle_seconds=idle_seconds,
            is_locked=bool(payload.get("is_locked")),
            input_event_count=(
                int(input_count) if isinstance(input_count, (int, float)) else None
            ),
            sampled_at_unix=float(unix) if isinstance(unix, (int, float)) else None,
        )


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime
    state: str
    app_name: str | None
    window_title: str | None
    gap_truncated: bool = False

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


@dataclass
class Session:
    start: datetime
    end: datetime
    app_name: str | None
    window_title: str | None
    active_seconds: float = 0.0
    passive_seconds: float = 0.0
    idle_seconds: float = 0.0
    away_seconds: float = 0.0
    unknown_seconds: float = 0.0
    interval_count: int = 0
    category: str | None = None
    sample_count: int = 0

    @property
    def engaged_seconds(self) -> float:
        return self.active_seconds + self.passive_seconds

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


def _optional_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def parse_datetime(value: Any, *, default_tz: ZoneInfo = JST) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        parsed = datetime.fromisoformat(value.strip())
    else:
        raise ValueError(f"invalid datetime: {value!r}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(JST)


def _in_date_range(
    day: date, start_date: date | None, end_date: date | None
) -> bool:
    if start_date is not None and day < start_date:
        return False
    if end_date is not None and day > end_date:
        return False
    return True


def load_samples(
    pilot_dir: Path,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[Sample]:
    directory = Path(pilot_dir)
    if not directory.exists():
        return []

    samples: list[Sample] = []
    for path in sorted(directory.glob("*.jsonl")):
        try:
            file_day = date.fromisoformat(path.stem)
        except ValueError:
            file_day = None
        if file_day is not None and not _in_date_range(file_day, start_date, end_date):
            continue

        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("invalid JSON at %s:%d", path, line_number)
                    continue
                try:
                    sample = Sample.from_payload(payload)
                except (TypeError, ValueError) as exc:
                    logger.warning(
                        "invalid sample at %s:%d: %s", path, line_number, exc
                    )
                    continue
                if not _in_date_range(sample.sampled_at.date(), start_date, end_date):
                    continue
                samples.append(sample)

    samples.sort(key=lambda item: item.sampled_at)
    by_timestamp: dict[datetime, Sample] = {}
    for sample in samples:
        by_timestamp[sample.sampled_at] = sample
    return [by_timestamp[key] for key in sorted(by_timestamp)]


def _classify_state_normalized(
    sample: Sample,
    *,
    active_idle_seconds: float,
    passive_app_keys: frozenset[str],
    passive_title_keys: Sequence[str],
) -> str:
    if sample.is_locked:
        return "away"

    app = (sample.app_name or "").strip()
    app_key = app.casefold()
    if app_key in AWAY_APPS:
        return "away"
    if not app_key:
        return "unknown"
    if sample.idle_seconds is None:
        return "unknown"
    if sample.idle_seconds < active_idle_seconds:
        return "active_input"
    if app_key in passive_app_keys:
        return "passive_engaged"

    title = (sample.window_title or "").casefold()
    if any(pattern in title for pattern in passive_title_keys):
        return "passive_engaged"
    return "idle_afk"


def _normalize_passive(
    passive_apps: Iterable[str] | None,
    passive_title_patterns: Iterable[str] | None,
) -> tuple[frozenset[str], tuple[str, ...]]:
    app_keys = frozenset(
        item.casefold() for item in (passive_apps or PASSIVE_APPS)
    )
    title_keys = tuple(
        pattern.casefold()
        for pattern in (passive_title_patterns or PASSIVE_TITLE_PATTERNS)
    )
    return app_keys, title_keys


def classify_state(
    sample: Sample,
    *,
    active_idle_seconds: float = DEFAULT_ACTIVE_IDLE_SECONDS,
    passive_apps: Iterable[str] | None = None,
    passive_title_patterns: Iterable[str] | None = None,
) -> str:
    passive_app_keys, passive_title_keys = _normalize_passive(
        passive_apps, passive_title_patterns
    )
    return _classify_state_normalized(
        sample,
        active_idle_seconds=active_idle_seconds,
        passive_app_keys=passive_app_keys,
        passive_title_keys=passive_title_keys,
    )


def build_intervals(
    samples: Sequence[Sample],
    *,
    active_idle_seconds: float = DEFAULT_ACTIVE_IDLE_SECONDS,
    passive_apps: Iterable[str] | None = None,
    passive_title_patterns: Iterable[str] | None = None,
    max_gap_seconds: float = DEFAULT_MAX_GAP_SECONDS,
    tail_seconds: float = 0.0,
) -> list[Interval]:
    if not samples:
        return []

    passive_app_keys, passive_title_keys = _normalize_passive(
        passive_apps, passive_title_patterns
    )
    ordered = sorted(samples, key=lambda item: item.sampled_at)
    intervals: list[Interval] = []
    for index, sample in enumerate(ordered):
        start = sample.sampled_at
        truncated = False
        if index + 1 < len(ordered):
            next_start = ordered[index + 1].sampled_at
            gap = (next_start - start).total_seconds()
            if gap <= 0:
                continue
            if gap > max_gap_seconds:
                end = start + timedelta(seconds=max_gap_seconds)
                truncated = True
            else:
                end = next_start
        else:
            end = start + timedelta(seconds=max(0.0, tail_seconds))

        if end <= start:
            continue

        intervals.append(
            Interval(
                start=start,
                end=end,
                state=_classify_state_normalized(
                    sample,
                    active_idle_seconds=active_idle_seconds,
                    passive_app_keys=passive_app_keys,
                    passive_title_keys=passive_title_keys,
                ),
                app_name=sample.app_name,
                window_title=sample.window_title,
                gap_truncated=truncated,
            )
        )
    return intervals


def _overlap_seconds(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> float:
    latest_start = max(a_start, b_start)
    earliest_end = min(a_end, b_end)
    return max(0.0, (earliest_end - latest_start).total_seconds())


def _app_key(app_name: str | None) -> str:
    return (app_name or "Unknown").strip().casefold()


def _session_key(app_name: str | None, window_title: str | None) -> str:
    title_key = (window_title or "").strip().casefold()
    return f"{_app_key(app_name)}\x00{title_key}"


def _finalize_session(
    *,
    start: datetime,
    end: datetime,
    app_name: str | None,
    title_seconds: Counter[str],
    interval_count: int,
    intervals: Sequence[Interval],
) -> Session:
    breakdown: defaultdict[str, float] = defaultdict(float)
    for interval in intervals:
        overlap = _overlap_seconds(interval.start, interval.end, start, end)
        if overlap > 0:
            breakdown[interval.state] += overlap

    span = max(0.0, (end - start).total_seconds())
    known = (
        breakdown["active_input"]
        + breakdown["passive_engaged"]
        + breakdown["idle_afk"]
        + breakdown["away"]
    )
    title = title_seconds.most_common(1)[0][0] if title_seconds else None
    return Session(
        start=start,
        end=end,
        app_name=app_name,
        window_title=title,
        active_seconds=breakdown["active_input"],
        passive_seconds=breakdown["passive_engaged"],
        idle_seconds=breakdown["idle_afk"],
        away_seconds=breakdown["away"],
        unknown_seconds=max(0.0, span - known),
        interval_count=interval_count,
        sample_count=interval_count,
    )


def build_sessions(
    intervals: Sequence[Interval],
    *,
    gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS,
    min_engaged_seconds: float = DEFAULT_MIN_SESSION_SECONDS,
) -> list[Session]:
    engaged = [item for item in intervals if item.state in ENGAGED_STATES]
    if not engaged:
        return []

    sessions: list[Session] = []
    current_key: str | None = None
    current_start: datetime | None = None
    current_end: datetime | None = None
    current_app: str | None = None
    current_intervals = 0
    title_seconds: Counter[str] = Counter()

    def close_current() -> None:
        nonlocal current_key, current_start, current_end, current_app
        nonlocal current_intervals, title_seconds
        if current_start is None or current_end is None:
            return
        session = _finalize_session(
            start=current_start,
            end=current_end,
            app_name=current_app,
            title_seconds=title_seconds,
            interval_count=current_intervals,
            intervals=intervals,
        )
        if session.engaged_seconds >= min_engaged_seconds:
            sessions.append(session)
        current_key = None
        current_start = None
        current_end = None
        current_app = None
        current_intervals = 0
        title_seconds = Counter()

    for interval in engaged:
        key = _session_key(interval.app_name, interval.window_title)
        continues = (
            current_key == key
            and current_end is not None
            and (interval.start - current_end).total_seconds() <= gap_seconds
        )
        if not continues:
            close_current()
            current_key = key
            current_start = interval.start
            current_end = interval.end
            current_app = interval.app_name
            current_intervals = 0
            title_seconds = Counter()

        if current_end is None or interval.end > current_end:
            current_end = interval.end
        current_intervals += 1
        if interval.window_title:
            title_seconds[interval.window_title] += interval.duration_seconds

    close_current()
    sessions.sort(key=lambda item: item.start)
    return sessions


def _finalize_baseline_session(
    items: list[tuple[datetime, dict[str, Any]]],
    category_key: str,
    tail_minutes: int,
) -> Session:
    start = items[0][0]
    end = items[-1][0] + timedelta(minutes=tail_minutes)
    if end <= start:
        end = start + timedelta(minutes=tail_minutes)
    last_row = items[-1][1]
    category = next(
        (
            row.get("category")
            for _, row in reversed(items)
            if row.get("category")
        ),
        category_key,
    )
    return Session(
        start=start,
        end=end,
        app_name=last_row.get("app_name"),
        window_title=last_row.get("window_title"),
        active_seconds=(end - start).total_seconds(),
        interval_count=len(items),
        category=category,
        sample_count=len(items),
    )


def build_baseline_sessions(
    rows: Iterable[dict[str, Any]],
    *,
    gap_minutes: int = DEFAULT_BASELINE_GAP_MINUTES,
    tail_minutes: int = DEFAULT_BASELINE_TAIL_MINUTES,
) -> list[Session]:
    grouped: defaultdict[str, list[tuple[datetime, dict[str, Any]]]] = defaultdict(list)
    for row in rows:
        try:
            occurred = parse_datetime(row.get("occurred_at"))
        except (TypeError, ValueError):
            continue
        key = str(row.get("category_id") or row.get("category") or "unknown")
        grouped[key].append((occurred, row))

    sessions: list[Session] = []
    for key, items in grouped.items():
        items.sort(key=lambda item: item[0])
        current: list[tuple[datetime, dict[str, Any]]] = []
        last: datetime | None = None
        for occurred, row in items:
            if last is not None and (occurred - last) > timedelta(minutes=gap_minutes):
                sessions.append(_finalize_baseline_session(current, key, tail_minutes))
                current = []
            current.append((occurred, row))
            last = occurred
        if current:
            sessions.append(_finalize_baseline_session(current, key, tail_minutes))

    sessions.sort(key=lambda item: item.start)
    return sessions


def _readonly_connection(db_path: Path) -> sqlite3.Connection:
    uri = Path(db_path).expanduser().resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_planner_entries(
    db_path: Path | None,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    if db_path is None:
        return []
    path = Path(db_path)
    if not path.exists():
        logger.warning("planner database does not exist: %s", path)
        return []

    start_bound = datetime.combine(start_date, time.min, tzinfo=JST).isoformat(
        timespec="seconds"
    )
    end_bound = datetime.combine(
        end_date + timedelta(days=1), time.min, tzinfo=JST
    ).isoformat(timespec="seconds")

    try:
        conn = _readonly_connection(path)
    except sqlite3.Error as exc:
        logger.warning("cannot open planner database read-only: %s", exc)
        return []

    select_with_category_id = """
        SELECT entry_id, entry_date, start_at, end_at, title, category,
               category_id, source, status
        FROM planner_time_entries
        WHERE status = 'recorded'
          AND source IN ('manual', 'recurring')
          AND start_at < ?
          AND end_at > ?
        ORDER BY start_at ASC
    """
    select_without_category_id = """
        SELECT entry_id, entry_date, start_at, end_at, title, category,
               NULL AS category_id, source, status
        FROM planner_time_entries
        WHERE status = 'recorded'
          AND source IN ('manual', 'recurring')
          AND start_at < ?
          AND end_at > ?
        ORDER BY start_at ASC
    """
    params = (end_bound, start_bound)
    try:
        try:
            rows = conn.execute(select_with_category_id, params).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such column: category_id" not in str(exc).casefold():
                raise
            logger.warning(
                "planner_time_entries has no category_id; using category names"
            )
            rows = conn.execute(select_without_category_id, params).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).casefold():
            logger.warning("planner_time_entries table is missing")
            return []
        raise
    finally:
        conn.close()

    entries: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["start_at_dt"] = parse_datetime(item.get("start_at"))
            item["end_at_dt"] = parse_datetime(item.get("end_at"))
        except (TypeError, ValueError):
            continue
        entries.append(item)
    return entries


def load_category_activity_flags(
    db_path: Path | None,
) -> dict[str, dict[str, bool]]:
    """Return category_id / name -> activity_enabled mappings.

    The user-managed ``categories`` table is the source of truth for whether a
    category is used by activity classification. Life categories are seeded
    with ``activity_enabled = 0``; users can add their own non-screen
    categories. Missing or older tables yield an empty mapping so callers can
    fall back to the legacy ``LIFE_CATEGORIES`` names.
    """
    empty = {"by_id": {}, "by_name": {}}
    if db_path is None:
        return empty
    path = Path(db_path)
    if not path.exists():
        return empty

    try:
        conn = _readonly_connection(path)
    except sqlite3.Error as exc:
        logger.warning("cannot open category database read-only: %s", exc)
        return empty

    try:
        rows = conn.execute(
            "SELECT category_id, name, activity_enabled FROM categories"
        ).fetchall()
    except sqlite3.OperationalError as exc:
        message = str(exc).casefold()
        if "no such table" in message or "no such column" in message:
            return empty
        raise
    finally:
        conn.close()

    by_id: dict[str, bool] = {}
    by_name: dict[str, bool] = {}
    for row in rows:
        enabled = bool(row["activity_enabled"])
        by_id[str(row["category_id"])] = enabled
        by_name[str(row["name"]).casefold()] = enabled
    return {"by_id": by_id, "by_name": by_name}


def is_screen_inferable_entry(
    entry: dict[str, Any],
    category_flags: dict[str, dict[str, bool]],
) -> bool:
    category_id = entry.get("category_id")
    if category_id:
        key = str(category_id)
        if key in category_flags["by_id"]:
            return category_flags["by_id"][key]

    name = (entry.get("category") or "").strip().casefold()
    if name and name in category_flags["by_name"]:
        return category_flags["by_name"][name]

    return name not in LIFE_CATEGORIES_FOLDED


def load_baseline_rows(
    db_path: Path | None,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    if db_path is None:
        return []
    path = Path(db_path)
    if not path.exists():
        logger.warning("activity database does not exist: %s", path)
        return []

    try:
        conn = _readonly_connection(path)
    except sqlite3.Error as exc:
        logger.warning("cannot open activity database read-only: %s", exc)
        return []

    try:
        rows = conn.execute(
            """
            SELECT activity_date, occurred_at, app_name, window_title,
                   category, category_id, summary
            FROM activity_logs
            WHERE activity_date >= ? AND activity_date <= ?
            ORDER BY occurred_at ASC
            """,
            (start_date.isoformat(), end_date.isoformat()),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).casefold():
            logger.warning("activity_logs table is missing")
            return []
        raise
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _session_ranges(sessions: Iterable[Session]) -> list[tuple[datetime, datetime]]:
    return [(item.start, item.end) for item in sessions]


def union_seconds(
    ranges: Iterable[tuple[datetime, datetime]],
    start: datetime,
    end: datetime,
) -> float:
    clipped: list[tuple[datetime, datetime]] = []
    for range_start, range_end in ranges:
        clipped_start = max(start, range_start)
        clipped_end = min(end, range_end)
        if clipped_end > clipped_start:
            clipped.append((clipped_start, clipped_end))
    if not clipped:
        return 0.0

    clipped.sort()
    total = 0.0
    current_start, current_end = clipped[0]
    for range_start, range_end in clipped[1:]:
        if range_start <= current_end:
            current_end = max(current_end, range_end)
        else:
            total += (current_end - current_start).total_seconds()
            current_start, current_end = range_start, range_end
    total += (current_end - current_start).total_seconds()
    return total


def _best_match(
    sessions: Sequence[Session], start: datetime, end: datetime
) -> tuple[Session | None, float]:
    best: Session | None = None
    best_overlap = 0.0
    for session in sessions:
        overlap = _overlap_seconds(session.start, session.end, start, end)
        if overlap > best_overlap:
            best = session
            best_overlap = overlap
    return best, best_overlap


def _median(values: list[float]) -> float | None:
    return median(values) if values else None


def _coverage_metrics(
    sessions: Sequence[Session],
    entries: Sequence[dict[str, Any]],
    *,
    ranges: Sequence[tuple[datetime, datetime]] | None = None,
    window: tuple[datetime, datetime] | None = None,
) -> dict[str, Any]:
    if ranges is None:
        ranges = _session_ranges(sessions)
    ratios: list[float] = []
    start_errors: list[float] = []
    end_errors: list[float] = []
    covered_50 = 0
    covered_80 = 0
    short_ratios: list[float] = []
    long_ratios: list[float] = []
    compared = 0

    for entry in entries:
        start = entry["start_at_dt"]
        end = entry["end_at_dt"]
        if window is not None:
            start = max(start, window[0])
            end = min(end, window[1])
        duration = (end - start).total_seconds()
        if duration < MIN_COMPARISON_OVERLAP_SECONDS:
            continue
        compared += 1
        ratio = union_seconds(ranges, start, end) / duration
        ratios.append(ratio)
        if ratio >= 0.5:
            covered_50 += 1
        if ratio >= 0.8:
            covered_80 += 1
        if duration <= 30 * 60:
            short_ratios.append(ratio)
        else:
            long_ratios.append(ratio)

        best, overlap = _best_match(sessions, start, end)
        if best is not None and overlap / duration >= 0.5:
            start_errors.append(abs((best.start - start).total_seconds()) / 60)
            end_errors.append(abs((best.end - end).total_seconds()) / 60)

    return {
        "entry_count": compared,
        "coverage_mean": mean(ratios) if ratios else None,
        "coverage_median": _median(ratios),
        "covered_50": covered_50,
        "covered_80": covered_80,
        "start_error_median_minutes": _median(start_errors),
        "end_error_median_minutes": _median(end_errors),
        "short_entry_coverage_mean": mean(short_ratios) if short_ratios else None,
        "long_entry_coverage_mean": mean(long_ratios) if long_ratios else None,
    }


def _undeclared_metrics(
    sessions: Sequence[Session],
    entries: Sequence[dict[str, Any]],
    *,
    min_engaged_seconds: float,
) -> dict[str, Any]:
    entry_ranges = [
        (entry["start_at_dt"], entry["end_at_dt"]) for entry in entries
    ]
    count = 0
    seconds = 0.0
    for session in sessions:
        if session.engaged_seconds < min_engaged_seconds:
            continue
        covered = union_seconds(entry_ranges, session.start, session.end)
        if covered / max(1.0, session.engaged_seconds) < UNDECLARED_RATIO:
            count += 1
            seconds += session.engaged_seconds
    return {"count": count, "seconds": seconds}


def compare_with_planner(
    pilot_sessions: Sequence[Session],
    pilot_intervals: Sequence[Interval],
    baseline_sessions: Sequence[Session],
    entries: Sequence[dict[str, Any]],
    *,
    min_session_seconds: float = DEFAULT_MIN_SESSION_SECONDS,
    window: tuple[datetime, datetime] | None = None,
) -> dict[str, Any]:
    engaged_ranges = [
        (item.start, item.end)
        for item in pilot_intervals
        if item.state in ENGAGED_STATES
    ]
    pilot = _coverage_metrics(pilot_sessions, entries, window=window)
    pilot_engaged = _coverage_metrics(
        pilot_sessions, entries, ranges=engaged_ranges, window=window
    )
    pilot["engaged_coverage_mean"] = pilot_engaged["coverage_mean"]
    pilot["engaged_covered_80"] = pilot_engaged["covered_80"]
    baseline = _coverage_metrics(baseline_sessions, entries, window=window)
    baseline["engaged_coverage_mean"] = baseline["coverage_mean"]
    baseline["engaged_covered_80"] = baseline["covered_80"]
    pilot["undeclared"] = _undeclared_metrics(
        pilot_sessions, entries, min_engaged_seconds=min_session_seconds
    )
    baseline["undeclared"] = _undeclared_metrics(
        baseline_sessions, entries, min_engaged_seconds=min_session_seconds
    )

    improved = 0
    regressed = 0
    if entries:
        pilot_ranges = _session_ranges(pilot_sessions)
        baseline_ranges = _session_ranges(baseline_sessions)
        for entry in entries:
            start = entry["start_at_dt"]
            end = entry["end_at_dt"]
            if window is not None:
                start = max(start, window[0])
                end = min(end, window[1])
            duration = (end - start).total_seconds()
            if duration < MIN_COMPARISON_OVERLAP_SECONDS:
                continue
            pilot_ratio = union_seconds(pilot_ranges, start, end) / duration
            baseline_ratio = union_seconds(baseline_ranges, start, end) / duration
            if pilot_ratio - baseline_ratio >= 0.2:
                improved += 1
            elif baseline_ratio - pilot_ratio >= 0.2:
                regressed += 1

    return {
        "pilot": pilot,
        "baseline": baseline,
        "improved_entries": improved,
        "regressed_entries": regressed,
    }


def count_switches(
    intervals: Sequence[Interval], *, gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS
) -> int:
    switches = 0
    previous: Interval | None = None
    for interval in intervals:
        if interval.state not in ENGAGED_STATES:
            continue
        if previous is not None:
            gap = (interval.start - previous.end).total_seconds()
            if gap <= gap_seconds and _app_key(previous.app_name) != _app_key(
                interval.app_name
            ):
                switches += 1
        previous = interval
    return switches


def build_daily_breakdown(
    samples: Sequence[Sample],
    intervals: Sequence[Interval],
    sessions: Sequence[Session],
) -> list[dict[str, Any]]:
    days: defaultdict[date, dict[str, Any]] = defaultdict(
        lambda: {
            "samples": 0,
            "first_at": None,
            "last_at": None,
            "active_seconds": 0.0,
            "passive_seconds": 0.0,
            "idle_seconds": 0.0,
            "away_seconds": 0.0,
            "session_count": 0,
            "longest_focus_seconds": 0.0,
            "switch_count": 0,
        }
    )

    for sample in samples:
        bucket = days[sample.sampled_at.date()]
        bucket["samples"] += 1
        if bucket["first_at"] is None or sample.sampled_at < bucket["first_at"]:
            bucket["first_at"] = sample.sampled_at
        if bucket["last_at"] is None or sample.sampled_at > bucket["last_at"]:
            bucket["last_at"] = sample.sampled_at
    for interval in intervals:
        bucket = days[interval.start.date()]
        if interval.state == "active_input":
            bucket["active_seconds"] += interval.duration_seconds
        elif interval.state == "passive_engaged":
            bucket["passive_seconds"] += interval.duration_seconds
        elif interval.state == "idle_afk":
            bucket["idle_seconds"] += interval.duration_seconds
        elif interval.state == "away":
            bucket["away_seconds"] += interval.duration_seconds
    for session in sessions:
        bucket = days[session.start.date()]
        bucket["session_count"] += 1
        bucket["longest_focus_seconds"] = max(
            bucket["longest_focus_seconds"], session.engaged_seconds
        )

    for day, day_intervals in _group_intervals_by_day(intervals).items():
        days[day]["switch_count"] = count_switches(day_intervals)

    result: list[dict[str, Any]] = []
    for day in sorted(days):
        bucket = days[day]
        first_at = bucket.pop("first_at", None)
        last_at = bucket.pop("last_at", None)
        span_seconds = (
            (last_at - first_at).total_seconds()
            if first_at is not None and last_at is not None
            else 0.0
        )
        known_seconds = (
            bucket["active_seconds"]
            + bucket["passive_seconds"]
            + bucket["idle_seconds"]
            + bucket["away_seconds"]
        )
        unknown_seconds = max(0.0, span_seconds - known_seconds)
        active_hours = (
            bucket["active_seconds"] + bucket["passive_seconds"]
        ) / 3600
        switches_per_hour = (
            bucket["switch_count"] / active_hours if active_hours > 0 else 0.0
        )
        result.append(
            {
                "date": day.isoformat(),
                **bucket,
                "first_sample": (
                    first_at.isoformat(timespec="seconds") if first_at else None
                ),
                "last_sample": (
                    last_at.isoformat(timespec="seconds") if last_at else None
                ),
                "span_seconds": span_seconds,
                "unknown_seconds": unknown_seconds,
                "switches_per_active_hour": switches_per_hour,
            }
        )
    return result


def _group_intervals_by_day(
    intervals: Sequence[Interval],
) -> dict[date, list[Interval]]:
    grouped: defaultdict[date, list[Interval]] = defaultdict(list)
    for interval in intervals:
        grouped[interval.start.date()].append(interval)
    return grouped


def top_apps(
    intervals: Sequence[Interval], *, limit: int = 15
) -> list[dict[str, Any]]:
    totals: defaultdict[str, float] = defaultdict(float)
    missing_titles: defaultdict[str, float] = defaultdict(float)
    for interval in intervals:
        if interval.state in ENGAGED_STATES:
            app_name = interval.app_name or "Unknown"
            totals[app_name] += interval.duration_seconds
            if not interval.window_title:
                missing_titles[app_name] += interval.duration_seconds
    ordered = sorted(totals.items(), key=lambda item: item[1], reverse=True)
    return [
        {
            "app_name": app_name,
            "seconds": seconds,
            "missing_title_seconds": missing_titles[app_name],
        }
        for app_name, seconds in ordered[:limit]
    ]


def session_length_stats(sessions: Sequence[Session]) -> dict[str, Any]:
    lengths = sorted(session.engaged_seconds for session in sessions)
    if not lengths:
        return {
            "count": 0,
            "median_seconds": None,
            "p90_seconds": None,
            "max_seconds": 0.0,
            "over_60m": 0,
            "over_120m": 0,
            "over_240m": 0,
        }
    p90_index = min(len(lengths) - 1, int(len(lengths) * 0.9))
    return {
        "count": len(lengths),
        "median_seconds": median(lengths),
        "p90_seconds": lengths[p90_index],
        "max_seconds": lengths[-1],
        "over_60m": sum(1 for value in lengths if value >= 60 * 60),
        "over_120m": sum(1 for value in lengths if value >= 120 * 60),
        "over_240m": sum(1 for value in lengths if value >= 240 * 60),
    }


def _session_to_dict(session: Session) -> dict[str, Any]:
    return {
        "start": session.start.isoformat(timespec="seconds"),
        "end": session.end.isoformat(timespec="seconds"),
        "app_name": session.app_name,
        "window_title": session.window_title,
        "category": session.category,
        "duration_minutes": round(session.duration_seconds / 60, 1),
        "engaged_minutes": round(session.engaged_seconds / 60, 1),
        "active_minutes": round(session.active_seconds / 60, 1),
        "passive_minutes": round(session.passive_seconds / 60, 1),
        "idle_minutes": round(session.idle_seconds / 60, 1),
        "away_minutes": round(session.away_seconds / 60, 1),
        "unknown_minutes": round(session.unknown_seconds / 60, 1),
        "sample_count": session.sample_count,
    }


def analyze(
    *,
    pilot_dir: Path,
    db_path: Path | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    active_idle_seconds: float = DEFAULT_ACTIVE_IDLE_SECONDS,
    passive_apps: Iterable[str] | None = None,
    passive_title_patterns: Iterable[str] | None = None,
    max_gap_seconds: float = DEFAULT_MAX_GAP_SECONDS,
    session_gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS,
    min_session_seconds: float = DEFAULT_MIN_SESSION_SECONDS,
    tail_seconds: float = 0.0,
    baseline_gap_minutes: int = DEFAULT_BASELINE_GAP_MINUTES,
    baseline_tail_minutes: int = DEFAULT_BASELINE_TAIL_MINUTES,
) -> dict[str, Any]:
    samples = load_samples(pilot_dir, start_date, end_date)
    if samples:
        if start_date is None:
            start_date = samples[0].sampled_at.date()
        if end_date is None:
            end_date = samples[-1].sampled_at.date()
    if start_date is None or end_date is None:
        today = datetime.now(JST).date()
        start_date = start_date or today
        end_date = end_date or start_date

    intervals = build_intervals(
        samples,
        active_idle_seconds=active_idle_seconds,
        passive_apps=passive_apps,
        passive_title_patterns=passive_title_patterns,
        max_gap_seconds=max_gap_seconds,
        tail_seconds=tail_seconds,
    )
    sessions = build_sessions(
        intervals,
        gap_seconds=session_gap_seconds,
        min_engaged_seconds=min_session_seconds,
    )

    baseline_rows = load_baseline_rows(db_path, start_date, end_date)
    baseline_sessions = build_baseline_sessions(
        baseline_rows,
        gap_minutes=baseline_gap_minutes,
        tail_minutes=baseline_tail_minutes,
    )
    entries = load_planner_entries(db_path, start_date, end_date)
    category_flags = load_category_activity_flags(db_path)
    screen_entries: list[dict[str, Any]] = []
    life_entries: list[dict[str, Any]] = []
    for entry in entries:
        if is_screen_inferable_entry(entry, category_flags):
            screen_entries.append(entry)
        else:
            life_entries.append(entry)

    pilot_window: tuple[datetime, datetime] | None = None
    if samples:
        pilot_start = samples[0].sampled_at
        pilot_end = samples[-1].sampled_at + timedelta(
            seconds=max(0.0, tail_seconds)
        )
        if pilot_end > pilot_start:
            pilot_window = (pilot_start, pilot_end)

    comparison = compare_with_planner(
        sessions,
        intervals,
        baseline_sessions,
        screen_entries,
        min_session_seconds=min_session_seconds,
        window=pilot_window,
    )
    comparison_all = compare_with_planner(
        sessions,
        intervals,
        baseline_sessions,
        entries,
        min_session_seconds=min_session_seconds,
        window=pilot_window,
    )
    comparison_life = compare_with_planner(
        sessions,
        intervals,
        baseline_sessions,
        life_entries,
        min_session_seconds=min_session_seconds,
        window=pilot_window,
    )
    comparison_available = bool(intervals)

    sample_sessions = sorted(
        sessions, key=lambda item: item.engaged_seconds, reverse=True
    )[:15]

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "pilot_dir": str(pilot_dir),
        "db_path": str(db_path) if db_path else None,
        "parameters": {
            "active_idle_seconds": active_idle_seconds,
            "max_gap_seconds": max_gap_seconds,
            "session_gap_seconds": session_gap_seconds,
            "min_session_seconds": min_session_seconds,
            "tail_seconds": tail_seconds,
            "baseline_gap_minutes": baseline_gap_minutes,
            "baseline_tail_minutes": baseline_tail_minutes,
        },
        "pilot_window": (
            {
                "start": pilot_window[0].isoformat(timespec="seconds"),
                "end": pilot_window[1].isoformat(timespec="seconds"),
            }
            if pilot_window
            else None
        ),
        "sample_count": len(samples),
        "interval_count": len(intervals),
        "session_count": len(sessions),
        "baseline_session_count": len(baseline_sessions),
        "planner_entry_count": len(entries),
        "entry_counts": {
            "all": len(entries),
            "screen": len(screen_entries),
            "life": len(life_entries),
        },
        "daily": build_daily_breakdown(samples, intervals, sessions),
        "session_stats": session_length_stats(sessions),
        "top_apps": top_apps(intervals),
        "comparison_available": comparison_available,
        "comparison": comparison,
        "comparison_all": comparison_all,
        "comparison_life": comparison_life,
        "sample_sessions": [_session_to_dict(item) for item in sample_sessions],
    }


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def format_percent(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.0f}%"


def format_minutes(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.0f}分"


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(
        f"# Activity Pilot Report ({report['start_date']} .. {report['end_date']})"
    )
    lines.append("")
    lines.append(
        "シャドー計測の結果です。本番の `activity_logs` やプランナー記録は変更していません。"
    )
    lines.append("")

    lines.append("## データ")
    lines.append("")
    lines.append(f"- サンプル数: {report['sample_count']}")
    lines.append(f"- 区間数: {report['interval_count']}")
    lines.append(f"- パイロットセッション数: {report['session_count']}")
    lines.append(f"- 現行15分ログのセッション数: {report['baseline_session_count']}")
    session_stats = report.get("session_stats")
    if session_stats and session_stats.get("count"):
        lines.append(
            "- セッション長: 中央値 {median} / p90 {p90} / 最長 {longest}"
            "（60分以上 {over60}件 / 120分以上 {over120}件）".format(
                median=format_duration(session_stats.get("median_seconds")),
                p90=format_duration(session_stats.get("p90_seconds")),
                longest=format_duration(session_stats.get("max_seconds")),
                over60=session_stats.get("over_60m", 0),
                over120=session_stats.get("over_120m", 0),
            )
        )
    entry_counts = report.get("entry_counts", {})
    lines.append(
        f"- 読み込んだプランナー記録: {report['planner_entry_count']}"
        f"（画面判定可能 {entry_counts.get('screen', '-')} / 対象外 {entry_counts.get('life', '-')}）"
    )
    if report.get("pilot_window"):
        lines.append(
            "- パイロット観測: {start} .. {end}（比較はこの範囲にクリップ）".format(
                start=report["pilot_window"]["start"],
                end=report["pilot_window"]["end"],
            )
        )
    lines.append("")

    lines.append("## 日別")
    lines.append("")
    lines.append(
        "| 日付 | 観測範囲 | アクティブ | パッシブ | アイドル | ロック | 不明 | セッション | 最長集中 | 切替/時 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for day in report["daily"]:
        lines.append(
            "| {date} | {span} | {active} | {passive} | {idle} | {away} | {unknown} | {sessions} | {longest} | {switches:.1f} |".format(
                date=day["date"],
                span=format_duration(day["span_seconds"]),
                active=format_duration(day["active_seconds"]),
                passive=format_duration(day["passive_seconds"]),
                idle=format_duration(day["idle_seconds"]),
                away=format_duration(day["away_seconds"]),
                unknown=format_duration(day["unknown_seconds"]),
                sessions=day["session_count"],
                longest=format_duration(day["longest_focus_seconds"]),
                switches=day["switches_per_active_hour"],
            )
        )
    lines.append("")

    comparison = report["comparison"]
    pilot = comparison["pilot"]
    baseline = comparison["baseline"]
    all_comparison = report.get("comparison_all")
    lines.append("## プランナー記録との比較（画面判定可能カテゴリ）")
    lines.append("")
    lines.append(
        "活動分類の対象外カテゴリは、"
        "画面活動から判定できないため主指標から除外しています。"
    )
    lines.append("")
    if not report.get("comparison_available", True):
        lines.append(
            "パイロットの区間がまだありません。サンプラーが数分以上動いた後に再実行してください。"
        )
    elif report["planner_entry_count"] == 0:
        lines.append(
            "比較できるプランナー記録（manual / recurring の recorded）がありません。"
            "記録がある日に再実行すると、カバレッジと境界誤差が出ます。"
        )
    elif entry_counts.get("screen", 0) == 0:
        lines.append(
            "活動分類の対象となるプランナー記録がありません。"
            "対象外カテゴリの記録は下の参考値を確認してください。"
        )
    elif pilot["entry_count"] == 0:
        lines.append(
            "活動分類の対象となるプランナー記録が、パイロット観測と5分以上重なりません。"
            "サンプラーをしばらく動かした後に再実行してください。"
        )
    else:
        lines.append("| 指標 | 現行15分ログ | パイロット |")
        lines.append("|---|---:|---:|")
        lines.append(
            f"| 比較対象（5分以上） | {baseline['entry_count']}件 | {pilot['entry_count']}件 |"
        )
        lines.append(
            f"| 平均カバレッジ（区間） | {format_percent(baseline['coverage_mean'])} | {format_percent(pilot['coverage_mean'])} |"
        )
        lines.append(
            f"| 平均カバレッジ（アクティブのみ） | {format_percent(baseline['engaged_coverage_mean'])} | {format_percent(pilot['engaged_coverage_mean'])} |"
        )
        lines.append(
            f"| 80%以上カバーした記録 | {baseline['covered_80']} | {pilot['covered_80']} |"
        )
        lines.append(
            f"| 開始時刻の誤差（中央値） | {format_minutes(baseline['start_error_median_minutes'])} | {format_minutes(pilot['start_error_median_minutes'])} |"
        )
        lines.append(
            f"| 終了時刻の誤差（中央値） | {format_minutes(baseline['end_error_median_minutes'])} | {format_minutes(pilot['end_error_median_minutes'])} |"
        )
        undeclared = (
            all_comparison["pilot"]["undeclared"]
            if all_comparison
            else pilot["undeclared"]
        )
        undeclared_baseline = (
            all_comparison["baseline"]["undeclared"]
            if all_comparison
            else baseline["undeclared"]
        )
        lines.append(
            f"| 未宣言セッション（全記録基準） | {undeclared_baseline['count']}件 / {format_duration(undeclared_baseline['seconds'])} | {undeclared['count']}件 / {format_duration(undeclared['seconds'])} |"
        )
        lines.append(
            f"| 短時間記録（30分以下）の平均カバレッジ | {format_percent(baseline['short_entry_coverage_mean'])} | {format_percent(pilot['short_entry_coverage_mean'])} |"
        )
        lines.append("")
        lines.append(
            f"- パイロットで改善した記録: {comparison['improved_entries']}件"
        )
        lines.append(
            f"- パイロットで悪化した記録: {comparison['regressed_entries']}件"
        )
    lines.append("")

    life_comparison = report.get("comparison_life")
    if (
        report.get("comparison_available")
        and life_comparison
        and life_comparison["pilot"]["entry_count"] > 0
    ):
        life_pilot = life_comparison["pilot"]
        life_baseline = life_comparison["baseline"]
        lines.append("## 参考: 活動分類の対象外カテゴリ")
        lines.append("")
        lines.append(
            "活動分類の対象外カテゴリは、"
            "画面活動から判定できないため低いカバレッジは想定内です。"
        )
        lines.append("")
        lines.append("| 指標 | 現行15分ログ | パイロット |")
        lines.append("|---|---:|---:|")
        lines.append(
            f"| 比較対象（5分以上） | {life_baseline['entry_count']}件 | {life_pilot['entry_count']}件 |"
        )
        lines.append(
            f"| 平均カバレッジ | {format_percent(life_baseline['coverage_mean'])} | {format_percent(life_pilot['coverage_mean'])} |"
        )
        lines.append(
            f"| 80%以上カバーした記録 | {life_baseline['covered_80']} | {life_pilot['covered_80']} |"
        )
        lines.append("")

    if (
        report.get("comparison_available")
        and all_comparison
        and all_comparison["pilot"]["entry_count"] > 0
    ):
        all_pilot = all_comparison["pilot"]
        all_baseline = all_comparison["baseline"]
        lines.append(
            "- 全カテゴリ（生活含む、参考）: パイロット "
            f"{format_percent(all_pilot['coverage_mean'])} / 現行 "
            f"{format_percent(all_baseline['coverage_mean'])}"
        )
        lines.append("")

    lines.append("## アプリ別エンゲージ時間（アクティブ＋パッシブ）")
    lines.append("")
    lines.append("| アプリ | 時間 | タイトル欠損 |")
    lines.append("|---|---:|---:|")
    for item in report["top_apps"]:
        total_seconds = item.get("seconds", 0.0)
        missing_seconds = item.get("missing_title_seconds", 0.0)
        missing_percent = (
            missing_seconds / total_seconds * 100 if total_seconds else 0.0
        )
        lines.append(
            f"| {_md_cell(item['app_name'])} | {format_duration(total_seconds)} | {missing_percent:.0f}% |"
        )
    lines.append("")

    lines.append("## セッション例")
    lines.append("")
    lines.append("| 開始 | 終了 | アプリ | ウィンドウ | 実時間 | アクティブ |")
    lines.append("|---|---|---|---|---:|---:|")
    for session in report["sample_sessions"]:
        lines.append(
            "| {start} | {end} | {app} | {title} | {engaged} | {active} |".format(
                start=session["start"][11:16],
                end=session["end"][11:16],
                app=_md_cell(session["app_name"] or "-"),
                title=_md_cell(session["window_title"] or "-")[:50],
                engaged=format_duration(session["engaged_minutes"] * 60),
                active=format_duration(session["active_minutes"] * 60),
            )
        )
    lines.append("")
    lines.append("## 注意")
    lines.append("")
    lines.append(
        "- 正解データはプランナーの manual / recurring 記録です。すべての作業を記録しているわけではないため、未宣言セッションは誤りとは限りません。"
    )
    lines.append(
        "- 主比較は画面判定可能カテゴリのみです。生活カテゴリは参考値で、低カバレッジは想定内です。"
    )
    lines.append(
        "- 終了時刻の誤差は、記録より長いセッション（追加の作業を拾った場合）でも大きくなります。候補確定時に編集する前提で見てください。"
    )
    lines.append(
        "- `passive_engaged` はアプリ名・ウィンドウタイトルのヒューリスティックです。読書・動画・会議の判定精度は、実データを見ながら調整してください。"
    )
    lines.append(
        "- 画面キャプチャ・OCR・クリップボード・LLM は使っていません。保存先は `logs/activity_pilot/` で、Git 管理外です。"
    )
    return "\n".join(lines) + "\n"


def _default_db_path() -> Path:
    from obsidian_ai_hub.utils import config

    return Path(config.MEMORY_SQLITE_PATH)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze the activity-log shadow pilot against planner records."
    )
    parser.add_argument(
        "--pilot-dir",
        type=Path,
        default=Path("logs") / "activity_pilot",
        help="Directory containing YYYY-MM-DD.jsonl pilot observations",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Application SQLite path (read-only; default: configured memory DB)",
    )
    parser.add_argument("--start", type=date.fromisoformat, default=None)
    parser.add_argument("--end", type=date.fromisoformat, default=None)
    parser.add_argument(
        "--active-idle-seconds",
        type=float,
        default=DEFAULT_ACTIVE_IDLE_SECONDS,
        help="Idle seconds below which a sample is treated as active input",
    )
    parser.add_argument(
        "--max-gap-seconds",
        type=float,
        default=DEFAULT_MAX_GAP_SECONDS,
        help="Cap an interval at this length; longer gaps are treated as unknown",
    )
    parser.add_argument(
        "--session-gap-seconds",
        type=float,
        default=DEFAULT_SESSION_GAP_SECONDS,
        help="Merge engaged intervals of the same app within this gap",
    )
    parser.add_argument(
        "--min-session-seconds",
        type=float,
        default=DEFAULT_MIN_SESSION_SECONDS,
        help="Ignore sessions shorter than this",
    )
    parser.add_argument(
        "--tail-seconds",
        type=float,
        default=0.0,
        help="Duration assigned to the final sample (default: 0)",
    )
    parser.add_argument(
        "--passive-app",
        action="append",
        default=None,
        help="Additional app name treated as passive engagement",
    )
    parser.add_argument(
        "--passive-title",
        action="append",
        default=None,
        help="Additional window-title substring treated as passive engagement",
    )
    parser.add_argument(
        "--baseline-gap-minutes",
        type=int,
        default=DEFAULT_BASELINE_GAP_MINUTES,
    )
    parser.add_argument(
        "--baseline-tail-minutes",
        type=int,
        default=DEFAULT_BASELINE_TAIL_MINUTES,
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    args = parse_args(argv)
    passive_apps = (
        set(PASSIVE_APPS) | set(args.passive_app)
        if args.passive_app
        else None
    )
    passive_titles = (
        tuple(PASSIVE_TITLE_PATTERNS) + tuple(args.passive_title)
        if args.passive_title
        else None
    )
    report = analyze(
        pilot_dir=args.pilot_dir,
        db_path=args.db or _default_db_path(),
        start_date=args.start,
        end_date=args.end,
        active_idle_seconds=args.active_idle_seconds,
        passive_apps=passive_apps,
        passive_title_patterns=passive_titles,
        max_gap_seconds=args.max_gap_seconds,
        session_gap_seconds=args.session_gap_seconds,
        min_session_seconds=args.min_session_seconds,
        tail_seconds=args.tail_seconds,
        baseline_gap_minutes=args.baseline_gap_minutes,
        baseline_tail_minutes=args.baseline_tail_minutes,
    )
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
