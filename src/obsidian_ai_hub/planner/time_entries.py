"""Planner time entries: manual records, recurring snapshots, and skip state.

The record table is the source of truth for time actually spent. Recurring
config rules are expanded and materialized into records after their occurrence
ends; an explicit skip row hides that occurrence without deleting the rule.
Activity logs are not written here until a candidate is confirmed (B3).
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.planner import recurring

logger = logging.getLogger(__name__)

JST = timezone(timedelta(hours=9))
ALLOWED_SOURCES = frozenset({"manual", "recurring", "activity", "plan", "apple"})
ALLOWED_STATUSES = frozenset({"recorded", "skipped", "deleted"})
ALLOWED_UPDATE_FIELDS = frozenset(
    {"title", "category_id", "note", "start_at", "end_at"}
)
MIN_DURATION_MINUTES = 5
MAX_DURATION_HOURS = 24
# Allow records to end slightly in the future so the 5-minute grid bucket
# around "now" can be saved without waiting for the next boundary.
FUTURE_GRACE_MINUTES = 5
MAX_TITLE_LENGTH = 200
MAX_NOTE_LENGTH = 2000
MAX_LOOKBACK_DAYS = 365
INITIAL_LOOKBACK_DAYS = 7


class PlannerTimeEntryConflict(RuntimeError):
    """Raised when an operation is invalid for the entry's source or status."""


@contextmanager
def auto_connection(conn: Optional[sqlite3.Connection] = None):
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        yield conn
    finally:
        if close_conn:
            conn.close()


def generate_entry_id() -> str:
    return f"pte_{uuid.uuid4().hex}"


def normalize_now(now: Optional[datetime] = None) -> datetime:
    value = now or datetime.now(JST)
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(JST)


def get_current_timestamp(now: Optional[datetime] = None) -> str:
    return normalize_now(now).isoformat(timespec="seconds")


def normalize_datetime(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Datetime is required")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid ISO datetime: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def normalize_datetime_str(value: str) -> str:
    return normalize_datetime(value).isoformat(timespec="seconds")


def normalize_optional_datetime(value: Optional[str]) -> Optional[str]:
    """Normalize a datetime or keep a date-only value unchanged.

    Apple/Inbox/proposal fields occasionally carry ``YYYY-MM-DD`` (date-only)
    or a timezone-naive datetime. Date-only stays date-only; naive datetimes
    are interpreted as JST.
    """
    if value is None or not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return normalize_datetime_str(text)
    except ValueError:
        try:
            date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"Invalid ISO datetime: {value}") from exc
        return text


def _normalize_title(title: str) -> str:
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Title is required")
    text = title.strip()
    if len(text) > MAX_TITLE_LENGTH:
        raise ValueError(f"Title must be at most {MAX_TITLE_LENGTH} characters")
    return text


def _normalize_note(note: Optional[str]) -> Optional[str]:
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("Note must be a string")
    text = note.strip()
    if not text:
        return None
    if len(text) > MAX_NOTE_LENGTH:
        raise ValueError(f"Note must be at most {MAX_NOTE_LENGTH} characters")
    return text


def _resolve_category(
    category_id: Optional[str], *, conn: Optional[sqlite3.Connection] = None
) -> tuple[Optional[str], Optional[str]]:
    if category_id is None:
        return None, None
    if not isinstance(category_id, str):
        raise ValueError("Category must be a string")
    text = category_id.strip()
    if not text:
        return None, None
    row = category_store.get_category(text, conn=conn)
    if row is None:
        # Accept a category name as well as an ID so callers (and LLM tools)
        # can pass what the user actually said instead of looking up the ID.
        row = category_store.find_by_stable_key_or_name(text, conn=conn)
    if row is None:
        raise ValueError(f"Unknown category: {category_id}")
    return row["category_id"], row["name"]


