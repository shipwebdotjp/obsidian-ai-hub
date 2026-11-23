"""Derive planner activity candidates from read-only activity logs.

Activity logs are 15-minute observations, not time declarations. This module
groups observations into sessions (same category, gaps up to 30 minutes) and
turns them into candidate blocks for the weekly grid. Candidates are derived on
demand; confirming or dismissing one writes only to ``planner_time_entries``.
Activity logs are never modified.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.planner import time_entries

JST = timezone(timedelta(hours=9))
SESSION_GAP_MINUTES = 30
SESSION_TAIL_MINUTES = 15
OVERLAP_DISMISS_RATIO = 0.5
DEFAULT_CATEGORY = "その他"
CANDIDATE_ID_RE = re.compile(r"^act_(\d{4}-\d{2}-\d{2})_(\d{4})_([0-9a-f]{8})$")


def _normalize_now(now: Optional[datetime] = None) -> datetime:
    value = now or datetime.now(JST)
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(JST)


def candidate_id_for(day: str, start_dt: datetime, stable_key: str) -> str:
    digest = hashlib.sha1(stable_key.encode("utf-8")).hexdigest()[:8]
    return f"act_{day}_{start_dt.strftime('%H%M')}_{digest}"


def parse_candidate_date(candidate_id: str) -> Optional[str]:
    match = CANDIDATE_ID_RE.match(candidate_id or "")
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1)).isoformat()
    except ValueError:
        return None


def _parse_occurred_at(value: object) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def _load_rows(
    start_date: date, end_date: date, conn
) -> list[dict]:
    rows = conn.execute(
        """
        SELECT activity_date, occurred_at, category, category_id, summary, keywords
        FROM activity_logs
        WHERE activity_date >= ? AND activity_date <= ?
        ORDER BY activity_date ASC, occurred_at ASC
        """,
        (start_date.isoformat(), end_date.isoformat()),
    ).fetchall()
    return [dict(row) for row in rows]


def _resolve_row_category(row: dict, conn) -> dict:
    category_id = row.get("category_id")
    if category_id:
        found = category_store.get_category(category_id, conn=conn)
        if found is not None:
            return found
    name = (row.get("category") or "").strip()
    if name:
        found = category_store.find_by_stable_key_or_name(name, conn=conn)
        if found is not None:
            return found
    fallback = category_store.get_fallback(conn=conn)
    if fallback is not None:
        return fallback
    return {
        "category_id": None,
        "stable_key": name or DEFAULT_CATEGORY,
        "name": name or DEFAULT_CATEGORY,
        "color": None,
    }


def _sessions_for_day(
    rows: Iterable[dict], day_end: datetime, conn
) -> list[dict]:
    by_category: dict[str, list[dict]] = {}
    for row in rows:
        occurred = _parse_occurred_at(row.get("occurred_at"))
        if occurred is None:
            continue
        category = _resolve_row_category(row, conn)
        key = category.get("category_id") or category.get("stable_key")
        by_category.setdefault(str(key), []).append(
            {**row, "occurred": occurred, "category_row": category}
        )

    sessions: list[dict] = []
    for samples in by_category.values():
        samples.sort(key=lambda item: item["occurred"])
        current: list[dict] = []
        last: Optional[datetime] = None
        for sample in samples:
            occurred = sample["occurred"]
            if last is not None and (occurred - last) > timedelta(
                minutes=SESSION_GAP_MINUTES
            ):
                sessions.append(
                    _build_session(sample["category_row"], current, day_end)
                )
                current = []
            current.append(sample)
            last = occurred
        if current:
            sessions.append(
                _build_session(current[0]["category_row"], current, day_end)
            )
    return sessions


def _build_session(
    category: dict, samples: list[dict], day_end: datetime
) -> dict:
    start_dt = samples[0]["occurred"].replace(second=0, microsecond=0)
    end_dt = (samples[-1]["occurred"] + timedelta(minutes=SESSION_TAIL_MINUTES)).replace(
        second=0, microsecond=0
    )
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(minutes=SESSION_TAIL_MINUTES)
    end_dt = min(end_dt, day_end)
    day = start_dt.date().isoformat()
    summary = next(
        (
            sample.get("summary")
            for sample in reversed(samples)
            if (sample.get("summary") or "").strip()
        ),
        None,
    )
    keywords: list[str] = []
    for sample in samples:
        raw = sample.get("keywords")
        if isinstance(raw, str):
            for keyword in raw.split(","):
                text = keyword.strip().strip('"[]')
                if text and text not in keywords:
                    keywords.append(text)
        elif isinstance(raw, list):
            for keyword in raw:
                if isinstance(keyword, str) and keyword and keyword not in keywords:
                    keywords.append(keyword)
    stable_key = category.get("stable_key") or category["name"]
    return {
        "candidate_id": candidate_id_for(day, start_dt, stable_key),
        "date": day,
        "title": category["name"],
        "category_id": category.get("category_id"),
        "category": category["name"],
        "category_color": category.get("color"),
        "start_at": start_dt.isoformat(timespec="seconds"),
        "end_at": end_dt.isoformat(timespec="seconds"),
        "duration_minutes": int((end_dt - start_dt).total_seconds() // 60),
        "sample_count": len(samples),
        "summary": summary.strip() if isinstance(summary, str) else None,
        "keywords": keywords[:5],
    }


def _overlap_seconds(start: datetime, end: datetime, entry: dict) -> float:
    try:
        entry_start = time_entries.normalize_datetime(entry["start_at"])
        entry_end = time_entries.normalize_datetime(entry["end_at"])
    except (KeyError, ValueError):
        return 0.0
    latest_start = max(start, entry_start)
    earliest_end = min(end, entry_end)
    return max(0.0, (earliest_end - latest_start).total_seconds())


def list_activity_candidates(
    start_date: date,
    end_date: date,
    *,
    now: Optional[datetime] = None,
    conn=None,
) -> list[dict]:
    """Return past activity sessions that are not confirmed, dismissed, or overlapped."""
    if start_date > end_date:
        return []
    now_dt = _normalize_now(now)
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = _load_rows(start_date, end_date, conn)

        sessions: list[dict] = []
        by_date: dict[str, list[dict]] = {}
        for row in rows:
            occurred = _parse_occurred_at(row.get("occurred_at"))
            if occurred is None:
                continue
            by_date.setdefault(occurred.date().isoformat(), []).append(row)
        for day_text, day_rows in by_date.items():
            day = date.fromisoformat(day_text)
            day_end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=JST)
            sessions.extend(_sessions_for_day(day_rows, day_end, conn))

        persisted = conn.execute(
            "SELECT source_ref, status FROM planner_time_entries "
            "WHERE source = 'activity' AND source_ref IS NOT NULL"
        ).fetchall()
        hidden = {row["source_ref"] for row in persisted}

        entries = time_entries.list_entries(
            start_date, end_date, statuses=("recorded",), conn=conn
        )
        candidates: list[dict] = []
        for session in sessions:
            if session["candidate_id"] in hidden:
                continue
            start_dt = time_entries.normalize_datetime(session["start_at"])
            end_dt = time_entries.normalize_datetime(session["end_at"])
            if end_dt > now_dt:
                continue
            duration = max(1.0, (end_dt - start_dt).total_seconds())
            covered = sum(
                _overlap_seconds(start_dt, end_dt, entry)
                for entry in entries
                if entry.get("entry_date") == session["date"]
            )
            if covered / duration >= OVERLAP_DISMISS_RATIO:
                continue
            if session["duration_minutes"] < time_entries.MIN_DURATION_MINUTES:
                continue
            candidates.append(session)

        candidates.sort(key=lambda item: (item["date"], item["start_at"]))
        return candidates
    finally:
        if close_conn:
            conn.close()


def find_candidate(
    candidate_id: str,
    *,
    now: Optional[datetime] = None,
    conn=None,
) -> Optional[dict]:
    day_text = parse_candidate_date(candidate_id)
    if day_text is None:
        return None
    day = date.fromisoformat(day_text)
    candidates = list_activity_candidates(day, day, now=now, conn=conn)
    return next(
        (
            candidate
            for candidate in candidates
            if candidate["candidate_id"] == candidate_id
        ),
        None,
    )
