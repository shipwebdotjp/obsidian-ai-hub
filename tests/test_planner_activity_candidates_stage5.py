from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.activity import store as activity_store
from obsidian_ai_hub.planner import activity_candidates
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app

JST = timezone(timedelta(hours=9))
FIXED_NOW = datetime(2026, 11, 20, 18, 0, tzinfo=JST)


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _write_pilot(day: str, start_hour: int, start_minute: int, minutes: int):
    pilot_dir = Path(app_config.ACTIVITY_PILOT_DIR)
    pilot_dir.mkdir(parents=True, exist_ok=True)
    base = datetime(2026, 11, 20, start_hour, start_minute, tzinfo=JST)
    lines = []
    for index in range(minutes + 1):
        moment = base + timedelta(minutes=index)
        lines.append(
            json.dumps(
                {
                    "sampled_at": moment.isoformat(),
                    "app_name": "Code",
                    "window_title": "main.py",
                    "idle_seconds": 1,
                    "is_locked": False,
                }
            )
        )
    target = pilot_dir / f"{day}.jsonl"
    existing = target.read_text(encoding="utf-8") if target.exists() else ""
    target.write_text(existing + "\n".join(lines) + "\n", encoding="utf-8")


def _bind_now(monkeypatch):
    monkeypatch.setattr(
        activity_candidates, "_normalize_now", lambda now=None: FIXED_NOW
    )


def _empty_external(*_args, **_kwargs):
    return {"calendar_events": [], "reminders": [], "error": None}


def test_timeline_uses_coarse_pilot_candidate_and_confirm_contract(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 9, 0, 20)
    activity_store.add_activity(
        activity_date="2026-11-20",
        occurred_at="2026-11-20T09:00:00+09:00",
        app_name="Code",
        window_title="main.py",
        category="開発",
        summary="実装作業",
    )
    activity_store.add_activity(
        activity_date="2026-11-20",
        occurred_at="2026-11-20T09:15:00+09:00",
        app_name="Code",
        window_title="main.py",
        category="開発",
        summary="実装作業を継続",
    )
    logs_before = len(activity_store.get_activities_by_date("2026-11-20"))

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        initial = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert initial.status_code == 200
    candidates = initial.json()["activity_candidates"]
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["candidate_id"].startswith("act_2026-11-20_0900_")
    assert candidate["category_id"] == "c01"
    assert candidate["category"] == "開発"
    assert candidate["title"] == "開発"
    assert candidate["status"] == "known"
    assert candidate["confidence"] == "high"
    assert candidate["concurrent_activities"] == []
    assert candidate["background_info"] == []
    assert len(candidate["evidence"]["screen"]) == 2
    assert candidate["evidence"]["pc"]["short_switch_count"] == 0
    assert "camera_unused" in candidate["evidence"]["unknown_reasons"]
    assert candidate["start_at"] == "2026-11-20T09:00:00+09:00"
    assert candidate["end_at"] == "2026-11-20T09:35:00+09:00"

    confirm = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/confirm",
        json={
            "title": "学習（本人確認）",
            "category_id": "c07",
            "start_at": candidate["start_at"],
            "end_at": candidate["end_at"],
        },
    )
    assert confirm.status_code == 201
    entry = confirm.json()["entry"]
    assert entry["source"] == "activity"
    assert entry["source_ref"] == candidate["candidate_id"]
    assert entry["title"] == "学習（本人確認）"
    assert entry["category_id"] == "c07"
    assert entry["status"] == "recorded"
    assert "concurrent_activities" not in entry
    assert "background_info" not in entry

    duplicate = client.post(
        f"/api/v1/planner/activity-candidates/{candidate['candidate_id']}/confirm",
        json={},
    )
    assert duplicate.status_code == 409
    assert len(activity_store.get_activities_by_date("2026-11-20")) == logs_before

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        after = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert after.json()["activity_candidates"] == []


