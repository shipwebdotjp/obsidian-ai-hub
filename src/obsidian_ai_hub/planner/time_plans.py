"""Planner future plans: local intentions, separate from confirmed records.

A plan is not a record. It stays ``planned`` after its time passes until the
user either confirms it into a record, marks it skipped, or it expires seven
days after its end. Confirmation creates exactly one linked record.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import time_entries
from obsidian_ai_hub.planner.time_entries import PlannerTimeEntryConflict

logger = logging.getLogger(__name__)

ALLOWED_STATUSES = frozenset({"planned", "done", "skipped", "expired"})
ALLOWED_UPDATE_FIELDS = frozenset(
    {"title", "category_id", "note", "start_at", "end_at"}
)
EXPIRY_DAYS = 7


class PlannerPlanConflict(RuntimeError):
    """Raised when a plan state transition is not allowed."""


@contextmanager
def _connection(conn: Optional[sqlite3.Connection] = None):
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        yield conn
    finally:
        if close_conn:
            conn.close()


def generate_plan_id() -> str:
    return f"ptp_{uuid.uuid4().hex}"


def _deserialize(row: sqlite3.Row | dict) -> dict:
    return dict(row)


def get_plan(
    plan_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        return _deserialize(row) if row is not None else None


def list_plans(
    start_date: date,
    end_date: date,
    *,
    statuses: Optional[Iterable[str]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict]:
    params: list[Any] = [start_date.isoformat(), end_date.isoformat()]
    sql = (
        "SELECT * FROM planner_time_plans "
        "WHERE plan_date >= ? AND plan_date <= ?"
    )
    if statuses is not None:
        status_list = list(statuses)
        if not status_list:
            return []
        for status in status_list:
            if status not in ALLOWED_STATUSES:
                raise ValueError(f"Invalid plan status: {status}")
        placeholders = ",".join("?" for _ in status_list)
        sql += f" AND status IN ({placeholders})"
        params.extend(status_list)
    sql += " ORDER BY plan_date ASC, start_at ASC"
    with _connection(conn) as active_conn:
        rows = active_conn.execute(sql, params).fetchall()
        return [_deserialize(row) for row in rows]


def _validate_plan_range(
    start_at: str,
    end_at: str,
    *,
    now: Optional[datetime] = None,
    enforce_not_future: bool = False,
) -> tuple[datetime, datetime, str]:
    start_dt, end_dt = time_entries._validate_range(
        start_at,
        end_at,
        now=now,
        enforce_not_future=enforce_not_future,
        allow_cross_midnight=False,
    )
    return start_dt, end_dt, start_dt.date().isoformat()


def create_plan(
    *,
    title: str,
    start_at: str,
    end_at: str,
    category_id: Optional[str] = None,
    note: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    title_text = time_entries._normalize_title(title)
    category_id_text, category_text = time_entries._resolve_category(
        category_id, conn=conn
    )
    note_text = time_entries._normalize_note(note)
    start_dt, end_dt, plan_date = _validate_plan_range(start_at, end_at, now=now)
    timestamp = time_entries.get_current_timestamp(now)
    plan_id = generate_plan_id()

    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            active_conn.execute(
                """
                INSERT INTO planner_time_plans (
                    plan_id, plan_date, start_at, end_at, title, category_id,
                    category, note, status, record_entry_id, created_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planned', NULL, ?, ?)
                """,
                (
                    plan_id,
                    plan_date,
                    start_dt.isoformat(timespec="seconds"),
                    end_dt.isoformat(timespec="seconds"),
                    title_text,
                    category_id_text,
                    category_text,
                    note_text,
                    timestamp,
                    timestamp,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    created = get_plan(plan_id, conn=conn)
    if created is None:
        raise RuntimeError("Created planner plan vanished")
    return created


def update_plan(
    plan_id: str,
    updates: dict[str, Any],
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    unknown = set(updates) - ALLOWED_UPDATE_FIELDS
    if unknown:
        raise ValueError(f"Unsupported update fields: {sorted(unknown)}")

    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Plan not found: {plan_id}")
            current = _deserialize(row)
            if current["status"] != "planned":
                raise PlannerPlanConflict("Only planned entries can be edited")

            title = (
                time_entries._normalize_title(updates["title"])
                if "title" in updates
                else current["title"]
            )
            category_id_value, category = (
                time_entries._resolve_category(updates["category_id"], conn=active_conn)
                if "category_id" in updates
                else (current.get("category_id"), current["category"])
            )
            note = (
                time_entries._normalize_note(updates["note"])
                if "note" in updates
                else current["note"]
            )
            start_at = updates.get("start_at", current["start_at"])
            end_at = updates.get("end_at", current["end_at"])
            start_dt, end_dt, plan_date = _validate_plan_range(
                start_at, end_at, now=now
            )
            active_conn.execute(
                """
                UPDATE planner_time_plans
                SET plan_date = ?, start_at = ?, end_at = ?, title = ?,
                    category_id = ?, category = ?, note = ?, updated_at = ?
                WHERE plan_id = ?
                """,
                (
                    plan_date,
                    start_dt.isoformat(timespec="seconds"),
                    end_dt.isoformat(timespec="seconds"),
                    title,
                    category_id_value,
                    category,
                    note,
                    time_entries.get_current_timestamp(now),
                    plan_id,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    updated = get_plan(plan_id, conn=conn)
    if updated is None:
        raise RuntimeError("Updated planner plan vanished")
    return updated


def confirm_plan(
    plan_id: str,
    payload: dict,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict, dict, list[dict]]:
    """Create the linked record and mark the plan done, atomically."""
    now_dt = time_entries.normalize_now(now)
    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Plan not found: {plan_id}")
            current = _deserialize(row)
            if current["status"] != "planned":
                raise PlannerPlanConflict("Only planned entries can be confirmed")
            if current["record_entry_id"]:
                raise PlannerPlanConflict("The plan is already linked to a record")
            existing = active_conn.execute(
                "SELECT entry_id FROM planner_time_entries "
                "WHERE source = 'plan' AND source_ref = ?",
                (plan_id,),
            ).fetchone()
            if existing is not None:
                raise PlannerPlanConflict("The plan is already linked to a record")

            title = payload.get("title", current["title"])
            category_id = (
                payload["category_id"]
                if "category_id" in payload
                else current["category_id"]
            )
            note = payload["note"] if "note" in payload else current["note"]
            entry, overlaps = time_entries.insert_recorded_entry(
                title=title,
                start_at=payload.get("start_at", current["start_at"]),
                end_at=payload.get("end_at", current["end_at"]),
                source="plan",
                source_ref=plan_id,
                required_date=current["plan_date"],
                category_id=category_id,
                note=note,
                enforce_not_future=True,
                now=now_dt,
                conn=active_conn,
                in_transaction=True,
            )
            active_conn.execute(
                """
                UPDATE planner_time_plans
                SET status = 'done', record_entry_id = ?, updated_at = ?
                WHERE plan_id = ?
                """,
                (
                    entry["entry_id"],
                    time_entries.get_current_timestamp(now_dt),
                    plan_id,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    plan = get_plan(plan_id, conn=conn)
    if plan is None:
        raise RuntimeError("Confirmed planner plan vanished")
    return plan, entry, overlaps


def skip_plan(
    plan_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Plan not found: {plan_id}")
            if row["status"] != "planned":
                raise PlannerPlanConflict("Only planned entries can be skipped")
            active_conn.execute(
                "UPDATE planner_time_plans SET status = 'skipped', updated_at = ? "
                "WHERE plan_id = ?",
                (time_entries.get_current_timestamp(now), plan_id),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    updated = get_plan(plan_id, conn=conn)
    if updated is None:
        raise RuntimeError("Skipped planner plan vanished")
    return updated


def delete_plan(
    plan_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> dict:
    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Plan not found: {plan_id}")
            current = _deserialize(row)
            if current["record_entry_id"]:
                raise PlannerPlanConflict(
                    "A plan linked to a record cannot be deleted"
                )
            active_conn.execute(
                "DELETE FROM planner_time_plans WHERE plan_id = ?", (plan_id,)
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    return current


def expire_plans(
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    now_dt = time_entries.normalize_now(now)
    cutoff = (now_dt - timedelta(days=EXPIRY_DAYS)).isoformat(timespec="seconds")
    with _connection(conn) as active_conn:
        cursor = active_conn.execute(
            """
            UPDATE planner_time_plans
            SET status = 'expired', updated_at = ?
            WHERE status = 'planned' AND end_at < ?
            """,
            (time_entries.get_current_timestamp(now_dt), cutoff),
        )
        active_conn.commit()
        return cursor.rowcount if cursor.rowcount > 0 else 0


def delete_plan_record(
    entry_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    """Delete a plan-linked record and return its plan to ``planned``."""
    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_entries WHERE entry_id = ?",
                (entry_id,),
            ).fetchone()
            if row is None:
                raise LookupError(f"Time entry not found: {entry_id}")
            current = dict(row)
            if current["source"] != "plan":
                raise PlannerTimeEntryConflict(
                    "Only plan-linked records can be unlinked this way"
                )
            plan_row = active_conn.execute(
                "SELECT * FROM planner_time_plans WHERE record_entry_id = ?",
                (entry_id,),
            ).fetchone()
            active_conn.execute(
                "DELETE FROM planner_time_entries WHERE entry_id = ?", (entry_id,)
            )
            if plan_row is not None:
                active_conn.execute(
                    """
                    UPDATE planner_time_plans
                    SET status = 'planned', record_entry_id = NULL, updated_at = ?
                    WHERE plan_id = ?
                    """,
                    (
                        time_entries.get_current_timestamp(now),
                        plan_row["plan_id"],
                    ),
                )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    return current
