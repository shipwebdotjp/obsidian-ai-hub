from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.planner import recurring, store, time_entries
from obsidian_ai_hub.web.app import create_app

FIXED_NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone(timedelta(hours=9)))


def _patch_now(monkeypatch):
    original = time_entries.normalize_now

    def fake(now=None):
        return original(now) if now is not None else FIXED_NOW

    monkeypatch.setattr(time_entries, "normalize_now", fake)


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _fake_external(start_date, end_date):
    return {
        "calendar_events": [
            {
                "title": "Appleイベント",
                "start": "2026-08-20T09:00:00",
                "end": "2026-08-20T10:00:00",
                "all_day": False,
            },
            {
                "title": "終日予定",
                "all_day": True,
                "start": "2026-08-20T00:00:00+09:00",
                "end": "2026-08-20T00:00:00+09:00",
            },
        ],
        "reminders": [{"title": "リマインダー", "due": "2026-08-20"}],
        "error": None,
    }


def _calendar_proposal():
    return store.create_proposal(
        kind="calendar",
        title="歯科検診",
        rationale="根拠",
        generation_source="daily_06:00",
        start_time="2026-08-26T10:00:00",
    )


def test_planner_timeline_merges_layers(test_memory_db_path, client):
    with (
        patch(
            "obsidian_ai_hub.web.services.planner.apple.get_external_data",
            side_effect=_fake_external,
        ),
        patch(
            "obsidian_ai_hub.web.services.planner.recurring.expand_recurring",
            return_value=[
                {
                    "title": "定期掃除",
                    "date": date(2026, 8, 20),
                    "category": 1,
                    "kind": "task",
                    "source": "recurring",
                }
            ],
        ),
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-08-19&end=2026-08-26"
        )

    assert response.status_code == 200
    data = response.json()
    assert len(data["apple_events"]) == 2
    assert data["apple_events"][0]["title"] == "Appleイベント"
    assert data["apple_events"][0]["start_time"] == "2026-08-20T09:00:00+09:00"
    assert data["apple_events"][1]["all_day"] is True
    assert data["apple_events"][1]["start_time"] == "2026-08-20T00:00:00+09:00"
    assert data["apple_events"][1]["end_time"] == "2026-08-20T00:00:00+09:00"
    assert data["apple_reminders"][0]["title"] == "リマインダー"
    assert data["recurring_events"][0]["title"] == "定期掃除"
    assert data["recurring_events"][0]["date"] == "2026-08-20"
    assert data["apple_error"] is None
    assert data["inbox_pending"] == []


def test_planner_apple_event_confirm_and_daily_totals(
    test_memory_db_path, client, monkeypatch
):
    _patch_now(monkeypatch)

    def fake_external(start_date, end_date):
        return {
            "calendar_events": [
                {
                    "title": "夜の睡眠",
                    "start": "2026-11-20T23:00:00+09:00",
                    "end": "2026-11-21T07:00:00+09:00",
                    "all_day": False,
                    "event_identifier": "apple-event-1",
                    "recurring": False,
                }
            ],
            "reminders": [],
            "error": None,
        }

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-21"
        )

    assert response.status_code == 200
    event = response.json()["apple_events"][0]
    assert event["source_ref"] == "apple:apple-event-1"
    assert event["status"] == "planned"

    payload = {
        "source_ref": event["source_ref"],
        "title": "夜の睡眠",
        "start_at": "2026-11-20T23:00:00+09:00",
        "end_at": "2026-11-21T07:00:00+09:00",
        "category_id": "c09",
    }
    response = client.post("/api/v1/planner/apple-events/confirm", json=payload)
    assert response.status_code == 201, response.text
    entry = response.json()["entry"]
    assert entry["source"] == "apple"
    assert entry["source_ref"] == event["source_ref"]
    assert entry["category_id"] == "c09"
    assert entry["category"] == "睡眠・昼寝"

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-21"
        )
    timeline = response.json()
    assert timeline["apple_events"][0]["status"] == "recorded"
    assert timeline["daily_totals"] == [
        {"date": "2026-11-20", "recorded_minutes": 60, "overlap_minutes": 0},
        {"date": "2026-11-21", "recorded_minutes": 420, "overlap_minutes": 0},
    ]

    duplicate = client.post("/api/v1/planner/apple-events/confirm", json=payload)
    assert duplicate.status_code == 409

    deleted = client.delete(f"/api/v1/planner/time-entries/{entry['entry_id']}")
    assert deleted.status_code == 204
    redo_payload = {
        **payload,
        "end_at": "2026-11-21T08:00:00+09:00",
    }
    redone = client.post(
        "/api/v1/planner/apple-events/confirm", json=redo_payload
    )
    assert redone.status_code == 201, redone.text
    assert redone.json()["entry"]["entry_id"] == entry["entry_id"]
    assert redone.json()["entry"]["end_at"] == "2026-11-21T08:00:00+09:00"