def test_unknown_candidate_requires_explicit_category_and_title(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 14, 0, 20)

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    candidate = response.json()["activity_candidates"][0]
    assert candidate["status"] == "unknown"
    assert candidate["category_id"] is None
    assert candidate["category"] == "未確定"
    assert "no_screen_annotation" in candidate["evidence"]["unknown_reasons"]
    assert "camera_unused" in candidate["evidence"]["unknown_reasons"]

    candidate_id = candidate["candidate_id"]
    missing_category = client.post(
        f"/api/v1/planner/activity-candidates/{candidate_id}/confirm",
        json={"title": "読書"},
    )
    assert missing_category.status_code == 400
    missing_title = client.post(
        f"/api/v1/planner/activity-candidates/{candidate_id}/confirm",
        json={"title": "", "category_id": "c05"},
    )
    assert missing_title.status_code == 400
    invalid_category = client.post(
        f"/api/v1/planner/activity-candidates/{candidate_id}/confirm",
        json={"title": "読書", "category_id": "nope"},
    )
    assert invalid_category.status_code == 400
    assert activity_candidates.find_candidate(candidate_id) is not None

    confirmed = client.post(
        f"/api/v1/planner/activity-candidates/{candidate_id}/confirm",
        json={"title": "読書", "category_id": "c05"},
    )
    assert confirmed.status_code == 201
    entry = confirmed.json()["entry"]
    assert entry["source_ref"] == candidate_id
    assert entry["title"] == "読書"
    assert entry["category_id"] == "c05"


def test_dismiss_unknown_candidate_and_restore_contract(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 14, 0, 20)

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    candidate = response.json()["activity_candidates"][0]
    candidate_id = candidate["candidate_id"]

    dismissed = client.post(
        f"/api/v1/planner/activity-candidates/{candidate_id}/dismiss"
    )
    assert dismissed.status_code == 200
    skipped = dismissed.json()
    assert skipped["status"] == "skipped"
    assert skipped["source"] == "activity"
    assert skipped["source_ref"] == candidate_id

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        hidden = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert hidden.json()["activity_candidates"] == []

    restored = client.post(
        f"/api/v1/planner/time-entries/{skipped['entry_id']}/restore"
    )
    assert restored.status_code == 200
    assert restored.json()["deleted"] is True

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        visible_again = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert [item["candidate_id"] for item in visible_again.json()["activity_candidates"]] == [
        candidate_id
    ]


