"""Read-only LINE search helpers used by the agent tools and the CLI."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection

MAX_LIMIT = 20
MAX_CONTEXT = 15
SNIPPET_LENGTH = 300


def _connection(conn: Optional[sqlite3.Connection]) -> tuple[sqlite3.Connection, bool]:
    if conn is not None:
        return conn, False
    return get_db_connection(), True


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _snippet(body: Optional[str]) -> str:
    text = re.sub(r"\s+", " ", body or "").strip()
    if len(text) <= SNIPPET_LENGTH:
        return text
    return text[:SNIPPET_LENGTH] + "…"


def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "message_ref": row["message_key"],
        "room_key": row["room_key"],
        "room": row["room_display_name"],
        "sent_at": row["sent_at"],
        "speaker": row["sender_name"],
        "side": row["side"],
        "kind": row["message_kind"],
        "text": _snippet(row["body"]),
        "deleted": row["deleted_at"] is not None,
    }


def search_messages(
    *,
    query: Optional[str] = None,
    person_id: Optional[str] = None,
    room: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = 10,
    include_deleted: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Search the ingested LINE copy.

    ``person_id`` restricts to the rooms where that person has a confirmed
    identity. ``room`` accepts a room key or a display-name fragment. At least
    one selector is required so a tool call cannot dump the whole store.
    """
    if not any([query, person_id, room]):
        raise ValueError("query / person_id / room のいずれかが必要です")
    if not 1 <= int(limit) <= MAX_LIMIT:
        raise ValueError(f"limit は 1〜{MAX_LIMIT} で指定してください")

    conn, close_conn = _connection(conn)
    try:
        sql = """
            SELECT m.message_key, m.room_key, m.side, m.sender_name, m.body,
                   m.message_kind, m.sent_at, m.deleted_at,
                   r.display_name AS room_display_name
            FROM line_messages m
            JOIN line_rooms r ON r.room_key = m.room_key
            WHERE 1 = 1
        """
        params: list[Any] = []

        if not include_deleted:
            sql += " AND m.deleted_at IS NULL"

        room_keys: Optional[set[str]] = None
        if person_id:
            rows = conn.execute(
                """
                SELECT room_key FROM line_person_identities
                WHERE person_id = ? AND status = 'confirmed'
                """,
                (person_id,),
            ).fetchall()
            room_keys = {r["room_key"] for r in rows}
            if not room_keys:
                return {"messages": [], "count": 0, "truncated": False}
            placeholders = ", ".join("?" for _ in room_keys)
            sql += f" AND m.room_key IN ({placeholders})"
            params.extend(sorted(room_keys))

        if room:
            sql += " AND (m.room_key = ? OR r.display_name LIKE ? ESCAPE '\\')"
            params.extend([room, f"%{_escape_like(room)}%"])

        if query:
            sql += " AND m.body LIKE ? ESCAPE '\\'"
            params.append(f"%{_escape_like(query)}%")

        if since:
            sql += " AND substr(m.sent_at, 1, 10) >= ?"
            params.append(since[:10])
        if until:
            sql += " AND substr(m.sent_at, 1, 10) <= ?"
            params.append(until[:10])

        sql += " ORDER BY m.sent_at DESC, m.order_key DESC LIMIT ?"
        params.append(int(limit) + 1)

        rows = conn.execute(sql, params).fetchall()
        truncated = len(rows) > int(limit)
        messages = [_row_to_message(r) for r in rows[: int(limit)]]
        return {"messages": messages, "count": len(messages), "truncated": truncated}
    finally:
        if close_conn:
            conn.close()


