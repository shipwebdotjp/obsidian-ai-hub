"""Daily interview API and end-to-end HITL operation scenario tests."""

from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from obsidian_ai_hub import hitl
from obsidian_ai_hub.daily_interview.models import run_id_for_date
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl.composition import register_hitl_handlers
from obsidian_ai_hub.hitl.dispatcher import clear_handlers, dispatch_runs
from obsidian_ai_hub.hitl.store import get_run
from obsidian_ai_hub.utils import reader
from obsidian_ai_hub.web.app import create_app

JST = ZoneInfo("Asia/Tokyo")
DAY = date(2026, 12, 17)
RUN_ID = "dint_2026-12-17"
EXPIRES_AT = datetime(2026, 12, 18, 9, 0, tzinfo=JST).isoformat()


def _questions_data():
    return [
        {
            "question_key": "q1",
            "question_type": "select",
            "display_text": "午後は設計資料を読んでいましたが、引っかかったことは？",
            "choices": [
                {"value": "c1", "label": "まだ曖昧な点がある"},
                {"value": "c2", "label": "おおむね固まった"},
            ],
            "is_required": 0,
            "sequence": 0,
            "prompt": "午後は設計資料を読んでいましたが、引っかかったことは？",
            "context_json": {"reason": "設計資料の閲覧が長かったことから"},
            "expires_at": EXPIRES_AT,
        },
        {
            "question_key": "q2",
            "question_type": "text",
            "display_text": "他に気になっていることはありますか？",
            "choices": None,
            "is_required": 0,
            "sequence": 1,
            "prompt": "他に気になっていることはありますか？",
            "context_json": {"reason": None},
            "expires_at": EXPIRES_AT,
        },
    ]


def _register_daily_run(run_id: str, target_date: date) -> None:
    conn = get_db_connection()
    try:
        hitl.register_run_and_questions(
            run_id=run_id,
            handler="daily_interview.apply_answers",
            checkpoint=json.dumps({"target_date": target_date.isoformat()}),
            question_set_id="daily",
            questions_data=_questions_data(),
            conn=conn,
            title="今日の振り返り",
            description=f"{target_date.isoformat()} の振り返り（任意）",
            display_type="daily_interview",
            completion_mode="explicit",
        )
    finally:
        conn.close()


def _client(api_token: str, headers: dict[str, str] | None = None) -> TestClient:
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=headers or {})


def test_daily_interviews_today_returns_null_without_run(
    test_memory_db_path, api_token, api_auth_headers
):
    client = _client(api_token, api_auth_headers)
    res = client.get("/api/v1/daily-interviews/today")

    assert res.status_code == 200
    assert res.json() == {"run": None}


def test_daily_interviews_today_returns_todays_run(
    test_memory_db_path, api_token, api_auth_headers
):
    today = datetime.now(JST).date()
    run_id = run_id_for_date(today)
    _register_daily_run(run_id, today)

    client = _client(api_token, api_auth_headers)
    res = client.get("/api/v1/daily-interviews/today")

    assert res.status_code == 200
    body = res.json()
    assert body["run"] is not None
    assert body["run"]["run_id"] == run_id
    assert body["run"]["display_type"] == "daily_interview"
    assert body["run"]["status"] == "pending_user"
    assert [q["question_key"] for q in body["run"]["questions"]] == ["q1", "q2"]


def test_daily_interviews_today_requires_token(test_memory_db_path, api_token):
    client = _client(api_token)
    res = client.get("/api/v1/daily-interviews/today")
    assert res.status_code == 401


def test_complete_through_api_then_worker_writes_daily_note_once(
    test_memory_db_path, api_token, api_auth_headers
):
    clear_handlers()
    register_hitl_handlers()
    try:
        _register_daily_run(RUN_ID, DAY)
        note_path = reader.get_daily_note_path(DAY)
        note_path.parent.mkdir(parents=True, exist_ok=True)
        note_path.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

        client = _client(api_token, api_auth_headers)
        res = client.post(
            f"/api/v1/hitl/runs/{RUN_ID}/complete",
            json={
                "answers": [
                    {
                        "question_key": "q1",
                        "answer": "c1",
                        "comment": "認証設計が未確定",
                    }
                ]
            },
        )
        assert res.status_code == 200
        assert res.json() == {"success": True, "status": "ready_to_resume"}

        conn = get_db_connection()
        try:
            assert dispatch_runs(conn) == 1
            run = get_run(RUN_ID, conn)
            assert run is not None
            assert run["status"] == "completed"
        finally:
            conn.close()

        content = note_path.read_text(encoding="utf-8")
        assert content.count("<!-- daily-interview:2026-12-17 -->") == 1
        assert "## 🗣️ 日次インタビュー" in content
        assert "まだ曖昧な点がある ／ 認証設計が未確定" in content
        # Unanswered optional question stays out of the daily note.
        assert "他に気になっていることはありますか？" not in content

        detail = client.get(f"/api/v1/hitl/runs/{RUN_ID}").json()
        assert detail["status"] == "completed"
        by_key = {q["question_key"]: q for q in detail["questions"]}
        assert by_key["q1"]["status"] == "answered"
        assert by_key["q2"]["status"] == "skipped"
    finally:
        clear_handlers()
