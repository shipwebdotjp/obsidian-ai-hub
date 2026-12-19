"""User-managed categories shared by planner records and activity logs.

Categories have two identifiers:

* ``category_id`` is the short, immutable reference used by API payloads and
  by the activity classifier (``c01``, ``c02``, ...). It is never reused.
* ``stable_key`` is internal-only and never changes on rename. Activity
  candidate IDs hash this key so renaming a category does not resurrect a
  dismissed candidate.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner.category_defaults import (
    CATEGORY_COLOR_PALETTE,
    DEFAULT_CATEGORIES,
)

JST = timezone(timedelta(hours=9))
CATEGORY_ID_RE = re.compile(r"^c(\d{2,})$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
NAME_MAX_LENGTH = 30
DESCRIPTION_MAX_LENGTH = 500
ALLOWED_UPDATE_FIELDS = frozenset(
    {
        "name",
        "color",
        "description",
        "activity_enabled",
        "archived",
    }
)


class CategoryConflict(RuntimeError):
    """Raised when a category operation conflicts with existing state."""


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


def _now(now: Optional[datetime] = None) -> datetime:
    value = now or datetime.now(JST)
    if value.tzinfo is None:
        value = value.replace(tzinfo=JST)
    return value.astimezone(JST)


def _timestamp(now: Optional[datetime] = None) -> str:
    return _now(now).isoformat(timespec="seconds")


def normalize_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Category name must be a string")
    text = value.strip()
    if not text:
        raise ValueError("Category name is required")
    if len(text) > NAME_MAX_LENGTH:
        raise ValueError(
            f"Category name must be at most {NAME_MAX_LENGTH} characters"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("Category name must not contain control characters")
    return text


def normalize_color(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Category color must be a string")
    text = value.strip()
    if not COLOR_RE.match(text):
        raise ValueError("Category color must be #RRGGBB")
    return text.lower()


def normalize_description(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Category description must be a string")
    text = value.strip()
    if not text:
        return None
    if len(text) > DESCRIPTION_MAX_LENGTH:
        raise ValueError(
            "Category description must be at most "
            f"{DESCRIPTION_MAX_LENGTH} characters"
        )
    return text


def _deserialize(row: sqlite3.Row | dict) -> dict:
    record = dict(row)
    for key in ("activity_enabled", "is_fallback", "archived"):
        record[key] = bool(record.get(key))
    return record


def _table_has_column(
    conn: sqlite3.Connection, table: str, column: str
) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(row[1] == column for row in rows)


def list_categories(
    *,
    include_archived: bool = True,
    activity_enabled_only: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if not include_archived:
        clauses.append("archived = 0")
    if activity_enabled_only:
        clauses.append("activity_enabled = 1")
    sql = "SELECT * FROM categories"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sort_order ASC, created_at ASC"
    with _connection(conn) as active_conn:
        rows = active_conn.execute(sql, params).fetchall()
        return [_deserialize(row) for row in rows]


def list_activity_categories(
    *, conn: Optional[sqlite3.Connection] = None
) -> list[dict]:
    return list_categories(
        include_archived=False, activity_enabled_only=True, conn=conn
    )


def list_selectable_categories(
    *, conn: Optional[sqlite3.Connection] = None
) -> list[dict]:
    """Return the compact catalog of categories a new record may use.

    Archived categories are excluded because the planner UI does not offer
    them for new records. The compact shape keeps an LLM-facing catalog small.
    """
    return [
        {
            "category_id": item["category_id"],
            "name": item["name"],
            "is_fallback": item["is_fallback"],
        }
        for item in list_categories(include_archived=False, conn=conn)
    ]


def get_category(
    category_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM categories WHERE category_id = ?", (category_id,)
        ).fetchone()
        return _deserialize(row) if row is not None else None


def get_category_by_name(
    name: str, *, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM categories WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        return _deserialize(row) if row is not None else None


def find_by_stable_key_or_name(
    value: str, *, conn: Optional[sqlite3.Connection] = None
) -> Optional[dict]:
    text = (value or "").strip()
    if not text:
        return None
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM categories "
            "WHERE stable_key = ? OR name = ? COLLATE NOCASE "
            "ORDER BY CASE WHEN stable_key = ? THEN 0 ELSE 1 END LIMIT 1",
            (text, text, text),
        ).fetchone()
        return _deserialize(row) if row is not None else None


def get_fallback(*, conn: Optional[sqlite3.Connection] = None) -> Optional[dict]:
    with _connection(conn) as active_conn:
        row = active_conn.execute(
            "SELECT * FROM categories WHERE is_fallback = 1 LIMIT 1"
        ).fetchone()
        return _deserialize(row) if row is not None else None


def resolve_activity_category(
    value: str, *, conn: Optional[sqlite3.Connection] = None
) -> tuple[Optional[str], str]:
    """Return ``(category_id, current_name)`` for an activity-log value.

    ``value`` may be a legacy category name or a current category ID. Unknown
    values fall back to the configured fallback category; if the table is
    unexpectedly empty the original name is kept with a NULL ID.
    """
    text = (value or "").strip()
    found = None
    if text:
        found = get_category(text, conn=conn)
        if found is None:
            found = find_by_stable_key_or_name(text, conn=conn)
    if found is None:
        found = get_fallback(conn=conn)
    if found is None:
        return None, text or "その他"
    return found["category_id"], found["name"]


def _next_category_id(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT category_id FROM categories").fetchall()
    max_number = 0
    for row in rows:
        match = CATEGORY_ID_RE.match(row["category_id"] or "")
        if match:
            max_number = max(max_number, int(match.group(1)))
    return f"c{max_number + 1:02d}"


# Kept for internal callers that need a deterministic order; public updates
# use reorder_categories so the whole active list changes atomically.
def _next_sort_order(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 10 AS next_order FROM categories"
    ).fetchone()
    return int(row["next_order"])


def _default_color(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT COUNT(*) AS count FROM categories").fetchone()
    return CATEGORY_COLOR_PALETTE[int(row["count"]) % len(CATEGORY_COLOR_PALETTE)]


def _insert_category_row(
    conn: sqlite3.Connection,
    *,
    category_id: str,
    stable_key: str,
    name: str,
    color: str,
    sort_order: int,
    activity_enabled: bool,
    is_fallback: bool,
    archived: bool,
    timestamp: str,
    description: Optional[str] = None,
    insert_or_ignore: bool = True,
) -> None:
    has_description = _table_has_column(conn, "categories", "description")
    columns = [
        "category_id",
        "stable_key",
        "name",
        "color",
        "sort_order",
        "activity_enabled",
        "is_fallback",
        "archived",
        "created_at",
        "updated_at",
    ]
    values: list[Any] = [
        category_id,
        stable_key,
        name,
        color,
        sort_order,
        1 if activity_enabled else 0,
        1 if is_fallback else 0,
        1 if archived else 0,
        timestamp,
        timestamp,
    ]
    if has_description:
        columns.insert(4, "description")
        values.insert(4, description)
    placeholders = ", ".join("?" for _ in columns)
    verb = "INSERT OR IGNORE" if insert_or_ignore else "INSERT"
    conn.execute(
        f"{verb} INTO categories ({', '.join(columns)}) "
        f"VALUES ({placeholders})",
        values,
    )


def seed_defaults(
    conn: sqlite3.Connection, *, now: Optional[datetime] = None
) -> None:
    timestamp = _timestamp(now)
    for item in DEFAULT_CATEGORIES:
        _insert_category_row(
            conn,
            category_id=item["category_id"],
            stable_key=item["stable_key"],
            name=item["name"],
            color=item["color"],
            sort_order=item["sort_order"],
            activity_enabled=bool(item["activity_enabled"]),
            is_fallback=bool(item["is_fallback"]),
            archived=False,
            timestamp=timestamp,
        )


def create_category(
    *,
    name: str,
    color: Optional[str] = None,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    name_text = normalize_name(name)
    timestamp = _timestamp(now)

    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            duplicate = active_conn.execute(
                "SELECT category_id FROM categories WHERE name = ? COLLATE NOCASE",
                (name_text,),
            ).fetchone()
            if duplicate is not None:
                raise CategoryConflict(f"Category already exists: {name_text}")
            category_id = _next_category_id(active_conn)
            color_text = (
                normalize_color(color) if color is not None else _default_color(active_conn)
            )
            _insert_category_row(
                active_conn,
                category_id=category_id,
                stable_key=category_id,
                name=name_text,
                color=color_text,
                sort_order=_next_sort_order(active_conn),
                activity_enabled=False,
                is_fallback=False,
                archived=False,
                timestamp=timestamp,
                insert_or_ignore=False,
            )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    created = get_category(category_id, conn=conn)
    if created is None:
        raise RuntimeError("Created category vanished")
    return created


def _cascade_category_name(
    conn: sqlite3.Connection, category_id: str, name: str
) -> None:
    for table in (
        "planner_time_entries",
        "planner_time_plans",
        "planner_time_templates",
    ):
        conn.execute(
            f"UPDATE {table} SET category = ? WHERE category_id = ?",
            (name, category_id),
        )
    if _table_has_column(conn, "activity_segments", "category_id"):
        conn.execute(
            "UPDATE activity_segments SET category = ? WHERE category_id = ?",
            (name, category_id),
        )


def update_category(
    category_id: str,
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
                "SELECT * FROM categories WHERE category_id = ?", (category_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Category not found: {category_id}")
            current = _deserialize(row)

            name = (
                normalize_name(updates["name"])
                if "name" in updates
                else current["name"]
            )
            color = (
                normalize_color(updates["color"])
                if "color" in updates
                else current["color"]
            )
            description = (
                normalize_description(updates["description"])
                if "description" in updates
                else current.get("description")
            )
            archived = (
                bool(updates["archived"])
                if "archived" in updates
                else current["archived"]
            )
            sort_order = (
                _next_sort_order(active_conn)
                if current["archived"] and not archived
                else current["sort_order"]
            )
            activity_enabled = (
                bool(updates["activity_enabled"])
                if "activity_enabled" in updates
                else current["activity_enabled"]
            )

            if name != current["name"]:
                duplicate = active_conn.execute(
                    "SELECT category_id FROM categories "
                    "WHERE name = ? COLLATE NOCASE AND category_id != ?",
                    (name, category_id),
                ).fetchone()
                if duplicate is not None:
                    raise CategoryConflict(f"Category already exists: {name}")
            if current["is_fallback"] and archived:
                raise CategoryConflict(
                    "The fallback category cannot be archived"
                )
            if current["is_fallback"] and not activity_enabled:
                raise CategoryConflict(
                    "The fallback category must stay enabled for activity logging"
                )

            has_description = _table_has_column(
                active_conn, "categories", "description"
            )
            if "description" in updates and not has_description:
                raise ValueError(
                    "Category descriptions require migration v89"
                )
            if has_description:
                active_conn.execute(
                    """
                    UPDATE categories
                    SET name = ?, color = ?, description = ?, sort_order = ?,
                        activity_enabled = ?, archived = ?, updated_at = ?
                    WHERE category_id = ?
                    """,
                    (
                        name,
                        color,
                        description,
                        sort_order,
                        1 if activity_enabled else 0,
                        1 if archived else 0,
                        _timestamp(now),
                        category_id,
                    ),
                )
            else:
                active_conn.execute(
                    """
                    UPDATE categories
                    SET name = ?, color = ?, sort_order = ?,
                        activity_enabled = ?, archived = ?, updated_at = ?
                    WHERE category_id = ?
                    """,
                    (
                        name,
                        color,
                        sort_order,
                        1 if activity_enabled else 0,
                        1 if archived else 0,
                        _timestamp(now),
                        category_id,
                    ),
                )
            if name != current["name"]:
                _cascade_category_name(active_conn, category_id, name)
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    updated = get_category(category_id, conn=conn)
    if updated is None:
        raise RuntimeError("Updated category vanished")
    return updated


def archive_category(
    category_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    return update_category(category_id, {"archived": True}, now=now, conn=conn)


def reorder_categories(
    category_ids: list[str],
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict]:
    if not category_ids:
        raise ValueError("category_ids is required")
    if any(not isinstance(value, str) or not value.strip() for value in category_ids):
        raise ValueError("category_ids must contain category IDs")
    if len(set(category_ids)) != len(category_ids):
        raise ValueError("category_ids must not contain duplicates")

    with _connection(conn) as active_conn:
        active_conn.execute("BEGIN IMMEDIATE")
        try:
            placeholders = ",".join("?" for _ in category_ids)
            rows = active_conn.execute(
                f"SELECT category_id FROM categories WHERE category_id IN ({placeholders})",
                category_ids,
            ).fetchall()
            existing = {row["category_id"] for row in rows}
            missing = [value for value in category_ids if value not in existing]
            if missing:
                raise LookupError(f"Category not found: {missing[0]}")
            active_ids = {
                row["category_id"]
                for row in active_conn.execute(
                    "SELECT category_id FROM categories WHERE archived = 0"
                ).fetchall()
            }
            if set(category_ids) != active_ids:
                raise ValueError(
                    "category_ids must include every active category"
                )
            timestamp = _timestamp(now)
            for order, category_id in enumerate(category_ids, start=1):
                active_conn.execute(
                    "UPDATE categories SET sort_order = ?, updated_at = ? "
                    "WHERE category_id = ?",
                    (order * 10, timestamp, category_id),
                )
            active_conn.commit()
        except Exception:
            active_conn.rollback()
            raise

    return list_categories(include_archived=True, conn=conn)


def restore_category(
    category_id: str,
    *,
    now: Optional[datetime] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    return update_category(category_id, {"archived": False}, now=now, conn=conn)


def _resolve_or_create_archived(
    conn: sqlite3.Connection,
    name: str,
    *,
    activity_enabled: bool,
    timestamp: str,
) -> dict:
    found = find_by_stable_key_or_name(name, conn=conn)
    if found is not None:
        if activity_enabled and not found["activity_enabled"]:
            conn.execute(
                "UPDATE categories SET activity_enabled = 1, updated_at = ? "
                "WHERE category_id = ?",
                (timestamp, found["category_id"]),
            )
            found = get_category(found["category_id"], conn=conn)
        return found
    category_id = _next_category_id(conn)
    _insert_category_row(
        conn,
        category_id=category_id,
        stable_key=name,
        name=name,
        color=_default_color(conn),
        sort_order=_next_sort_order(conn),
        activity_enabled=activity_enabled,
        is_fallback=False,
        archived=True,
        timestamp=timestamp,
    )
    created = get_category(category_id, conn=conn)
    if created is None:
        raise RuntimeError("Created legacy category vanished")
    return created


def backfill_planner_category_ids(
    conn: sqlite3.Connection, *, now: Optional[datetime] = None
) -> None:
    """Backfill planner tables from their legacy category names."""
    timestamp = _timestamp(now)
    for table in (
        "planner_time_entries",
        "planner_time_plans",
        "planner_time_templates",
    ):
        if not _table_has_column(conn, table, "category_id"):
            continue
        rows = conn.execute(
            f"SELECT DISTINCT category FROM {table} "
            "WHERE category IS NOT NULL AND TRIM(category) != ''"
        ).fetchall()
        for row in rows:
            name = str(row["category"]).strip()
            category = _resolve_or_create_archived(
                conn,
                name,
                activity_enabled=False,
                timestamp=timestamp,
            )
            conn.execute(
                f"UPDATE {table} SET category_id = ? "
                "WHERE category_id IS NULL AND category = ?",
                (category["category_id"], row["category"]),
            )


def backfill_activity_category_ids(
    conn: sqlite3.Connection,
    *,
    now: Optional[datetime] = None,
    tables: tuple[str, ...] = ("activity_logs", "activity_segments"),
) -> None:
    """Backfill activity category ids from legacy category names.

    ``tables`` scopes which activity tables are touched: the v89 migration
    uses the default (legacy ``activity_logs``; ``activity_segments`` does
    not exist yet and is skipped), while v103 passes only
    ``activity_segments`` so the legacy table stays untouched.
    """
    timestamp = _timestamp(now)
    if not _table_has_column(conn, "categories", "category_id"):
        return
    for table in tables:
        if not _table_has_column(conn, table, "category_id"):
            continue
        rows = conn.execute(
            f"SELECT DISTINCT category FROM {table} "
            "WHERE category IS NOT NULL AND TRIM(category) != ''"
        ).fetchall()
        for row in rows:
            name = str(row["category"]).strip()
            category = _resolve_or_create_archived(
                conn,
                name,
                activity_enabled=True,
                timestamp=timestamp,
            )
            conn.execute(
                f"UPDATE {table} SET category_id = ?, category = ? "
                "WHERE category_id IS NULL AND category = ?",
                (category["category_id"], category["name"], row["category"]),
            )
        # A category may have been renamed after planner C2; make the cached
        # names in already-linked rows follow the current category name.
        conn.execute(
            f"""
            UPDATE {table}
            SET category = (
                SELECT categories.name FROM categories
                WHERE categories.category_id = {table}.category_id
            )
            WHERE category_id IS NOT NULL
              AND EXISTS (
                SELECT 1 FROM categories
                WHERE categories.category_id = {table}.category_id
              )
            """
        )