def test_planner_timeline_includes_proposed_proposals(test_memory_db_path, client):
    proposal = _calendar_proposal()
    with (
        patch(
            "obsidian_ai_hub.web.services.planner.apple.get_external_data",
            return_value={
                "calendar_events": [],
                "reminders": [],
                "error": None,
            },
        ),
        patch(
            "obsidian_ai_hub.web.services.planner.recurring.expand_recurring",
            return_value=[],
        ),
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-08-19&end=2026-08-26"
        )

    assert response.status_code == 200
    proposals = response.json()["ai_proposals"]
    assert any(p["proposal_id"] == proposal["proposal_id"] for p in proposals)


def test_planner_proposals_list_and_get(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.get("/api/v1/planner/proposals")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] >= 1
    assert any(
        p["proposal_id"] == proposal["proposal_id"] for p in data["items"]
    )

    response = client.get(f"/api/v1/planner/proposals/{proposal['proposal_id']}")
    assert response.status_code == 200
    assert response.json()["title"] == "歯科検診"

    response = client.get("/api/v1/planner/proposals/pp_missing")
    assert response.status_code == 404


def test_planner_proposal_delete_physically_removes_and_allows_recreate(
    test_memory_db_path, client
):
    proposal = _calendar_proposal()

    response = client.delete(f"/api/v1/planner/proposals/{proposal['proposal_id']}")
    assert response.status_code == 204
    assert response.content == b""
    assert (
        client.get(f"/api/v1/planner/proposals/{proposal['proposal_id']}").status_code
        == 404
    )
    listed = client.get("/api/v1/planner/proposals")
    assert all(p["proposal_id"] != proposal["proposal_id"] for p in listed.json()["items"])

    recreated = _calendar_proposal()
    assert recreated["proposal_id"] != proposal["proposal_id"]
    assert (
        client.get(f"/api/v1/planner/proposals/{recreated['proposal_id']}").status_code
        == 200
    )


def test_planner_proposal_delete_unknown_returns_404(test_memory_db_path, client):
    response = client.delete("/api/v1/planner/proposals/pp_missing")

    assert response.status_code == 404


@pytest.mark.parametrize("to_status", ["rejected", "promoted", "expired"])
def test_planner_proposal_delete_non_proposed_returns_409_and_keeps_row(
    test_memory_db_path, client, to_status
):
    proposal = _calendar_proposal()
    assert store.transition_status(proposal["proposal_id"], to_status=to_status) is True

    response = client.delete(f"/api/v1/planner/proposals/{proposal['proposal_id']}")

    assert response.status_code == 409
    assert store.get_proposal(proposal["proposal_id"])["status"] == to_status


def test_planner_proposal_update(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.patch(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}",
        json={"title": "歯科検診(変更)", "location": "駅前"},
    )
    assert response.status_code == 200
    assert response.json()["title"] == "歯科検診(変更)"
    assert response.json()["location"] == "駅前"


def test_planner_proposal_reject(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.post(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}/reject", json={}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"

    response = client.post(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}/reject", json={}
    )
    assert response.status_code == 409