def _validate_range(
    start_at: str,
    end_at: str,
    *,
    now: Optional[datetime] = None,
    enforce_not_future: bool = True,
    allow_cross_midnight: bool = True,
) -> tuple[datetime, datetime]:
    start_dt = normalize_datetime(start_at)
    end_dt = normalize_datetime(end_at)
    if end_dt <= start_dt:
        raise ValueError("end_at must be after start_at")
    duration = end_dt - start_dt
    if duration.total_seconds() < MIN_DURATION_MINUTES * 60:
        raise ValueError(f"Duration must be at least {MIN_DURATION_MINUTES} minutes")
    if allow_cross_midnight:
        if duration > timedelta(hours=MAX_DURATION_HOURS):
            raise ValueError(
                f"Duration must be at most {MAX_DURATION_HOURS} hours"
            )
    else:
        start_date = start_dt.date()
        end_date = end_dt.date()
        if start_date != end_date:
            next_midnight = datetime.combine(
                start_date + timedelta(days=1), time.min, tzinfo=JST
            )
            if end_dt != next_midnight:
                raise ValueError("An entry must stay within one JST day")

    if enforce_not_future and end_dt > normalize_now(now) + timedelta(
        minutes=FUTURE_GRACE_MINUTES
    ):
        raise ValueError(
            f"Future entries are not allowed (more than {FUTURE_GRACE_MINUTES} minutes ahead)"
        )
    return start_dt, end_dt


def _entry_date_for(start_dt: datetime) -> str:
    return start_dt.date().isoformat()


def get_entry(
    entry_id: str, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    with auto_connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        return dict(row) if row is not None else None


def list_entries(
    start_date: date,
    end_date: date,
    *,
    statuses: Iterable[str] = ("recorded",),
    source: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict]:
    status_list = list(statuses)
    if not status_list:
        return []
    for status in status_list:
        if status not in ALLOWED_STATUSES:
            raise ValueError(f"Invalid status: {status}")
    if source is not None and source not in ALLOWED_SOURCES:
        raise ValueError(f"Invalid source: {source}")

    placeholders = ",".join("?" for _ in status_list)
    start_bound = datetime.combine(start_date, time.min, tzinfo=JST).isoformat(
        timespec="seconds"
    )
    end_bound = datetime.combine(
        end_date + timedelta(days=1), time.min, tzinfo=JST
    ).isoformat(timespec="seconds")
    params: list[Any] = [end_bound, start_bound, *status_list]
    sql = (
        "SELECT * FROM planner_time_entries "
        f"WHERE start_at < ? AND end_at > ? AND status IN ({placeholders})"
    )
    if source is not None:
        sql += " AND source = ?"
        params.append(source)
    sql += " ORDER BY start_at ASC"

    with auto_connection(conn) as active_conn:
        rows = active_conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]


