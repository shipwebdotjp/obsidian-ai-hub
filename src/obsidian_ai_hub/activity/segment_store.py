"""Canonical store for interval activity segments.

``activity_segments`` is the activity log's system of record. A segment's
times, deterministic time accounting, and evidence references are produced by
the timeline/segmenter layer and never by an LLM; interpretation fields are
filled in later by the batch interpreter and keyed to ``evidence_hash`` so a
segment is re-interpreted only when its evidence actually changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.database import get_db_connection

logger = logging.getLogger(__name__)

SEGMENT_SCHEMA_VERSION = 1
SEGMENTER_VERSION = 3
INTERPRETATION_MAX_ATTEMPTS = 3
PROMPT_VERSION = "segment-interpretation-v2"

_SEGMENT_COLUMNS = [
    "segment_id",
    "activity_date",
    "start_at",
    "end_at",
    "duration_seconds",
    "primary_app_name",
    "primary_window_title",
    "primary_label",
    "time_stats_json",
    "evidence_json",
    "evidence_hash",
    "segmenter_version",
    "state",
    "summary",
    "category_id",
    "category",
    "keywords_json",
    "project_id",
    "status",
    "confidence",
    "unknown_reasons_json",
    "parallel_activities_json",
    "interpretation_status",
    "interpretation_attempts",
    "interpretation_error",
    "prompt_version",
    "provider",
    "model",
    "interpreted_at",
    "schema_version",
    "created_at",
    "updated_at",
]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).strip())
    return parsed


def _iso(value: Any) -> str:
    parsed = _parse_dt(value)
    if parsed.tzinfo is None:
        return parsed.isoformat(timespec="seconds")
    return parsed.astimezone(parsed.tzinfo).isoformat(timespec="seconds")


def compute_evidence_hash(time_stats: Any, evidence: Any) -> str:
    """Stable hash of the deterministic evidence package for a segment."""
    payload = json.dumps(
        {"time_stats": time_stats or {}, "evidence": evidence or {}},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def generate_segment_id(
    start_at: Any,
    end_at: Any,
    primary_label: str | None,
    evidence_ids: Any = None,
) -> str:
    start = _parse_dt(start_at)
    ids = ",".join(str(item) for item in (evidence_ids or []))
    digest = hashlib.sha1(
        f"{_iso(start_at)}|{_iso(end_at)}|{primary_label or ''}|{ids}".encode("utf-8")
    ).hexdigest()[:8]
    return f"seg_{start.strftime('%Y%m%d')}_{start.strftime('%H%M%S')}_{digest}"


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        if not value.strip():
            return default
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            logger.warning("malformed JSON in activity_segments: %r", value[:200])
            return default
    return default


def deserialize_segment(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["time_stats"] = _loads(data.pop("time_stats_json", None), {})
    data["evidence"] = _loads(data.pop("evidence_json", None), {})
    data["keywords"] = _loads(data.pop("keywords_json", None), [])
    data["unknown_reasons"] = _loads(data.pop("unknown_reasons_json", None), [])
    data["parallel_activities"] = _loads(
        data.pop("parallel_activities_json", None), []
    )
    return data


def serialize_segment(segment: dict[str, Any]) -> dict[str, Any]:
    row = dict(segment)
    row["time_stats_json"] = json.dumps(
        row.pop("time_stats", {}) or {}, ensure_ascii=False
    )
    row["evidence_json"] = json.dumps(
        row.pop("evidence", {}) or {}, ensure_ascii=False
    )
    row["keywords_json"] = json.dumps(row.pop("keywords", []) or [], ensure_ascii=False)
    row["unknown_reasons_json"] = json.dumps(
        row.pop("unknown_reasons", []) or [], ensure_ascii=False
    )
    row["parallel_activities_json"] = json.dumps(
        row.pop("parallel_activities", []) or [], ensure_ascii=False
    )
    return row


def _resolve_category(
    conn: sqlite3.Connection,
    category_id: str | None,
    category: str | None,
    *,
    fallback: bool = True,
) -> tuple[str | None, str | None]:
    from obsidian_ai_hub.planner import categories as category_store

    found = None
    if category_id:
        found = category_store.get_category(str(category_id), conn=conn)
    if found is None and category:
        found = category_store.find_by_stable_key_or_name(str(category), conn=conn)
    if found is not None:
        return found["category_id"], found["name"]
    if fallback:
        fallback_category = category_store.get_fallback(conn=conn)
        if fallback_category is not None:
            return fallback_category["category_id"], fallback_category["name"]
    return category_id, category


def _execute(
    conn: Optional[sqlite3.Connection], work
):
    if conn is not None:
        return work(conn)
    active = get_db_connection()
    try:
        result = work(active)
        active.commit()
        return result
    finally:
        active.close()


def upsert_segment(
    conn: Optional[sqlite3.Connection] = None,
    *,
    segment_id: str,
    activity_date: str,
    start_at: Any,
    end_at: Any,
    primary_app_name: str | None = None,
    primary_window_title: str | None = None,
    primary_label: str | None = None,
    time_stats: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    evidence_hash: str | None = None,
    segmenter_version: int = SEGMENTER_VERSION,
    state: str = "sealed",
) -> dict[str, Any]:
    """Insert a pending segment, or refresh deterministic fields if evidence changed.

    An unchanged ``evidence_hash`` and ``state`` preserve completed
    interpretation so rebuilds are idempotent. A changed hash or state resets
    interpretation to ``pending`` in the same write.
    """
    if state not in ("provisional", "sealed"):
        raise ValueError(f"invalid segment state: {state!r}")
    start_iso = _iso(start_at)
    end_iso = _iso(end_at)
    duration = max(0.0, (_parse_dt(end_iso) - _parse_dt(start_iso)).total_seconds())
    stats = time_stats or {}
    ev = evidence or {}
    digest = evidence_hash or compute_evidence_hash(stats, ev)
    now = _now_iso()

    def work(active: sqlite3.Connection) -> dict[str, Any]:
        existing = active.execute(
            "SELECT * FROM activity_segments WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        existing_state = existing["state"] if existing is not None else None
        if (
            existing is not None
            and existing["evidence_hash"] == digest
            and existing_state == state
        ):
            return deserialize_segment(existing)
        record = {
            "segment_id": segment_id,
            "activity_date": activity_date,
            "start_at": start_iso,
            "end_at": end_iso,
            "duration_seconds": duration,
            "primary_app_name": primary_app_name,
            "primary_window_title": primary_window_title,
            "primary_label": primary_label,
            "time_stats": stats,
            "evidence": ev,
            "evidence_hash": digest,
            "segmenter_version": int(segmenter_version),
            "state": state,
            "summary": None,
            "category_id": None,
            "category": None,
            "keywords": [],
            "project_id": None,
            "status": "unknown",
            "confidence": "low",
            "unknown_reasons": [],
            "parallel_activities": [],
            "interpretation_status": "pending",
            "interpretation_attempts": 0,
            "interpretation_error": None,
            "prompt_version": None,
            "provider": None,
            "model": None,
            "interpreted_at": None,
            "schema_version": SEGMENT_SCHEMA_VERSION,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        row = serialize_segment(record)
        if existing is not None:
            assignments = ", ".join(f"{col} = ?" for col in _SEGMENT_COLUMNS[1:])
            active.execute(
                f"UPDATE activity_segments SET {assignments} WHERE segment_id = ?",
                tuple(row.get(col) for col in _SEGMENT_COLUMNS[1:]) + (segment_id,),
            )
        else:
            columns = ", ".join(_SEGMENT_COLUMNS)
            placeholders = ", ".join("?" for _ in _SEGMENT_COLUMNS)
            active.execute(
                f"INSERT INTO activity_segments ({columns}) VALUES ({placeholders})",
                tuple(row.get(col) for col in _SEGMENT_COLUMNS),
            )
        return get_segment(segment_id, conn=active) or deserialize_segment(row)

    return _execute(conn, work)


def add_segment(
    conn: Optional[sqlite3.Connection] = None,
    *,
    segment_id: str | None = None,
    activity_date: str | None = None,
    start_at: Any = None,
    occurred_at: Any = None,
    end_at: Any = None,
    app_name: str | None = None,
    window_title: str | None = None,
    primary_app_name: str | None = None,
    primary_window_title: str | None = None,
    primary_label: str | None = None,
    summary: str | None = None,
    category: str | None = None,
    category_id: str | None = None,
    keywords: list[str] | None = None,
    project_id: int | None = None,
    time_stats: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    status: str | None = None,
    confidence: str | None = None,
    unknown_reasons: list[str] | None = None,
    parallel_activities: list[dict[str, Any]] | None = None,
    interpretation_status: str | None = None,
    state: str = "sealed",
) -> dict[str, Any]:
    """Persist one complete segment (segmenter output and seed/demo data)."""
    if state not in ("provisional", "sealed"):
        raise ValueError(f"invalid segment state: {state!r}")
    start_value = start_at if start_at is not None else occurred_at
    if start_value is None:
        day = activity_date or datetime.now().date().isoformat()
        start_value = f"{day}T00:00:00"
    start_dt = _parse_dt(start_value)
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=ZoneInfo("Asia/Tokyo"))
    if end_at is not None:
        end_dt = _parse_dt(end_at)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=ZoneInfo("Asia/Tokyo"))
    else:
        end_dt = start_dt + timedelta(minutes=15)
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = end_dt.isoformat(timespec="seconds")
    day = activity_date or start_dt.date().isoformat()
    primary_app = primary_app_name if primary_app_name is not None else app_name
    primary_window = (
        primary_window_title if primary_window_title is not None else window_title
    )
    if primary_label is None:
        from obsidian_ai_hub.activity.pilot_analysis import classify_activity_label

        primary_label = classify_activity_label(primary_app, primary_window)
    duration = max(0.0, (end_dt - start_dt).total_seconds())
    stats = dict(time_stats or {})
    stats.setdefault("duration_seconds", duration)
    stats.setdefault(
        "state_seconds",
        {
            "active_input": duration,
            "passive_engaged": 0.0,
            "idle_afk": 0.0,
            "away": 0.0,
            "unknown": 0.0,
        },
    )
    ev = dict(evidence or {})
    digest = compute_evidence_hash(stats, ev)
    if segment_id is None:
        base = generate_segment_id(start_iso, end_iso, primary_label, ev.get("evidence_ids"))
        segment_id = f"{base}_{uuid.uuid4().hex[:6]}"
    resolved_status = status or ("known" if (summary or category_id or category) else "unknown")
    resolved_confidence = confidence or ("medium" if resolved_status == "known" else "low")
    resolved_interp = interpretation_status or ("done" if summary else "pending")
    now = _now_iso()

    def work(active: sqlite3.Connection) -> dict[str, Any]:
        resolved_category_id, resolved_category = _resolve_category(
            active, category_id, category, fallback=resolved_status == "known"
        )
        record = {
            "segment_id": segment_id,
            "activity_date": day,
            "start_at": start_iso,
            "end_at": end_iso,
            "duration_seconds": duration,
            "primary_app_name": primary_app,
            "primary_window_title": primary_window,
            "primary_label": primary_label,
            "time_stats": stats,
            "evidence": ev,
            "evidence_hash": digest,
            "segmenter_version": SEGMENTER_VERSION,
            "state": state,
            "summary": summary,
            "category_id": resolved_category_id,
            "category": resolved_category,
            "keywords": keywords or [],
            "project_id": project_id,
            "status": resolved_status,
            "confidence": resolved_confidence,
            "unknown_reasons": unknown_reasons or [],
            "parallel_activities": parallel_activities or [],
            "interpretation_status": resolved_interp,
            "interpretation_attempts": 1 if resolved_interp == "done" else 0,
            "interpretation_error": None,
            "prompt_version": PROMPT_VERSION if resolved_interp == "done" else None,
            "provider": None,
            "model": None,
            "interpreted_at": now if resolved_interp == "done" else None,
            "schema_version": SEGMENT_SCHEMA_VERSION,
            "created_at": now,
            "updated_at": now,
        }
        row = serialize_segment(record)
        columns = ", ".join(_SEGMENT_COLUMNS)
        placeholders = ", ".join("?" for _ in _SEGMENT_COLUMNS)
        active.execute(
            f"INSERT INTO activity_segments ({columns}) VALUES ({placeholders})",
            tuple(row.get(col) for col in _SEGMENT_COLUMNS),
        )
        return get_segment(segment_id, conn=active) or deserialize_segment(row)

    return _execute(conn, work)


def delete_stale_segments(
    conn: Optional[sqlite3.Connection],
    *,
    activity_date: str,
    keep_ids: set[str],
) -> int:
    """Delete superseded timeline rows for a date rebuilt in this run.

    Segments are derived artifacts rebuilt from observations for a whole
    date, so any existing row for that date whose segment id is no longer
    produced (different boundaries, evidence, or segmenter version) is stale
    and must not remain alongside the new rows (it would double-count time
    and reappear as a candidate).
    """

    def work(active: sqlite3.Connection) -> int:
        rows = active.execute(
            "SELECT segment_id FROM activity_segments WHERE activity_date = ?",
            (activity_date,),
        ).fetchall()
        deleted = 0
        for row in rows:
            if row["segment_id"] in keep_ids:
                continue
            active.execute(
                "DELETE FROM activity_segments WHERE segment_id = ?",
                (row["segment_id"],),
            )
            deleted += 1
        return deleted

    return _execute(conn, work)


def get_sealed_segments(
    activity_date: str, *, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT * FROM activity_segments
            WHERE activity_date = ? AND state = 'sealed'
            ORDER BY start_at ASC
            """,
            (activity_date,),
        ).fetchall()
        return [deserialize_segment(row) for row in rows]

    return _execute(conn, work)


