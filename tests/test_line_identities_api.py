from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub import memory
from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line import memory as line_memory
from obsidian_ai_hub.web.app import create_app

ROOM_KEY = "list-name:山田家"


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _seed(conn) -> None:
    conn.execute(
        "INSERT INTO people (person_id, normalized_name, display_name) "
        "VALUES ('peo_alice', 'alice', 'Alice')"
    )
    conn.execute(
        "INSERT INTO people (person_id, normalized_name, display_name) "
        "VALUES ('peo_bob', 'bob', 'Bob')"
    )
    conn.execute(
        """
        INSERT INTO line_rooms (
            room_key, display_name, kind, coverage_start, coverage_end,
            first_seen_at, last_seen_at, updated_at
        ) VALUES (?, '山田家', 'group', '2026-09-01T00:00:00+09:00',
                  '2026-09-30T23:59:59+09:00',
                  '2026-09-01T00:00:00+09:00', '2026-09-30T23:59:59+09:00',
                  '2026-09-30T23:59:59+09:00')
        """,
        (ROOM_KEY,),
    )
    messages = [
        ("msg_alice_1", "them", "Alice", "こんにちは", "2026-09-05T10:00:00+09:00"),
        ("msg_alice_2", "them", "Alice", "また明日", "2026-09-06T10:00:00+09:00"),
        ("msg_bob_1", "them", "Robert", "よろしく", "2026-09-07T10:00:00+09:00"),
        ("msg_me_1", "me", None, "こちらこそ", "2026-09-07T10:01:00+09:00"),
    ]
    for index, (key, side, sender, body, sent_at) in enumerate(messages):
        conn.execute(
            """
            INSERT INTO line_messages (
                message_key, room_key, side, sender_name, body, message_kind,
                source_kind, sent_at, order_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'text', 'export', ?, ?, ?, ?)
            """,
            (
                key,
                ROOM_KEY,
                side,
                sender,
                body,
                sent_at,
                float(index),
                sent_at,
                sent_at,
            ),
        )
    conn.commit()


@pytest.fixture
def seeded(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        _seed(conn)
    finally:
        conn.close()
    return test_memory_db_path


def test_suggest_confirm_and_enable_bundle_creation(seeded, client):
    response = client.post("/api/v1/line-identities/suggestions")
    assert response.status_code == 200
    created = response.json()["created"]
    assert [(i["person_id"], i["sender_name"]) for i in created] == [
        ("peo_alice", "Alice")
    ]
    identity_id = created[0]["identity_id"]

    response = client.get("/api/v1/line-identities?status=unresolved")
    assert response.status_code == 200
    assert [i["identity_id"] for i in response.json()["identities"]] == [identity_id]

    response = client.post(f"/api/v1/line-identities/{identity_id}/confirm")
    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmed_at"] is not None

    conn = memory.get_db_connection()
    try:
        built = bundle_store.build_bundles(person_id="peo_alice", conn=conn)
    finally:
        conn.close()
    assert len(built["bundles"]) == 1


def test_ignore_is_reversible_and_stops_future_extraction(seeded, client):
    identity_id = client.post(
        "/api/v1/line-identities/suggestions"
    ).json()["created"][0]["identity_id"]
    client.post(f"/api/v1/line-identities/{identity_id}/confirm")

    conn = memory.get_db_connection()
    try:
        bundle_id = bundle_store.build_bundles(
            person_id="peo_alice", conn=conn
        )["bundles"][0]["bundle_id"]
    finally:
        conn.close()

    response = client.post(f"/api/v1/line-identities/{identity_id}/ignore")
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    assert response.json()["confirmed_at"] is not None

    # Suggestions do not recreate a row that was explicitly ignored.
    again = client.post("/api/v1/line-identities/suggestions").json()["created"]
    assert again == []

    conn = memory.get_db_connection()
    try:
        assert (
            conn.execute("SELECT COUNT(*) FROM line_room_bundles").fetchone()[0] == 1
        )
        assert (
            bundle_store.build_bundles(person_id="peo_alice", conn=conn)["bundles"]
            == []
        )
        result = line_memory.extract_memories_for_bundle(bundle_id, conn=conn)
        assert result["skipped"] == "no_confirmed_people"
    finally:
        conn.close()

    response = client.post(f"/api/v1/line-identities/{identity_id}/reopen")
    assert response.status_code == 200
    assert response.json()["status"] == "unresolved"
    assert response.json()["confirmed_at"] is None


def test_manual_identity_validates_person_room_and_sender(seeded, client):
    ok = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_bob",
            "room_key": ROOM_KEY,
            "sender_name": "Robert",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "confirmed"

    bad_person = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_missing",
            "room_key": ROOM_KEY,
            "sender_name": "Robert",
        },
    )
    assert bad_person.status_code == 404

    bad_room = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_bob",
            "room_key": "list-name:ない部屋",
            "sender_name": "Robert",
        },
    )
    assert bad_room.status_code == 404

    bad_sender = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_bob",
            "room_key": ROOM_KEY,
            "sender_name": "存在しない送信者",
        },
    )
    assert bad_sender.status_code == 422

    conn = memory.get_db_connection()
    try:
        rows = conn.execute(
            "SELECT person_id, sender_name FROM line_person_identities"
        ).fetchall()
    finally:
        conn.close()
    assert [(r["person_id"], r["sender_name"]) for r in rows] == [
        ("peo_bob", "Robert")
    ]