def _find_overlaps(
    conn: sqlite3.Connection,
    *,
    start_at: str,
    end_at: str,
    exclude_entry_id: Optional[str] = None,
) -> list[dict]:
    params: list[Any] = [end_at, start_at]
    sql = (
        "SELECT * FROM planner_time_entries "
        "WHERE status = 'recorded' AND start_at < ? AND end_at > ?"
    )
    if exclude_entry_id is not None:
        sql += " AND entry_id != ?"
        params.append(exclude_entry_id)
    sql += " ORDER BY start_at ASC"
    rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def insert_recorded_entry(
    *,
    title: str,
    start_at: str,
    end_at: str,
    source: str,
    category_id: Optional[str] = None,
    note: Optional[str] = None,
    source_ref: Optional[str] = None,
    required_date: Optional[str] = None,
    enforce_not_future: bool = True,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
    in_transaction: bool = False,
) -> tuple[dict, list[dict]]:
    """Insert one recorded entry from any source (manual, activity, plan)."""
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"Invalid source: {source}")
    if source in {"manual", "recurring"} and source_ref is not None:
        raise ValueError(f"source_ref is not supported for {source} entries")
    if source in {"activity", "plan", "apple"} and not source_ref:
        raise ValueError(f"source_ref is required for {source} entries")

    title_text = _normalize_title(title)
    category_id_text, category_text = _resolve_category(category_id, conn=conn)
    note_text = _normalize_note(note)
    start_dt, end_dt = _validate_range(
        start_at, end_at, now=now, enforce_not_future=enforce_not_future
    )
    entry_date = _entry_date_for(start_dt)
    if required_date is not None and entry_date != required_date:
        raise PlannerTimeEntryConflict(
            "The entry must stay on the source occurrence's date"
        )
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = end_dt.isoformat(timespec="seconds")
    timestamp = get_current_timestamp(now)

    with auto_connection(conn) as active_conn:
        if not in_transaction:
            active_conn.execute("BEGIN IMMEDIATE")
        try:
            overlaps = _find_overlaps(
                active_conn,
                start_at=start_iso,
                end_at=end_iso,
            )
            entry_id = generate_entry_id()
            active_conn.execute(
                """
                INSERT INTO planner_time_entries (
                    entry_id, entry_date, start_at, end_at, title, category_id,
                    category, note, source, source_ref, status, created_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recorded', ?, ?)
                """,
                (
                    entry_id,
                    entry_date,
                    start_iso,
                    end_iso,
                    title_text,
                    category_id_text,
                    category_text,
                    note_text,
                    source,
                    source_ref,
                    timestamp,
                    timestamp,
                ),
            )
            if not in_transaction:
                active_conn.commit()
        except sqlite3.IntegrityError as exc:
            if not in_transaction:
                active_conn.rollback()
            raise PlannerTimeEntryConflict(
                f"{source} entry already exists for {source_ref}"
            ) from exc
        except Exception:
            if not in_transaction:
                active_conn.rollback()
            raise

    created = get_entry(entry_id, conn=conn)
    if created is None:
        raise RuntimeError("Created planner time entry vanished")
    return created, overlaps


def create_manual_entry(
    *,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    note: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict, list[dict]]:
    return insert_recorded_entry(
        title=title,
        start_at=start_at,
        end_at=end_at,
        source="manual",
        category_id=category_id,
        note=note,
        now=now,
        conn=conn,
    )


def create_activity_entry(
    *,
    candidate_id: str,
    candidate_date: str,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    note: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict, list[dict]]:
    if not candidate_id or not candidate_id.strip():
        raise ValueError("candidate_id is required")
    return insert_recorded_entry(
        title=title,
        start_at=start_at,
        end_at=end_at,
        source="activity",
        source_ref=candidate_id,
        required_date=candidate_date,
        category_id=category_id,
        note=note,
        now=now,
        conn=conn,
    )