def get_provisional_segments(
    start_date: date | str,
    end_date: date | str,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    start_text = start_date.isoformat() if isinstance(start_date, date) else str(start_date)
    end_text = end_date.isoformat() if isinstance(end_date, date) else str(end_date)

    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT * FROM activity_segments
            WHERE activity_date >= ? AND activity_date <= ? AND state = 'provisional'
            ORDER BY activity_date ASC, start_at ASC
            """,
            (start_text, end_text),
        ).fetchall()
        return [deserialize_segment(row) for row in rows]

    return _execute(conn, work)


def get_segment(
    segment_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any] | None:
    def work(active: sqlite3.Connection):
        row = active.execute(
            "SELECT * FROM activity_segments WHERE segment_id = ?", (segment_id,)
        ).fetchone()
        return deserialize_segment(row) if row is not None else None

    return _execute(conn, work)


def get_segments_by_date(
    activity_date: str, *, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT s.*, p.display_name AS project_name
            FROM activity_segments s
            LEFT JOIN projects p ON s.project_id = p.project_id
            WHERE s.activity_date = ? AND s.state = 'sealed'
            ORDER BY s.start_at ASC
            """,
            (activity_date,),
        ).fetchall()
        return [deserialize_segment(row) for row in rows]

    return _execute(conn, work)


