from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.activity import interpretation, segment_store
from obsidian_ai_hub.planner import activity_candidates
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app

JST = timezone(timedelta(hours=9))
FIXED_NOW = datetime(2026, 11, 20, 18, 0, tzinfo=JST)
DAY = "2026-11-20"


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _bind_now(monkeypatch):
    monkeypatch.setattr(
        activity_candidates, "_normalize_now", lambda now=None: FIXED_NOW
    )


def _empty_external(*_args, **_kwargs):
    return {"calendar_events": [], "reminders": [], "error": None}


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
                    "input_event_count": 1000 + index * 10,
                }
            )
        )
    target = pilot_dir / f"{day}.jsonl"
    existing = target.read_text(encoding="utf-8") if target.exists() else ""
    target.write_text(existing + "\n".join(lines) + "\n", encoding="utf-8")
    return base


def _write_evidence(day: str, records: list[dict]):
    evidence_dir = Path(app_config.ACTIVITY_EVIDENCE_DIR)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    path = evidence_dir / f"{day}.jsonl"
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def _write_presence(day: str, start: datetime, minutes: int, *, presence: str):
    facts_dir = Path(app_config.ACTIVITY_CAMERA_FACTS_DIR)
    presence_dir = facts_dir / "presence"
    presence_dir.mkdir(parents=True, exist_ok=True)
    detected = presence == "present"
    lines = []
    for index in range(minutes + 1):
        moment = start + timedelta(minutes=index)
        lines.append(
            json.dumps(
                {
                    "sampled_at": moment.isoformat(timespec="seconds"),
                    "status": "done",
                    "presence": presence,
                    "detected": detected,
                    "confidence": 0.9 if detected else 0.0,
                    "source": "local_vision",
                    "error": None,
                }
            )
        )
    (presence_dir / f"{day}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _interpret_day(llm_payload: dict) -> dict:
    def fake_llm(prompt_text: str) -> str:
        ids = re.findall(r'"segment_id": "(seg_[^"]+)"', prompt_text)
        assert ids
        return json.dumps(
            {
                "segments": [
                    {**llm_payload, "segment_id": segment_id}
                    for segment_id in ids
                ]
            },
            ensure_ascii=False,
        )

    return interpretation.run_interpretation(
        datetime.fromisoformat(DAY).date(),
        datetime.fromisoformat(DAY).date(),
        llm_caller=fake_llm,
        projects=[],
    )


def _known_payload(**overrides):
    payload = {
        "summary": "実装作業",
        "status": "known",
        "confidence": "high",
        "category_id": "c01",
        "keywords": ["python"],
        "project_id": None,
        "unknown_reasons": [],
        "parallel_activities": [],
        "evidence_refs": [],
    }
    payload.update(overrides)
    return payload


def test_timeline_uses_interpreted_segment_and_confirm_contract(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    base = _write_pilot(DAY, 9, 0, 20)
    _write_evidence(
        DAY,
        [
            {
                "evidence_id": "ev-day-0900",
                "captured_at": (base + timedelta(minutes=5)).isoformat(timespec="seconds"),
                "trigger": "context_change",
                "app_name": "Code",
                "window_title": "main.py",
                "screenshot_paths": ["/tmp/shot.png"],
                "ocr_text": "実装作業のコード",
                "image_hash": "0000000000000000",
            }
        ],
    )
    counts = _interpret_day(_known_payload())
    assert counts["interpreted"] == 1
    assert counts["requests"] == 1
    segments_before = segment_store.get_segments_by_date(DAY)
    assert len(segments_before) == 1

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
    assert len(candidate["evidence"]["screen"]) == 1
    assert candidate["evidence"]["pc"]["state_seconds"]["active_input"] == pytest.approx(1200)
    assert candidate["evidence"]["pc"]["short_switch_count"] == 0
    assert "interpretation_pending" not in candidate["evidence"]["unknown_reasons"]
    assert candidate["start_at"] == "2026-11-20T09:00:00+09:00"
    assert candidate["end_at"] == "2026-11-20T09:20:00+09:00"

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
    assert len(segment_store.get_segments_by_date(DAY)) == len(segments_before)

    with patch(
        "obsidian_ai_hub.web.services.planner.apple.get_external_data",
        side_effect=_empty_external,
    ):
        after = client.get(
            "/api/v1/planner/timeline?start=2026-11-20&end=2026-11-20"
        )
    remaining_ids = [item["candidate_id"] for item in after.json()["activity_candidates"]]
    assert candidate["candidate_id"] not in remaining_ids
    assert after.json()["activity_candidates"] == []


def test_unknown_segment_requires_explicit_category_and_title(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    _write_pilot(DAY, 14, 0, 20)
    _interpret_day(
        _known_payload(
            summary="不明な時間",
            status="unknown",
            confidence="low",
            category_id=None,
            unknown_reasons=["no_screen_evidence"],
        )
    )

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
    assert "no_screen_evidence" in candidate["evidence"]["unknown_reasons"]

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
    _write_pilot(DAY, 14, 0, 20)
    _interpret_day(
        _known_payload(
            summary="不明な時間",
            status="unknown",
            confidence="low",
            category_id=None,
            unknown_reasons=["no_screen_evidence"],
        )
    )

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


def test_presence_conflict_is_kept_as_unknown_conflict(
    test_memory_db_path, client, monkeypatch
):
    _bind_now(monkeypatch)
    base = _write_pilot(DAY, 9, 0, 20)
    _write_presence(DAY, base - timedelta(minutes=5), 35, presence="absent")
    _interpret_day(
        _known_payload(
            summary="作業中だが在席が確認できない時間",
            status="unknown_conflict",
            confidence="low",
            category_id=None,
            unknown_reasons=["presence_conflict"],
        )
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
    assert "presence_conflict" in candidate["evidence"]["unknown_reasons"]