def test_planner_proposal_reject_persists_reason(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.post(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}/reject",
        json={"reason": "not_now", "comment": "来月まで待つ"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "rejected"
    assert body["rejection_reason"] == "not_now"
    assert body["rejection_comment"] == "来月まで待つ"
    assert body["external_result"] is None
    fetched = store.get_proposal(proposal["proposal_id"])
    assert fetched["rejection_reason"] == "not_now"
    assert fetched["rejection_comment"] == "来月まで待つ"
    assert fetched["external_result"] is None


def test_planner_proposal_reject_accepts_unknown_reason_key(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.post(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}/reject",
        json={"reason": "下期に延期"},
    )
    assert response.status_code == 422


def test_planner_proposal_reject_without_reason_is_allowed(test_memory_db_path, client):
    proposal = _calendar_proposal()

    response = client.post(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}/reject",
        json={},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["rejection_reason"] is None
    assert body["rejection_comment"] is None


def test_planner_proposal_update_rejects_malformed_datetime(
    test_memory_db_path, client
):
    proposal = _calendar_proposal()

    response = client.patch(
        f"/api/v1/planner/proposals/{proposal['proposal_id']}",
        json={"start_time": "not-a-date"},
    )
    assert response.status_code == 422


def test_planner_timeline_range_limit(test_memory_db_path, client):
    with (
        patch(
            "obsidian_ai_hub.web.services.planner.apple.get_external_data",
            return_value={"calendar_events": [], "reminders": [], "error": None},
        ),
        patch(
            "obsidian_ai_hub.web.services.planner.recurring.expand_recurring",
            return_value=[],
        ),
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-01-01&end=2026-12-31"
        )

    assert response.status_code == 400


def test_planner_proposal_promote(test_memory_db_path, client):
    proposal = _calendar_proposal()
    with patch(
        "obsidian_ai_hub.web.services.planner.promote_service.promote_proposal",
        return_value={
            **store.get_proposal(proposal["proposal_id"]),
            "status": "promoted",
            "promoted_at": "2026-08-19T00:00:00+00:00",
        },
    ) as mock_promote:
        response = client.post(
            f"/api/v1/planner/proposals/{proposal['proposal_id']}/promote"
        )
        mock_promote.assert_called_once_with(proposal["proposal_id"])

    assert response.status_code == 200
    assert response.json()["status"] == "promoted"


def test_planner_generate(test_memory_db_path, client):
    with patch(
        "obsidian_ai_hub.web.services.planner.suggest.generate_proposals",
        return_value=[_calendar_proposal()],
    ) as mock_generate:
        response = client.post("/api/v1/planner/generate")

    assert response.status_code == 200
    data = response.json()
    assert data["generated"] == 1
    assert data["proposals"][0]["kind"] == "calendar"
    mock_generate.assert_called_once_with(source="manual")

def test_planner_time_entry_crud_and_timeline(test_memory_db_path, client, monkeypatch):
    _patch_now(monkeypatch)
    payload = {
        "title": "開発",
        "category_id": "c01",
        "start_at": "2026-11-22T09:00:00+09:00",
        "end_at": "2026-11-22T10:30:00+09:00",
        "note": "週ビュー",
    }
    response = client.post("/api/v1/planner/time-entries", json=payload)
    assert response.status_code == 201
    created = response.json()
    entry = created["entry"]
    assert entry["entry_id"].startswith("pte_")
    assert entry["title"] == "開発"
    assert entry["source"] == "manual"
    assert created["overlaps"] == []

    overlap_payload = {
        "title": "調査",
        "category_id": "c02",
        "start_at": "2026-11-22T10:00:00+09:00",
        "end_at": "2026-11-22T11:00:00+09:00",
    }
    response = client.post("/api/v1/planner/time-entries", json=overlap_payload)
    assert response.status_code == 201
    second = response.json()
    assert [item["entry_id"] for item in second["overlaps"]] == [
        entry["entry_id"]
    ]

    response = client.patch(
        f"/api/v1/planner/time-entries/{entry['entry_id']}",
        json={"title": "開発2", "end_at": "2026-11-22T10:00:00+09:00"},
    )
    assert response.status_code == 200
    assert response.json()["entry"]["title"] == "開発2"

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-22&end=2026-11-22"
        )
    assert response.status_code == 200
    timeline = response.json()
    assert len(timeline["time_entries"]) == 2
    assert timeline["daily_totals"] == [
        {"date": "2026-11-22", "recorded_minutes": 120, "overlap_minutes": 0}
    ]

    response = client.delete(f"/api/v1/planner/time-entries/{entry['entry_id']}")
    assert response.status_code == 204
    response = client.delete(f"/api/v1/planner/time-entries/{entry['entry_id']}")
    assert response.status_code == 404


def test_planner_time_entry_validation_errors(test_memory_db_path, client, monkeypatch):
    _patch_now(monkeypatch)
    base = {
        "title": "開発",
        "start_at": "2026-11-22T09:00:00+09:00",
        "end_at": "2026-11-22T09:04:00+09:00",
    }
    assert client.post("/api/v1/planner/time-entries", json=base).status_code == 400

    future = {
        "title": "未来",
        "start_at": "2026-11-22T13:00:00+09:00",
        "end_at": "2026-11-22T14:00:00+09:00",
    }
    assert (
        client.post("/api/v1/planner/time-entries", json=future).status_code == 400
    )

    near_future = {
        "title": "直後",
        "start_at": "2026-11-22T11:55:00+09:00",
        "end_at": "2026-11-22T12:04:00+09:00",
    }
    response = client.post("/api/v1/planner/time-entries", json=near_future)
    assert response.status_code == 201, response.json()

    cross_day = {
        "title": "日またぎ",
        "start_at": "2026-11-22T23:00:00+09:00",
        "end_at": "2026-11-23T01:00:00+09:00",
    }
    assert (
        client.post("/api/v1/planner/time-entries", json=cross_day).status_code
        == 400
    )


def test_planner_skip_and_restore_recurring(test_memory_db_path, client, monkeypatch):
    _patch_now(monkeypatch)
    occurrence = {
        "title": "礼拝",
        "date": date(2026, 12, 1),
        "category": 2,
        "kind": "event",
        "source": "recurring",
        "rule_id": "worship",
        "source_ref": "worship:2026-12-01",
        "auto_record": True,
        "start_time": "2026-12-01T10:00:00+09:00",
        "end_time": "2026-12-01T11:00:00+09:00",
        "all_day": False,
    }
    with patch(
        "obsidian_ai_hub.web.services.planner.recurring.expand_recurring",
        return_value=[occurrence],
    ):
        response = client.post(
            "/api/v1/planner/time-entries/skip",
            json={
                "source": "recurring",
                "source_ref": "worship:2026-12-01",
            },
        )
    assert response.status_code == 200
    skipped = response.json()
    assert skipped["status"] == "skipped"

    response = client.post(
        f"/api/v1/planner/time-entries/{skipped['entry_id']}/restore"
    )
    assert response.status_code == 200
    assert response.json() == {"entry": None, "deleted": True}


def test_planner_timeline_recurring_status(test_memory_db_path, client):
    occurrence = {
        "title": "礼拝",
        "date": date(2026, 11, 15),
        "category": 2,
        "kind": "event",
        "source": "recurring",
        "rule_id": "worship",
        "source_ref": "worship:2026-11-15",
        "auto_record": True,
        "start_time": "2026-11-15T10:00:00+09:00",
        "end_time": "2026-11-15T11:00:00+09:00",
        "all_day": False,
    }
    time_entries.upsert_skipped_recurring(
        source_ref=occurrence["source_ref"],
        title=occurrence["title"],
        start_at=occurrence["start_time"],
        end_at=occurrence["end_time"],
    )
    skipped_rows = time_entries.list_entries(
        date(2026, 11, 15),
        date(2026, 11, 15),
        statuses=("recorded", "skipped"),
    )
    assert len(skipped_rows) == 1
    # Restore the past occurrence so the timeline reports it as recorded.
    time_entries.restore_entry(
        skipped_rows[0]["entry_id"],
        now=datetime(2026, 11, 22, 12, 0, tzinfo=timezone(timedelta(hours=9))),
    )

    with (
        patch(
            "obsidian_ai_hub.web.services.planner.apple.get_external_data",
            side_effect=_fake_external,
        ),
        patch(
            "obsidian_ai_hub.web.services.planner.recurring.expand_recurring",
            return_value=[occurrence],
        ),
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-15&end=2026-11-15"
        )
    assert response.status_code == 200
    data = response.json()
    assert data["recurring_events"][0]["status"] == "recorded"
    assert data["recurring_events"][0]["auto_record"] is True
    assert len(data["time_entries"]) == 1
    assert data["time_entries"][0]["source"] == "recurring"


def _seed_activity(day: str, time_text: str, category: str) -> None:
    from obsidian_ai_hub.activity import segment_store as activity_store

    activity_store.add_segment(
        activity_date=day,
        start_at=f"{day}T{time_text}:00",
        category=category,
        summary=f"{category}の作業",
    )


def test_planner_timeline_includes_activity_candidates(
    test_memory_db_path, client, monkeypatch
):
    from obsidian_ai_hub.planner import activity_candidates

    fixed_now = datetime(2026, 11, 20, 18, 0, tzinfo=timezone(timedelta(hours=9)))
    monkeypatch.setattr(
        activity_candidates, "_normalize_now", lambda now=None: fixed_now
    )
    _seed_activity("2026-11-20", "09:00", "開発")
    _seed_activity("2026-11-20", "09:15", "開発")

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert response.status_code == 200
    candidates = response.json()["activity_candidates"]
    assert len(candidates) == 2
    candidate = candidates[0]
    assert candidate["category"] == "開発"
    assert candidate["start_at"] == "2026-11-20T09:00:00+09:00"
    assert candidate["end_at"] == "2026-11-20T09:15:00+09:00"

    response = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/confirm",
        json={"title": "開発（確定）"},
    )
    assert response.status_code == 201
    entry = response.json()["entry"]
    assert entry["source"] == "activity"
    assert entry["source_ref"] == candidate["candidate_id"]
    assert entry["title"] == "開発（確定）"
    assert entry["status"] == "recorded"

    response = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/confirm",
        json={},
    )
    assert response.status_code == 409

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    remaining = response.json()["activity_candidates"]
    assert [item["candidate_id"] for item in remaining] == [
        candidates[1]["candidate_id"]
    ]


