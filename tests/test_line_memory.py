from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line.identity import add_identity
from obsidian_ai_hub.line.ingest import sync_from_bridge
from obsidian_ai_hub.line.memory import (
    extract_memories_for_bundle,
    extract_memories_for_rooms,
)
from obsidian_ai_hub.memory.models import get_approved_memories_path
from obsidian_ai_hub.memory.projection import project_approved_memories
from tests.line_fixtures import seed_person, write_source_db

ROOM = {"id": 1, "stable_key": "room_friend_2", "display_name": "山田太郎", "kind": "friend"}


def _messages() -> list[dict]:
    return [
        {
            "room_id": 1,
            "side": "me",
            "sender": "山下慎平",
            "body": "私は朝の時間に集中して作業するのが好きです",
            "ts": "2026-11-01T08:00:00+09:00",
            "order_key": 1,
        },
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "山下さんはいつも頼りにしています",
            "ts": "2026-11-02T09:00:00+09:00",
            "order_key": 2,
        },
        {
            "room_id": 1,
            "side": "them",
            "sender": "山田太郎",
            "body": "佐藤花子さんは先月転職しました",
            "ts": "2026-11-03T09:00:00+09:00",
            "order_key": 3,
        },
    ]


@pytest.fixture
def db():
    conn = get_db_connection()
    yield conn
    conn.close()


@pytest.fixture
def bundle(db, tmp_path):
    path = write_source_db(
        tmp_path / "line.db",
        rooms=[ROOM],
        messages=_messages(),
        exports={
            1: {
                "sha256": "sha1",
                "message_count": 3,
                "first_ts": _messages()[0]["ts"],
                "last_ts": _messages()[-1]["ts"],
            }
        },
    )
    sync_from_bridge(path=path, conn=db)
    seed_person(db, "peo_yamada", "山田太郎")
    seed_person(db, "peo_sato", "佐藤花子")
    add_identity(
        person_id="peo_yamada",
        room_key=ROOM["stable_key"],
        sender_name="山田太郎",
        status="confirmed",
        conn=db,
    )
    add_identity(
        person_id="peo_sato",
        room_key=ROOM["stable_key"],
        sender_name="佐藤花子",
        status="confirmed",
        conn=db,
    )
    return bundle_store.build_bundles(person_id="peo_yamada", conn=db)["bundles"][0]


def _keys(db):
    return {
        r["body"]: r["message_key"] for r in db.execute("SELECT body, message_key FROM line_messages")
    }


def test_extract_memories_for_rooms_uses_shared_bundle(db, bundle):
    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps([], ensure_ascii=False),
    ) as generate:
        result = extract_memories_for_rooms([ROOM["stable_key"]], conn=db)

    assert generate.call_count == 1
    assert result["bundles"] == 1
    assert result["created"] == 0
    assert (
        bundle_store.pending_bundles(
            room_keys=[ROOM["stable_key"]], stage="memories", conn=db
        )
        == []
    )


def test_claim_type_controls_scope_and_evidence(db, bundle):
    keys = _keys(db)
    items = [
        {
            "claim_type": "self_fact",
            "kind": "preference",
            "person_ids": [],
            "content": "朝の時間帯に集中して作業することを好む。",
            "evidence": [
                {"message_key": keys["私は朝の時間に集中して作業するのが好きです"], "quote": "朝の時間に集中して作業するのが好き"}
            ],
            "extraction_confidence": 0.95,
        },
        {
            # A self claim with only a third-party quote must be rejected.
            "claim_type": "self_fact",
            "kind": "preference",
            "person_ids": [],
            "content": "几帳面な性格である。",
            "evidence": [
                {"message_key": keys["山下さんはいつも頼りにしています"], "quote": "山下さんはいつも頼りにしています"}
            ],
        },
        {
            "claim_type": "relational_fact",
            "kind": "fact",
            "person_ids": ["peo_yamada"],
            "content": "山田太郎は山下慎平を頼りにしている。",
            "evidence": [
                {"message_key": keys["山下さんはいつも頼りにしています"], "quote": "山下さんはいつも頼りにしています"}
            ],
            "extraction_confidence": 0.98,
        },
        {
            "claim_type": "other_person_fact",
            "kind": "episode",
            "person_ids": ["peo_sato"],
            "content": "先月転職した。",
            "evidence": [
                {"message_key": keys["佐藤花子さんは先月転職しました"], "quote": "佐藤花子さんは先月転職しました"}
            ],
        },
        {
            # pattern needs two distinct dates.
            "claim_type": "self_fact",
            "kind": "pattern",
            "person_ids": [],
            "content": "朝に集中する習慣がある。",
            "evidence": [
                {"message_key": keys["私は朝の時間に集中して作業するのが好きです"], "quote": "朝の時間に集中して作業するのが好き"}
            ],
        },
    ]

    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(items, ensure_ascii=False),
    ):
        result = extract_memories_for_bundle(bundle["bundle_id"], conn=db)

    assert result["created"] == 3

    rows = db.execute(
        "SELECT scope, kind, content, extraction_confidence, evidence FROM memories ORDER BY created_at, content"
    ).fetchall()
    scopes = {r["scope"] for r in rows}
    assert scopes == {"user", "person"}

    self_memory = next(r for r in rows if "朝の時間帯" in r["content"])
    assert self_memory["scope"] == "user"

    relational = next(r for r in rows if "頼りにしている" in r["content"])
    assert relational["scope"] == "user"
    # Third-party-only evidence caps confidence.
    assert relational["extraction_confidence"] <= 0.85

    other = next(r for r in rows if "転職" in r["content"])
    assert other["scope"] == "person"

    evidence = json.loads(other["evidence"])
    assert evidence[0]["path"].startswith("line://")
    assert evidence[0]["observed_at"] == "2026-11-03"

    mem_id = db.execute(
        "SELECT memory_id FROM memories WHERE content LIKE '%転職%'"
    ).fetchone()["memory_id"]
    linked = db.execute(
        "SELECT person_id FROM memory_people WHERE memory_id = ?", (mem_id,)
    ).fetchall()
    assert [r["person_id"] for r in linked] == ["peo_sato"]


