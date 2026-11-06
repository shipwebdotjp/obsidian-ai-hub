# ruff: noqa: E402
import sys
from unittest.mock import MagicMock

# Mock macOS-specific modules before importing obsidian_ai_hub to prevent ModuleNotFoundError on Linux/CI
mock_modules = {
    "EventKit": MagicMock(),
    "AppKit": MagicMock(),
    "objc": MagicMock(),
    "Foundation": MagicMock(),
    "ApplicationServices": MagicMock(),
    "atomacos": MagicMock(),
    "Quartz": MagicMock(),
    "Vision": MagicMock(),
    "Cocoa": MagicMock(),
}
for name, m in mock_modules.items():
    sys.modules[name] = m

from unittest.mock import patch
import pytest

from obsidian_ai_hub import memory
from obsidian_ai_hub.memory.models import compute_memory_fingerprint
from obsidian_ai_hub.utils import config


@pytest.fixture
def clean_memory_env(tmp_path, monkeypatch):
    vault_path = tmp_path / "vault"
    vault_path.mkdir(exist_ok=True)
    monkeypatch.setattr(config, "VAULT_PATH", vault_path)

    activity_dir = vault_path / "activity"
    activity_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(config, "ACTIVITY_PATH", activity_dir)

    db_path = tmp_path / "memory.sqlite3"
    monkeypatch.setattr(config, "MEMORY_SQLITE_PATH", db_path)

    return vault_path


@pytest.fixture
def loopback_client(clean_memory_env, api_token, api_auth_headers):
    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _seed(memory_id: str, status: str = "candidate", content: str = "本文") -> None:
    cand = _make_candidate(memory_id, status=status, content=content)
    existing = memory.load_all_memories()
    memory.save_all_memories(existing + [cand])


def _make_candidate(
    memory_id: str, status: str = "candidate", content: str = "本文"
) -> dict:
    return {
        "schema_version": 1,
        "memory_id": memory_id,
        "status": status,
        "kind": "preference",
        "memory_key": f"key-{memory_id}",
        "content": content,
        "topics": ["その他"],
        "tags": ["seed"],
        "evidence": [],
        "valid_from": "2026-07-01",
        "valid_until": None,
        "review_due_at": None,
        "stability": "stable",
        "sensitivity": "personal",
        "extraction_confidence": 0.9,
        "supersedes": None,
        "contradicts": [],
        "dedup_suggestions": [],
        "provenance": {"extraction_method": "test"},
        "created_at": "2026-07-01T00:00:00+09:00",
        "updated_at": "2026-07-01T00:00:00+09:00",
        "reviewed_by": None,
        "reviewed_at": None,
    }


def _seed_person(person_id: str = "peo_a", display_name: str = "大瀧治子") -> None:
    conn = memory.get_db_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO people "
            "(person_id, display_name, normalized_name, vault_id) "
            "VALUES (?, ?, ?, ?)",
            (person_id, display_name, display_name, person_id),
        )
        conn.commit()
    finally:
        conn.close()


def _seed_person_memory(
    memory_id: str,
    *,
    status: str,
    content: str,
    person_id: str = "peo_a",
    memory_key: str = "person-key",
    valid_from: str = "2026-06-13",
    review_due_at: str | None = "2026-09-01",
) -> None:
    mem = _make_candidate(memory_id, status=status, content=content)
    mem.update(
        {
            "scope": "person",
            "kind": "episode",
            "memory_key": memory_key,
            "valid_from": valid_from,
            "review_due_at": review_due_at,
            "stability": "tentative",
            "extraction_confidence": 0.99,
            "people": [{"person_id": person_id, "display_name": "大瀧治子"}],
        }
    )
    memory.save_all_memories(memory.load_all_memories() + [mem])


