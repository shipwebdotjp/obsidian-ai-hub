"""Map LINE room senders to confirmed AI Hub people.

A LINE display name is not an identity. Nothing is auto-confirmed: suggestions
are exact, normalised name matches and stay ``unresolved`` until a human
confirms them. Candidate extraction only uses confirmed rows.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import uuid
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.summary.store import normalize_entity_name

logger = logging.getLogger(__name__)

ALLOWED_STATUSES = {"unresolved", "confirmed", "ignored"}


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _connection(conn: Optional[sqlite3.Connection]) -> tuple[sqlite3.Connection, bool]:
    if conn is not None:
        return conn, False
    return get_db_connection(), True


def add_identity(
    *,
    person_id: str,
    room_key: str,
    sender_name: str,
    status: str = "unresolved",
    note: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"invalid identity status: {status}")
    if not sender_name.strip():
        raise ValueError("sender_name is required")

    conn, close_conn = _connection(conn)
    try:
        person = conn.execute(
            "SELECT person_id FROM people WHERE person_id = ?", (person_id,)
        ).fetchone()
        if person is None:
            raise ValueError(f"person not found: {person_id}")
        room = conn.execute(
            "SELECT room_key FROM line_rooms WHERE room_key = ?", (room_key,)
        ).fetchone()
        if room is None:
            raise ValueError(f"LINE room not found: {room_key}")

        timestamp = now_iso()
        identity_id = f"lid_{uuid.uuid4().hex[:16]}"
        with conn:
            conn.execute(
                """
                INSERT INTO line_person_identities (
                    identity_id, person_id, room_key, sender_name, status, note,
                    created_at, confirmed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(person_id, room_key, sender_name) DO UPDATE SET
                    status = CASE
                        WHEN line_person_identities.status = 'confirmed' THEN 'confirmed'
                        WHEN line_person_identities.status = 'ignored'
                             AND excluded.status = 'unresolved' THEN 'ignored'
                        ELSE excluded.status
                    END,
                    note = COALESCE(excluded.note, line_person_identities.note),
                    confirmed_at = CASE
                        WHEN excluded.status = 'confirmed' THEN excluded.confirmed_at
                        WHEN line_person_identities.status IN ('confirmed', 'ignored')
                        THEN line_person_identities.confirmed_at
                        ELSE NULL
                    END
                """,
                (
                    identity_id,
                    person_id,
                    room_key,
                    sender_name.strip(),
                    status,
                    note,
                    timestamp,
                    timestamp if status == "confirmed" else None,
                ),
            )
        row = conn.execute(
            """
            SELECT identity_id FROM line_person_identities
            WHERE person_id = ? AND room_key = ? AND sender_name = ?
            """,
            (person_id, room_key, sender_name.strip()),
        ).fetchone()
        return get_identity(row["identity_id"], conn=conn)
    finally:
        if close_conn:
            conn.close()


def get_identity(
    identity_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any]:
    conn, close_conn = _connection(conn)
    try:
        row = conn.execute(
            """
            SELECT i.*, p.display_name AS person_display_name,
                   r.display_name AS room_display_name
            FROM line_person_identities i
            JOIN people p ON p.person_id = i.person_id
            JOIN line_rooms r ON r.room_key = i.room_key
            WHERE i.identity_id = ?
            """,
            (identity_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"identity not found: {identity_id}")
        return dict(row)
    finally:
        if close_conn:
            conn.close()


def list_identities(
    *,
    person_id: Optional[str] = None,
    status: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    conn, close_conn = _connection(conn)
    try:
        sql = """
            SELECT i.*, p.display_name AS person_display_name,
                   r.display_name AS room_display_name
            FROM line_person_identities i
            JOIN people p ON p.person_id = i.person_id
            JOIN line_rooms r ON r.room_key = i.room_key
            WHERE 1 = 1
        """
        params: list[Any] = []
        if person_id:
            sql += " AND i.person_id = ?"
            params.append(person_id)
        if status:
            sql += " AND i.status = ?"
            params.append(status)
        sql += " ORDER BY p.display_name, r.display_name, i.sender_name"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        if close_conn:
            conn.close()


def confirmed_identities(
    person_id: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    return list_identities(person_id=person_id, status="confirmed", conn=conn)


def confirmed_room_keys(
    conn: Optional[sqlite3.Connection] = None,
) -> list[str]:
    """Return every room that has at least one confirmed identity."""
    conn, close_conn = _connection(conn)
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT room_key
            FROM line_person_identities
            WHERE status = 'confirmed'
            ORDER BY room_key
            """
        ).fetchall()
        return [row["room_key"] for row in rows]
    finally:
        if close_conn:
            conn.close()