def confirm_apple_entry(
    *,
    source_ref: str,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    note: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict, list[dict]]:
    """Confirm an Apple Calendar event into a local record.

    A deleted tombstone for the same event is revived in place so the unique
    ``(source, source_ref)`` index does not block re-confirmation after undo.
    """
    if not source_ref or not source_ref.startswith("apple:"):
        raise ValueError("source_ref must be an Apple event reference")
    title_text = _normalize_title(title)
    category_id_text, category_text = _resolve_category(category_id, conn=conn)
    note_text = _normalize_note(note)
    start_dt, end_dt = _validate_range(start_at, end_at, now=now)
    entry_date = _entry_date_for(start_dt)
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = end_dt.isoformat(timespec="seconds")
    timestamp = get_current_timestamp(now)

    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries "
                "WHERE source = 'apple' AND source_ref = ?",
                (source_ref,),
            ).fetchone()
            if row is not None and row["status"] != "deleted":
                raise PlannerTimeEntryConflict(
                    "This Apple event was already confirmed as a record"
                )
            overlaps = _find_overlaps(
                active_conn,
                start_at=start_iso,
                end_at=end_iso,
                exclude_entry_id=row["entry_id"] if row is not None else None,
            )
            if row is None:
                entry_id = generate_entry_id()
                active_conn.execute(
                    """
                    INSERT INTO planner_time_entries (
                        entry_id, entry_date, start_at, end_at, title,
                        category_id, category, note, source, source_ref, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'apple', ?, 'recorded', ?, ?)
                    """,
                    (
                        entry_id,
                        entry_date,
                        start_iso,
                        end_iso,
                        title_text,
                        category_id_text,
                        category_text,
                        note_text,
                        source_ref,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                entry_id = row["entry_id"]
                active_conn.execute(
                    """
                    UPDATE planner_time_entries
                    SET entry_date = ?, start_at = ?, end_at = ?, title = ?,
                        category_id = ?, category = ?, note = ?,
                        status = 'recorded', updated_at = ?
                    WHERE entry_id = ?
                    """,
                    (
                        entry_date,
                        start_iso,
                        end_iso,
                        title_text,
                        category_id_text,
                        category_text,
                        note_text,
                        timestamp,
                        entry_id,
                    ),
                )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    confirmed = get_entry(entry_id, conn=conn)
    if confirmed is None:
        raise RuntimeError("Confirmed Apple entry vanished")
    return confirmed, overlaps


def find_entry_by_source_ref(
    source: str,
    source_ref: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> Optional[dict]:
    with auto_connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM planner_time_entries "
            "WHERE source = ? AND source_ref = ? AND status != 'deleted'",
            (source, source_ref),
        ).fetchone()
        return dict(row) if row is not None else None


def update_entry(
    entry_id: str,
    updates: dict[str, Any],
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict, list[dict]]:
    unknown = set(updates) - ALLOWED_UPDATE_FIELDS
    if unknown:
        raise ValueError(f"Unsupported update fields: {sorted(unknown)}")

    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Time entry not found: {entry_id}")
            current = dict(row)
            if current["status"] != "recorded":
                raise PlannerTimeEntryConflict(
                    "Skipped entries must be restored before editing"
                )

            title = (
                _normalize_title(updates["title"])
                if "title" in updates
                else current["title"]
            )
            category_id_value, category = (
                _resolve_category(updates["category_id"], conn=active_conn)
                if "category_id" in updates
                else (current.get("category_id"), current["category"])
            )
            note = (
                _normalize_note(updates["note"])
                if "note" in updates
                else current["note"]
            )
            start_at = updates.get("start_at", current["start_at"])
            end_at = updates.get("end_at", current["end_at"])
            start_dt, end_dt = _validate_range(start_at, end_at, now=now)
            entry_date = _entry_date_for(start_dt)
            if (
                current["source"] not in {"manual", "apple"}
                and entry_date != current["entry_date"]
            ):
                raise PlannerTimeEntryConflict(
                    "Recurring/activity/plan entries must stay on their original date"
                )
            start_iso = start_dt.isoformat(timespec="seconds")
            end_iso = end_dt.isoformat(timespec="seconds")
            timestamp = get_current_timestamp(now)

            overlaps = _find_overlaps(
                active_conn,
                start_at=start_iso,
                end_at=end_iso,
                exclude_entry_id=entry_id,
            )
            active_conn.execute(
                """
                UPDATE planner_time_entries
                SET entry_date = ?, start_at = ?, end_at = ?, title = ?,
                    category_id = ?, category = ?, note = ?, updated_at = ?
                WHERE entry_id = ?
                """,
                (
                    entry_date,
                    start_iso,
                    end_iso,
                    title,
                    category_id_value,
                    category,
                    note,
                    timestamp,
                    entry_id,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    updated = get_entry(entry_id, conn=conn)
    if updated is None:
        raise RuntimeError("Updated planner time entry vanished")
    return updated, overlaps


def delete_manual_entry(
    entry_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    """Hide a manual or Apple-confirmed entry with a deleted tombstone.

    The row is kept so the client-side undo can restore the exact record. The
    tombstone is excluded from the timeline, totals, and summaries.
    """
    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Time entry not found: {entry_id}")
            current = dict(row)
            if current["status"] == "deleted":
                raise LookupError(f"Time entry not found: {entry_id}")
            if current["source"] not in {"manual", "apple"}:
                raise PlannerTimeEntryConflict(
                    "Only manual/Apple entries can be deleted; use skip for recurring/activity entries"
                )
            active_conn.execute(
                "UPDATE planner_time_entries SET status = 'deleted', updated_at = ? "
                "WHERE entry_id = ?",
                (get_current_timestamp(now), entry_id),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    deleted = get_entry(entry_id, conn=conn)
    if deleted is None:
        raise RuntimeError("Deleted planner time entry vanished")
    return deleted


def skip_entry(
    entry_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Time entry not found: {entry_id}")
            current = dict(row)
            if current["source"] not in {"recurring", "activity"}:
                raise PlannerTimeEntryConflict(
                    "Only recurring/activity entries can be skipped"
                )
            if current["status"] == "skipped":
                active_conn.commit()
                return current
            active_conn.execute(
                "UPDATE planner_time_entries SET status = 'skipped', updated_at = ? "
                "WHERE entry_id = ?",
                (get_current_timestamp(now), entry_id),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    updated = get_entry(entry_id, conn=conn)
    if updated is None:
        raise RuntimeError("Skipped planner time entry vanished")
    return updated


def _upsert_skipped_entry(
    *,
    source: str,
    source_ref: str,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    if source not in {"recurring", "activity"}:
        raise ValueError(f"Hidden entries are not supported for {source}")
    if not source_ref or not source_ref.strip():
        raise ValueError("source_ref is required")
    title_text = _normalize_title(title)
    category_id_text, category_text = _resolve_category(category_id, conn=conn)
    start_dt = normalize_datetime(start_at)
    raw_end_dt = normalize_datetime(end_at)
    clipped_end = _clip_to_day_end(start_dt, raw_end_dt)
    if clipped_end is None:
        raise ValueError("end_at must be after start_at")
    start_dt, end_dt = _validate_range(
        start_dt.isoformat(),
        clipped_end.isoformat(),
        now=now,
        enforce_not_future=False,
        allow_cross_midnight=False,
    )
    entry_date = _entry_date_for(start_dt)
    start_iso = start_dt.isoformat(timespec="seconds")
    end_iso = end_dt.isoformat(timespec="seconds")
    timestamp = get_current_timestamp(now)

    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries "
                "WHERE source = ? AND source_ref = ?",
                (source, source_ref),
            ).fetchone()
            if row is None:
                entry_id = generate_entry_id()
                active_conn.execute(
                    """
                    INSERT INTO planner_time_entries (
                        entry_id, entry_date, start_at, end_at, title,
                        category_id, category, note, source, source_ref, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 'skipped', ?, ?)
                    """,
                    (
                        entry_id,
                        entry_date,
                        start_iso,
                        end_iso,
                        title_text,
                        category_id_text,
                        category_text,
                        source,
                        source_ref,
                        timestamp,
                        timestamp,
                    ),
                )
                active_conn.commit()
            else:
                active_conn.execute(
                    """
                    UPDATE planner_time_entries
                    SET entry_date = ?, start_at = ?, end_at = ?, title = ?,
                        category_id = ?, category = ?, status = 'skipped',
                        updated_at = ?
                    WHERE entry_id = ?
                    """,
                    (
                        entry_date,
                        start_iso,
                        end_iso,
                        title_text,
                        category_id_text,
                        category_text,
                        timestamp,
                        row["entry_id"],
                    ),
                )
                active_conn.commit()
                entry_id = row["entry_id"]
        except Exception:
            active_conn.rollback()
            raise

    result = get_entry(entry_id, conn=conn)
    if result is None:
        raise RuntimeError("Skipped planner time entry vanished")
    return result


def upsert_skipped_recurring(
    *,
    source_ref: str,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    return _upsert_skipped_entry(
        source="recurring",
        source_ref=source_ref,
        title=title,
        start_at=start_at,
        end_at=end_at,
        category_id=category_id,
        now=now,
        conn=conn,
    )


def upsert_skipped_activity(
    *,
    candidate_id: str,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    return _upsert_skipped_entry(
        source="activity",
        source_ref=candidate_id,
        title=title,
        start_at=start_at,
        end_at=end_at,
        category_id=category_id,
        now=now,
        conn=conn,
    )


def restore_entry(
    entry_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[Optional[dict], bool]:
    """Restore a skipped or deleted entry.

    Returns ``(entry, deleted)``. A future recurring occurrence or an activity
    dismissal is deleted so it returns to its derived state; a past recurring
    occurrence becomes recorded again. Deleted manual/Apple tombstones are
    revived in place.
    """
    now_dt = normalize_now(now)
    with auto_connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Time entry not found: {entry_id}")
            current = dict(row)
            if current["status"] == "deleted":
                if current["source"] not in {"manual", "apple"}:
                    raise PlannerTimeEntryConflict(
                        "Only deleted manual/Apple entries can be restored"
                    )
                active_conn.execute(
                    "UPDATE planner_time_entries SET status = 'recorded', updated_at = ? "
                    "WHERE entry_id = ?",
                    (get_current_timestamp(now), entry_id),
                )
                active_conn.commit()
                restored = get_entry(entry_id, conn=conn)
                if restored is None:
                    raise RuntimeError("Restored planner time entry vanished")
                return restored, False

            if current["status"] != "skipped":
                raise PlannerTimeEntryConflict("Only skipped entries can be restored")

            source = current["source"]
            end_dt = normalize_datetime(current["end_at"])
            delete_row = source == "activity" or (
                source == "recurring" and end_dt > now_dt
            )
            if delete_row:
                active_conn.execute(
                    "DELETE FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
                )
                active_conn.commit()
                return None, True

            active_conn.execute(
                "UPDATE planner_time_entries SET status = 'recorded', updated_at = ? "
                "WHERE entry_id = ?",
                (get_current_timestamp(now), entry_id),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    restored = get_entry(entry_id, conn=conn)
    if restored is None:
        raise RuntimeError("Restored planner time entry vanished")
    return restored, False


def compute_daily_totals(
    entries: Iterable[dict],
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> list[dict]:
    """Return per-day recorded minutes and overlap minutes.

    ``recorded_minutes`` is the union of recorded intervals clipped to each
    JST day. An entry that crosses midnight contributes its tail to the next
    day. ``start_date``/``end_date`` optionally restrict the returned days to
    a query range.
    """
    by_date: dict[str, list[tuple[datetime, datetime]]] = {}
    for entry in entries:
        if entry.get("status") != "recorded":
            continue
        start = normalize_datetime(entry["start_at"])
        end = normalize_datetime(entry["end_at"])
        if end <= start:
            continue
        cursor = start.date()
        last_date = (end - timedelta(microseconds=1)).date()
        while cursor <= last_date:
            day_start = datetime.combine(cursor, time.min, tzinfo=JST)
            day_end = day_start + timedelta(days=1)
            segment_start = max(start, day_start)
            segment_end = min(end, day_end)
            if segment_end > segment_start:
                by_date.setdefault(cursor.isoformat(), []).append(
                    (segment_start, segment_end)
                )
            cursor += timedelta(days=1)

    results: list[dict] = []
    for entry_date in sorted(by_date):
        if start_date is not None and entry_date < start_date.isoformat():
            continue
        if end_date is not None and entry_date > end_date.isoformat():
            continue
        intervals = sorted(by_date[entry_date], key=lambda item: item[0])
        merged: list[list[datetime]] = []
        total_seconds = 0.0
        for start, end in intervals:
            total_seconds += (end - start).total_seconds()
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                if end > merged[-1][1]:
                    merged[-1][1] = end
        union_seconds = sum((end - start).total_seconds() for start, end in merged)
        results.append(
            {
                "date": entry_date,
                "recorded_minutes": int(round(union_seconds / 60)),
                "overlap_minutes": int(round((total_seconds - union_seconds) / 60)),
            }
        )
    return results


def _read_cursor(conn: sqlite3.Connection) -> Optional[date]:
    row = conn.execute(
        "SELECT last_processed_date FROM planner_record_state WHERE id = 1"
    ).fetchone()
    if row is None:
        return None
    try:
        return date.fromisoformat(row["last_processed_date"])
    except (TypeError, ValueError):
        logger.warning(
            "Invalid planner materializer cursor: %r", row["last_processed_date"]
        )
        return None


def _write_cursor(
    conn: sqlite3.Connection, cursor_date: date, now: Optional[datetime]
) -> None:
    timestamp = get_current_timestamp(now)
    conn.execute(
        """
        INSERT INTO planner_record_state (id, last_processed_date, updated_at)
        VALUES (1, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            last_processed_date = excluded.last_processed_date,
            updated_at = excluded.updated_at
        """,
        (cursor_date.isoformat(), timestamp),
    )


def _clip_to_day_end(start_dt: datetime, end_dt: datetime) -> Optional[datetime]:
    day_end = datetime.combine(
        start_dt.date() + timedelta(days=1), time.min, tzinfo=JST
    )
    clipped = min(end_dt, day_end)
    if clipped <= start_dt:
        return None
    return clipped


def materialize_recurring(
    now: Optional[datetime] = None,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    """Materialize ended recurring occurrences into recorded time entries.

    The job runner calls this every cycle. A cursor in
    ``planner_record_state`` makes the operation idempotent and allows
    catch-up after downtime. The cursor is advanced one day at a time only
    after that day's inserts succeed.
    """
    now_dt = normalize_now(now)
    today = now_dt.date()
    timestamp = get_current_timestamp(now_dt)

    created = 0
    processed_from: Optional[date] = None
    processed_to: Optional[date] = None

    with auto_connection(conn) as active_conn:
        cursor = _read_cursor(active_conn)
        if cursor is None:
            start_date = today - timedelta(days=INITIAL_LOOKBACK_DAYS - 1)
        else:
            # Re-process yesterday so an occurrence ending after midnight is
            # picked up even though the cursor already advanced past its start.
            start_date = cursor - timedelta(days=1)
        if start_date < today - timedelta(days=MAX_LOOKBACK_DAYS):
            start_date = today - timedelta(days=MAX_LOOKBACK_DAYS)
        if cursor is not None and cursor > today:
            start_date = today - timedelta(days=1)

        current = start_date
        while current <= today:
            try:
                active_conn.execute("BEGIN IMMEDIATE")
                items = recurring.expand_recurring(current, current)
                for item in items:
                    if not item.get("auto_record"):
                        continue
                    if item.get("category") != recurring.CAT_EVENT:
                        continue
                    if item.get("all_day"):
                        continue
                    title = (item.get("title") or "").strip()
                    if not title:
                        continue
                    start_raw = item.get("start_time")
                    end_raw = item.get("end_time")
                    if not start_raw or not end_raw:
                        continue
                    start_dt = normalize_datetime(start_raw)
                    end_dt = normalize_datetime(end_raw)
                    if end_dt <= start_dt:
                        continue
                    if end_dt > now_dt:
                        continue
                    clipped_end = _clip_to_day_end(start_dt, end_dt)
                    if clipped_end is None:
                        continue
                    source_ref = item.get("source_ref")
                    if not source_ref:
                        continue
                    cursor_row = active_conn.execute(
                        """
                        INSERT OR IGNORE INTO planner_time_entries (
                            entry_id, entry_date, start_at, end_at, title,
                            category_id, category, note, source, source_ref,
                            status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 'recurring', ?, 'recorded', ?, ?)
                        """,
                        (
                            generate_entry_id(),
                            current.isoformat(),
                            start_dt.isoformat(timespec="seconds"),
                            clipped_end.isoformat(timespec="seconds"),
                            title,
                            source_ref,
                            timestamp,
                            timestamp,
                        ),
                    )
                    created += cursor_row.rowcount if cursor_row.rowcount > 0 else 0
                _write_cursor(active_conn, current, now_dt)
                active_conn.commit()
            except Exception:
                active_conn.rollback()
                logger.exception(
                    "Failed to materialize planner recurring records for %s",
                    current.isoformat(),
                )
                return {
                    "created": created,
                    "processed_from": processed_from.isoformat()
                    if processed_from
                    else None,
                    "processed_to": processed_to.isoformat()
                    if processed_to
                    else None,
                    "error": f"failed on {current.isoformat()}",
                }
            processed_from = processed_from or current
            processed_to = current
            current += timedelta(days=1)

    return {
        "created": created,
        "processed_from": processed_from.isoformat() if processed_from else None,
        "processed_to": processed_to.isoformat() if processed_to else None,
        "error": None,
    }