def test_list_and_detail(loopback_client):
    _seed("mem_a", content="おはよう")
    _seed("mem_b", content="こんばんは", status="approved")

    res = loopback_client.get("/api/v1/memories?status=candidate")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1, body
    assert body["items"][0]["memory_id"] == "mem_a"

    detail = loopback_client.get("/api/v1/memories/mem_a")
    assert detail.status_code == 200
    assert detail.json()["content"] == "おはよう"
    assert "events" in detail.json()


def test_list_pagination_returns_total_and_slices(loopback_client):
    _seed("mem_p1", content="1")
    _seed("mem_p2", content="2")
    _seed("mem_p3", content="3")

    res = loopback_client.get("/api/v1/memories?status=candidate&limit=2&offset=0")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2

    res2 = loopback_client.get("/api/v1/memories?status=candidate&limit=2&offset=2")
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert body2["total"] == 3
    assert len(body2["items"]) == 1

    ids = {i["memory_id"] for i in body["items"]} | {
        i["memory_id"] for i in body2["items"]
    }
    assert ids == {"mem_p1", "mem_p2", "mem_p3"}

    res3 = loopback_client.get("/api/v1/memories?status=candidate")
    assert res3.status_code == 200, res3.text
    assert len(res3.json()["items"]) == 3


def test_review_approve_reject(loopback_client):
    _seed("mem_x")
    res = loopback_client.post(
        "/api/v1/memories/mem_x/review", json={"action": "approve"}
    )
    assert res.status_code == 200
    assert res.json()["memory"]["status"] == "approved"

    _seed("mem_y")
    res = loopback_client.post(
        "/api/v1/memories/mem_y/review", json={"action": "reject"}
    )
    assert res.status_code == 200
    assert res.json()["memory"]["status"] == "rejected"

    res = loopback_client.post(
        "/api/v1/memories/mem_unknown/review", json={"action": "approve"}
    )
    assert res.status_code == 404


def test_edit_validates_payload(loopback_client):
    _seed("mem_e")
    # "bogus" is caught by Pydantic Literal validation at the schema layer (422)
    res = loopback_client.post(
        "/api/v1/memories/mem_e/edit",
        json={"content": "  ", "stability": "bogus"},
    )
    assert res.status_code == 422

    res = loopback_client.post(
        "/api/v1/memories/mem_e/edit",
        json={"kind": "fact"},
    )
    assert res.status_code == 400