def _write_daily_camera_fact_day(
    day: str,
    *,
    frame_id: str,
    captured_at: str,
    person_present: str,
    object_use: dict | None = None,
) -> Path:
    facts_dir = Path(app_config.ACTIVITY_CAMERA_FACTS_DIR)
    facts_dir.mkdir(parents=True, exist_ok=True)
    path = facts_dir / f"{day}.jsonl"
    record = {
        "frame_id": frame_id,
        "captured_at": captured_at,
        "image_path": f"screenshots/{day.replace('-', '/')}/camera_{day}_09-05-00.jpg",
        "status": "done",
        "facts": {
            "person_present": person_present,
            "object_use": object_use
            or {
                "smartphone": "not_visible",
                "tablet": "in_use",
                "tableware": "not_visible",
                "book_paper": "not_visible",
            },
            "head_direction": "hand",
        },
        "provenance": {
            "provider": "ollama",
            "model": "d3:4b",
            "prompt_version": "facts-v2",
            "attempt": 1,
            "latency_seconds": 12.0,
            "usage": {},
            "list_cost_usd": None,
        },
        "error": None,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def test_timeline_uses_daily_camera_facts_as_readonly_evidence(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 9, 0, 20)
    activity_store.add_activity(
        activity_date="2026-11-20",
        occurred_at="2026-11-20T09:00:00+09:00",
        app_name="Code",
        window_title="main.py",
        category="開発",
        summary="実装作業",
    )
    facts_path = _write_daily_camera_fact_day(
        "2026-11-20",
        frame_id="2026-11-20T09:05:00+09:00",
        captured_at="2026-11-20T09:05:00+09:00",
        person_present="present",
    )
    facts_before = facts_path.read_bytes()
    logs_before = len(activity_store.get_activities_by_date("2026-11-20"))

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert response.status_code == 200
    candidate = response.json()["activity_candidates"][0]
    assert candidate["status"] == "known"
    assert candidate["confidence"] == "high"
    assert candidate["evidence"]["camera"] == [
        {
            "observed_at": "2026-11-20T09:05:00+09:00",
            "frame_id": "2026-11-20T09:05:00+09:00",
            "person_present": "present",
            "object_use": {
                "smartphone": "not_visible",
                "tablet": "in_use",
                "tableware": "not_visible",
                "book_paper": "not_visible",
            },
            "in_use_objects": ["tablet"],
        }
    ]
    assert candidate["concurrent_activities"] == [
        {
            "object": "tablet",
            "label": "タブレット操作",
            "state": "in_use",
            "source": "camera_facts",
            "observed_at": "2026-11-20T09:05:00+09:00",
        }
    ]
    assert "head_direction" not in json.dumps(candidate, ensure_ascii=False)
    assert facts_path.read_bytes() == facts_before
    assert len(activity_store.get_activities_by_date("2026-11-20")) == logs_before


def test_timeline_marks_daily_camera_absent_conflict_without_auto_record(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 9, 0, 20)
    activity_store.add_activity(
        activity_date="2026-11-20",
        occurred_at="2026-11-20T09:00:00+09:00",
        app_name="Code",
        window_title="main.py",
        category="開発",
        summary="実装作業",
    )
    _write_daily_camera_fact_day(
        "2026-11-20",
        frame_id="2026-11-20T09:05:00+09:00",
        captured_at="2026-11-20T09:05:00+09:00",
        person_present="absent",
        object_use={
            "smartphone": "not_visible",
            "tablet": "not_visible",
            "tableware": "not_visible",
            "book_paper": "not_visible",
        },
    )

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    candidate = response.json()["activity_candidates"][0]
    assert candidate["status"] == "unknown_conflict"
    assert "observation_conflict" in candidate["evidence"]["unknown_reasons"]
    assert candidate["concurrent_activities"] == []


def test_timeline_reads_both_legacy_camera_run_and_daily_facts_dir(
    test_memory_db_path, client, monkeypatch, tmp_path
):
    _bind_now(monkeypatch)
    _write_pilot("2026-11-20", 9, 0, 20)
    activity_store.add_activity(
        activity_date="2026-11-20",
        occurred_at="2026-11-20T09:00:00+09:00",
        app_name="Code",
        window_title="main.py",
        category="開発",
        summary="実装作業",
    )
    _write_daily_camera_fact_day(
        "2026-11-20",
        frame_id="2026-11-20T09:05:00+09:00",
        captured_at="2026-11-20T09:05:00+09:00",
        person_present="present",
    )
    legacy_run = tmp_path / "legacy_camera_run"
    metadata = legacy_run / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "frames.jsonl").write_text(
        json.dumps(
            {
                "frame_id": "2026-11-20T09:06:00+09:00",
                "captured_at": "2026-11-20T09:06:00+09:00",
                "camera_ok": True,
            }
        )
        + "\n"
    )
    predictions = legacy_run / "fact_predictions"
    predictions.mkdir()
    (predictions / "ollama_d3_4b.jsonl").write_text(
        json.dumps(
            {
                "key": "2026-11-20T09:06:00+09:00:ollama:d3:4b:facts-v2",
                "attempt": 1,
                "prompt_version": "facts-v2",
                "model": "ollama:d3:4b",
                "frame_id": "2026-11-20T09:06:00+09:00",
                "ok": True,
                "valid": True,
                "facts": {
                    "person_present": "present",
                    "object_use": {
                        "smartphone": "not_visible",
                        "tablet": "not_visible",
                        "tableware": "not_visible",
                        "book_paper": "in_use",
                    },
                },
            }
        )
        + "\n"
    )
    monkeypatch.setattr(app_config, "ACTIVITY_CAMERA_RUN_DIR", legacy_run)

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        response = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    assert response.status_code == 200
    camera = response.json()["activity_candidates"][0]["evidence"]["camera"]
    assert [item["frame_id"] for item in camera] == [
        "2026-11-20T09:05:00+09:00",
        "2026-11-20T09:06:00+09:00",
    ]
