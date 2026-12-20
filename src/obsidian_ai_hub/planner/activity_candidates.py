"""Derive planner activity candidates from activity segments.

Segments are interval records with deterministic time accounting; candidates
are a read-only projection of segments that are long enough, in the past, and
not already covered by confirmed entries. Confirming or dismissing a
candidate writes only to ``planner_time_entries``. Segment records are never
modified here.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from obsidian_ai_hub.activity import segment_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.planner import time_entries

logger = logging.getLogger(__name__)

JST = timezone(timedelta(hours=9))
OVERLAP_DISMISS_RATIO = 0.5
CANDIDATE_ID_RE = re.compile(r"^act_(\d{4}-\d{2}-\d{2})_(\d{4})_([0-9a-f]{8})$")
CONCURRENT_OBJECT_LABELS = {
    "smartphone": "スマホ操作",
    "tablet": "タブレット操作",
    "tableware": "飲食",
    "book_paper": "読書・紙",
}


def _normalize_now(now: Optional[datetime] = None) -> datetime:
    value = now or datetime.now(JST)
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(JST)


def _ensure_today_built(
    start_date: date,
    end_date: date,
    now_dt: datetime,
    conn,
) -> None:
    """Refresh today's sealed/provisional segments only for app-owned reads."""
    if conn is not None:
        return
    today = now_dt.date()
    if not (start_date <= today <= end_date):
        return
    try:
        from obsidian_ai_hub.activity.interpretation import ensure_segments_built

        ensure_segments_built(today, now=now_dt)
    except Exception:
        logger.warning(
            "on-demand segment build failed for activity reads", exc_info=True
        )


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


def _overlap_seconds(start: datetime, end: datetime, entry: dict) -> float:
    try:
        entry_start = time_entries.normalize_datetime(entry["start_at"])
        entry_end = time_entries.normalize_datetime(entry["end_at"])
    except (KeyError, ValueError):
        return 0.0
    latest_start = max(start, entry_start)
    earliest_end = min(end, entry_end)
    return max(0.0, (earliest_end - latest_start).total_seconds())