def confirmed_people_in_room(
    room_key: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    conn, close_conn = _connection(conn)
    try:
        rows = conn.execute(
            """
            SELECT i.person_id, i.sender_name, p.display_name
            FROM line_person_identities i
            JOIN people p ON p.person_id = i.person_id
            WHERE i.room_key = ? AND i.status = 'confirmed'
            ORDER BY p.display_name
            """,
            (room_key,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        if close_conn:
            conn.close()


def set_status(
    identity_id: str,
    status: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Move an identity between unresolved, confirmed and ignored.

    ``confirmed_at`` records the last confirmation. Returning to ``unresolved``
    clears it; ignoring keeps it so that the history of a past confirmation is
    not lost.
    """
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"invalid identity status: {status}")
    conn, close_conn = _connection(conn)
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE line_person_identities
                SET status = ?,
                    confirmed_at = CASE
                        WHEN ? = 'confirmed' THEN ?
                        WHEN ? = 'unresolved' THEN NULL
                        ELSE confirmed_at
                    END
                WHERE identity_id = ?
                """,
                (status, status, now_iso(), status, identity_id),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"identity not found: {identity_id}")
        return get_identity(identity_id, conn=conn)
    finally:
        if close_conn:
            conn.close()


def delete_identity(
    identity_id: str, conn: Optional[sqlite3.Connection] = None
) -> bool:
    conn, close_conn = _connection(conn)
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM line_person_identities WHERE identity_id = ?",
                (identity_id,),
            )
        return cursor.rowcount > 0
    finally:
        if close_conn:
            conn.close()


def suggest_identities(
    *, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    """Create exact-name suggestions from room senders, leaving them unresolved."""
    conn, close_conn = _connection(conn)
    created: list[dict[str, Any]] = []
    try:
        people = conn.execute(
            "SELECT person_id, display_name, normalized_name FROM people"
        ).fetchall()
        aliases = conn.execute(
            "SELECT person_id, display_name, normalized_name FROM person_aliases"
        ).fetchall()
        index: dict[str, str] = {}
        for row in list(people) + list(aliases):
            key = normalize_entity_name(row["normalized_name"] or row["display_name"])
            if key:
                index.setdefault(key, row["person_id"])

        if not index:
            return []

        senders = conn.execute(
            """
            SELECT DISTINCT room_key, sender_name
            FROM line_messages
            WHERE deleted_at IS NULL
              AND side = 'them'
              AND sender_name IS NOT NULL
              AND TRIM(sender_name) != ''
            """
        ).fetchall()

        for row in senders:
            sender_name = (row["sender_name"] or "").strip()
            if not sender_name:
                continue
            person_id = index.get(normalize_entity_name(sender_name))
            if person_id is None:
                continue
            exists = conn.execute(
                """
                SELECT identity_id FROM line_person_identities
                WHERE person_id = ? AND room_key = ? AND sender_name = ?
                """,
                (person_id, row["room_key"], sender_name),
            ).fetchone()
            if exists is not None:
                continue
            created.append(
                add_identity(
                    person_id=person_id,
                    room_key=row["room_key"],
                    sender_name=sender_name,
                    status="unresolved",
                    note="exact-name suggestion",
                    conn=conn,
                )
            )
        return created
    finally:
        if close_conn:
            conn.close()
