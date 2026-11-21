from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.web.app import create_app

JST = ZoneInfo("Asia/Tokyo")


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


@pytest.fixture
def seed_people(test_memory_db_path):
    conn = get_db_connection()
    with conn:
        cursor = conn.cursor()
        cursor.executemany(
            "INSERT INTO people (person_id, display_name, normalized_name) VALUES (?, ?, ?)",
            [
                ("peo_taro", "山田 太郎", "山田太郎"),
                ("peo_hanako", "鈴木 花子", "鈴木花子"),
                ("peo_jiro", "佐藤 次郎", "佐藤次郎"),
                ("peo_shiro", "高橋 四郎", "高橋四郎"),
            ],
        )
        cursor.execute(
            "INSERT INTO person_aliases (normalized_name, person_id, display_name) VALUES (?, ?, ?)",
            ("タロウ", "peo_taro", "タロウ"),
        )
    conn.close()


def _relation_type_id(client: TestClient, slug: str) -> str:
    res = client.get("/api/v1/person-relation-types")
    assert res.status_code == 200
    return next(t["relation_type_id"] for t in res.json() if t["slug"] == slug)


def _create_relation(
    client: TestClient,
    *,
    person_id: str,
    subject_person_id: str,
    object_person_id: str,
    relation_type_id: str,
    started_on: str | None = None,
    ended_on: str | None = None,
    note: str | None = None,
    evidence: bool = False,
) -> dict:
    body = {
        "subject_person_id": subject_person_id,
        "object_person_id": object_person_id,
        "relation_type_id": relation_type_id,
        "started_on": started_on,
        "ended_on": ended_on,
        "note": note,
        "initial_evidence": (
            [
                {
                    "source_type": "manual",
                    "quote": "確認済み",
                    "note": "テスト根拠",
                }
            ]
            if evidence
            else []
        ),
    }
    res = client.post(f"/api/v1/people/{person_id}/relations", json=body)
    assert res.status_code == 201, res.text
    return res.json()["relation"]