def test_planner_activity_candidate_dismiss(
    test_memory_db_path, client, monkeypatch
):
    from obsidian_ai_hub.planner import activity_candidates

    fixed_now = datetime(2026, 11, 20, 18, 0, tzinfo=timezone(timedelta(hours=9)))
    monkeypatch.setattr(
        activity_candidates, "_normalize_now", lambda now=None: fixed_now
    )
    _seed_activity("2026-11-20", "14:00", "調査・リサーチ")
    _seed_activity("2026-11-20", "14:15", "調査・リサーチ")

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    candidate = response.json()["activity_candidates"][0]

    response = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/dismiss"
    )
    assert response.status_code == 200
    skipped = response.json()
    assert skipped["status"] == "skipped"
    assert skipped["source"] == "activity"

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    remaining = response.json()["activity_candidates"]
    assert len(remaining) == 1
    assert candidate["candidate_id"] not in [item["candidate_id"] for item in remaining]

    response = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/dismiss"
    )
    assert response.status_code == 409


def test_planner_time_template_crud(test_memory_db_path, client):
    response = client.post(
        "/api/v1/planner/time-templates",
        json={
            "title": "開発",
            "category_id": "c01",
            "default_duration_min": 90,
            "color": "blue",
        },
    )
    assert response.status_code == 201
    template = response.json()
    assert template["template_id"].startswith("ptm_")
    assert template["default_duration_min"] == 90

    response = client.get("/api/v1/planner/time-templates")
    assert response.status_code == 200
    assert [t["template_id"] for t in response.json()["templates"]] == [
        template["template_id"]
    ]

    response = client.patch(
        f"/api/v1/planner/time-templates/{template['template_id']}",
        json={"default_duration_min": 30, "archived": True},
    )
    assert response.status_code == 200
    assert response.json()["default_duration_min"] == 30
    assert response.json()["archived"] is True
    assert client.get("/api/v1/planner/time-templates").json()["templates"] == []

    response = client.delete(
        f"/api/v1/planner/time-templates/{template['template_id']}"
    )
    assert response.status_code == 204
    response = client.delete(
        f"/api/v1/planner/time-templates/{template['template_id']}"
    )
    assert response.status_code == 404

    response = client.post(
        "/api/v1/planner/time-templates",
        json={"title": "不正", "default_duration_min": 7},
    )
    assert response.status_code == 400


