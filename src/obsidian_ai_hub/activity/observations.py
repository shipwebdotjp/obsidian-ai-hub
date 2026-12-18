"""Common read-only observation records for the Activity shadow pipeline.

Three sources are normalized into one record shape:

- ``pc_sampler``: 10-second Activity pilot intervals (interval scope)
- ``screen_15m``: existing 15-minute ``activity_logs`` observations (point scope)
- ``camera_facts``: adopted facts-v2 camera predictions (single-frame scope)

The adapters never write to production tables or call an LLM. Camera facts pass
through an explicit allowed-attribute gate so unapproved attributes cannot leak
into candidate generation.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity import pilot_analysis
from obsidian_ai_hub.activity.camera_facts import (
    FACT_PROMPT_VERSION,
    MODEL_HAND_OBJECTS,
    OBJECT_USE_VALUES,
    PRESENCE_VALUES,
)
from obsidian_ai_hub.activity.camera_store import load_camera_fact_records

logger = logging.getLogger(__name__)
JST = ZoneInfo("Asia/Tokyo")

SOURCES = ("pc_sampler", "screen_15m", "camera_facts")
SCOPES = ("interval", "point", "single_frame")
DEFAULT_ADOPTED_CAMERA_ATTRIBUTES = ("person_present", "object_use")
SUPPORTED_CAMERA_ATTRIBUTES = ("person_present", "object_use")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(JST).isoformat(timespec="seconds")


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


@dataclass(frozen=True)
class Observation:
    """One source-normalized observation record (read-only)."""

    source: str
    scope: str
    source_id: str
    facts: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"Unsupported observation source: {self.source!r}")
        if self.scope not in SCOPES:
            raise ValueError(f"Unsupported observation scope: {self.scope!r}")
        if self.scope == "interval":
            if self.valid_from is None or self.valid_to is None:
                raise ValueError("interval observation requires valid_from/valid_to")
            if self.valid_to <= self.valid_from:
                raise ValueError("interval observation requires valid_to > valid_from")
        else:
            if self.observed_at is None:
                raise ValueError(f"{self.scope} observation requires observed_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "scope": self.scope,
            "source_id": self.source_id,
            "observed_at": _iso(self.observed_at),
            "valid_from": _iso(self.valid_from),
            "valid_to": _iso(self.valid_to),
            "facts": dict(self.facts),
            "provenance": dict(self.provenance),
        }


def load_pc_observations(
    pilot_dir: Path,
    start_date: date,
    end_date: date,
    *,
    active_idle_seconds: float = pilot_analysis.DEFAULT_ACTIVE_IDLE_SECONDS,
    passive_apps: Iterable[str] | None = None,
    passive_title_patterns: Iterable[str] | None = None,
    max_gap_seconds: float = pilot_analysis.DEFAULT_MAX_GAP_SECONDS,
    tail_seconds: float = 0.0,
) -> list[Observation]:
    """Load Activity pilot intervals as common interval observations."""
    samples = pilot_analysis.load_samples(
        Path(pilot_dir), start_date, end_date
    )
    intervals = pilot_analysis.build_intervals(
        samples,
        active_idle_seconds=active_idle_seconds,
        passive_apps=passive_apps,
        passive_title_patterns=passive_title_patterns,
        max_gap_seconds=max_gap_seconds,
        tail_seconds=tail_seconds,
    )
    observations: list[Observation] = []
    for interval in intervals:
        observations.append(
            Observation(
                source="pc_sampler",
                scope="interval",
                source_id=f"pc:{interval.start.isoformat(timespec='seconds')}",
                valid_from=interval.start,
                valid_to=interval.end,
                facts={
                    "state": interval.state,
                    "app_name": interval.app_name,
                    "window_title": interval.window_title,
                    "label": pilot_analysis.classify_activity_label(
                        interval.app_name, interval.window_title
                    ),
                },
                provenance={
                    "sampler": "activity_pilot",
                    "gap_truncated": interval.gap_truncated,
                },
            )
        )
    return observations


def load_screen_observations(
    db_path: Path | None,
    start_date: date,
    end_date: date,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[Observation]:
    """Load existing 15-minute screen summaries read-only as point observations."""
    owns_connection = False
    if conn is None:
        if db_path is None:
            return []
        path = Path(db_path).expanduser()
        if not path.exists():
            logger.warning("screen observation database does not exist: %s", path)
            return []
        uri = path.resolve().as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.Error as exc:
            logger.warning("Cannot open screen observation database: %s", exc)
            return []
        owns_connection = True
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT activity_date, occurred_at, app_name, window_title,
                   category, category_id, summary, keywords
            FROM activity_logs
            WHERE activity_date >= ? AND activity_date <= ?
            ORDER BY occurred_at ASC
            """,
            (start_date.isoformat(), end_date.isoformat()),
        ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("Cannot read activity_logs read-only: %s", exc)
        return []
    finally:
        if owns_connection and conn is not None:
            conn.close()

    observations: list[Observation] = []
    for row in rows:
        occurred = _parse_dt(row["occurred_at"])
        if occurred is None:
            logger.warning(
                "Skipping activity_logs row with unparseable occurred_at: %r",
                row["occurred_at"],
            )
            continue
        raw_keywords = row["keywords"]
        if isinstance(raw_keywords, str):
            parsed_keywords: Any = []
            if raw_keywords.strip():
                try:
                    parsed_keywords = json.loads(raw_keywords)
                except json.JSONDecodeError:
                    logger.warning(
                        "Skipping malformed keywords column: %r",
                        raw_keywords[:200],
                    )
            keywords = (
                [str(item) for item in parsed_keywords if item is not None]
                if isinstance(parsed_keywords, list)
                else []
            )
        elif isinstance(raw_keywords, list):
            keywords = [str(item) for item in raw_keywords if item is not None]
        else:
            keywords = []
        facts = {
            "category": row["category"],
            "category_id": row["category_id"],
            "summary": row["summary"],
            "keywords": keywords,
            "app_name": row["app_name"],
            "window_title": row["window_title"],
        }
        observations.append(
            Observation(
                source="screen_15m",
                scope="point",
                source_id=f"screen:{_iso(occurred)}",
                observed_at=occurred,
                facts=facts,
                provenance={
                    "table": "activity_logs",
                    "activity_date": row["activity_date"],
                },
            )
        )
    return observations