def test_list_relations_filters_pagination_and_detail(client, seed_people):
    parent_type = _relation_type_id(client, "parent-child")
    friend_type = _relation_type_id(client, "friend")
    colleague_type = _relation_type_id(client, "colleague")
    spouse_type = _relation_type_id(client, "spouse")

    today = datetime.now(JST).date()
    active_start = (today - timedelta(days=10)).isoformat()
    active_end = (today + timedelta(days=10)).isoformat()
    upcoming_start = (today + timedelta(days=10)).isoformat()
    ended_start = (today - timedelta(days=20)).isoformat()
    ended_end = (today - timedelta(days=10)).isoformat()

    active_rel = _create_relation(
        client,
        person_id="peo_taro",
        subject_person_id="peo_taro",
        object_person_id="peo_hanako",
        relation_type_id=parent_type,
        started_on=active_start,
        ended_on=active_end,
        note="継続中",
        evidence=True,
    )
    upcoming_rel = _create_relation(
        client,
        person_id="peo_hanako",
        subject_person_id="peo_hanako",
        object_person_id="peo_jiro",
        relation_type_id=friend_type,
        started_on=upcoming_start,
    )
    ended_rel = _create_relation(
        client,
        person_id="peo_jiro",
        subject_person_id="peo_jiro",
        object_person_id="peo_shiro",
        relation_type_id=colleague_type,
        started_on=ended_start,
        ended_on=ended_end,
    )
    undated_rel = _create_relation(
        client,
        person_id="peo_shiro",
        subject_person_id="peo_shiro",
        object_person_id="peo_taro",
        relation_type_id=spouse_type,
    )

    # Cross-person list includes all four and is ordered by updated_at desc.
    res = client.get("/api/v1/person-relations")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] >= 4
    ids = {item["relation_id"] for item in data["items"]}
    assert {active_rel["relation_id"], upcoming_rel["relation_id"], ended_rel["relation_id"], undated_rel["relation_id"]} <= ids
    active_item = next(i for i in data["items"] if i["relation_id"] == active_rel["relation_id"])
    assert active_item["subject"]["display_name"] == "山田 太郎"
    assert active_item["object"]["display_name"] == "鈴木 花子"
    assert active_item["evidence_count"] == 1
    assert active_item["status"] == "active"

    # Person filter matches either endpoint.
    res = client.get("/api/v1/person-relations", params={"person_id": "peo_hanako"})
    assert res.status_code == 200
    person_ids = {
        p
        for item in res.json()["items"]
        for p in (item["subject"]["person_id"], item["object"]["person_id"])
    }
    assert "peo_hanako" in person_ids
    assert res.json()["total"] == 2

    # Name query matches aliases.
    res = client.get("/api/v1/person-relations", params={"q": "タロウ"})
    assert res.status_code == 200
    assert res.json()["total"] == 2

    # Relation type filter.
    res = client.get(
        "/api/v1/person-relations",
        params={"relation_type_id": friend_type},
    )
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["relation_id"] == upcoming_rel["relation_id"]

    # Status filters.
    for status, expected_ids in (
        ("active", {active_rel["relation_id"]}),
        ("upcoming", {upcoming_rel["relation_id"]}),
        ("ended", {ended_rel["relation_id"]}),
        ("undated", {undated_rel["relation_id"]}),
    ):
        res = client.get("/api/v1/person-relations", params={"status": status})
        assert res.status_code == 200
        assert {i["relation_id"] for i in res.json()["items"]} == expected_ids

    # Period overlap: active overlaps; ended does not. Undated is unbounded.
    res = client.get(
        "/api/v1/person-relations",
        params={
            "from": (today - timedelta(days=5)).isoformat(),
            "to": (today + timedelta(days=5)).isoformat(),
        },
    )
    assert res.status_code == 200
    period_ids = {i["relation_id"] for i in res.json()["items"]}
    assert active_rel["relation_id"] in period_ids
    assert ended_rel["relation_id"] not in period_ids
    assert undated_rel["relation_id"] in period_ids

    # Pagination.
    res = client.get("/api/v1/person-relations", params={"limit": 1, "offset": 0})
    assert res.status_code == 200
    first_page = res.json()
    assert len(first_page["items"]) == 1
    res = client.get("/api/v1/person-relations", params={"limit": 1, "offset": 1})
    assert res.status_code == 200
    assert res.json()["items"][0]["relation_id"] != first_page["items"][0]["relation_id"]

    # Detail includes evidence.
    res = client.get(f"/api/v1/person-relations/{active_rel['relation_id']}")
    assert res.status_code == 200
    detail = res.json()
    assert detail["relation_id"] == active_rel["relation_id"]
    assert len(detail["evidence"]) == 1
    assert detail["relation_type"]["slug"] == "parent-child"


def test_inactive_relation_types_are_hidden_by_default(client, seed_people):
    custom = client.post(
        "/api/v1/person-relation-types",
        json={
            "slug": "custom-inactive",
            "forward_label": "特別な関係",
            "reverse_label": "特別な関係",
            "directionality": "symmetric",
        },
    )
    assert custom.status_code == 201
    type_id = custom.json()["relation_type_id"]
    rel = _create_relation(
        client,
        person_id="peo_taro",
        subject_person_id="peo_taro",
        object_person_id="peo_hanako",
        relation_type_id=type_id,
    )
    res = client.patch(
        f"/api/v1/person-relation-types/{type_id}",
        json={"is_active": False},
    )
    assert res.status_code == 200

    res = client.get("/api/v1/person-relations")
    assert res.status_code == 200
    assert rel["relation_id"] not in {i["relation_id"] for i in res.json()["items"]}

    res = client.get(
        "/api/v1/person-relations",
        params={"include_inactive_types": True},
    )
    assert res.status_code == 200
    assert rel["relation_id"] in {i["relation_id"] for i in res.json()["items"]}


def test_list_relations_validation(client, seed_people):
    res = client.get("/api/v1/person-relations", params={"person_id": "missing"})
    assert res.status_code == 404

    res = client.get("/api/v1/person-relations", params={"from": "not-a-date"})
    assert res.status_code == 400

    res = client.get("/api/v1/person-relations", params={"status": "bogus"})
    assert res.status_code == 422

    res = client.get("/api/v1/person-relations/rel_missing")
    assert res.status_code == 404
