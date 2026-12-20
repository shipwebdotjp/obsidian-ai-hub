"""Batch interpretation of activity segments.

Deterministic segment drafts are persisted first; this module then asks an
LLM to judge each pending segment from its evidence package. Output is
validated against the category/project allowlists before any write, and each
segment is updated (or marked failed) in its own transaction so one bad
response never blocks or partially updates the batch.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity import segment_store, timeline
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.activity.segment_store import PROMPT_VERSION
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.utils import config, llm_client, prompt

logger = logging.getLogger(__name__)

STATUSES = ("known", "unknown", "unknown_conflict")
CONFIDENCES = ("high", "medium", "low")
JST = ZoneInfo("Asia/Tokyo")
DEFAULT_SEAL_LAG_SECONDS = 300.0


@dataclass(frozen=True)
class SegmentInterpretation:
    summary: str
    category_id: str | None
    category: str | None
    keywords: list[str]
    project_id: int | None
    status: str
    confidence: str
    unknown_reasons: list[str]
    parallel_activities: list[dict[str, Any]]
    evidence_refs: list[str]


def _default_llm_caller(prompt_text: str) -> str:
    max_tokens = int(
        getattr(config, "ACTIVITY_INTERPRETATION_MAX_TOKENS", 16384) or 16384
    )
    return llm_client.generate_llm_response(
        provider=config.MAKE_TODAY_TARGET_PROVIDER,
        model=config.MAKE_TODAY_TARGET_MODEL,
        prompt=prompt_text,
        max_tokens=max_tokens,
    )


def _normalize_now(now: datetime | None = None) -> datetime:
    value = now or datetime.now().astimezone()
    if value.tzinfo is None:
        return value.replace(tzinfo=JST)
    return value.astimezone(JST)


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def parse_llm_response(response: str) -> dict[str, Any]:
    cleaned = (response or "").strip()
    # Strip one optional markdown fence (opening line and/or closing token)
    # without assuming anything about line counts.
    cleaned = re.sub(r"^```[A-Za-z0-9_-]*[ \t]*\r?\n?", "", cleaned)
    cleaned = re.sub(r"\r?\n?[ \t]*```$", "", cleaned.strip()).strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("LLM response must be a JSON object")
    return data


def _normalize_project_id(value: Any, valid_ids: set[int]) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in valid_ids else None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        candidate = int(value)
        return candidate if candidate in valid_ids else None
    if isinstance(value, str) and value.strip().isdigit():
        candidate = int(value.strip())
        return candidate if candidate in valid_ids else None
    return None


def _string_list(value: Any, *, limit: int = 20) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if item is not None and str(item).strip()][
        :limit
    ]


def _parallel_activities(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    sanitized: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        entry = {
            key: str(item[key])
            for key in ("label", "object", "state", "source", "observed_at")
            if item.get(key) is not None and str(item[key]).strip()
        }
        if entry:
            sanitized.append(entry)
    return sanitized[:20]


def validate_interpretation(
    raw: dict[str, Any],
    *,
    segment: dict[str, Any],
    categories: list[dict[str, Any]],
    valid_project_ids: set[int],
) -> SegmentInterpretation:
    """Validate one LLM response against allowlists before persistence."""
    by_id = {str(cat["category_id"]): cat for cat in categories}
    raw_category_id = raw.get("category_id")
    category_id: str | None = None
    category_name: str | None = None
    if raw_category_id is not None and str(raw_category_id).strip():
        candidate = str(raw_category_id).strip()
        if candidate not in by_id:
            raise ValueError(f"invalid category_id from LLM: {candidate!r}")
        matched = by_id[candidate]
        category_id = matched["category_id"]
        category_name = matched["name"]

    status = str(raw.get("status") or "").strip()
    if status not in STATUSES:
        status = "known" if category_id else "unknown"
    if status == "known" and category_id is None:
        raise ValueError("known interpretation requires a valid category_id")
    if status != "known":
        category_id = None
        category_name = None

    confidence = str(raw.get("confidence") or "low").strip()
    if confidence not in CONFIDENCES:
        confidence = "low"

    summary = str(raw.get("summary") or "").strip()
    if not summary:
        primary = segment.get("primary_label") or segment.get("primary_app_name")
        summary = f"{primary}での作業" if primary else "不明な時間"

    evidence_ids = set((segment.get("evidence") or {}).get("evidence_ids") or [])
    evidence_refs = [
        ref for ref in _string_list(raw.get("evidence_refs")) if ref in evidence_ids
    ]

    return SegmentInterpretation(
        summary=summary[:500],
        category_id=category_id,
        category=category_name,
        keywords=_string_list(raw.get("keywords")),
        project_id=_normalize_project_id(raw.get("project_id"), valid_project_ids),
        status=status,
        confidence=confidence,
        unknown_reasons=_string_list(raw.get("unknown_reasons")),
        parallel_activities=_parallel_activities(raw.get("parallel_activities")),
        evidence_refs=evidence_refs,
    )


def _evenly_selected(items: list[Any], limit: int) -> list[Any]:
    if limit <= 0 or not items:
        return []
    if len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[0]]
    return [
        items[int(index * (len(items) - 1) / (limit - 1))]
        for index in range(limit)
    ]


def build_segment_package(segment: dict[str, Any]) -> dict[str, Any]:
    """Compact LLM-facing evidence package for one segment.

    Keeps time accounting deterministic and bounded: drops local file paths,
    caps long ranking lists, and samples representative screen/camera
    evidence instead of sending every capture in a broad block.
    """
    stats = dict(segment.get("time_stats") or {})
    for key, limit in (
        ("foreground", 10),
        ("apps", 10),
        ("windows", 10),
        ("short_switches", 10),
        ("visible_windows", 5),
    ):
        if isinstance(stats.get(key), list):
            stats[key] = stats[key][:limit]
    raw_evidence = segment.get("evidence") or {}
    raw_entries = [
        item for item in (raw_evidence.get("evidence") or []) if isinstance(item, dict)
    ]
    selected_entries = _evenly_selected(raw_entries, 8)
    screen_evidence = [
        {
            "evidence_id": item.get("evidence_id"),
            "captured_at": item.get("captured_at"),
            "trigger": item.get("trigger"),
            "app_name": item.get("app_name"),
            "window_title": item.get("window_title"),
            "ocr_excerpt": str(item.get("ocr_excerpt") or "")[:300],
            "image_hash": item.get("image_hash"),
        }
        for item in selected_entries
    ]
    raw_camera = [
        item for item in (raw_evidence.get("camera_facts") or []) if isinstance(item, dict)
    ]
    camera_facts = [
        {
            "frame_id": item.get("frame_id"),
            "captured_at": item.get("captured_at"),
            "person_present": item.get("person_present"),
            "object_use": item.get("object_use") or {},
        }
        for item in _evenly_selected(raw_camera, 8)
    ]
    return {
        "segment_id": segment.get("segment_id"),
        "activity_date": segment.get("activity_date"),
        "start_at": segment.get("start_at"),
        "end_at": segment.get("end_at"),
        "duration_seconds": segment.get("duration_seconds"),
        "primary_app_name": segment.get("primary_app_name"),
        "primary_window_title": segment.get("primary_window_title"),
        "primary_label": segment.get("primary_label"),
        "time_stats": stats,
        "evidence": {
            "evidence": screen_evidence,
            "camera_facts": camera_facts,
            "unknown_reasons": (raw_evidence.get("unknown_reasons") or []),
        },
    }


def _categories_prompt(categories: list[dict[str, Any]]) -> str:
    lines = []
    for category in categories:
        description = category.get("description")
        suffix = f"（{description}）" if description else ""
        lines.append(f"- {category['category_id']}: {category['name']}{suffix}")
    return "\n".join(lines) or "- （候補なし）"


def _valid_project_ids(projects: list[dict[str, Any]]) -> set[int]:
    return {
        int(project["id"])
        for project in projects
        if isinstance(project, dict) and isinstance(project.get("id"), int)
    }


def interpret_segments_batch(
    segments: list[dict[str, Any]],
    *,
    conn: Optional[sqlite3.Connection] = None,
    llm_caller: Callable[[str], str] = _default_llm_caller,
    categories: list[dict[str, Any]],
    projects: list[dict[str, Any]],
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Interpret several adjacent segments in one LLM request.

    Only one request is sent for the whole batch. Each returned item is
    validated and persisted per segment; missing, duplicate, or invalid
    items fail only their own segment while valid items in the batch still
    commit. A transport/parse error fails the entire caller-side batch
    (caller marks every segment failed).
    """
    packages = [build_segment_package(segment) for segment in segments]
    rendered = prompt.render_prompt(
        config.ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH,
        {
            "categories_str": _categories_prompt(categories),
            "projects_str": json.dumps(projects, ensure_ascii=False, indent=2),
            "segments_json": json.dumps(packages, ensure_ascii=False, indent=2),
        },
    )
    response = llm_caller(rendered)
    raw = parse_llm_response(response)
    items = raw.get("segments")
    if not isinstance(items, list):
        raise ValueError("LLM response must contain a 'segments' list")

    by_id: dict[str, dict[str, Any]] = {}
    duplicates: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        segment_id = item.get("segment_id")
        if not isinstance(segment_id, str) or not segment_id.strip():
            continue
        key = segment_id.strip()
        if key in by_id:
            duplicates.add(key)
            continue
        by_id[key] = item

    valid_ids = _valid_project_ids(projects)
    interpreted: list[dict[str, Any]] = []
    errors: list[tuple[str, str]] = []
    for segment in segments:
        segment_id = str(segment["segment_id"])
        raw_item = by_id.get(segment_id)
        if segment_id in duplicates:
            error = "duplicate segment_id in batch response"
        elif raw_item is None:
            error = "missing from batch response"
        else:
            try:
                result = validate_interpretation(
                    raw_item,
                    segment=segment,
                    categories=categories,
                    valid_project_ids=valid_ids,
                )
                updated = segment_store.update_interpretation(
                    conn,
                    segment_id,
                    summary=result.summary,
                    category_id=result.category_id,
                    category=result.category,
                    keywords=result.keywords,
                    project_id=result.project_id,
                    status=result.status,
                    confidence=result.confidence,
                    unknown_reasons=result.unknown_reasons,
                    parallel_activities=result.parallel_activities,
                    evidence_refs=result.evidence_refs,
                    provider=provider or config.MAKE_TODAY_TARGET_PROVIDER,
                    model=model or config.MAKE_TODAY_TARGET_MODEL,
                    prompt_version=PROMPT_VERSION,
                )
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            else:
                interpreted.append(updated)
                continue
        logger.warning(
            "segment interpretation rejected segment_id=%s: %s", segment_id, error
        )
        try:
            segment_store.mark_interpretation_failed(
                conn,
                segment_id,
                error,
                provider=provider or config.MAKE_TODAY_TARGET_PROVIDER,
                model=model or config.MAKE_TODAY_TARGET_MODEL,
            )
        except Exception:
            logger.warning(
                "failed to mark segment failed segment_id=%s",
                segment_id,
                exc_info=True,
            )
        errors.append((segment_id, error))
    return {"interpreted": interpreted, "errors": errors}