def test_rooms_and_senders_expose_existing_mappings(seeded, client):
    rooms = client.get("/api/v1/line-rooms")
    assert rooms.status_code == 200
    assert rooms.json()["rooms"][0]["room_key"] == ROOM_KEY

    sender_list = client.get(
        "/api/v1/line-rooms/senders", params={"room_key": ROOM_KEY}
    )
    assert sender_list.status_code == 200
    senders = sender_list.json()["senders"]
    assert [s["sender_name"] for s in senders] == ["Alice", "Robert"]
    assert senders[0]["message_count"] == 2
    assert senders[0]["identities"] == []

    identity = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_bob",
            "room_key": ROOM_KEY,
            "sender_name": "Robert",
        },
    ).json()
    sender_list = client.get(
        "/api/v1/line-rooms/senders", params={"room_key": ROOM_KEY}
    ).json()["senders"]
    robert = next(s for s in sender_list if s["sender_name"] == "Robert")
    assert [i["identity_id"] for i in robert["identities"]] == [
        identity["identity_id"]
    ]


def test_sender_names_are_trimmed_consistently(seeded, client):
    conn = memory.get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO line_messages (
                message_key, room_key, side, sender_name, body, message_kind,
                source_kind, sent_at, order_key, created_at, updated_at
            ) VALUES ('msg_space', ?, 'them', ?, 'こんばんは', 'text', 'export',
                      '2026-09-08T10:00:00+09:00', 10.0,
                      '2026-09-08T10:00:00+09:00', '2026-09-08T10:00:00+09:00')
            """,
            (ROOM_KEY, "\u3000 田中 "),
        )
        conn.commit()
    finally:
        conn.close()

    senders = client.get(
        "/api/v1/line-rooms/senders", params={"room_key": ROOM_KEY}
    ).json()["senders"]
    names = [s["sender_name"] for s in senders]
    assert "田中" in names
    assert all("\u3000" not in name for name in names)

    response = client.post(
        "/api/v1/line-identities",
        json={
            "person_id": "peo_bob",
            "room_key": ROOM_KEY,
            "sender_name": "田中",
        },
    )
    assert response.status_code == 200
    assert response.json()["sender_name"] == "田中"


def test_v92_migration_preserves_identities_and_allows_ignored(tmp_path):
    import sqlite3

    from obsidian_ai_hub.database import run_migration_v92

    conn = sqlite3.connect(tmp_path / "identity-v91.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "CREATE TABLE people (person_id TEXT PRIMARY KEY, "
            "normalized_name TEXT, display_name TEXT)"
        )
        conn.execute(
            "CREATE TABLE line_rooms (room_key TEXT PRIMARY KEY, display_name TEXT)"
        )
        conn.execute(
            "INSERT INTO people (person_id, normalized_name, display_name) "
            "VALUES ('peo_1', 'alice', 'Alice')"
        )
        conn.execute(
            "INSERT INTO line_rooms (room_key, display_name) VALUES ('room_1', 'Room')"
        )
        conn.execute(
            """
            CREATE TABLE line_person_identities (
                identity_id TEXT PRIMARY KEY,
                person_id TEXT NOT NULL,
                room_key TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'unresolved'
                    CHECK (status IN ('unresolved', 'confirmed')),
                note TEXT,
                created_at TEXT NOT NULL,
                confirmed_at TEXT,
                UNIQUE(person_id, room_key, sender_name)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO line_person_identities (
                identity_id, person_id, room_key, sender_name, status,
                created_at, confirmed_at
            ) VALUES ('lid_old', 'peo_1', 'room_1', 'Alice', 'confirmed',
                      '2026-12-01T00:00:00+09:00', '2026-12-02T00:00:00+09:00')
            """
        )
        conn.commit()

        run_migration_v92(conn)

        assert conn.execute("PRAGMA user_version").fetchone()[0] == 92
        row = conn.execute(
            "SELECT status, confirmed_at FROM line_person_identities "
            "WHERE identity_id = 'lid_old'"
        ).fetchone()
        assert row["status"] == "confirmed"
        assert row["confirmed_at"] == "2026-12-02T00:00:00+09:00"

        conn.execute(
            """
            INSERT INTO line_person_identities (
                identity_id, person_id, room_key, sender_name, status, created_at
            ) VALUES ('lid_ignored', 'peo_1', 'room_1', 'Bob', 'ignored',
                      '2026-12-03T00:00:00+09:00')
            """
        )
        conn.commit()
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM line_person_identities WHERE status = 'ignored'"
            ).fetchone()[0]
            == 1
        )
    finally:
        conn.close()