def get_segments_by_range(
    start_date: date | str,
    end_date: date | str,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    start_text = start_date.isoformat() if isinstance(start_date, date) else str(start_date)
    end_text = end_date.isoformat() if isinstance(end_date, date) else str(end_date)

    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT s.*, p.display_name AS project_name
            FROM activity_segments s
            LEFT JOIN projects p ON s.project_id = p.project_id
            WHERE s.activity_date >= ? AND s.activity_date <= ?
              AND s.state = 'sealed'
            ORDER BY s.activity_date ASC, s.start_at ASC
            """,
            (start_text, end_text),
        ).fetchall()
        return [deserialize_segment(row) for row in rows]

    return _execute(conn, work)


def get_pending_segments(
    start_date: date | str,
    end_date: date | str,
    *,
    conn: Optional[sqlite3.Connection] = None,
    max_attempts: int = INTERPRETATION_MAX_ATTEMPTS,
) -> list[dict[str, Any]]:
    start_text = start_date.isoformat() if isinstance(start_date, date) else str(start_date)
    end_text = end_date.isoformat() if isinstance(end_date, date) else str(end_date)

    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT * FROM activity_segments
            WHERE activity_date >= ? AND activity_date <= ?
              AND state = 'sealed'
              AND (
                interpretation_status = 'pending'
                OR (
                    interpretation_status = 'failed'
                    AND interpretation_attempts < ?
                )
              )
            ORDER BY activity_date ASC, start_at ASC
            """,
            (start_text, end_text, int(max_attempts)),
        ).fetchall()
        return [deserialize_segment(row) for row in rows]

    return _execute(conn, work)