def refresh_day_segments(
    day: date,
    *,
    conn: Optional[sqlite3.Connection] = None,
    pilot_dir: Path | None = None,
    evidence_dir: Path | None = None,
    camera_facts_dir: Path | None = None,
    now: datetime | None = None,
    seal_lag_seconds: float | None = None,
    observations: tuple[list[Any], list[Any], list[Any], list[Any]] | None = None,
) -> dict[str, int]:
    """Incrementally refresh one day using a sealed-prefix fixed lag.

    Already sealed segments are frozen and excluded from re-segmentation;
    only the unsealed suffix is partitioned. For today, blocks ending more
    than ``seal_lag_seconds`` before the latest observation are sealed; the
    trailing in-progress block stays provisional (never sent to the LLM).
    For a past day every newly built block is sealed.
    """
    now_dt = _normalize_now(now)
    day_start = datetime.combine(day, time.min, tzinfo=JST)
    day_end = day_start + timedelta(days=1)
    if observations is None:
        samples, evidence_records, camera_records, presence_records = (
            timeline.load_observations_for_range(
                day,
                day,
                pilot_dir=Path(pilot_dir or config.ACTIVITY_PILOT_DIR),
                evidence_dir=Path(evidence_dir or config.ACTIVITY_EVIDENCE_DIR),
                camera_facts_dir=Path(camera_facts_dir or config.ACTIVITY_CAMERA_FACTS_DIR),
            )
        )
    else:
        samples, evidence_records, camera_records, presence_records = observations
    owns_conn = conn is None
    active = get_db_connection() if owns_conn else conn
    try:
        existing_sealed = segment_store.get_sealed_segments(
            day.isoformat(), conn=active
        )
        sealed_ranges: list[tuple[datetime, datetime]] = []
        for row in existing_sealed:
            start_at = _parse_iso(row.get("start_at"))
            end_at = _parse_iso(row.get("end_at"))
            if start_at is not None and end_at is not None and end_at > start_at:
                sealed_ranges.append((start_at, end_at))
        drafts = timeline.build_segments_for_date(
            day,
            samples,
            evidence_records,
            camera_records,
            presence_records,
            sealed_ranges=sealed_ranges,
        )
        day_sample_times = [
            sample.sampled_at
            for sample in samples
            if day_start <= sample.sampled_at < day_end
        ]
        latest_at = max(day_sample_times, default=None)
        is_past = day < now_dt.date()
        lag = (
            float(seal_lag_seconds)
            if seal_lag_seconds is not None
            else float(
                getattr(
                    config,
                    "ACTIVITY_SEGMENT_SEAL_LAG_SECONDS",
                    DEFAULT_SEAL_LAG_SECONDS,
                )
            )
        )
        cutoff = (
            None
            if is_past or latest_at is None
            else latest_at - timedelta(seconds=max(0.0, lag))
        )
        keep_ids = {row["segment_id"] for row in existing_sealed}
        sealed = 0
        provisional = 0
        for draft in drafts:
            state = (
                "sealed"
                if is_past or (cutoff is not None and draft.end_at <= cutoff)
                else "provisional"
            )
            segment_store.upsert_segment(
                active, **draft.to_store_kwargs(), state=state
            )
            keep_ids.add(draft.segment_id)
            if state == "sealed":
                sealed += 1
            else:
                provisional += 1
        pruned = segment_store.delete_stale_segments(
            active, activity_date=day.isoformat(), keep_ids=keep_ids
        )
        if owns_conn:
            active.commit()
    except Exception:
        if owns_conn:
            active.rollback()
        raise
    finally:
        if owns_conn:
            active.close()
    return {
        "built": len(drafts),
        "sealed": sealed,
        "provisional": provisional,
        "pruned": pruned,
    }