def message_context(
    message_ref: str,
    *,
    before: int = 10,
    after: int = 10,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    if not 0 <= int(before) <= MAX_CONTEXT:
        raise ValueError(f"before は 0〜{MAX_CONTEXT} で指定してください")
    if not 0 <= int(after) <= MAX_CONTEXT:
        raise ValueError(f"after は 0〜{MAX_CONTEXT} で指定してください")

    conn, close_conn = _connection(conn)
    try:
        anchor = conn.execute(
            """
            SELECT m.*, r.display_name AS room_display_name
            FROM line_messages m
            JOIN line_rooms r ON r.room_key = m.room_key
            WHERE m.message_key = ?
              AND m.deleted_at IS NULL
            """,
            (message_ref,),
        ).fetchone()
        if anchor is None:
            raise ValueError("message_ref が見つかりません")
        if not anchor["sent_at"]:
            raise ValueError("message_ref に日時が無いため前後を取得できません")

        earlier = conn.execute(
            """
            SELECT m.*, r.display_name AS room_display_name
            FROM line_messages m
            JOIN line_rooms r ON r.room_key = m.room_key
            WHERE m.room_key = ?
              AND m.deleted_at IS NULL
              AND (m.sent_at < ? OR (m.sent_at = ? AND m.order_key < ?))
            ORDER BY m.sent_at DESC, m.order_key DESC
            LIMIT ?
            """,
            (
                anchor["room_key"],
                anchor["sent_at"],
                anchor["sent_at"],
                anchor["order_key"],
                int(before),
            ),
        ).fetchall()

        later = conn.execute(
            """
            SELECT m.*, r.display_name AS room_display_name
            FROM line_messages m
            JOIN line_rooms r ON r.room_key = m.room_key
            WHERE m.room_key = ?
              AND m.deleted_at IS NULL
              AND (m.sent_at > ? OR (m.sent_at = ? AND m.order_key > ?))
            ORDER BY m.sent_at ASC, m.order_key ASC
            LIMIT ?
            """,
            (
                anchor["room_key"],
                anchor["sent_at"],
                anchor["sent_at"],
                anchor["order_key"],
                int(after),
            ),
        ).fetchall()

        ordered = list(reversed(earlier)) + [anchor] + list(later)
        return {
            "messages": [_row_to_message(r) for r in ordered],
            "anchor": message_ref,
        }
    finally:
        if close_conn:
            conn.close()


def recent_messages(
    *,
    since: str,
    until: Optional[str] = None,
    limit: int = 40,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Return recent non-deleted messages across rooms (oldest first).

    ``since`` and ``until`` are inclusive ``YYYY-MM-DD`` bounds on the message
    sent date. The result is capped at ``limit`` messages (1..100).
    """
    if not isinstance(since, str):
        raise ValueError("since は YYYY-MM-DD で指定してください")
    try:
        since_date = date.fromisoformat(since.strip())
    except ValueError:
        raise ValueError("since は YYYY-MM-DD で指定してください") from None
    until_date = None
    if until is not None:
        if not isinstance(until, str):
            raise ValueError("until は YYYY-MM-DD で指定してください")
        try:
            until_date = date.fromisoformat(until.strip())
        except ValueError:
            raise ValueError("until は YYYY-MM-DD で指定してください") from None
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit は 1〜100 で指定してください")

    conn, close_conn = _connection(conn)
    try:
        sql = """
            SELECT m.message_key, m.room_key, m.side, m.sender_name, m.body,
                   m.message_kind, m.sent_at, m.deleted_at,
                   r.display_name AS room_display_name
            FROM line_messages m
            JOIN line_rooms r ON r.room_key = m.room_key
            WHERE m.deleted_at IS NULL
              AND substr(m.sent_at, 1, 10) >= ?
        """
        params: list[Any] = [since_date.isoformat()]
        if until_date is not None:
            sql += " AND substr(m.sent_at, 1, 10) <= ?"
            params.append(until_date.isoformat())
        sql += " ORDER BY m.sent_at DESC, m.order_key DESC LIMIT ?"
        params.append(int(limit))
        rows = conn.execute(sql, params).fetchall()
        messages = [_row_to_message(r) for r in reversed(rows)]
        return {"messages": messages, "count": len(messages)}
    finally:
        if close_conn:
            conn.close()