def _camera_facts_allowlist(
    raw_facts: Mapping[str, Any],
    allowed_attributes: Iterable[str],
) -> dict[str, Any]:
    allowed = set(allowed_attributes)
    facts: dict[str, Any] = {}
    if "person_present" in allowed:
        value = raw_facts.get("person_present")
        if value in PRESENCE_VALUES:
            facts["person_present"] = str(value)
    if "object_use" in allowed:
        raw_object_use = raw_facts.get("object_use")
        if isinstance(raw_object_use, dict):
            sanitized: dict[str, str] = {}
            for obj in MODEL_HAND_OBJECTS:
                state = raw_object_use.get(obj)
                if state in OBJECT_USE_VALUES:
                    sanitized[obj] = str(state)
            if sanitized:
                facts["object_use"] = sanitized
    return facts


def load_camera_observations(
    facts_dir: Path | None,
    *,
    prompt_version: str = FACT_PROMPT_VERSION,
    allowed_attributes: Iterable[str] = DEFAULT_ADOPTED_CAMERA_ATTRIBUTES,
    preferred_model: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[Observation]:
    """Load adopted daily camera facts as timestamped single-frame observations.

    Reads the Stage 5B ``YYYY-MM-DD.jsonl`` directory. Only the allowlisted
    adopted attributes leave this adapter; raw model responses, validation
    predictions, and image bytes are never read or exposed.
    """
    allowed_tuple = tuple(allowed_attributes)
    unsupported = set(allowed_tuple) - set(SUPPORTED_CAMERA_ATTRIBUTES)
    if unsupported:
        raise ValueError(
            "Unsupported camera attribute(s): " + ", ".join(sorted(unsupported))
        )
    if facts_dir is None or not allowed_tuple:
        return []
    facts_path = Path(facts_dir)
    if not facts_path.is_dir():
        logger.debug("camera facts directory does not exist: %s", facts_path)
        return []

    observations: list[Observation] = []
    for record in load_camera_fact_records(
        facts_path, start_date=start_date, end_date=end_date
    ):
        if record.get("status") != "done":
            continue
        frame_id = record.get("frame_id")
        if not isinstance(frame_id, str) or not frame_id:
            continue
        provenance_raw = record.get("provenance")
        if not isinstance(provenance_raw, dict):
            provenance_raw = {}
        record_prompt_version = provenance_raw.get("prompt_version")
        if record_prompt_version != prompt_version:
            continue
        captured = _parse_dt(record.get("captured_at"))
        if captured is None:
            captured = _parse_dt(frame_id)
        if captured is None:
            logger.warning(
                "Skipping daily camera record with no usable time: %s", frame_id
            )
            continue
        if start_date is not None and captured.date() < start_date:
            continue
        if end_date is not None and captured.date() > end_date:
            continue
        provider = provenance_raw.get("provider")
        model = provenance_raw.get("model")
        model_label = model
        if (
            isinstance(provider, str)
            and isinstance(model, str)
            and provider == "ollama"
            and not model.startswith("ollama:")
        ):
            model_label = f"ollama:{model}"
        if preferred_model is not None and preferred_model not in (model_label, model):
            continue
        raw_facts = record.get("facts")
        if not isinstance(raw_facts, dict):
            continue
        facts = _camera_facts_allowlist(raw_facts, allowed_tuple)
        if not facts:
            continue
        observations.append(
            Observation(
                source="camera_facts",
                scope="single_frame",
                source_id=frame_id,
                observed_at=captured,
                facts=facts,
                provenance={
                    "model": model_label,
                    "provider": provider,
                    "prompt_version": record_prompt_version,
                    "image_quality": None,
                    "frame_id": frame_id,
                },
            )
        )
    observations.sort(
        key=lambda item: item.observed_at or datetime.min.replace(tzinfo=JST)
    )
    return observations