def build_and_persist_segments(
    start_date: date,
    end_date: date,
    *,
    conn: Optional[sqlite3.Connection] = None,
    pilot_dir: Path | None = None,
    evidence_dir: Path | None = None,
    camera_facts_dir: Path | None = None,
) -> dict[str, int]:
    """Rebuild deterministic segments for a range and prune superseded rows."""
    drafts = timeline.build_segments_for_range(
        start_date,
        end_date,
        pilot_dir=Path(pilot_dir or config.ACTIVITY_PILOT_DIR),
        evidence_dir=Path(evidence_dir or config.ACTIVITY_EVIDENCE_DIR),
        camera_facts_dir=Path(camera_facts_dir or config.ACTIVITY_CAMERA_FACTS_DIR),
    )
    keep_ids_by_date: dict[str, set[str]] = {}
    for draft in drafts:
        segment_store.upsert_segment(conn, **draft.to_store_kwargs())
        keep_ids_by_date.setdefault(draft.activity_date, set()).add(draft.segment_id)
    pruned = 0
    # Only days that actually produced a fresh build are pruned: a day with
    # no raw observations (e.g. seeded/demo rows or legacy data) is left alone.
    for activity_date, keep_ids in keep_ids_by_date.items():
        pruned += segment_store.delete_stale_segments(
            conn,
            activity_date=activity_date,
            keep_ids=keep_ids,
        )
    return {"built": len(drafts), "pruned": pruned}


