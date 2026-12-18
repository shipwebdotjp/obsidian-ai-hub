"""Full-day coarse shadow candidate blocks on the PC time axis (Stage 3-1).

The Activity pilot time layer is the backbone. Existing 15-minute screen
observations are overlaid as annotations, and adopted camera facts are
attached as timestamped observations. Everything here is read-only with
respect to production tables; outputs are local validation artifacts.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import logging
import sqlite3
from collections import Counter, defaultdict
from datetime import date as date_type
from datetime import datetime, time, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity import observations as observation_store
from obsidian_ai_hub.activity import pilot_analysis
from obsidian_ai_hub.activity.observations import (
    DEFAULT_ADOPTED_CAMERA_ATTRIBUTES,
    Observation,
)

logger = logging.getLogger(__name__)
JST = ZoneInfo("Asia/Tokyo")

DEFAULT_BLOCK_GAP_MINUTES = 30.0
DEFAULT_BLOCK_TAIL_MINUTES = 15.0
DEFAULT_MIN_BLOCK_MINUTES = 5.0
DEFAULT_SCREEN_GAP_MINUTES = 30.0
DEFAULT_SCREEN_TAIL_MINUTES = 15.0
DEFAULT_CAMERA_SUPPORT_GAP_SECONDS = 600.0
ENGAGED_STATES = ("active_input", "passive_engaged")
STATE_KEYS = ("active_input", "passive_engaged", "idle_afk", "away", "unknown")


def default_db_path() -> Path:
    from obsidian_ai_hub.utils import config

    return Path(config.MEMORY_SQLITE_PATH)


def _parse_dt(value: Any) -> datetime | None:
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


def _iso(value: datetime) -> str:
    return value.astimezone(JST).isoformat(timespec="seconds")


def _block_id(day: str, start: datetime, key: str) -> str:
    digest = hashlib.sha1(
        f"{day}|{start.isoformat()}|{key}".encode("utf-8")
    ).hexdigest()[:8]
    return f"blk_{day}_{start.strftime('%H%M')}_{digest}"


def _screen_sessions(
    screen_observations: Sequence[Observation],
    *,
    gap_minutes: float = DEFAULT_SCREEN_GAP_MINUTES,
    tail_minutes: float = DEFAULT_SCREEN_TAIL_MINUTES,
) -> list[dict[str, Any]]:
    ordered = sorted(
        (obs for obs in screen_observations if obs.observed_at is not None),
        key=lambda obs: obs.observed_at,
    )
    sessions: list[dict[str, Any]] = []
    gap = timedelta(minutes=gap_minutes)
    tail = timedelta(minutes=tail_minutes)
    for obs in ordered:
        occurred = obs.observed_at
        assert occurred is not None
        category = obs.facts.get("category")
        category_id = obs.facts.get("category_id")
        key = str(category_id or category or "__unknown__")
        if (
            sessions
            and sessions[-1]["key"] == key
            and occurred - sessions[-1]["last_observed_at"] <= gap
        ):
            session = sessions[-1]
            session["observations"].append(obs)
            session["last_observed_at"] = occurred
            session["end"] = occurred + tail
            continue
        sessions.append(
            {
                "session_id": f"screen_session_{len(sessions)}",
                "key": key,
                "category": category,
                "category_id": category_id,
                "observations": [obs],
                "start": occurred,
                "end": occurred + tail,
                "last_observed_at": occurred,
            }
        )
    # Make sessions non-overlapping so each PC time point maps to one annotation.
    sessions.sort(key=lambda session: session["start"])
    normalized: list[dict[str, Any]] = []
    for index, session in enumerate(sessions):
        start = session["start"]
        end = session["end"]
        if index + 1 < len(sessions):
            next_start = sessions[index + 1]["start"]
            if end > next_start:
                end = next_start
        if end <= start:
            continue
        session["start"] = start
        session["end"] = end
        normalized.append(session)
    return normalized


def _session_at(
    moment: datetime,
    sessions: Sequence[dict[str, Any]],
    session_starts: Sequence[datetime],
) -> dict[str, Any] | None:
    index = bisect.bisect_right(session_starts, moment) - 1
    if index < 0:
        return None
    session = sessions[index]
    if session["start"] <= moment < session["end"]:
        return session
    return None


def _pc_interval_from_observation(
    observation: Observation,
    *,
    clip_start: datetime | None = None,
    clip_end: datetime | None = None,
) -> pilot_analysis.Interval | None:
    start = observation.valid_from
    end = observation.valid_to
    if start is None or end is None:
        return None
    if clip_start is not None:
        start = max(start, clip_start)
    if clip_end is not None:
        end = min(end, clip_end)
    if end <= start:
        return None
    facts = observation.facts
    return pilot_analysis.Interval(
        start=start,
        end=end,
        state=str(facts.get("state") or "unknown"),
        app_name=facts.get("app_name"),
        window_title=facts.get("window_title"),
        gap_truncated=False,
    )


def _pc_state_at(
    pc_observations: Sequence[Observation],
    starts: Sequence[datetime],
    moment: datetime,
) -> str:
    index = bisect.bisect_right(starts, moment) - 1
    candidates = []
    if index >= 0:
        candidates.append(index)
    if index + 1 < len(pc_observations):
        candidates.append(index + 1)
    for candidate in candidates:
        observation = pc_observations[candidate]
        if (
            observation.valid_from is not None
            and observation.valid_to is not None
            and observation.valid_from <= moment < observation.valid_to
        ):
            return str(observation.facts.get("state") or "unknown")
    return "unknown"


def _series_observations(
    observations: Sequence[Observation],
) -> dict[tuple[str, str | None], list[tuple[datetime, str, Observation]]]:
    series: defaultdict[
        tuple[str, str | None], list[tuple[datetime, str, Observation]]
    ] = defaultdict(list)
    for observation in observations:
        observed = observation.observed_at
        if observed is None:
            continue
        person = observation.facts.get("person_present")
        if isinstance(person, str):
            series[("person_present", None)].append((observed, person, observation))
        object_use = observation.facts.get("object_use")
        if isinstance(object_use, dict):
            for obj, state in object_use.items():
                if isinstance(state, str):
                    series[("object_use", str(obj))].append(
                        (observed, state, observation)
                    )
    for values in series.values():
        values.sort(key=lambda item: item[0])
    return series


def build_camera_support(
    camera_observations: Sequence[Observation],
    *,
    max_gap_seconds: float = DEFAULT_CAMERA_SUPPORT_GAP_SECONDS,
) -> list[dict[str, Any]]:
    """Expand only consecutive same-fact camera frames within the allowed gap."""
    support: list[dict[str, Any]] = []
    for (attribute, obj), values in _series_observations(camera_observations).items():
        chain: list[tuple[datetime, str, Observation]] = []
        for item in values:
            if (
                chain
                and chain[-1][1] == item[1]
                and (item[0] - chain[-1][0]).total_seconds()
                <= max_gap_seconds
            ):
                chain.append(item)
            else:
                if len(chain) >= 2:
                    support.extend(_support_from_chain(attribute, obj, chain))
                chain = [item]
        if len(chain) >= 2:
            support.extend(_support_from_chain(attribute, obj, chain))
    support.sort(key=lambda item: (item["valid_from"], item["attribute"]))
    return support


def _support_from_chain(
    attribute: str,
    obj: str | None,
    chain: Sequence[tuple[datetime, str, Observation]],
) -> list[dict[str, Any]]:
    first_time = chain[0][0]
    last_time = chain[-1][0]
    record: dict[str, Any] = {
        "attribute": attribute,
        "value": chain[0][1],
        "scope": "interval",
        "valid_from": _iso(first_time),
        "valid_to": _iso(last_time),
        "frame_ids": [item[2].source_id for item in chain],
        "frame_count": len(chain),
    }
    if obj is not None:
        record["object"] = obj
    return [record]


def _support_overlaps_block(
    support: dict[str, Any], start: datetime, end: datetime
) -> bool:
    valid_from = _parse_dt(support.get("valid_from"))
    valid_to = _parse_dt(support.get("valid_to"))
    if valid_from is None or valid_to is None:
        return False
    return valid_from < end and valid_to > start


def build_candidate_blocks(
    *,
    day: date_type,
    pc_observations: Sequence[Observation],
    screen_observations: Sequence[Observation],
    camera_observations: Sequence[Observation] = (),
    block_gap_minutes: float = DEFAULT_BLOCK_GAP_MINUTES,
    block_tail_minutes: float = DEFAULT_BLOCK_TAIL_MINUTES,
    screen_gap_minutes: float = DEFAULT_SCREEN_GAP_MINUTES,
    screen_tail_minutes: float = DEFAULT_SCREEN_TAIL_MINUTES,
    min_block_minutes: float = DEFAULT_MIN_BLOCK_MINUTES,
    camera_support_gap_seconds: float = DEFAULT_CAMERA_SUPPORT_GAP_SECONDS,
) -> list[dict[str, Any]]:
    """Build coarse candidate blocks on the PC time axis."""
    day_text = day.isoformat()
    day_start = datetime.combine(day, time.min, tzinfo=JST)
    day_end = day_start + timedelta(days=1)
    pc_sorted = sorted(
        (
            obs
            for obs in pc_observations
            if obs.source == "pc_sampler"
            and obs.scope == "interval"
            and obs.valid_from is not None
            and obs.valid_to is not None
        ),
        key=lambda obs: obs.valid_from,
    )
    pc_starts = [obs.valid_from for obs in pc_sorted]  # type: ignore[misc]
    screen_sessions = _screen_sessions(
        screen_observations,
        gap_minutes=screen_gap_minutes,
        tail_minutes=screen_tail_minutes,
    )
    session_starts = [session["start"] for session in screen_sessions]

    annotated_engaged: list[dict[str, Any]] = []
    for observation in pc_sorted:
        if observation.facts.get("state") not in ENGAGED_STATES:
            continue
        start = observation.valid_from
        end = observation.valid_to
        assert start is not None and end is not None
        session = _session_at(start, screen_sessions, session_starts)
        key = session["key"] if session else "__unknown__"
        annotated_engaged.append(
            {
                "observation": observation,
                "start": start,
                "end": end,
                "key": key,
                "session_ids": [session["session_id"]] if session else [],
            }
        )

    gap = timedelta(minutes=block_gap_minutes)
    raw_blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for item in annotated_engaged:
        if (
            current is not None
            and current["key"] == item["key"]
            and item["start"] - current["last_active_end"] <= gap
        ):
            current["last_active_end"] = max(
                current["last_active_end"], item["end"]
            )
            for session_id in item["session_ids"]:
                if session_id not in current["session_ids"]:
                    current["session_ids"].append(session_id)
            continue
        current = {
            "key": item["key"],
            "start": item["start"],
            "last_active_end": item["end"],
            "session_ids": list(item["session_ids"]),
        }
        raw_blocks.append(current)

    # Absorb screen-unannotated gaps into the preceding block when they are
    # short, so missing screen observations do not create a micro block for
    # every gap between 15-minute observations.
    absorbed: list[dict[str, Any]] = []
    for raw in raw_blocks:
        if (
            raw["key"] == "__unknown__"
            and absorbed
            and raw["start"] - absorbed[-1]["last_active_end"] <= gap
            and raw["last_active_end"] - raw["start"] <= gap
        ):
            absorbed[-1]["last_active_end"] = max(
                absorbed[-1]["last_active_end"], raw["last_active_end"]
            )
            for session_id in raw["session_ids"]:
                if session_id not in absorbed[-1]["session_ids"]:
                    absorbed[-1]["session_ids"].append(session_id)
            continue
        if (
            absorbed
            and absorbed[-1]["key"] == raw["key"]
            and raw["start"] - absorbed[-1]["last_active_end"] <= gap
        ):
            absorbed[-1]["last_active_end"] = max(
                absorbed[-1]["last_active_end"], raw["last_active_end"]
            )
            for session_id in raw["session_ids"]:
                if session_id not in absorbed[-1]["session_ids"]:
                    absorbed[-1]["session_ids"].append(session_id)
            continue
        absorbed.append(raw)
    raw_blocks = absorbed

    # Keep blocks coarse: merge sub-5-minute boundary fragments into a
    # neighboring block rather than emitting micro candidates.
    min_block_duration = timedelta(minutes=min_block_minutes)
    changed = True
    while changed and len(raw_blocks) > 1:
        changed = False
        for index, raw in enumerate(raw_blocks):
            next_start = (
                raw_blocks[index + 1]["start"]
                if index + 1 < len(raw_blocks)
                else day_end
            )
            block_end = min(
                raw["last_active_end"] + timedelta(minutes=block_tail_minutes),
                next_start,
                day_end,
            )
            if block_end - raw["start"] >= min_block_duration:
                continue
            if index > 0 and raw["start"] - raw_blocks[index - 1]["last_active_end"] <= gap:
                previous = raw_blocks[index - 1]
                previous["last_active_end"] = max(
                    previous["last_active_end"], raw["last_active_end"]
                )
                for session_id in raw["session_ids"]:
                    if session_id not in previous["session_ids"]:
                        previous["session_ids"].append(session_id)
                if previous["key"] == "__unknown__" and raw["key"] != "__unknown__":
                    previous["key"] = raw["key"]
                raw_blocks.pop(index)
                changed = True
                break
            if index + 1 < len(raw_blocks) and raw_blocks[index + 1]["start"] - raw["last_active_end"] <= gap:
                following = raw_blocks[index + 1]
                following["start"] = min(following["start"], raw["start"])
                for session_id in raw["session_ids"]:
                    if session_id not in following["session_ids"]:
                        following["session_ids"].append(session_id)
                if following["key"] == "__unknown__" and raw["key"] != "__unknown__":
                    following["key"] = raw["key"]
                raw_blocks.pop(index)
                changed = True
                break

    screen_by_id = {
        session["session_id"]: session for session in screen_sessions
    }
    camera_sorted = sorted(
        (obs for obs in camera_observations if obs.observed_at is not None),
        key=lambda obs: obs.observed_at,
    )
    supports = build_camera_support(
        camera_sorted, max_gap_seconds=camera_support_gap_seconds
    )

    blocks: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_blocks):
        start = raw["start"]
        end = raw["last_active_end"] + timedelta(minutes=block_tail_minutes)
        if index + 1 < len(raw_blocks):
            next_start = raw_blocks[index + 1]["start"]
            if end > next_start:
                end = next_start
        if end > day_end:
            end = day_end
        if end <= start:
            end = min(raw["last_active_end"], day_end)
        if end <= start:
            continue

        clipped_intervals = []
        for observation in pc_sorted:
            interval = _pc_interval_from_observation(
                observation, clip_start=start, clip_end=end
            )
            if interval is not None:
                clipped_intervals.append(interval)
        state_seconds = {state: 0.0 for state in STATE_KEYS}
        for interval in clipped_intervals:
            state = interval.state if interval.state in state_seconds else "unknown"
            state_seconds[state] += interval.duration_seconds
        foreground_breakdown = pilot_analysis.activity_time_breakdown(
            clipped_intervals
        )
        short_switches = pilot_analysis.find_short_switches(clipped_intervals)
        transitions = pilot_analysis.transition_analysis(
            clipped_intervals, short_switches
        )

        block_screen_observations: list[Observation] = []
        seen_screen_ids: set[str] = set()
        for session_id in raw["session_ids"]:
            session = screen_by_id.get(session_id)
            if session is None:
                continue
            for obs in session["observations"]:
                if obs.source_id not in seen_screen_ids:
                    seen_screen_ids.add(obs.source_id)
                    block_screen_observations.append(obs)
        block_screen_observations.sort(
            key=lambda obs: obs.observed_at or datetime.min.replace(tzinfo=JST)
        )

        category = None
        category_id = None
        if raw["key"] != "__unknown__":
            sessions = [
                screen_by_id[session_id]
                for session_id in raw["session_ids"]
                if session_id in screen_by_id
            ]
            chosen = next(
                (session for session in sessions if session.get("key") == raw["key"]),
                sessions[0] if sessions else None,
            )
            if chosen is not None:
                category = chosen.get("category")
                category_id = chosen.get("category_id")
                if category is None and category_id is not None:
                    category = category_id
        matching = [
            obs
            for obs in block_screen_observations
            if obs.facts.get("category") == category
            or (category_id is not None and obs.facts.get("category_id") == category_id)
        ]
        representative = (matching or block_screen_observations)[-1] if (
            matching or block_screen_observations
        ) else None
        summary = representative.facts.get("summary") if representative else None

        block_cameras = [
            obs
            for obs in camera_sorted
            if start <= (obs.observed_at or start) < end
        ]
        off_pc_facts: list[dict[str, Any]] = []
        conflict_found = False
        presence_unknown = False
        for obs in block_cameras:
            observed = obs.observed_at
            assert observed is not None
            pc_state = _pc_state_at(pc_sorted, pc_starts, observed)
            person = obs.facts.get("person_present")
            if person == "absent" and pc_state == "active_input":
                conflict_found = True
            if person == "unknown":
                presence_unknown = True
            off_pc_facts.append(
                {
                    "observed_at": _iso(observed),
                    "source": "camera_facts",
                    "frame_id": obs.source_id,
                    "scope": "single_frame",
                    "facts": dict(obs.facts),
                    "pc_state_at_observation": pc_state,
                    "provenance": {
                        "model": obs.provenance.get("model"),
                        "prompt_version": obs.provenance.get("prompt_version"),
                        "image_quality": obs.provenance.get("image_quality"),
                    },
                }
            )
        block_supports = [
            support
            for support in supports
            if _support_overlaps_block(support, start, end)
        ]

        unknown_reasons: list[str] = []
        if category is None:
            unknown_reasons.append("no_screen_annotation")
        if not block_cameras:
            unknown_reasons.append("camera_unused")
        else:
            if conflict_found:
                unknown_reasons.append("observation_conflict")
            if presence_unknown:
                unknown_reasons.append("camera_presence_unknown")
        status = (
            "unknown_conflict"
            if conflict_found
            else ("unknown" if category is None else "known")
        )
        if status != "known":
            confidence = "low"
        elif (
            not block_screen_observations
            or any(
                obs.facts.get("person_present") in ("absent", "unknown")
                for obs in block_cameras
            )
        ):
            confidence = "medium"
        else:
            confidence = "high"
        duration_minutes = round((end - start).total_seconds() / 60, 1)
        blocks.append(
            {
                "block_id": _block_id(day_text, start, raw["key"]),
                "date": day_text,
                "start_at": _iso(start),
                "end_at": _iso(end),
                "duration_minutes": duration_minutes,
                "status": status,
                "confidence": confidence,
                "primary_activity": {
                    "category": category,
                    "category_id": category_id,
                    "title": category or "未確定",
                    "summary": summary,
                    "source": "screen_15m" if category is not None else None,
                },
                "screen_observations": [
                    {
                        "observation_id": obs.source_id,
                        "observed_at": _iso(obs.observed_at),  # type: ignore[arg-type]
                        "category": obs.facts.get("category"),
                        "category_id": obs.facts.get("category_id"),
                        "summary": obs.facts.get("summary"),
                        "app_name": obs.facts.get("app_name"),
                        "window_title": obs.facts.get("window_title"),
                    }
                    for obs in block_screen_observations
                ],
                "off_pc_facts": off_pc_facts,
                "camera_supported_facts": block_supports,
                "background": [],
                "evidence": {
                    "screen_observation_ids": [
                        obs.source_id for obs in block_screen_observations
                    ],
                    "camera_frame_ids": [obs.source_id for obs in block_cameras],
                    "frame_shadow_links": [],
                },
                "detail_layer": {
                    "state_seconds": {
                        key: round(value, 1) for key, value in state_seconds.items()
                    },
                    "foreground_breakdown": foreground_breakdown,
                    "short_switches": short_switches,
                    "transitions": transitions,
                    "pc_interval_count": len(clipped_intervals),
                },
                "unknown_reasons": unknown_reasons,
            }
        )
    return blocks


def link_frame_shadow_evidence(
    blocks: list[dict[str, Any]],
    shadow_entries: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach frame-level shadow entries to overlapping coarse blocks as evidence."""
    parsed_blocks = [
        (
            block,
            _parse_dt(block.get("start_at")),
            _parse_dt(block.get("end_at")),
        )
        for block in blocks
    ]
    for entry in shadow_entries:
        moment = _parse_dt(entry.get("captured_at"))
        if moment is None:
            continue
        target = None
        for block, start, end in parsed_blocks:
            if start and end and start <= moment < end:
                target = block
                break
        if target is None:
            continue
        links = target["evidence"].setdefault("frame_shadow_links", [])
        link = {
            "frame_id": entry.get("frame_id"),
            "captured_at": entry.get("captured_at"),
            "status": (entry.get("shadow_recommendation") or {}).get("status"),
            "change_type": (entry.get("comparison") or {}).get("change_type"),
        }
        if link not in links:
            links.append(link)
    return blocks


