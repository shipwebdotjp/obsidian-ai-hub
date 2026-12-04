"""Application services for reviewing LINE sender identities in the web UI."""

from __future__ import annotations

from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.line import identity as identity_store
from obsidian_ai_hub.line import ingest as ingest_store


def list_line_identities(
    *,
    status: Optional[str] = None,
    person_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in identity_store.ALLOWED_STATUSES:
        raise ValueError(f"invalid identity status: {status}")
    return identity_store.list_identities(person_id=person_id, status=status)


def suggest_line_identities() -> list[dict[str, Any]]:
    """Create exact-name suggestions. Nothing is confirmed automatically."""
    return identity_store.suggest_identities()


def _validate_target(
    conn,
    *,
    person_id: str,
    room_key: str,
    sender_name: str,
) -> None:
    if not person_id.strip():
        raise ValueError("person_id is required")
    if not room_key.strip():
        raise ValueError("room_key is required")
    if not sender_name.strip():
        raise ValueError("sender_name is required")

    person = conn.execute(
        "SELECT 1 FROM people WHERE person_id = ?", (person_id,)
    ).fetchone()
    if person is None:
        raise FileNotFoundError(f"person not found: {person_id}")

    room = conn.execute(
        "SELECT 1 FROM line_rooms WHERE room_key = ?", (room_key,)
    ).fetchone()
    if room is None:
        raise FileNotFoundError(f"LINE room not found: {room_key}")

    if not ingest_store.sender_exists_in_room(room_key, sender_name, conn=conn):
        raise ValueError(
            "指定した送信者名はこのルームの会話に見つかりません"
        )


def create_manual_identity(
    *,
    person_id: str,
    room_key: str,
    sender_name: str,
    note: Optional[str] = None,
) -> dict[str, Any]:
    """Register a human-selected mapping as confirmed after validating it."""
    conn = get_db_connection()
    try:
        _validate_target(
            conn,
            person_id=person_id,
            room_key=room_key,
            sender_name=sender_name,
        )
        return identity_store.add_identity(
            person_id=person_id,
            room_key=room_key,
            sender_name=sender_name,
            status="confirmed",
            note=note,
            conn=conn,
        )
    finally:
        conn.close()


def set_line_identity_status(identity_id: str, status: str) -> dict[str, Any]:
    if status not in identity_store.ALLOWED_STATUSES:
        raise ValueError(f"invalid identity status: {status}")
    conn = get_db_connection()
    try:
        try:
            return identity_store.set_status(identity_id, status, conn=conn)
        except ValueError as e:
            # The status itself was validated above, so this is a missing row.
            raise FileNotFoundError(f"identity not found: {identity_id}") from e
    finally:
        conn.close()


def list_line_rooms() -> list[dict[str, Any]]:
    return ingest_store.list_rooms()


def list_line_room_senders(room_key: str) -> list[dict[str, Any]]:
    """List the people who spoke in a room, with existing mappings attached."""
    conn = get_db_connection()
    try:
        room = conn.execute(
            "SELECT 1 FROM line_rooms WHERE room_key = ?", (room_key,)
        ).fetchone()
        if room is None:
            raise FileNotFoundError(f"LINE room not found: {room_key}")

        senders = ingest_store.list_room_senders(room_key, conn=conn)
        identity_rows = conn.execute(
            """
            SELECT i.identity_id, i.person_id, i.sender_name, i.status,
                   p.display_name AS person_display_name
            FROM line_person_identities i
            JOIN people p ON p.person_id = i.person_id
            WHERE i.room_key = ?
            ORDER BY p.display_name
            """,
            (room_key,),
        ).fetchall()

        by_sender: dict[str, list[dict[str, Any]]] = {}
        for row in identity_rows:
            by_sender.setdefault(row["sender_name"], []).append(dict(row))

        for sender in senders:
            sender["identities"] = by_sender.get(sender["sender_name"], [])
        return senders
    finally:
        conn.close()
