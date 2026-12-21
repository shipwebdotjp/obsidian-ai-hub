"""Single locked write path for daily notes.

Every append to a daily note goes through here so concurrent writers (the
per-minute inbox merge and any future capture entry) cannot lose each
other's lines or leave a partially written file. The lock is a ``flock``
on a per-note file outside the Vault. Precondition checks
(:func:`ensure_daily_note`) are non-blocking and raise
:class:`DailyNoteBusy` so callers can defer before doing work that a retry
would repeat. Appends wait briefly for the lock instead: holders only keep
it during a read-modify-write, so an append that runs after caller side
effects (classification routing) must not surface contention and cause
those side effects to be duplicated on retry. Writes are atomic via a
same-directory temporary file followed by ``os.replace``.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from stat import S_IMODE
from zoneinfo import ZoneInfo

from obsidian_ai_hub.utils import config, extracter, reader
from obsidian_ai_hub.utils.daily_note_context import (
    extract_section_body,
    has_section_heading,
    insert_lines_in_section,
    section_has_user_content,
)

logger = logging.getLogger(__name__)

JST = ZoneInfo("Asia/Tokyo")
MEMO_HEADER = "## 📝メモ"
_UNSAFE_KEY_CHARS = re.compile(r"[^A-Za-z0-9_.-]+")


class DailyNoteBusy(RuntimeError):
    """Another writer is currently appending to this daily note."""


def _lock_key_for(daily_file: Path) -> str:
    key = _UNSAFE_KEY_CHARS.sub("_", daily_file.stem).strip("._") or "daily"
    return key[:80]


@contextmanager
def _daily_note_lock(
    daily_file: Path, *, timeout_seconds: float = 0.0
) -> Iterator[None]:
    path = config.daily_note_lock_path(_lock_key_for(daily_file))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise DailyNoteBusy(
                        f"daily note is busy: {daily_file}"
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _atomic_write(path: Path, content: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f"{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        assert tmp_path is not None
        # NamedTemporaryFile stages are 0600; keep the target's permissions
        # so other readers of the Vault do not lose access after a rewrite.
        if path.exists():
            os.chmod(tmp_path, S_IMODE(path.stat().st_mode))
        else:
            os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def captured_at_from_file(path: Path) -> datetime:
    """Return the file's creation time (birthtime, else mtime) in JST."""
    stat_info = path.stat()
    try:
        timestamp = stat_info.st_birthtime
    except (AttributeError, OSError):
        timestamp = stat_info.st_mtime
    return datetime.fromtimestamp(timestamp, tz=JST)


def resolve_daily_note_target(captured_at: datetime) -> tuple[Path, str, datetime]:
    """Resolve the daily note for a capture moment.

    Captures before 09:00 belong to the previous day's note (existing inbox
    rule). Returns ``(daily_file, hour_str, captured_at_jst)`` — the
    unfudged capture moment is what context lookups must use.
    """
    if captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=JST)
    else:
        captured_at = captured_at.astimezone(JST)

    target_day = captured_at.date()
    if captured_at.hour < 9:
        target_day = target_day - timedelta(days=1)

    daily_file = reader.get_daily_note_path(target_day)
    daily_file.parent.mkdir(parents=True, exist_ok=True)
    return daily_file, captured_at.strftime("%H:%M"), captured_at


def _ensure_daily_note_locked(daily_file: Path, ensure_from_template: bool) -> None:
    """Create the daily note from the template when missing (lock held)."""
    if daily_file.exists():
        return
    if not ensure_from_template:
        raise FileNotFoundError(daily_file)
    logger.info("Creating new daily note from template: %s", daily_file)
    template_content = config.TEMPLATE_PATH.read_text(encoding="utf-8")
    _atomic_write(daily_file, template_content)


def ensure_daily_note(daily_file: Path) -> None:
    """Create the daily note from the template under lock when missing.

    Callers use this as a precondition check before doing any work that
    would be repeated on a retry (classification side effects), so a
    missing/unreadable template fails before those side effects happen.
    Raises :class:`DailyNoteBusy` when another writer holds the note.
    """
    daily_file.parent.mkdir(parents=True, exist_ok=True)
    with _daily_note_lock(daily_file):
        _ensure_daily_note_locked(daily_file, ensure_from_template=True)


def append_to_subheader_locked(
    daily_file: Path,
    subheader: str,
    new_lines: list[str],
    *,
    ensure_from_template: bool = True,
) -> None:
    """Append lines under a daily-note header under lock, atomically.

    Waits up to 10 seconds for the lock (holders keep it only for a
    read-modify-write), then raises :class:`DailyNoteBusy`. Callers run
    this after classification side effects, so contention must not be
    surfaced here and cause those side effects to repeat on a retry.
    A missing daily note is created from the configured template first
    (unless *ensure_from_template* is False and it must already exist).
    """
    daily_file.parent.mkdir(parents=True, exist_ok=True)
    with _daily_note_lock(daily_file, timeout_seconds=10.0):
        _ensure_daily_note_locked(daily_file, ensure_from_template)
        content = daily_file.read_text(encoding="utf-8")
        updated = extracter.append_to_subheader(content, subheader, new_lines)
        _atomic_write(daily_file, updated)


def append_block_once(
    daily_file: Path,
    header: str,
    marker: str,
    lines: list[str],
) -> bool:
    """Append a marker-guarded block under a header at most once.

    Waits up to 10 seconds for the per-note lock, then reads, checks for
    *marker*, and atomically replaces the note only when the marker is
    absent. A missing daily note is created from the configured template
    first. Returns True when the block was written, False when *marker*
    already exists.
    """
    daily_file.parent.mkdir(parents=True, exist_ok=True)
    with _daily_note_lock(daily_file, timeout_seconds=10.0):
        _ensure_daily_note_locked(daily_file, ensure_from_template=True)
        content = daily_file.read_text(encoding="utf-8")
        if marker in content:
            return False
        updated = extracter.append_to_subheader(content, header, [marker, *lines])
        _atomic_write(daily_file, updated)
        return True


def append_memo_to_daily_note(daily_file: Path, new_lines: list[str]) -> None:
    """Append lines to the daily note's memo section under lock."""
    append_to_subheader_locked(daily_file, MEMO_HEADER, new_lines)


def write_ai_block_if_section_empty(
    daily_file: Path,
    *,
    header: str,
    marker_start: str,
    marker_end: str,
    lines: list[str],
) -> bool:
    """Insert a marked AI-generated block under *header* at most once.

    Waits up to 10 seconds for the per-note lock, then reads, checks that
    neither marker is already present and that the section has no user-written
    content, and atomically replaces the note only then. A missing daily note
    is created from the configured template first.

    Returns True when the block was written, False when the section already
    has a generated block or user content. Re-running never overwrites or
    duplicates an existing block.
    """
    daily_file.parent.mkdir(parents=True, exist_ok=True)
    with _daily_note_lock(daily_file, timeout_seconds=10.0):
        _ensure_daily_note_locked(daily_file, ensure_from_template=True)
        content = daily_file.read_text(encoding="utf-8")
        if marker_start in content or marker_end in content:
            return False
        if not has_section_heading(content, header):
            return False
        section_body = extract_section_body(content, header)
        if section_has_user_content(section_body):
            return False
        if any(marker_start in line or marker_end in line for line in lines):
            return False
        block = [marker_start, *lines, marker_end]
        updated = insert_lines_in_section(content, header, block)
        if updated is None:
            return False
        _atomic_write(daily_file, updated)
        return True