def _segment_to_candidate(segment: dict, conn) -> dict:
    start_dt = time_entries.normalize_datetime(segment["start_at"])
    end_dt = time_entries.normalize_datetime(segment["end_at"])
    day = str(segment.get("activity_date") or start_dt.date().isoformat())
    # Stable across re-segmentation evidence changes (unlike segment_id,
    # which embeds end time and evidence ids): start + primary label only.
    stable_key = f"{start_dt.isoformat(timespec='seconds')}|{segment.get('primary_label') or ''}"
    candidate_id = candidate_id_for(day, start_dt, stable_key)

    category_id = segment.get("category_id")
    category_name = segment.get("category")
    category_color = None
    if category_id:
        found = category_store.get_category(str(category_id), conn=conn)
        if found is not None:
            category_name = found.get("name") or category_name
            category_color = found.get("color")
    display_category = category_name or "未確定"

    time_stats = segment.get("time_stats") if isinstance(segment.get("time_stats"), dict) else {}
    evidence = segment.get("evidence") if isinstance(segment.get("evidence"), dict) else {}
    interpretation_status = segment.get("interpretation_status")
    status = str(segment.get("status") or "unknown")
    if interpretation_status == "pending":
        status = "unknown"
    if status not in ("known", "unknown", "unknown_conflict"):
        status = "unknown"
    confidence = str(segment.get("confidence") or "low")
    if confidence not in ("high", "medium", "low"):
        confidence = "low"
    if interpretation_status == "pending":
        confidence = "low"
    if status != "known":
        category_id = None
        category_color = None
        display_category = "未確定"

    unknown_reasons: list[str] = []
    for source in (
        time_stats.get("unknown_reasons"),
        evidence.get("unknown_reasons"),
        segment.get("unknown_reasons"),
    ):
        if isinstance(source, list):
            for reason in source:
                text = str(reason)
                if text and text not in unknown_reasons:
                    unknown_reasons.append(text)
    if interpretation_status == "pending" and "interpretation_pending" not in unknown_reasons:
        unknown_reasons.append("interpretation_pending")
    if interpretation_status == "failed" and "interpretation_failed" not in unknown_reasons:
        unknown_reasons.append("interpretation_failed")

    concurrent: list[dict] = []
    seen: set[str] = set()
    for item in segment.get("parallel_activities") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or CONCURRENT_OBJECT_LABELS.get(str(item.get("object")), ""))
        key = str(item.get("object") or label)
        if not label or key in seen:
            continue
        seen.add(key)
        concurrent.append(
            {
                "object": item.get("object"),
                "label": label,
                "state": item.get("state") or "in_use",
                "source": item.get("source") or "camera_facts",
                "observed_at": item.get("observed_at"),
            }
        )
    if not concurrent:
        for fact in evidence.get("camera_facts") or []:
            if not isinstance(fact, dict):
                continue
            for obj, state in (fact.get("object_use") or {}).items():
                if state != "in_use":
                    continue
                key = str(obj)
                if key in seen:
                    continue
                seen.add(key)
                concurrent.append(
                    {
                        "object": obj,
                        "label": CONCURRENT_OBJECT_LABELS.get(key, key),
                        "state": "in_use",
                        "source": "camera_facts",
                        "observed_at": fact.get("captured_at"),
                    }
                )

    screens = [
        {
            "observed_at": item.get("captured_at"),
            "evidence_id": item.get("evidence_id"),
            "category": category_name if status == "known" else None,
            "category_id": category_id,
            "summary": (
                str(item.get("ocr_excerpt") or "").splitlines()[0][:120]
                if str(item.get("ocr_excerpt") or "").strip()
                else None
            ),
            "app_name": item.get("app_name"),
            "window_title": item.get("window_title"),
        }
        for item in (evidence.get("evidence") or [])
        if isinstance(item, dict)
    ]
    cameras = [
        {
            "observed_at": item.get("captured_at"),
            "frame_id": item.get("frame_id"),
            "person_present": item.get("person_present"),
            "object_use": item.get("object_use") or {},
            "in_use_objects": [
                obj
                for obj, state in (item.get("object_use") or {}).items()
                if state == "in_use"
            ],
        }
        for item in (evidence.get("camera_facts") or [])
        if isinstance(item, dict)
    ]
    foreground = [
        {
            "label": row.get("label"),
            "seconds": float(row.get("seconds") or 0.0),
        }
        for row in (time_stats.get("foreground") or [])[:5]
        if isinstance(row, dict)
    ]
    evidence_out = {
        "screen": screens,
        "pc": {
            "state_seconds": time_stats.get("state_seconds") or {},
            "top_foreground": foreground,
            "short_switch_count": len(time_stats.get("short_switches") or []),
        },
        "camera": cameras,
        "unknown_reasons": unknown_reasons,
    }
    duration_minutes = max(1, int((end_dt - start_dt).total_seconds() // 60))
    return {
        "candidate_id": candidate_id,
        "date": day,
        "title": display_category,
        "category_id": category_id,
        "category": display_category,
        "category_color": category_color,
        "start_at": start_dt.isoformat(timespec="seconds"),
        "end_at": end_dt.isoformat(timespec="seconds"),
        "duration_minutes": duration_minutes,
        "sample_count": len(screens) + len(cameras),
        "summary": segment.get("summary"),
        "keywords": segment.get("keywords") or [],
        "status": status,
        "confidence": confidence,
        "concurrent_activities": concurrent,
        "background_info": [],
        "evidence": evidence_out,
    }


def list_activity_candidates(
    start_date: date,
    end_date: date,
    *,
    now: Optional[datetime] = None,
    conn=None,
    pilot_dir: Optional[Path] = None,
) -> list[dict]:
    """Return past segment candidates not handled or mostly covered by entries.

    ``pilot_dir`` is accepted for call compatibility; segments are the sole
    source and no observation fallback exists.
    """
    if start_date > end_date:
        return []
    now_dt = _normalize_now(now)
    _ensure_today_built(start_date, end_date, now_dt, conn)
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        segments = segment_store.get_segments_by_range(start_date, end_date, conn=conn)
        persisted = conn.execute(
            "SELECT source_ref, status FROM planner_time_entries "
            "WHERE source = 'activity' AND source_ref IS NOT NULL"
        ).fetchall()
        hidden = {row["source_ref"] for row in persisted}
        entries = time_entries.list_entries(
            start_date, end_date, statuses=("recorded",), conn=conn
        )
        # Dismissals from before segment-based ids (or after re-segmentation)
        # may not match the current candidate_id; suppress by span overlap
        # so a dismissed candidate does not reappear under a new id.
        skipped_entries = [
            entry
            for entry in time_entries.list_entries(
                start_date, end_date, statuses=("skipped",), conn=conn
            )
            if entry.get("source") == "activity"
        ]

        result: list[dict] = []
        for segment in segments:
            candidate = _segment_to_candidate(segment, conn)
            if candidate["candidate_id"] in hidden:
                continue
            start_dt = time_entries.normalize_datetime(candidate["start_at"])
            end_dt = time_entries.normalize_datetime(candidate["end_at"])
            if end_dt > now_dt:
                continue
            duration = max(1.0, (end_dt - start_dt).total_seconds())
            if duration < time_entries.MIN_DURATION_MINUTES * 60:
                continue
            covered = sum(
                _overlap_seconds(start_dt, end_dt, entry)
                for entry in entries
                if entry.get("entry_date") == candidate["date"]
            )
            if covered / duration >= OVERLAP_DISMISS_RATIO:
                continue
            dismissed_cover = sum(
                _overlap_seconds(start_dt, end_dt, entry)
                for entry in skipped_entries
                if entry.get("entry_date") == candidate["date"]
            )
            if dismissed_cover / duration >= OVERLAP_DISMISS_RATIO:
                continue
            result.append(candidate)

        result.sort(key=lambda item: (item["date"], item["start_at"]))
        return result
    finally:
        if close_conn:
            conn.close()


def list_provisional_activities(
    start_date: date,
    end_date: date,
    *,
    now: Optional[datetime] = None,
    conn=None,
) -> list[dict]:
    """Return in-progress provisional segments (display only, never confirmable)."""
    if start_date > end_date:
        return []
    now_dt = _normalize_now(now)
    _ensure_today_built(start_date, end_date, now_dt, conn)
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        effective_start = max(start_date, now_dt.date())
        if effective_start > end_date:
            return []
        rows = segment_store.get_provisional_segments(
            effective_start, end_date, conn=conn
        )
        result = []
        for row in rows:
            result.append(
                {
                    "segment_id": row.get("segment_id"),
                    "date": row.get("activity_date"),
                    "start_at": row.get("start_at"),
                    "end_at": row.get("end_at"),
                    "duration_minutes": max(
                        1, int(float(row.get("duration_seconds") or 0) // 60)
                    ),
                    "label": row.get("primary_label") or "不明",
                    "app_name": row.get("primary_app_name"),
                }
            )
        return result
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
