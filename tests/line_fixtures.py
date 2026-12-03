"""Shared helpers for the LINE conversation store tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

SOURCE_SCHEMA = """
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    stable_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    kind TEXT
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL,
    side TEXT,
    sender TEXT,
    body TEXT,
    kind TEXT,
    ts TEXT,
    ts_precision TEXT,
    order_key REAL,
    occurrence INTEGER DEFAULT 0,
    run_id INTEGER,
    snapshot_id INTEGER
);
CREATE TABLE room_exports (
    room_id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL,
    exported_at TEXT,
    message_count INTEGER,
    first_ts TEXT,
    last_ts TEXT,
    header TEXT
);
"""


def write_source_db(
    path: Path,
    *,
    rooms: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    exports: dict[int, dict[str, Any]],
) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SOURCE_SCHEMA)
        for room in rooms:
            conn.execute(
                "INSERT INTO rooms (id, stable_key, display_name, kind) VALUES (?, ?, ?, ?)",
                (
                    room["id"],
                    room["stable_key"],
                    room["display_name"],
                    room.get("kind", "friend"),
                ),
            )
        for message in messages:
            conn.execute(
                """
                INSERT INTO messages (
                    room_id, side, sender, body, kind, ts, ts_precision,
                    order_key, occurrence, run_id, snapshot_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message["room_id"],
                    message.get("side", "them"),
                    message.get("sender"),
                    message.get("body", ""),
                    message.get("kind", "text"),
                    message.get("ts"),
                    message.get("ts_precision", "minute"),
                    message.get("order_key", 0),
                    message.get("occurrence", 0),
                    message.get("run_id"),
                    message.get("snapshot_id"),
                ),
            )
        for room_id, export in exports.items():
            conn.execute(
                """
                INSERT INTO room_exports (
                    room_id, sha256, exported_at, message_count,
                    first_ts, last_ts, header
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    export["sha256"],
                    export.get("exported_at", "2026-12-01T10:00:00+09:00"),
                    export.get("message_count", 0),
                    export.get("first_ts"),
                    export.get("last_ts"),
                    export.get("header", "テスト部屋"),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return path


def seed_person(conn: sqlite3.Connection, person_id: str, name: str) -> None:
    conn.execute(
        "INSERT INTO people (person_id, normalized_name, display_name) VALUES (?, ?, ?)",
        (person_id, name.casefold(), name),
    )
    conn.commit()


def seed_relation_type(
    conn: sqlite3.Connection, relation_type_id: str, slug: str
) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO person_relation_types (
            relation_type_id, slug, forward_label, reverse_label,
            directionality, is_builtin, is_active, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'symmetric', 0, 1, '2026-12-01T00:00:00', '2026-12-01T00:00:00')
        """,
        (relation_type_id, slug, "同僚", "同僚"),
    )
    conn.commit()


def add_export_and_messages(
    path: Path,
    *,
    room: dict[str, Any],
    messages: list[dict[str, Any]],
    export: dict[str, Any],
) -> None:
    """Rewrite a single room's source export in place (source DB already exists)."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("DELETE FROM messages WHERE room_id = ?", (room["id"],))
        for message in messages:
            conn.execute(
                """
                INSERT INTO messages (
                    room_id, side, sender, body, kind, ts, ts_precision,
                    order_key, occurrence, run_id, snapshot_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room["id"],
                    message.get("side", "them"),
                    message.get("sender"),
                    message.get("body", ""),
                    message.get("kind", "text"),
                    message.get("ts"),
                    message.get("ts_precision", "minute"),
                    message.get("order_key", 0),
                    message.get("occurrence", 0),
                    message.get("run_id"),
                    message.get("snapshot_id"),
                ),
            )
        conn.execute("DELETE FROM room_exports WHERE room_id = ?", (room["id"],))
        conn.execute(
            """
            INSERT INTO room_exports (
                room_id, sha256, exported_at, message_count, first_ts, last_ts, header
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                room["id"],
                export["sha256"],
                export.get("exported_at", "2026-12-02T10:00:00+09:00"),
                export.get("message_count", len(messages)),
                export.get("first_ts"),
                export.get("last_ts"),
                export.get("header", "テスト部屋"),
            ),
        )
        conn.commit()
    finally:
        conn.close()