_LAST_BUILD_MONOTONIC: dict[str, float] = {}
_BUILD_LOCK = threading.Lock()


def ensure_segments_built(
    day: date,
    *,
    throttle_seconds: float = 60.0,
    now: datetime | None = None,
) -> bool:
    """Refresh one day's sealed/provisional segments on demand (throttled)."""
    import time as _time

    key = day.isoformat()
    monotonic_now = _time.monotonic()
    with _BUILD_LOCK:
        last = _LAST_BUILD_MONOTONIC.get(key, 0.0)
        if monotonic_now - last < throttle_seconds:
            return False
        _LAST_BUILD_MONOTONIC[key] = monotonic_now
    try:
        refresh_day_segments(day, now=now)
        return True
    except Exception:
        logger.warning("on-demand segment build failed for %s", key, exc_info=True)
        return False


def run_interpretation(
    start_date: date,
    end_date: date,
    *,
    conn: Optional[sqlite3.Connection] = None,
    pilot_dir: Path | None = None,
    evidence_dir: Path | None = None,
    camera_facts_dir: Path | None = None,
    llm_caller: Callable[[str], str] = _default_llm_caller,
    provider: str | None = None,
    model: str | None = None,
    categories: list[dict[str, Any]] | None = None,
    projects: list[dict[str, Any]] | None = None,
    build: bool = True,
    now: datetime | None = None,
    seal_lag_seconds: float | None = None,
) -> dict[str, int]:
    """Refresh sealed/provisional segments incrementally and interpret sealed pending ones."""
    counts = {
        "built": 0,
        "pending": 0,
        "interpreted": 0,
        "failed": 0,
        "pruned": 0,
        "sealed": 0,
        "provisional": 0,
        "requests": 0,
    }
    if build:
        preloaded = timeline.load_observations_for_range(
            start_date,
            end_date,
            pilot_dir=Path(pilot_dir or config.ACTIVITY_PILOT_DIR),
            evidence_dir=Path(evidence_dir or config.ACTIVITY_EVIDENCE_DIR),
            camera_facts_dir=Path(camera_facts_dir or config.ACTIVITY_CAMERA_FACTS_DIR),
        )
        cursor = start_date
        while cursor <= end_date:
            refreshed = refresh_day_segments(
                cursor,
                conn=conn,
                pilot_dir=pilot_dir,
                evidence_dir=evidence_dir,
                camera_facts_dir=camera_facts_dir,
                now=now,
                seal_lag_seconds=seal_lag_seconds,
                observations=preloaded,
            )
            counts["built"] += refreshed["built"]
            counts["sealed"] += refreshed["sealed"]
            counts["provisional"] += refreshed["provisional"]
            counts["pruned"] += refreshed["pruned"]
            cursor += timedelta(days=1)

    pending = segment_store.get_pending_segments(start_date, end_date, conn=conn)
    counts["pending"] = len(pending)
    if categories is None:
        categories = category_store.list_activity_categories(conn=conn)
    if projects is None:
        try:
            from obsidian_ai_hub.summary.project_utils import (
                get_active_projects_for_prompt,
            )

            projects = get_active_projects_for_prompt()
        except Exception:
            logger.warning("failed to load active projects for interpretation", exc_info=True)
            projects = []

    batch_size = int(getattr(config, "ACTIVITY_INTERPRETATION_BATCH_SIZE", 8) or 8)
    batch_size = max(1, min(batch_size, 20))
    for offset in range(0, len(pending), batch_size):
        batch = pending[offset : offset + batch_size]
        counts["requests"] += 1
        try:
            outcome = interpret_segments_batch(
                batch,
                conn=conn,
                llm_caller=llm_caller,
                categories=categories,
                projects=projects,
                provider=provider,
                model=model,
            )
        except Exception as exc:
            logger.warning(
                "segment batch interpretation failed segment_ids=%s: %s",
                [segment.get("segment_id") for segment in batch],
                exc,
            )
            error = f"{type(exc).__name__}: {exc}"
            for segment in batch:
                try:
                    segment_store.mark_interpretation_failed(
                        conn,
                        str(segment["segment_id"]),
                        error,
                        provider=provider or config.MAKE_TODAY_TARGET_PROVIDER,
                        model=model or config.MAKE_TODAY_TARGET_MODEL,
                    )
                except Exception:
                    logger.warning(
                        "failed to mark batch segment failed segment_id=%s",
                        segment.get("segment_id"),
                        exc_info=True,
                    )
            counts["failed"] += len(batch)
            continue
        counts["interpreted"] += len(outcome["interpreted"])
        counts["failed"] += len(outcome["errors"])
    return counts


def run_incremental_cycle(
    *,
    conn: Optional[sqlite3.Connection] = None,
    today: date | None = None,
    now: datetime | None = None,
    **kwargs: Any,
) -> dict[str, int]:
    """Frequent incremental pass: seal yesterday's tail and today's closed blocks."""
    today_date = today or _normalize_now(now).date()
    start = today_date - timedelta(days=1)
    return run_interpretation(
        start, today_date, conn=conn, now=now, **kwargs
    )
