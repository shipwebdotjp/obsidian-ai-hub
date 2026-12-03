from __future__ import annotations


import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.line.ingest import (
    make_message_key,
    stats_snapshot,
    sync_from_bridge,
)
from tests.line_fixtures import add_export_and_messages, write_source_db

ROOM = {"id": 1, "stable_key": "room_friend_1", "display_name": "山田太郎", "kind": "friend"}


def _messages() -> list[dict]:
    return [
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "こんにちは",
            "ts": "2026-11-01T10:00:00+09:00",
            "order_key": 1,
        },
        {
            "room_id": 1,
            "side": "me",
            "sender": "山下慎平",
            "body": "おはようございます",
            "ts": "2026-11-01T10:01:00+09:00",
            "order_key": 2,
        },
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "画像",
            "kind": "image",
            "ts": "2026-11-02T09:00:00+09:00",
            "order_key": 3,
        },
    ]


@pytest.fixture
def db():
    conn = get_db_connection()
    yield conn
    conn.close()


@pytest.fixture
def source_db(tmp_path):
    path = tmp_path / "line.db"
    messages = _messages()
    return write_source_db(
        path,
        rooms=[ROOM],
        messages=messages,
        exports={
            1: {
                "sha256": "sha1",
                "message_count": len(messages),
                "first_ts": messages[0]["ts"],
                "last_ts": messages[-1]["ts"],
            }
        },
    )


def test_ingest_stores_messages_and_kinds(db, source_db):
    stats = sync_from_bridge(path=source_db, conn=db)
    assert stats["messages_added"] == 3

    rows = db.execute(
        "SELECT side, sender_name, message_kind, deleted_at FROM line_messages ORDER BY sent_at"
    ).fetchall()
    assert [r["side"] for r in rows] == ["them", "me", "them"]
    assert rows[2]["message_kind"] == "image"
    assert all(r["deleted_at"] is None for r in rows)
    assert stats_snapshot(conn=db)["messages"] == 3


def test_reimport_same_export_is_skipped(db, source_db):
    sync_from_bridge(path=source_db, conn=db)
    stats = sync_from_bridge(path=source_db, conn=db)
    assert stats["rooms_skipped"] == 1
    assert stats["messages_added"] == 0


def test_absence_inside_coverage_is_tombstoned_and_reversible(db, source_db):
    sync_from_bridge(path=source_db, conn=db)
    key = make_message_key(
        ROOM["stable_key"],
        "me",
        "山下慎平",
        "おはようございます",
        "2026-11-01T10:01:00+09:00",
        0,
    )

    # Remove the middle message: the surviving range still covers it, so this
    # is a real deletion rather than a narrower export.
    all_messages = _messages()
    remaining = [all_messages[0], all_messages[2]]
    add_export_and_messages(
        source_db,
        room=ROOM,
        messages=remaining,
        export={
            "sha256": "sha2",
            "message_count": len(remaining),
            "first_ts": remaining[0]["ts"],
            "last_ts": remaining[-1]["ts"],
        },
    )
    stats = sync_from_bridge(path=source_db, conn=db)
    assert stats["messages_tombstoned"] == 1

    row = db.execute(
        "SELECT deleted_at, absence_count FROM line_messages WHERE message_key = ?",
        (key,),
    ).fetchone()
    assert row["deleted_at"] is not None
    assert row["absence_count"] == 1

    # The message reappears in a later export: the flag must clear.
    restored = _messages()
    add_export_and_messages(
        source_db,
        room=ROOM,
        messages=restored,
        export={
            "sha256": "sha3",
            "message_count": len(restored),
            "first_ts": restored[0]["ts"],
            "last_ts": restored[-1]["ts"],
        },
    )
    stats = sync_from_bridge(path=source_db, conn=db)
    assert stats["messages_restored"] == 1
    row = db.execute(
        "SELECT deleted_at, absence_count FROM line_messages WHERE message_key = ?",
        (key,),
    ).fetchone()
    assert row["deleted_at"] is None
    assert row["absence_count"] == 0


def test_narrower_export_does_not_tombstone_out_of_range(db, source_db):
    sync_from_bridge(path=source_db, conn=db)

    # A narrower export: only the 11-01 messages, so the 11-02 image is out of range.
    messages = _messages()[:2]
    add_export_and_messages(
        source_db,
        room=ROOM,
        messages=messages,
        export={
            "sha256": "sha_narrow",
            "message_count": len(messages),
            "first_ts": messages[0]["ts"],
            "last_ts": messages[-1]["ts"],
        },
    )
    stats = sync_from_bridge(path=source_db, conn=db)
    assert stats["messages_tombstoned"] == 0

    image = db.execute(
        "SELECT deleted_at FROM line_messages WHERE message_kind = 'image'"
    ).fetchone()
    assert image["deleted_at"] is None


def test_null_timestamp_is_never_auto_tombstoned(db, source_db):
    sync_from_bridge(path=source_db, conn=db)
    messages = _messages()[:2]
    messages[0] = {**messages[0], "ts": None}
    add_export_and_messages(
        source_db,
        room=ROOM,
        messages=messages,
        export={
            "sha256": "sha_null",
            "message_count": len(messages),
            "first_ts": "2026-11-01T10:00:00+09:00",
            "last_ts": "2026-11-01T10:00:00+09:00",
        },
    )
    sync_from_bridge(path=source_db, conn=db, full=True)
    row = db.execute(
        "SELECT deleted_at FROM line_messages WHERE sent_at IS NULL"
    ).fetchone()
    assert row is not None
    assert row["deleted_at"] is None