def test_planner_time_plan_confirm_and_unlink(test_memory_db_path, client, monkeypatch):
    fixed_now = datetime(2026, 11, 22, 12, 0, tzinfo=timezone(timedelta(hours=9)))
    original_now = time_entries.normalize_now

    def fake_now(now=None):
        return original_now(now) if now is not None else fixed_now

    monkeypatch.setattr(time_entries, "normalize_now", fake_now)

    response = client.post(
        "/api/v1/planner/time-plans",
        json={
            "title": "開発",
            "category_id": "c01",
            "start_at": "2026-11-20T09:00:00+09:00",
            "end_at": "2026-11-20T10:00:00+09:00",
        },
    )
    assert response.status_code == 201
    plan = response.json()
    assert plan["status"] == "planned"

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    timeline = response.json()
    assert [p["plan_id"] for p in timeline["time_plans"]] == [plan["plan_id"]]
    assert timeline["time_templates"] == []

    response = client.post(
        f"/api/v1/planner/time-plans/{plan['plan_id']}/confirm",
        json={"title": "開発（実績）", "end_at": "2026-11-20T10:15:00+09:00"},
    )
    assert response.status_code == 200
    confirmed = response.json()
    assert confirmed["plan"]["status"] == "done"
    assert confirmed["entry"]["source"] == "plan"
    assert confirmed["entry"]["source_ref"] == plan["plan_id"]

    response = client.post(
        f"/api/v1/planner/time-plans/{plan['plan_id']}/confirm", json={}
    )
    assert response.status_code == 409

    response = client.delete(f"/api/v1/planner/time-plans/{plan['plan_id']}")
    assert response.status_code == 409

    response = client.delete(
        f"/api/v1/planner/time-entries/{confirmed['entry']['entry_id']}"
    )
    assert response.status_code == 204
    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_fake_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    timeline = response.json()
    assert timeline["time_entries"] == []
    assert timeline["time_plans"][0]["status"] == "planned"
    assert timeline["time_plans"][0]["record_entry_id"] is None