def test_pattern_with_two_dates_is_kept(db, bundle):
    keys = _keys(db)
    items = [
        {
            "claim_type": "self_fact",
            "kind": "pattern",
            "person_ids": [],
            "content": "朝に集中する習慣がある。",
            "evidence": [
                {"message_key": keys["私は朝の時間に集中して作業するのが好きです"], "quote": "朝の時間に集中して作業するのが好き"},
                {"message_key": keys["山下さんはいつも頼りにしています"], "quote": "山下さんはいつも頼りにしています"},
            ],
        }
    ]
    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(items, ensure_ascii=False),
    ):
        result = extract_memories_for_bundle(bundle["bundle_id"], conn=db)
    assert result["created"] == 1


def test_other_person_fact_without_confirmed_person_is_dropped(db, bundle):
    keys = _keys(db)
    items = [
        {
            "claim_type": "other_person_fact",
            "kind": "episode",
            "person_ids": [],
            "content": "先月転職した。",
            "evidence": [
                {"message_key": keys["佐藤花子さんは先月転職しました"], "quote": "佐藤花子さんは先月転職しました"}
            ],
        }
    ]
    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(items, ensure_ascii=False),
    ):
        result = extract_memories_for_bundle(bundle["bundle_id"], conn=db)
    assert result["created"] == 0
    assert db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0


def test_person_dry_run_does_not_write(db, bundle):
    keys = _keys(db)
    items = [
        {
            "claim_type": "self_fact",
            "kind": "fact",
            "person_ids": [],
            "content": "朝に作業することを好む。",
            "evidence": [
                {"message_key": keys["私は朝の時間に集中して作業するのが好きです"], "quote": "朝の時間に集中して作業するのが好き"}
            ],
        }
    ]
    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(items, ensure_ascii=False),
    ):
        result = extract_memories_for_bundle(
            bundle["bundle_id"], conn=db, dry_run=True
        )
    assert result["created"] == 1
    assert db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
    row = db.execute(
        "SELECT memories_hash, status FROM line_room_bundles WHERE bundle_id = ?",
        (bundle["bundle_id"],),
    ).fetchone()
    assert row["memories_hash"] is None
    assert row["status"] == "pending"


def test_projection_omits_line_quotes(db, bundle):
    keys = _keys(db)
    items = [
        {
            "claim_type": "self_fact",
            "kind": "fact",
            "person_ids": [],
            "content": "朝に作業することを好む。",
            "evidence": [
                {"message_key": keys["私は朝の時間に集中して作業するのが好きです"], "quote": "朝の時間に集中して作業するのが好き"}
            ],
        }
    ]
    with patch(
        "obsidian_ai_hub.utils.llm_client.generate_llm_response",
        return_value=json.dumps(items, ensure_ascii=False),
    ):
        extract_memories_for_bundle(bundle["bundle_id"], conn=db)

    db.execute("UPDATE memories SET status = 'approved'")
    db.commit()
    project_approved_memories()

    text = get_approved_memories_path().read_text(encoding="utf-8")
    assert "line://" in text
    assert "朝の時間に集中して作業するのが好き" not in text
