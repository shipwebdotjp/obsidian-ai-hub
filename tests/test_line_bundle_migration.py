from __future__ import annotations

import hashlib
import sqlite3

from obsidian_ai_hub.database import run_migration_v93


def _old_content_hash(keys: list[str]) -> str:
    return hashlib.sha1("\n".join(keys).encode("utf-8")).hexdigest()


def _legacy_conn(
    tmp_path, confirmed_ids: tuple[str, ...] = ("peo_a", "peo_b")
) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "bundles-v92.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE people (
            person_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL
        );
        CREATE TABLE line_rooms (
            room_key TEXT PRIMARY KEY,
            display_name TEXT NOT NULL
        );
        CREATE TABLE line_messages (
            message_key TEXT PRIMARY KEY,
            sent_at TEXT,
            order_key REAL,
            deleted_at TEXT,
            source_kind TEXT NOT NULL DEFAULT 'export'
        );
        CREATE TABLE line_bundles (
            bundle_id TEXT PRIMARY KEY,
            person_id TEXT NOT NULL,
            room_key TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            covered_start TEXT,
            covered_end TEXT,
            status TEXT NOT NULL,
            candidates_hash TEXT,
            memories_hash TEXT
        );
        CREATE TABLE line_bundle_messages (
            bundle_id TEXT NOT NULL,
            message_key TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY(bundle_id, message_key)
        );
        CREATE TABLE line_person_identities (
            room_key TEXT NOT NULL,
            person_id TEXT NOT NULL,
            status TEXT NOT NULL
        );
        """
    )
    for person_id, display_name in (
        ("peo_a", "Alice"),
        ("peo_b", "Bob"),
        ("peo_c", "Carol"),
    ):
        conn.execute(
            "INSERT INTO people VALUES (?, ?)", (person_id, display_name)
        )
    conn.execute("INSERT INTO line_rooms VALUES ('room_1', 'Room')")
    for person_id in confirmed_ids:
        conn.execute(
            "INSERT INTO line_person_identities VALUES ('room_1', ?, 'confirmed')",
            (person_id,),
        )
    conn.execute(
        "INSERT INTO line_messages (message_key, sent_at, order_key) "
        "VALUES ('msg_1', '2026-01-05T10:00:00+09:00', 1)"
    )
    conn.execute(
        "INSERT INTO line_messages (message_key, sent_at, order_key) "
        "VALUES ('msg_2', '2026-01-06T10:00:00+09:00', 2)"
    )
    content_hash = _old_content_hash(["msg_1", "msg_2"])
    for bundle_id, person_id in (("old_a", "peo_a"), ("old_b", "peo_b")):
        conn.execute(
            """
            INSERT INTO line_bundles VALUES (
                ?, ?, 'room_1', '2026-01-01', '2026-06-30', ?,
                '2026-01-05', '2026-01-06', 'processed', ?, ?
            )
            """,
            (bundle_id, person_id, content_hash, content_hash, content_hash),
        )
        conn.execute(
            "INSERT INTO line_bundle_messages VALUES (?, 'msg_1', 0)",
            (bundle_id,),
        )
        conn.execute(
            "INSERT INTO line_bundle_messages VALUES (?, 'msg_2', 1)",
            (bundle_id,),
        )
    conn.commit()
    return conn


def test_v93_backfills_person_bundles_into_one_room_bundle(tmp_path):
    conn = _legacy_conn(tmp_path)
    try:
        run_migration_v93(conn)

        assert conn.execute("PRAGMA user_version").fetchone()[0] == 93
        bundles = conn.execute("SELECT * FROM line_room_bundles").fetchall()
        assert len(bundles) == 1
        bundle = bundles[0]
        assert bundle["room_key"] == "room_1"
        assert bundle["status"] == "processed"
        assert bundle["candidates_hash"] == bundle["stage_key"]
        assert bundle["memories_hash"] == bundle["stage_key"]
        assert {
            row["person_id"]
            for row in conn.execute("SELECT person_id FROM line_room_bundle_people")
        } == {"peo_a", "peo_b"}
        assert {
            row["message_key"]
            for row in conn.execute("SELECT message_key FROM line_room_bundle_messages")
        } == {"msg_1", "msg_2"}
    finally:
        conn.close()


def test_v93_does_not_carry_processed_when_confirmed_people_changed(tmp_path):
    conn = _legacy_conn(tmp_path, confirmed_ids=("peo_a", "peo_b", "peo_c"))
    try:
        run_migration_v93(conn)

        bundle = conn.execute("SELECT * FROM line_room_bundles").fetchone()
        assert bundle["status"] == "pending"
        assert bundle["candidates_hash"] is None
        assert bundle["memories_hash"] is None
        assert {
            row["person_id"]
            for row in conn.execute("SELECT person_id FROM line_room_bundle_people")
        } == {"peo_a", "peo_b", "peo_c"}
    finally:
        conn.close()