def test_edit_writable_fields_auto_approve(loopback_client):
    _seed("mem_e", content="old content")
    res = loopback_client.post(
        "/api/v1/memories/mem_e/edit",
        json={
            "content": "new content",
            "topics": ["ライティング・コンテンツ制作", "unknown-topic"],
            "tags": ["x", "y"],
            "valid_from": "2026-07-01",
            "valid_until": "2026-12-31",
            "stability": "tentative",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["updated"] is True
    mem = body["memory"]
    assert mem["content"] == "new content"
    assert mem["stability"] == "tentative"
    assert mem["status"] == "approved"
    assert "ライティング・コンテンツ制作" in mem["topics"]
    assert "unknown-topic" not in mem["topics"]


def test_edit_with_person_ids(loopback_client):
    conn = memory.get_db_connection()
    try:
        conn.execute(
            "INSERT INTO people (person_id, display_name, normalized_name, vault_id) "
            "VALUES (?, ?, ?, ?)",
            ("peo_a", "甲", "甲", "a"),
        )
        conn.commit()
    finally:
        conn.close()

    cand = _make_candidate("mem_person", content="old")
    cand["scope"] = "person"
    cand["people"] = [{"person_id": "peo_a", "display_name": "甲"}]
    memory.save_all_memories(memory.load_all_memories() + [cand])

    res = loopback_client.post(
        "/api/v1/memories/mem_person/edit",
        json={"content": "new", "person_ids": ["peo_a"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["updated"] is True
    assert body["memory"]["people"] == [{"person_id": "peo_a", "display_name": "甲"}]


def test_edit_rejects_invalid_date_range(loopback_client):
    _seed("mem_d")
    res = loopback_client.post(
        "/api/v1/memories/mem_d/edit",
        json={"valid_from": "2026-12-31", "valid_until": "2026-01-01"},
    )
    assert res.status_code == 400


def test_batch_review_partial(loopback_client):
    _seed("mem_p1")
    _seed("mem_p2", status="approved")
    res = loopback_client.post(
        "/api/v1/memories/batch-review",
        json={"memory_ids": ["mem_p1", "mem_p2", "mem_missing"], "action": "approve"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["updated"] == ["mem_p1"]
    assert body["skipped"] == ["mem_p2"]
    assert body["not_found"] == ["mem_missing"]
    assert body["events"] == 1


def test_token_required_when_not_loopback():
    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="0.0.0.0", port=0, token="secret-token")
    client = TestClient(app)

    protected_routes = [
        ("GET", "/api/v1/memories"),
        ("POST", "/api/v1/memories/mem_x/review", {"action": "approve"}),
        ("POST", "/api/v1/memories/mem_x/edit", {"content": "updated"}),
        (
            "POST",
            "/api/v1/memories/batch-review",
            {"memory_ids": ["mem_x"], "action": "approve"},
        ),
    ]

    for method, path, *payload in protected_routes:
        kwargs = {"json": payload[0]} if payload else {}
        res = client.request(method, path, **kwargs)
        assert res.status_code == 401, (method, path, res.status_code)

        res = client.request(
            method, path, headers={"Authorization": "Bearer wrong"}, **kwargs
        )
        assert res.status_code == 401, (method, path, res.status_code)

        res = client.request(
            method, path, headers={"Authorization": "Bearer secret-token"}, **kwargs
        )
        assert res.status_code in (200, 404), (method, path, res.status_code)


def test_token_required_at_startup_even_loopback():
    """create_app must fail at startup without a token, even on loopback."""
    from obsidian_ai_hub.web import app as web_app

    with pytest.raises(RuntimeError):
        web_app.create_app(host="127.0.0.1", port=0, token="")


def test_resolve_memory_keep_both(loopback_client):
    # Seed approved target memory
    m_target = _make_candidate(
        "mem_target_1", status="approved", content="ターゲットの内容です"
    )
    # Seed candidate with target in suggestions
    m_cand = _make_candidate(
        "mem_candidate_1", status="candidate", content="候補の内容です"
    )
    m_cand["dedup_suggestions"] = [
        {
            "target_memory_id": "mem_target_1",
            "relation": "supersedes",
            "reason": "置換候補",
            "score": 0.90,
        }
    ]

    memory.save_all_memories([m_target, m_cand])

    res = loopback_client.post(
        "/api/v1/memories/mem_candidate_1/resolve",
        json={"action": "keep_both", "target_memory_id": "mem_target_1"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["candidate"]["status"] == "approved"
    assert body["candidate"]["reviewed_by"] == "user"
    assert body["target"]["status"] == "approved"
    assert body["target"]["content"] == "ターゲットの内容です"

    # Check candidate events
    events = memory.get_memory_events("mem_candidate_1")
    assert len(events) == 1
    assert events[0]["event_type"] == "approved"


def test_resolve_memory_replace_existing(loopback_client):
    m_target = _make_candidate(
        "mem_target_2", status="approved", content="古いターゲットの内容です"
    )
    m_target["tags"] = ["tagA"]
    m_target["evidence"] = [
        {"path": "noteA.md", "quote": "quoteA", "observed_at": "2026-07-01"}
    ]

    m_cand = _make_candidate(
        "mem_candidate_2", status="candidate", content="新しい候補の内容です"
    )
    m_cand["tags"] = ["tagB"]
    m_cand["evidence"] = [
        {"path": "noteB.md", "quote": "quoteB", "observed_at": "2026-07-13"}
    ]
    m_cand["dedup_suggestions"] = [
        {"target_memory_id": "mem_target_2", "relation": "supersedes"}
    ]
    m_cand["dedup_assessment"] = {
        "decision": "supersede",
        "target_memory_id": "mem_target_2",
        "target_fingerprint": compute_memory_fingerprint(m_target),
        "reason": "置換提案",
    }

    memory.save_all_memories([m_target, m_cand])

    res = loopback_client.post(
        "/api/v1/memories/mem_candidate_2/resolve",
        json={"action": "replace_existing", "target_memory_id": "mem_target_2"},
    )
    assert res.status_code == 200
    body = res.json()

    assert body["candidate"]["status"] == "rejected"
    assert body["target"]["status"] == "approved"
    assert body["target"]["content"] == "新しい候補の内容です"
    assert set(body["target"]["tags"]) == {"tagA", "tagB"}
    assert len(body["target"]["evidence"]) == 2

    # Check target events for diff
    target_events = memory.get_memory_events("mem_target_2")
    assert len(target_events) == 1
    assert target_events[0]["event_type"] == "edited"
    assert target_events[0]["changes"]["content"]["after"] == "新しい候補の内容です"

    # Check candidate events for rejection
    cand_events = memory.get_memory_events("mem_candidate_2")
    assert len(cand_events) == 1
    assert cand_events[0]["event_type"] == "rejected"


def test_resolve_memory_409_dedup_reassessment_required(loopback_client):
    m_target = _make_candidate(
        "mem_target_409", status="approved", content="ターゲット内容"
    )
    m_cand = _make_candidate(
        "mem_candidate_409", status="candidate", content="マージ候補内容"
    )
    m_cand["dedup_suggestions"] = [
        {"target_memory_id": "mem_target_409", "relation": "duplicate"}
    ]
    m_cand["dedup_assessment"] = {
        "decision": "merge",
        "target_memory_id": "mem_target_409",
        "integrated_content": "統合された内容",
    }

    memory.save_all_memories([m_target, m_cand])

    res = loopback_client.post(
        "/api/v1/memories/mem_candidate_409/resolve",
        json={
            "action": "merge_existing",
            "target_memory_id": "mem_target_409",
            "integrated_content": "統合された内容",
        },
    )
    assert res.status_code == 409
    body = res.json()
    assert body["detail"]["code"] == "dedup_reassessment_required"
    assert "月次メモリ保守で再判定します" in body["detail"]["message"]

    cand_detail = memory.get_memory("mem_candidate_409")
    assert cand_detail["status"] == "candidate"
    assert cand_detail["dedup_assessment"]["reassessment_required"] is True

    events = memory.get_memory_events("mem_candidate_409")
    assert any(e["event_type"] == "dedup_reassessment_required" for e in events)

    target_detail = memory.get_memory("mem_target_409")
    assert target_detail["status"] == "approved"
    assert target_detail["content"] == "ターゲット内容"


def test_resolve_memory_validation_errors(loopback_client):
    # Seed memories
    m_target = _make_candidate("mem_target_3", status="approved", content="既存")
    m_cand = _make_candidate("mem_candidate_3", status="candidate", content="候補")
    m_cand["dedup_suggestions"] = []  # Empty suggestions

    memory.save_all_memories([m_target, m_cand])

    # 1. target not in suggestions
    res = loopback_client.post(
        "/api/v1/memories/mem_candidate_3/resolve",
        json={"action": "keep_both", "target_memory_id": "mem_target_3"},
    )
    assert res.status_code == 400
    assert "not in candidate's suggestions" in res.json()["detail"]

    # 2. invalid action
    res = loopback_client.post(
        "/api/v1/memories/mem_candidate_3/resolve",
        json={"action": "invalid_action", "target_memory_id": "mem_target_3"},
    )
    assert res.status_code == 422  # Pydantic Validation Error for literal field


def test_reassess_memory_endpoint(loopback_client):
    # 1. 404 for unknown memory
    res = loopback_client.post("/api/v1/memories/mem_unknown/reassess")
    assert res.status_code == 404

    # 2. 400 for non-candidate memory
    _seed("mem_approved", status="approved")
    res = loopback_client.post("/api/v1/memories/mem_approved/reassess")
    assert res.status_code == 400

    # 3. 400 for ready candidate memory
    _seed("mem_ready_cand", status="candidate")
    res = loopback_client.post("/api/v1/memories/mem_ready_cand/reassess")
    assert res.status_code == 400

    # 4. 200 for candidate needing reassessment
    m_cand = _make_candidate("mem_reassess_cand", status="candidate", content="再判定対象内容")
    m_cand["dedup_assessment"] = {
        "decision": "merge",
        "target_memory_id": "mem_target_nonexistent",
        "reassessment_required": True,
    }
    memory.save_all_memories(memory.load_all_memories() + [m_cand])

    res = loopback_client.post("/api/v1/memories/mem_reassess_cand/reassess")
    assert res.status_code == 200
    body = res.json()
    assert body["memory_id"] == "mem_reassess_cand"
    assert "events" in body
    event_types = [e["event_type"] for e in body["events"]]
    assert "dedup_reassessment_requested" in event_types


def test_renew_memory_endpoint(loopback_client):
    from datetime import datetime, timezone, timedelta
    future_date = (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=30)).strftime("%Y-%m-%d")
    past_date = "2020-01-01"

    # 1. 404 for unknown memory
    res = loopback_client.post(
        "/api/v1/memories/mem_unknown/renew",
        json={"review_due_at": future_date},
    )
    assert res.status_code == 404

    # 2. 400 for non-expired memory (e.g. candidate / approved)
    _seed("mem_cand_renew", status="candidate")
    res = loopback_client.post(
        "/api/v1/memories/mem_cand_renew/renew",
        json={"review_due_at": future_date},
    )
    assert res.status_code == 400

    # 3. 400 when review_due_at is past/today
    _seed("mem_expired_1", status="expired")
    res = loopback_client.post(
        "/api/v1/memories/mem_expired_1/renew",
        json={"review_due_at": past_date},
    )
    assert res.status_code in (400, 422)

    # 4. Normal edit returns 400 when memory is expired
    res = loopback_client.post(
        "/api/v1/memories/mem_expired_1/edit",
        json={"content": "new content"},
    )
    assert res.status_code == 400

    # 5. 200 for expired memory with future review_due_at
    res = loopback_client.post(
        "/api/v1/memories/mem_expired_1/renew",
        json={
            "content": "renewed content",
            "review_due_at": future_date,
            "reason": "手動更新",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "approved"
    assert body["content"] == "renewed content"
    assert body["review_due_at"] == future_date

    event_types = [e["event_type"] for e in body["events"]]
    assert "renewed" in event_types


def test_create_memory_person_permanent(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    observed = (datetime.now(jst) - timedelta(days=2)).strftime("%Y-%m-%d")
    _seed_person()

    res = loopback_client.post(
        "/api/v1/memories",
        json={
            "content": "大瀧治子さんの夫は2026年11月2日に亡くなった。",
            "scope": "person",
            "kind": "episode",
            "person_ids": ["peo_a"],
            "topics": ["家族"],
            "tags": ["訃報"],
            "evidence": {
                "path": "summary/day/2026-11-02",
                "quote": "夫は2026年11月2日に亡くなった。",
                "observed_at": observed,
            },
            "stability": "stable",
            "memory_key": "ohtaki-haruko-husband-death",
            "valid_from": observed,
            "valid_until": None,
            "review_due_at": None,
            "review_policy": "permanent",
            "supersedes_memory_id": None,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["status"] == "approved"
    assert body["review_policy"] == "permanent"
    assert body["review_due_at"] is None
    assert body["valid_until"] is None
    assert body["valid_from"] == observed
    assert body["evidence"][0]["path"] == "summary/day/2026-11-02"
    assert body["people"] == [{"person_id": "peo_a", "display_name": "大瀧治子"}]
    assert [e["event_type"] for e in body["events"]] == ["created"]
    assert body["warnings"] == []


def test_create_successor_supersedes_expired_person_memory(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    observed = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    _seed_person()
    _seed_person_memory(
        "mem_old_hospitalized",
        status="expired",
        content="大瀧治子さんの夫は富士山病院に入院中である。",
        memory_key="ohtaki-haruko-husband-hospitalized",
    )

    res = loopback_client.post(
        "/api/v1/memories",
        json={
            "content": "大瀧治子さんの夫は2026年11月2日に亡くなった。あいネットホール春日でお別れの集いが行われた。",
            "scope": "person",
            "kind": "episode",
            "person_ids": ["peo_a"],
            "topics": ["家族"],
            "tags": ["訃報"],
            "evidence": {
                "path": "summary/day/2026-11-02",
                "quote": "夫は2026年11月2日に亡くなった。",
                "observed_at": observed,
            },
            "stability": "stable",
            "memory_key": "ohtaki-haruko-husband-death",
            "valid_from": observed,
            "review_policy": "permanent",
            "supersedes_memory_id": "mem_old_hospitalized",
        },
    )
    assert res.status_code == 201, res.text
    created = res.json()
    assert created["status"] == "approved"
    assert created["supersedes"] == "mem_old_hospitalized"
    assert created["review_policy"] == "permanent"

    old = loopback_client.get("/api/v1/memories/mem_old_hospitalized").json()
    assert old["status"] == "superseded"
    assert old["content"] == "大瀧治子さんの夫は富士山病院に入院中である。"
    expected_until = (datetime.strptime(observed, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    assert old["valid_until"] == expected_until
    assert any(
        e["event_type"] == "superseded"
        and e["changes"].get("superseded_by") == created["memory_id"]
        for e in old["events"]
    )

    # Retry is not allowed to create a second successor.
    retry = loopback_client.post(
        "/api/v1/memories",
        json={
            "content": "別の後継本文",
            "scope": "person",
            "kind": "episode",
            "person_ids": ["peo_a"],
            "evidence": {
                "path": "summary/day/2026-11-02",
                "quote": "再送",
                "observed_at": observed,
            },
            "valid_from": observed,
            "review_policy": "permanent",
            "supersedes_memory_id": "mem_old_hospitalized",
        },
    )
    assert retry.status_code == 409, retry.text
    detail = retry.json()["detail"]
    assert detail["code"] == "already_superseded"
    assert detail["successor_memory_id"] == created["memory_id"]

    # Person-scoped memories are not projected into the global approved.md.
    approved_md = memory.get_approved_memories_path()
    if approved_md.exists():
        text = approved_md.read_text(encoding="utf-8")
        assert created["content"] not in text
        assert old["content"] not in text


def test_create_memory_duplicate_returns_existing_id(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    observed = (datetime.now(jst) - timedelta(days=1)).strftime("%Y-%m-%d")
    payload = {
        "content": "同じ本文の記憶",
        "scope": "user",
        "kind": "fact",
        "person_ids": [],
        "evidence": {"quote": "同じ根拠", "observed_at": observed},
        "valid_from": observed,
    }
    first = loopback_client.post("/api/v1/memories", json=payload)
    assert first.status_code == 201, first.text
    second = loopback_client.post("/api/v1/memories", json=payload)
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "duplicate_memory"
    assert detail["existing_memory_id"] == first.json()["memory_id"]


def test_create_memory_same_key_different_content_warns(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    observed = (datetime.now(jst) - timedelta(days=1)).strftime("%Y-%m-%d")
    base = {
        "scope": "user",
        "kind": "fact",
        "person_ids": [],
        "evidence": {"quote": "根拠", "observed_at": observed},
        "valid_from": observed,
        "memory_key": "shared-key",
    }
    first = loopback_client.post(
        "/api/v1/memories", json={**base, "content": "一つ目の本文"}
    )
    assert first.status_code == 201, first.text
    second = loopback_client.post(
        "/api/v1/memories", json={**base, "content": "二つ目の本文"}
    )
    assert second.status_code == 201, second.text
    assert second.json()["warnings"]
    assert first.json()["memory_id"] in second.json()["warnings"][0]


def test_create_memory_rejects_non_expired_source_without_changes(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    observed = (datetime.now(jst) - timedelta(days=1)).strftime("%Y-%m-%d")
    _seed("mem_approved_source", status="approved", content="承認済み")
    before = memory.load_all_memories()

    res = loopback_client.post(
        "/api/v1/memories",
        json={
            "content": "後継本文",
            "scope": "user",
            "kind": "fact",
            "evidence": {"quote": "根拠", "observed_at": observed},
            "valid_from": observed,
            "supersedes_memory_id": "mem_approved_source",
        },
    )
    assert res.status_code == 409, res.text
    assert res.json()["detail"]["code"] == "source_not_expired"
    after = memory.load_all_memories()
    assert {m["memory_id"]: m["status"] for m in after} == {
        m["memory_id"]: m["status"] for m in before
    }


def test_renew_memory_appends_evidence(loopback_client):
    from datetime import datetime, timedelta, timezone

    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    future = (now + timedelta(days=30)).strftime("%Y-%m-%d")
    observed = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    _seed("mem_expired_evidence", status="expired")

    res = loopback_client.post(
        "/api/v1/memories/mem_expired_evidence/renew",
        json={
            "review_due_at": future,
            "evidence": {
                "path": "summary/day/2026-11-02",
                "quote": "再確認した根拠",
                "observed_at": observed,
            },
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["evidence"] == [
        {
            "path": "summary/day/2026-11-02",
            "quote": "再確認した根拠",
            "observed_at": observed,
        }
    ]


def test_get_memory_options(loopback_client):
    from obsidian_ai_hub.utils.topics import TOPIC_ENUM
    from obsidian_ai_hub.web.schemas import ALLOWED_KINDS

    res = loopback_client.get("/api/v1/memory-options")
    assert res.status_code == 200
    body = res.json()
    assert "kinds" in body
    assert "topics" in body
    assert body["topics"] == TOPIC_ENUM
    assert set(body["kinds"]) == ALLOWED_KINDS


def test_render_copilot_profile_success(loopback_client):
    with patch("obsidian_ai_hub.memory.render_copilot_profile") as mock_render:
        mock_render.return_value = ["copilot/AI_README.md", "copilot/core/values.md"]
        res = loopback_client.post("/api/v1/copilot-profile/render")
        assert res.status_code == 200
        body = res.json()
        assert body["updated_files"] == [
            "copilot/AI_README.md",
            "copilot/core/values.md",
        ]
        mock_render.assert_called_once()


def test_render_copilot_profile_failure(loopback_client):
    with patch(
        "obsidian_ai_hub.memory.render_copilot_profile",
        side_effect=ValueError("LLM Error"),
    ):
        res = loopback_client.post("/api/v1/copilot-profile/render")
        assert res.status_code == 500
        assert "Failed to render copilot profile: LLM Error" in res.json()["detail"]


def test_render_copilot_profile_token_protection():
    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="0.0.0.0", port=0, token="secret-token")
    client = TestClient(app)

    # 411/401 is returned when not authorized
    res = client.post("/api/v1/copilot-profile/render")
    assert res.status_code == 401

    with patch("obsidian_ai_hub.memory.render_copilot_profile") as mock_render:
        mock_render.return_value = []
        res = client.post(
            "/api/v1/copilot-profile/render",
            headers={"Authorization": "Bearer secret-token"},
        )
        assert res.status_code == 200
