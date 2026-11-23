"""Planner time templates: reusable input presets for manual time records.

Templates are only a starting point. Creating a record copies the template
values; deleting or editing a template never changes existing records.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import time_entries

ALLOWED_COLORS = frozenset(
    {"slate", "blue", "cyan", "emerald", "amber", "violet", "rose"}
)
MIN_DURATION_MINUTES = 5
MAX_DURATION_MINUTES = 24 * 60
MAX_TITLE_LENGTH = 200
ALLOWED_UPDATE_FIELDS = frozenset(
    {
        "title",
        "category_id",
        "default_duration_min",
        "color",
        "sort_order",
        "archived",
    }
)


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


def generate_template_id() -> str:
    return f"ptm_{uuid.uuid4().hex}"


def _normalize_duration(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("default_duration_min must be an integer")
    if value < MIN_DURATION_MINUTES or value > MAX_DURATION_MINUTES:
        raise ValueError(
            f"default_duration_min must be between {MIN_DURATION_MINUTES} and "
            f"{MAX_DURATION_MINUTES}"
        )
    if value % 5 != 0:
        raise ValueError("default_duration_min must be a multiple of 5")
    return value


def _normalize_color(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("color must be a string")
    text = value.strip()
    if not text:
        return None
    if text not in ALLOWED_COLORS:
        raise ValueError(f"Unknown template color: {value}")
    return text


def _normalize_sort_order(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("sort_order must be an integer")
    return value


def _deserialize(row: sqlite3.Row | dict) -> dict:
    record = dict(row)
    record["archived"] = bool(record.get("archived"))
    return record


def list_templates(
    *, include_archived: bool = False, conn: Optional[sqlite3.Connection] = None
) -> list[dict]:
    sql = "SELECT * FROM planner_time_templates"
    if not include_archived:
        sql += " WHERE archived = 0"
    sql += " ORDER BY sort_order ASC, created_at ASC"
    with _connection(conn) as active_conn:
        rows = active_conn.execute(sql).fetchall()
        return [_deserialize(row) for row in rows]


def get_template(
    template_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM planner_time_templates WHERE template_id = ?",
            (template_id,),
        ).fetchone()
        return _deserialize(row) if row is not None else None


def create_template(
    *,
    title: str,
    category_id: Optional[str] = None,
    default_duration_min: int = 30,
    color: Optional[str] = None,
    sort_order: Optional[int] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    title_text = time_entries._normalize_title(title)
    category_id_text, category_text = time_entries._resolve_category(
        category_id, conn=conn
    )
    duration = _normalize_duration(default_duration_min)
    color_text = _normalize_color(color)
    timestamp = time_entries.get_current_timestamp(now)

    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            if sort_order is None:
                row = active_conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order "
                    "FROM planner_time_templates"
                ).fetchone()
                order = int(row["next_order"])
            else:
                order = _normalize_sort_order(sort_order)
            template_id = generate_template_id()
            active_conn.execute(
                """
                INSERT INTO planner_time_templates (
                    template_id, title, category_id, category,
                    default_duration_min, color, sort_order, archived,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    template_id,
                    title_text,
                    category_id_text,
                    category_text,
                    duration,
                    color_text,
                    order,
                    timestamp,
                    timestamp,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    created = get_template(template_id, conn=conn)
    if created is None:
        raise RuntimeError("Created planner template vanished")
    return created


def update_template(
    template_id: str,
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
                "SELECT * FROM planner_time_templates WHERE template_id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                raise LookupError(f"Template not found: {template_id}")
            current = _deserialize(row)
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
            duration = (
                _normalize_duration(updates["default_duration_min"])
                if "default_duration_min" in updates
                else current["default_duration_min"]
            )
            color = (
                _normalize_color(updates["color"])
                if "color" in updates
                else current["color"]
            )
            order = (
                _normalize_sort_order(updates["sort_order"])
                if "sort_order" in updates
                else current["sort_order"]
            )
            if "archived" in updates:
                archived = 1 if bool(updates["archived"]) else 0
            else:
                archived = 1 if current["archived"] else 0
            active_conn.execute(
                """
                UPDATE planner_time_templates
                SET title = ?, category_id = ?, category = ?,
                    default_duration_min = ?, color = ?, sort_order = ?,
                    archived = ?, updated_at = ?
                WHERE template_id = ?
                """,
                (
                    title,
                    category_id_value,
                    category,
                    duration,
                    color,
                    order,
                    archived,
                    time_entries.get_current_timestamp(now),
                    template_id,
                ),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    updated = get_template(template_id, conn=conn)
    if updated is None:
        raise RuntimeError("Updated planner template vanished")
    return updated


def delete_template(
    template_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> dict:
    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            row = active_conn.execute(
                "SELECT * FROM planner_time_templates WHERE template_id = ?",
                (template_id,),
            ).fetchone()
            if row is None:
                raise LookupError(f"Template not found: {template_id}")
            current = _deserialize(row)
            active_conn.execute(
                "DELETE FROM planner_time_templates WHERE template_id = ?",
                (template_id,),
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise
    return current