def _legacy_view(segment: dict[str, Any]) -> dict[str, Any]:
    """Reader-shaped view of a segment for day-level consumers.

    The timestamps and IDs follow the segment itself; this only adapts field
    names for callers that historically consumed point observations.
    """
    evidence = segment.get("evidence") or {}
    screenshots = evidence.get("screenshot_paths") or []
    return {
        **segment,
        "activity_id": segment.get("segment_id"),
        "occurred_at": segment.get("start_at"),
        "app_name": segment.get("primary_app_name"),
        "window_title": segment.get("primary_window_title"),
        "screenshots": screenshots,
    }


def get_activities_by_date(
    activity_date: str, *, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    return [_legacy_view(s) for s in get_segments_by_date(activity_date, conn=conn)]


def get_recent_activities(
    days: int = 30,
    base_date: date | None = None,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    anchor = base_date or date.today()
    start = anchor - timedelta(days=max(0, days - 1))

    def work(active: sqlite3.Connection):
        rows = active.execute(
            """
            SELECT s.*, p.display_name AS project_name
            FROM activity_segments s
            LEFT JOIN projects p ON s.project_id = p.project_id
            WHERE s.activity_date >= ? AND s.activity_date <= ?
              AND s.state = 'sealed'
              AND s.summary IS NOT NULL AND TRIM(s.summary) != ''
            ORDER BY s.activity_date DESC, s.start_at DESC
            """,
            (start.isoformat(), anchor.isoformat()),
        ).fetchall()
        return [_legacy_view(deserialize_segment(row)) for row in rows]

    return _execute(conn, work)


def update_interpretation(
    conn: Optional[sqlite3.Connection],
    segment_id: str,
    *,
    summary: str,
    category_id: str | None,
    category: str | None,
    keywords: list[str],
    project_id: int | None,
    status: str,
    confidence: str,
    unknown_reasons: list[str],
    parallel_activities: list[dict[str, Any]],
    evidence_refs: list[str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    prompt_version: str = PROMPT_VERSION,
) -> dict[str, Any]:
    now = _now_iso()

    def work(active: sqlite3.Connection) -> dict[str, Any]:
        existing = active.execute(
            "SELECT interpretation_attempts, evidence_json FROM activity_segments WHERE segment_id = ?",
            (segment_id,),
        ).fetchone()
        if existing is None:
            raise LookupError(f"unknown segment_id: {segment_id}")
        evidence_payload = _loads(existing["evidence_json"], {})
        if not isinstance(evidence_payload, dict):
            evidence_payload = {}
        if evidence_refs is not None:
            evidence_payload["interpretation_evidence_refs"] = list(evidence_refs)
        active.execute(
            """
            UPDATE activity_segments
            SET summary = ?, category_id = ?, category = ?, keywords_json = ?,
                project_id = ?, status = ?, confidence = ?,
                unknown_reasons_json = ?, parallel_activities_json = ?,
                evidence_json = ?,
                interpretation_status = 'done',
                interpretation_attempts = interpretation_attempts + 1,
                interpretation_error = NULL,
                prompt_version = ?, provider = ?, model = ?,
                interpreted_at = ?, updated_at = ?
            WHERE segment_id = ?
            """,
            (
                summary,
                category_id,
                category,
                json.dumps(keywords, ensure_ascii=False),
                project_id,
                status,
                confidence,
                json.dumps(unknown_reasons, ensure_ascii=False),
                json.dumps(parallel_activities, ensure_ascii=False),
                json.dumps(evidence_payload, ensure_ascii=False),
                prompt_version,
                provider,
                model,
                now,
                now,
                segment_id,
            ),
        )
        updated = get_segment(segment_id, conn=active)
        assert updated is not None
        return updated

    return _execute(conn, work)


def mark_interpretation_failed(
    conn: Optional[sqlite3.Connection],
    segment_id: str,
    error: str,
    *,
    provider: str | None = None,
    model: str | None = None,
    prompt_version: str = PROMPT_VERSION,
) -> dict[str, Any] | None:
    now = _now_iso()

    def work(active: sqlite3.Connection):
        active.execute(
            """
            UPDATE activity_segments
            SET interpretation_status = 'failed',
                interpretation_attempts = interpretation_attempts + 1,
                interpretation_error = ?,
                prompt_version = ?, provider = ?, model = ?,
                updated_at = ?
            WHERE segment_id = ?
            """,
            (error[:1000], prompt_version, provider, model, now, segment_id),
        )
        return get_segment(segment_id, conn=active)

    return _execute(conn, work)
