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
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

from obsidian_ai_hub.activity import observations as observation_store
from obsidian_ai_hub.activity import shadow_candidates
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.planner import time_entries
from obsidian_ai_hub.utils import config

JST = timezone(timedelta(hours=9))
SESSION_GAP_MINUTES = 30
SESSION_TAIL_MINUTES = 15
OVERLAP_DISMISS_RATIO = 0.5
DEFAULT_CATEGORY = "その他"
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
        "status": "known",
        "confidence": "medium",
        "concurrent_activities": [],
        "background_info": [],
        "evidence": {},
    }


def _block_to_candidate(block: dict) -> dict:
    """Convert a coarse shadow block into the planner candidate API shape."""
    primary = block.get("primary_activity") or {}
    detail = block.get("detail_layer") or {}
    category = primary.get("category") or primary.get("category_id")
    category_id = primary.get("category_id")
    display_category = category or "未確定"
    start_dt = time_entries.normalize_datetime(block["start_at"])
    end_dt = time_entries.normalize_datetime(block["end_at"])
    candidate_id = candidate_id_for(
        block["date"], start_dt, str(block.get("block_id") or block["start_at"])
    )

    concurrent: list[dict] = []
    seen_concurrent: set[str] = set()
    for item in block.get("off_pc_facts") or []:
        facts = item.get("facts") or {}
        object_use = facts.get("object_use")
        if not isinstance(object_use, dict):
            continue
        for obj, state in object_use.items():
            if state != "in_use":
                continue
            label = CONCURRENT_OBJECT_LABELS.get(str(obj), str(obj))
            key = str(obj)
            if key in seen_concurrent:
                continue
            seen_concurrent.add(key)
            concurrent.append(
                {
                    "object": obj,
                    "label": label,
                    "state": "in_use",
                    "source": "camera_facts",
                    "observed_at": item.get("observed_at"),
                }
            )

    screens = [
        {
            "observed_at": item.get("observed_at"),
            "category": item.get("category"),
            "category_id": item.get("category_id"),
            "summary": item.get("summary"),
            "app_name": item.get("app_name"),
            "window_title": item.get("window_title"),
        }
        for item in block.get("screen_observations") or []
    ]
    cameras = [
        {
            "observed_at": item.get("observed_at"),
            "frame_id": item.get("frame_id"),
            "person_present": (item.get("facts") or {}).get("person_present"),
            "object_use": (item.get("facts") or {}).get("object_use") or {},
            "in_use_objects": [
                obj
                for obj, state in (
                    ((item.get("facts") or {}).get("object_use") or {})
                ).items()
                if state == "in_use"
            ],
        }
        for item in block.get("off_pc_facts") or []
    ]
    foreground = [
        {
            "label": row.get("label"),
            "seconds": float(row.get("active_seconds") or 0.0)
            + float(row.get("passive_seconds") or 0.0),
        }
        for row in (detail.get("foreground_breakdown") or [])[:5]
    ]
    evidence = {
        "screen": screens,
        "pc": {
            "state_seconds": detail.get("state_seconds") or {},
            "top_foreground": foreground,
            "short_switch_count": len(detail.get("short_switches") or []),
        },
        "camera": cameras,
        "unknown_reasons": list(block.get("unknown_reasons") or []),
    }
    duration_minutes = max(
        1, int((end_dt - start_dt).total_seconds() // 60)
    )
    return {
        "candidate_id": candidate_id,
        "date": block["date"],
        "title": display_category,
        "category_id": category_id,
        "category": display_category,
        "category_color": None,
        "start_at": start_dt.isoformat(timespec="seconds"),
        "end_at": end_dt.isoformat(timespec="seconds"),
        "duration_minutes": duration_minutes,
        "sample_count": len(screens) + len(cameras),
        "summary": primary.get("summary"),
        "keywords": [],
        "status": block.get("status") or "known",
        "confidence": block.get("confidence") or "low",
        "concurrent_activities": concurrent,
        "background_info": list(block.get("background") or []),
        "evidence": evidence,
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


def _observations_for_range(
    start_date: date,
    end_date: date,
    *,
    conn,
    pilot_dir: Optional[Path] = None,
    camera_run_dir: Optional[Path] = None,
) -> tuple[
    dict[date, list],
    dict[date, list],
    dict[date, list],
]:
    resolved_pilot = (
        Path(pilot_dir).expanduser()
        if pilot_dir is not None
        else Path(config.ACTIVITY_PILOT_DIR).expanduser()
    )
    pc_obs = observation_store.load_pc_observations(
        resolved_pilot, start_date, end_date
    )
    screen_obs = observation_store.load_screen_observations(
        None, start_date, end_date, conn=conn
    )
    resolved_camera: Optional[Path]
    if camera_run_dir is not None:
        resolved_camera = Path(camera_run_dir).expanduser()
    else:
        configured_camera = getattr(config, "ACTIVITY_CAMERA_RUN_DIR", None)
        resolved_camera = (
            Path(configured_camera).expanduser()
            if configured_camera is not None
            else None
        )
    camera_obs = (
        observation_store.load_camera_observations(
            resolved_camera,
            start_date=start_date,
            end_date=end_date,
        )
        if resolved_camera is not None
        else []
    )
    if camera_run_dir is None:
        configured_facts = getattr(config, "ACTIVITY_CAMERA_FACTS_DIR", None)
        if configured_facts is not None:
            facts_path = Path(configured_facts).expanduser()
            if (
                resolved_camera is None
                or facts_path.resolve() != resolved_camera.resolve()
            ):
                camera_obs.extend(
                    observation_store.load_camera_observations(
                        facts_path,
                        start_date=start_date,
                        end_date=end_date,
                    )
                )
    camera_obs.sort(
        key=lambda item: item.observed_at or datetime.min.replace(tzinfo=JST)
    )
    pc_by_day: defaultdict[date, list] = defaultdict(list)
    for observation in pc_obs:
        if observation.valid_from is not None:
            pc_by_day[observation.valid_from.date()].append(observation)
    screen_by_day: defaultdict[date, list] = defaultdict(list)
    for observation in screen_obs:
        if observation.observed_at is not None:
            screen_by_day[observation.observed_at.date()].append(observation)
    camera_by_day: defaultdict[date, list] = defaultdict(list)
    for observation in camera_obs:
        if observation.observed_at is not None:
            camera_by_day[observation.observed_at.date()].append(observation)
    return pc_by_day, screen_by_day, camera_by_day


def list_activity_candidates(
    start_date: date,
    end_date: date,
    *,
    now: Optional[datetime] = None,
    conn=None,
    pilot_dir: Optional[Path] = None,
    camera_run_dir: Optional[Path] = None,
) -> list[dict]:
    """Return past activity candidate blocks that are not handled or overlapped.

    Days with Activity pilot samples use the PC-time-axis coarse blocks from
    Stage 3-1. Days without pilot samples fall back to the legacy 15-minute
    activity_logs sessions so the planner keeps working without the sampler.
    Candidate generation is read-only; confirming/dismissing happens only in
    planner_time_entries.
    """
    if start_date > end_date:
        return []
    now_dt = _normalize_now(now)
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = _load_rows(start_date, end_date, conn)
        by_date: dict[str, list[dict]] = {}
        for row in rows:
            occurred = _parse_occurred_at(row.get("occurred_at"))
            if occurred is None:
                continue
            by_date.setdefault(occurred.date().isoformat(), []).append(row)

        pc_by_day, screen_by_day, camera_by_day = _observations_for_range(
            start_date,
            end_date,
            conn=conn,
            pilot_dir=pilot_dir,
            camera_run_dir=camera_run_dir,
        )
        candidates: list[dict] = []
        cursor = start_date
        while cursor <= end_date:
            day_rows = by_date.get(cursor.isoformat(), [])
            pc_day = pc_by_day.get(cursor, [])
            if pc_day:
                blocks = shadow_candidates.build_candidate_blocks(
                    day=cursor,
                    pc_observations=pc_day,
                    screen_observations=screen_by_day.get(cursor, []),
                    camera_observations=camera_by_day.get(cursor, []),
                )
                candidates.extend(_block_to_candidate(block) for block in blocks)
            elif day_rows:
                day_end = datetime.combine(
                    cursor + timedelta(days=1), time.min, tzinfo=JST
                )
                candidates.extend(_sessions_for_day(day_rows, day_end, conn))
            cursor += timedelta(days=1)

        persisted = conn.execute(
            "SELECT source_ref, status FROM planner_time_entries "
            "WHERE source = 'activity' AND source_ref IS NOT NULL"
        ).fetchall()
        hidden = {row["source_ref"] for row in persisted}

        entries = time_entries.list_entries(
            start_date, end_date, statuses=("recorded",), conn=conn
        )
        result: list[dict] = []
        for candidate in candidates:
            if candidate["candidate_id"] in hidden:
                continue
            start_dt = time_entries.normalize_datetime(candidate["start_at"])
            end_dt = time_entries.normalize_datetime(candidate["end_at"])
            if end_dt > now_dt:
                continue
            duration = max(1.0, (end_dt - start_dt).total_seconds())
            covered = sum(
                _overlap_seconds(start_dt, end_dt, entry)
                for entry in entries
                if entry.get("entry_date") == candidate["date"]
            )
            if covered / duration >= OVERLAP_DISMISS_RATIO:
                continue
            if candidate["duration_minutes"] < time_entries.MIN_DURATION_MINUTES:
                continue
            result.append(candidate)

        result.sort(key=lambda item: (item["date"], item["start_at"]))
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