def load_current_candidates(
    db_path: Path | None,
    day: date_type,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    if db_path is None:
        return []
    path = Path(db_path).expanduser()
    if not path.exists():
        logger.warning("planner database does not exist: %s", path)
        return []
    uri = path.resolve().as_uri() + "?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        from obsidian_ai_hub.planner import activity_candidates

        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return activity_candidates.list_activity_candidates(
            day, day, now=now, conn=conn
        )
    except sqlite3.Error as exc:
        logger.warning("Cannot read current activity candidates: %s", exc)
        return []
    finally:
        if conn is not None:
            conn.close()


def summarize_blocks(blocks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    durations = sorted(float(block["duration_minutes"]) for block in blocks)
    status_counts = Counter(block["status"] for block in blocks)
    confidence_counts = Counter(block["confidence"] for block in blocks)
    unknown_counts: Counter[str] = Counter()
    for block in blocks:
        for reason in block.get("unknown_reasons") or []:
            unknown_counts[reason] += 1
    short_switches = sum(
        len((block.get("detail_layer") or {}).get("short_switches") or [])
        for block in blocks
    )
    camera_blocks = sum(1 for block in blocks if block.get("off_pc_facts"))
    supported_ranges = sum(
        len(block.get("camera_supported_facts") or []) for block in blocks
    )
    return {
        "block_count": len(blocks),
        "total_minutes": round(sum(durations), 1),
        "median_minutes": round(median(durations), 1) if durations else None,
        "min_minutes": durations[0] if durations else None,
        "max_minutes": durations[-1] if durations else None,
        "under_5min_blocks": sum(1 for value in durations if value < 5.0),
        "status_counts": dict(status_counts),
        "confidence_counts": dict(confidence_counts),
        "unknown_reason_counts": dict(unknown_counts),
        "detail_short_switch_count": short_switches,
        "camera_block_count": camera_blocks,
        "camera_supported_range_count": supported_ranges,
    }


def summarize_current_candidates(
    candidates: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    durations = sorted(
        float(candidate.get("duration_minutes") or 0) for candidate in candidates
    )
    return {
        "block_count": len(candidates),
        "total_minutes": round(sum(durations), 1),
        "median_minutes": round(median(durations), 1) if durations else None,
        "min_minutes": durations[0] if durations else None,
        "max_minutes": durations[-1] if durations else None,
        "under_5min_blocks": sum(1 for value in durations if value < 5.0),
    }


def link_shadow_file(
    blocks: list[dict[str, Any]],
    shadow_path: Path | None,
) -> list[dict[str, Any]]:
    if shadow_path is None or not Path(shadow_path).exists():
        return blocks
    try:
        document = json.loads(Path(shadow_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Cannot read frame shadow file %s: %s", shadow_path, exc)
        return blocks
    entries = document.get("entries")
    if isinstance(entries, list):
        link_frame_shadow_evidence(blocks, entries)
    return blocks


def render_shadow_candidates_report(report: dict[str, Any]) -> str:
    summary = report["comparison"]
    lines: list[str] = [
        "# 段階3-1 シャドー候補ブロックレポート",
        "",
        f"- date: {report['date']}",
        f"- ブロック間隔: {report['parameters']['block_gap_minutes']}分 / 末尾: {report['parameters']['block_tail_minutes']}分",
        f"- 画面セッション: 間隔 {report['parameters']['screen_gap_minutes']}分 / 末尾 {report['parameters']['screen_tail_minutes']}分",
        f"- カメラ採用属性: {', '.join(report['parameters']['allowed_camera_attributes']) or '(なし)'}",
        "",
        "本番の `activity_logs`・プランナーDB・既存APIは変更していません。"
        "PC時間層を時間軸にし、15分観測は注釈、カメラ事実は時刻付き観測として重ねています。",
        "",
        "## モード比較",
        "",
        "| モード | ブロック数 | 合計分 | 中央値 | 最小 | 最大 | 5分未満 | 不明 | 競合 | カメラ未使用 | 詳細の短い切替 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    current = summary["current_candidates"]
    lines.append(
        "| 現行候補 | {count} | {total} | {median} | {min} | {max} | {under} | - | - | - | - |".format(
            count=current["block_count"],
            total=current["total_minutes"],
            median=current["median_minutes"],
            min=current["min_minutes"],
            max=current["max_minutes"],
            under=current["under_5min_blocks"],
        )
    )
    for key, label in (("screen_only", "画面のみ（PC軸）"), ("merged", "合流後（PC軸＋カメラ）")):
        item = summary[key]
        lines.append(
            "| {label} | {count} | {total} | {median} | {min} | {max} | {under} | {unknown} | {conflict} | {unused} | {detail} |".format(
                label=label,
                count=item["block_count"],
                total=item["total_minutes"],
                median=item["median_minutes"],
                min=item["min_minutes"],
                max=item["max_minutes"],
                under=item["under_5min_blocks"],
                unknown=item["status_counts"].get("unknown", 0),
                conflict=item["status_counts"].get("unknown_conflict", 0),
                unused=item["unknown_reason_counts"].get("camera_unused", 0),
                detail=item["detail_short_switch_count"],
            )
        )
    lines.append("")
    lines.append(
        "- 合流後のブロック数: "
        f"{summary['merged']['block_count']}（画面のみ {summary['screen_only']['block_count']}）"
    )
    lines.append(
        "- カメラ観測が付いたブロック: "
        f"{summary['merged']['camera_block_count']} / 連続支持区間: {summary['merged']['camera_supported_range_count']}"
    )
    lines.append("")
    lines.append("## 候補ブロック（合流後）")
    lines.append("")
    for block in report["blocks_merged"]:
        primary = block["primary_activity"]
        lines.append(
            f"### {str(block['start_at'])[11:16]}〜{str(block['end_at'])[11:16]} "
            f"`{block['block_id']}`"
        )
        lines.append("")
        lines.append(
            "- 主活動案: "
            f"{primary.get('title')} / status={block['status']} / confidence={block['confidence']}"
        )
        lines.append(
            "- 画面要約: "
            + (
                f"{primary.get('summary')}"
                if primary.get("summary")
                else "なし"
            )
        )
        detail_layer = block.get("detail_layer") or {}
        lines.append(
            "- PC詳細: "
            + ", ".join(
                f"{key}={pilot_analysis.format_duration(value)}"
                for key, value in (detail_layer.get("state_seconds") or {}).items()
                if value
            )
            + " / 短い切替 "
            + str(len(detail_layer.get("short_switches") or []))
            + "件"
        )
        if block.get("off_pc_facts"):
            lines.append(
                "- PC外の事実: "
                + " / ".join(
                    f"{str(item['observed_at'])[11:16]} 在席={item['facts'].get('person_present')}"
                    for item in block["off_pc_facts"]
                )
            )
        if block.get("camera_supported_facts"):
            lines.append(
                "- カメラ連続支持: "
                + " / ".join(
                    f"{item['attribute']}={item['value']} {str(item['valid_from'])[11:16]}〜{str(item['valid_to'])[11:16]}"
                    for item in block["camera_supported_facts"]
                )
            )
        if block.get("unknown_reasons"):
            lines.append("- 不明・注意: " + ", ".join(block["unknown_reasons"]))
        links = (block.get("evidence") or {}).get("frame_shadow_links") or []
        if links:
            lines.append(
                "- フレーム試作リンク: "
                + " / ".join(
                    f"{link.get('frame_id')} ({link.get('status')})"
                    for link in links
                )
            )
        lines.append("")
    lines.extend(
        [
            "## 注意",
            "",
            "- カメラ事実は連続フレームが許容ギャップ内で同じ事実を支持する場合だけ区間として保持し、"
            "単発フレームは撮影時刻の事実に留める。",
            "- 同じ時刻に PC が active_input かつカメラが absent の場合は unknown_conflict とする。",
            "- 画面要約がない PC 活動ブロックは主活動を unknown とする。",
            "",
        ]
    )
    return "\n".join(lines)


def generate_shadow_candidate_report(
    *,
    day: str,
    pilot_dir: Path,
    db_path: Path | None = None,
    camera_facts_dir: Path | None = None,
    camera_prompt_version: str = "facts-v2",
    allowed_camera_attributes: Iterable[str] = DEFAULT_ADOPTED_CAMERA_ATTRIBUTES,
    output_dir: Path | None = None,
    now: datetime | None = None,
    block_gap_minutes: float = DEFAULT_BLOCK_GAP_MINUTES,
    block_tail_minutes: float = DEFAULT_BLOCK_TAIL_MINUTES,
    min_block_minutes: float = DEFAULT_MIN_BLOCK_MINUTES,
    screen_gap_minutes: float = DEFAULT_SCREEN_GAP_MINUTES,
    screen_tail_minutes: float = DEFAULT_SCREEN_TAIL_MINUTES,
    camera_support_gap_seconds: float = DEFAULT_CAMERA_SUPPORT_GAP_SECONDS,
) -> dict[str, Any]:
    day_value = date_type.fromisoformat(day)
    pc_obs = observation_store.load_pc_observations(
        Path(pilot_dir), day_value, day_value
    )
    screen_obs = observation_store.load_screen_observations(
        db_path, day_value, day_value
    )
    allowed_tuple = tuple(allowed_camera_attributes)
    camera_obs = observation_store.load_camera_observations(
        camera_facts_dir,
        prompt_version=camera_prompt_version,
        allowed_attributes=allowed_tuple,
    )
    blocks_screen_only = build_candidate_blocks(
        day=day_value,
        pc_observations=pc_obs,
        screen_observations=screen_obs,
        camera_observations=(),
        block_gap_minutes=block_gap_minutes,
        block_tail_minutes=block_tail_minutes,
        min_block_minutes=min_block_minutes,
        screen_gap_minutes=screen_gap_minutes,
        screen_tail_minutes=screen_tail_minutes,
        camera_support_gap_seconds=camera_support_gap_seconds,
    )
    blocks_merged = build_candidate_blocks(
        day=day_value,
        pc_observations=pc_obs,
        screen_observations=screen_obs,
        camera_observations=camera_obs,
        block_gap_minutes=block_gap_minutes,
        block_tail_minutes=block_tail_minutes,
        min_block_minutes=min_block_minutes,
        screen_gap_minutes=screen_gap_minutes,
        screen_tail_minutes=screen_tail_minutes,
        camera_support_gap_seconds=camera_support_gap_seconds,
    )
    if camera_facts_dir is not None:
        shadow_file = (
            Path(camera_facts_dir) / "shadow" / day / "shadow_recommendations.json"
        )
        link_shadow_file(blocks_merged, shadow_file)
    current_candidates = load_current_candidates(db_path, day_value, now=now)
    comparison = {
        "current_candidates": summarize_current_candidates(current_candidates),
        "screen_only": summarize_blocks(blocks_screen_only),
        "merged": summarize_blocks(blocks_merged),
    }
    report: dict[str, Any] = {
        "date": day,
        "parameters": {
            "block_gap_minutes": block_gap_minutes,
            "block_tail_minutes": block_tail_minutes,
            "min_block_minutes": min_block_minutes,
            "screen_gap_minutes": screen_gap_minutes,
            "screen_tail_minutes": screen_tail_minutes,
            "camera_support_gap_seconds": camera_support_gap_seconds,
            "allowed_camera_attributes": list(allowed_tuple),
            "camera_prompt_version": camera_prompt_version,
        },
        "comparison": comparison,
        "current_candidates": current_candidates,
        "blocks_screen_only": blocks_screen_only,
        "blocks_merged": blocks_merged,
    }
    target_dir = (
        Path(output_dir)
        if output_dir
        else (Path("logs") / "activity_pilot" / "shadow_candidates" / day)
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    json_path = target_dir / "shadow_candidates.json"
    markdown_path = target_dir / "shadow_candidates.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    markdown_path.write_text(
        render_shadow_candidates_report(report), encoding="utf-8"
    )
    return {
        **report,
        "json_path": str(json_path),
        "markdown_path": str(markdown_path),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate full-day coarse shadow candidate blocks on the PC time axis."
    )
    parser.add_argument("--date", required=True)
    parser.add_argument(
        "--pilot-dir", default=str(Path("logs") / "activity_pilot")
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Application SQLite path (read-only; default: configured memory DB)",
    )
    parser.add_argument(
        "--camera-facts-dir",
        default=None,
        help="Daily camera facts directory (optional)",
    )
    parser.add_argument("--camera-prompt-version", default="facts-v2")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    args = parse_args(argv)
    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    report = generate_shadow_candidate_report(
        day=args.date,
        pilot_dir=Path(args.pilot_dir),
        db_path=db_path,
        camera_facts_dir=Path(args.camera_facts_dir).expanduser()
        if args.camera_facts_dir
        else None,
        camera_prompt_version=args.camera_prompt_version,
        output_dir=Path(args.output_dir).expanduser() if args.output_dir else None,
    )
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(report["markdown_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