def test_planner_time_plan_skip(test_memory_db_path, client):
    response = client.post(
        "/api/v1/planner/time-plans",
        json={
            "title": "未来",
            "start_at": "2026-11-23T09:00:00+09:00",
            "end_at": "2026-11-23T10:00:00+09:00",
        },
    )
    assert response.status_code == 201
    plan = response.json()
    response = client.post(f"/api/v1/planner/time-plans/{plan['plan_id']}/skip")
    assert response.status_code == 200
    assert response.json()["status"] == "skipped"
    response = client.post(f"/api/v1/planner/time-plans/{plan['plan_id']}/skip")
    assert response.status_code == 409
    response = client.delete(f"/api/v1/planner/time-plans/{plan['plan_id']}")
    assert response.status_code == 204

    response = client.post(
        "/api/v1/planner/time-plans",
        json={
            "title": "不正",
            "start_at": "2026-11-23T09:00:00+09:00",
            "end_at": "2026-11-23T09:04:00+09:00",
        },
    )
    assert response.status_code == 400


def test_planner_category_crud_and_timeline_colors(
    test_memory_db_path, client, monkeypatch
):
    _patch_now(monkeypatch)

    response = client.get("/api/v1/categories")
    assert response.status_code == 200
    defaults = response.json()["categories"]
    assert len(defaults) == 13
    assert defaults[0]["category_id"] == "c01"
    assert defaults[-1]["is_fallback"] is True

    ids = [category["category_id"] for category in defaults]
    response = client.post(
        "/api/v1/categories/reorder",
        json={"category_ids": [ids[-1], *ids[:-1]]},
    )
    assert response.status_code == 200
    reordered = response.json()["categories"]
    assert reordered[0]["category_id"] == ids[-1]

    response = client.post(
        "/api/v1/categories/reorder",
        json={"category_ids": ids[:2]},
    )
    assert response.status_code == 400

    response = client.post(
        "/api/v1/categories",
        json={"name": "勉強会", "color": "#0EA5E9"},
    )
    assert response.status_code == 201
    created = response.json()
    assert created["category_id"] == "c14"
    assert created["color"] == "#0ea5e9"

    response = client.patch(
        "/api/v1/categories/c14", json={"name": "勉強会2"}
    )
    assert response.status_code == 200
    assert response.json()["name"] == "勉強会2"

    response = client.post(
        "/api/v1/planner/time-entries",
        json={
            "title": "勉強会",
            "category_id": "c14",
            "start_at": "2026-11-22T09:00:00+09:00",
            "end_at": "2026-11-22T10:00:00+09:00",
        },
    )
    assert response.status_code == 201, response.text
    entry = response.json()["entry"]
    assert entry["category_id"] == "c14"
    assert entry["category"] == "勉強会2"
    assert entry["category_color"] == "#0ea5e9"

    response = client.get(
        "/api/v1/planner/timeline?start=2026-11-22&end=2026-11-22"
    )
    assert response.status_code == 200
    timeline = response.json()
    assert any(
        category["category_id"] == "c14" for category in timeline["categories"]
    )
    assert timeline["time_entries"][0]["category_color"] == "#0ea5e9"

    response = client.delete("/api/v1/categories/c14")
    assert response.status_code == 204
    response = client.get("/api/v1/categories")
    assert any(
        category["category_id"] == "c14" and category["archived"]
        for category in response.json()["categories"]
    )

    response = client.delete("/api/v1/categories/c13")
    assert response.status_code == 409
