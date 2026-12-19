"""Local JSONL store for the daily desk-camera observation (Stage 5B).

Camera images are stored under ``SCREENSHOT_PATH`` alongside screen captures.
Only adopted facts and provenance are appended here; raw model responses and
camera image paths are never sent to a model by this module.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def camera_fact_path(facts_dir: Path, day: date | str) -> Path:
    """Return the per-day JSONL path (``YYYY-MM-DD.jsonl``)."""
    day_text = day.isoformat() if isinstance(day, date) else str(day)
    return Path(facts_dir) / f"{day_text}.jsonl"


def append_camera_fact_record(
    facts_dir: Path,
    captured_on: date | str,
    record: dict[str, Any],
) -> Path:
    """Append one frame record to the day JSONL file."""
    path = camera_fact_path(facts_dir, captured_on)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            logger.debug("fsync failed for %s", path, exc_info=True)
    return path


def _date_from_filename(path: Path) -> date | None:
    try:
        return date.fromisoformat(path.stem)
    except ValueError:
        return None


def load_camera_fact_records(
    facts_dir: Path | None,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Read valid JSON-object rows from the daily camera fact JSONL files.

    Malformed lines and unrelated files are skipped with a warning. Records
    retain their stored status so callers can decide which rows are usable.
    """
    if facts_dir is None:
        return []
    directory = Path(facts_dir)
    if not directory.is_dir():
        return []
    paths: list[Path] = []
    for path in sorted(directory.glob("*.jsonl")):
        if not path.is_file():
            continue
        day = _date_from_filename(path)
        if day is None:
            continue
        if start_date is not None and day < start_date:
            continue
        if end_date is not None and day > end_date:
            continue
        paths.append(path)

    records: list[dict[str, Any]] = []
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Cannot read camera facts file %s: %s", path, exc)
            continue
        for line_number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                logger.warning(
                    "Skipping malformed camera fact line %s:%d", path, line_number
                )
                continue
            if not isinstance(row, dict):
                logger.warning(
                    "Skipping non-object camera fact line %s:%d",
                    path,
                    line_number,
                )
                continue
            records.append(row)
    return records


def presence_dir(facts_dir: Path) -> Path:
    """Directory holding local-Vision presence samples (``facts_dir/presence``)."""
    return Path(facts_dir) / "presence"


def append_presence_record(
    facts_dir: Path,
    captured_on: date | str,
    record: dict[str, Any],
) -> Path:
    """Append one presence sample to the per-day presence JSONL file."""
    day_text = captured_on.isoformat() if isinstance(captured_on, date) else str(captured_on)
    path = presence_dir(Path(facts_dir)) / f"{day_text}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            logger.debug("fsync failed for %s", path, exc_info=True)
    return path


def load_presence_records(
    facts_dir: Path | None,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Read presence samples from ``facts_dir/presence/YYYY-MM-DD.jsonl``."""
    if facts_dir is None:
        return []
    # Reuse the fact loader against the presence subdirectory.
    records = load_camera_fact_records(
        presence_dir(Path(facts_dir)),
        start_date=start_date,
        end_date=end_date,
    )
    return records
