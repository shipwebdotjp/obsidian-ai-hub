from __future__ import annotations

import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.line.identity import add_identity
from obsidian_ai_hub.line.ingest import sync_from_bridge
from obsidian_ai_hub.line.tools import message_context, recent_messages, search_messages
from tests.line_fixtures import seed_person, write_source_db

ROOM_A = {"id": 1, "stable_key": "room_a", "display_name": "山田太郎", "kind": "friend"}
ROOM_B = {"id": 2, "stable_key": "room_b", "display_name": "地域イベント", "kind": "group"}


def _messages() -> list[dict]:
    return [
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "シフトの件で相談があります",
            "ts": "2026-11-01T10:00:00+09:00",
            "order_key": 1,
        },
        {
            "room_id": 1,
            "side": "me",
            "sender": "山下慎平",
            "body": "はい、どうぞ",
            "ts": "2026-11-01T10:01:00+09:00",
            "order_key": 2,
        },
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "来週のシフトを代わってもらえますか",
            "ts": "2026-11-01T10:02:00+09:00",
            "order_key": 3,
        },
        {
            "room_id": 2,
            "side": "them",
            "sender": "佐藤花子",
            "body": "会計の締めを確認しました",
            "ts": "2026-11-05T12:00:00+09:00",
            "order_key": 1,
        },
    ]


@pytest.fixture
def db():
    conn = get_db_connection()
    yield conn
    conn.close()


@pytest.fixture
def ingested(db, tmp_path):
    path = write_source_db(
        tmp_path / "line.db",
        rooms=[ROOM_A, ROOM_B],
        messages=_messages(),
        exports={
            1: {
                "sha256": "a1",
                "message_count": 3,
                "first_ts": "2026-11-01T10:00:00+09:00",
                "last_ts": "2026-11-01T10:02:00+09:00",
            },
            2: {
                "sha256": "b1",
                "message_count": 1,
                "first_ts": "2026-11-05T12:00:00+09:00",
                "last_ts": "2026-11-05T12:00:00+09:00",
            },
        },
    )
    sync_from_bridge(path=path, conn=db)
    seed_person(db, "peo_yamada", "山田太郎")
    add_identity(
        person_id="peo_yamada",
        room_key="room_a",
        sender_name="山田太郎",
        status="confirmed",
        conn=db,
    )
    return path


def test_search_requires_a_selector(db):
    with pytest.raises(ValueError):
        search_messages(conn=db)


def test_search_by_query_finds_all_rooms(db, ingested):
    result = search_messages(query="シフト", conn=db)
    assert result["count"] == 2
    assert {m["room"] for m in result["messages"]} == {"山田太郎"}


def test_search_by_person_limits_to_confirmed_rooms(db, ingested):
    result = search_messages(person_id="peo_yamada", conn=db)
    assert result["count"] == 3
    assert {m["room_key"] for m in result["messages"]} == {"room_a"}
    assert {m["side"] for m in result["messages"]} == {"me", "them"}


def test_search_respects_limit_and_truncation(db, ingested):
    result = search_messages(query="シフト", limit=1, conn=db)
    assert result["count"] == 1
    assert result["truncated"] is True


def test_deleted_messages_are_excluded_by_default(db, ingested):
    key = db.execute(
        "SELECT message_key FROM line_messages WHERE body LIKE '%相談%'"
    ).fetchone()["message_key"]
    db.execute("UPDATE line_messages SET deleted_at = '2026-12-01T00:00:00+09:00' WHERE message_key = ?", (key,))
    db.commit()

    assert search_messages(query="相談", conn=db)["count"] == 0
    included = search_messages(query="相談", include_deleted=True, conn=db)
    assert included["count"] == 1
    assert included["messages"][0]["deleted"] is True


def test_message_context_returns_surrounding_turns(db, ingested):
    anchor = db.execute(
        "SELECT message_key FROM line_messages WHERE body = 'はい、どうぞ'"
    ).fetchone()["message_key"]

    result = message_context(anchor, before=1, after=1, conn=db)
    bodies = [m["text"] for m in result["messages"]]
    assert bodies == [
        "シフトの件で相談があります",
        "はい、どうぞ",
        "来週のシフトを代わってもらえますか",
    ]


def test_message_context_excludes_deleted_messages(db, ingested):
    key = db.execute(
        "SELECT message_key FROM line_messages WHERE body LIKE '%相談%'"
    ).fetchone()["message_key"]
    db.execute(
        "UPDATE line_messages SET deleted_at = '2026-12-01T00:00:00+09:00' WHERE message_key = ?",
        (key,),
    )
    db.commit()

    anchor = db.execute(
        "SELECT message_key FROM line_messages WHERE body = 'はい、どうぞ'"
    ).fetchone()["message_key"]
    bodies = [
        m["text"] for m in message_context(anchor, before=1, after=1, conn=db)["messages"]
    ]
    assert "シフトの件で相談があります" not in bodies

    with pytest.raises(ValueError):
        message_context(key, conn=db)


def test_invalid_limit_is_rejected(db, ingested):
    with pytest.raises(ValueError):
        search_messages(query="シフト", limit=100, conn=db)


def test_recent_messages_filters_by_date_and_orders_oldest_first(db, ingested):
    result = recent_messages(
        since="2026-11-01", until="2026-11-01", limit=40, conn=db
    )
    assert result["count"] == 3
    assert [m["text"] for m in result["messages"]] == [
        "シフトの件で相談があります",
        "はい、どうぞ",
        "来週のシフトを代わってもらえますか",
    ]

    all_recent = recent_messages(since="2026-11-01", until="2026-11-05", conn=db)
    assert all_recent["count"] == 4
    assert all_recent["messages"][-1]["room"] == "地域イベント"

    with pytest.raises(ValueError):
        recent_messages(since="2026-11-01", limit=0, conn=db)
    with pytest.raises(ValueError):
        recent_messages(since="bad-date", conn=db)
    with pytest.raises(ValueError):
        recent_messages(since="2026/11/01", conn=db)
    with pytest.raises(ValueError):
        recent_messages(since="2026-11-01", until="2026/11/05", conn=db)


def test_recent_messages_excludes_deleted(db, ingested):
    key = db.execute(
        "SELECT message_key FROM line_messages WHERE body LIKE '%相談%'"
    ).fetchone()["message_key"]
    db.execute(
        "UPDATE line_messages SET deleted_at = '2026-12-01T00:00:00+09:00' WHERE message_key = ?",
        (key,),
    )
    db.commit()

    result = recent_messages(since="2026-11-01", until="2026-11-01", conn=db)
    assert result["count"] == 2
    assert all("相談" not in m["text"] for m in result["messages"])
