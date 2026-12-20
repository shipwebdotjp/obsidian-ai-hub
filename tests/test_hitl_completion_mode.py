from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub import database, hitl
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl import service as hitl_service
from obsidian_ai_hub.hitl.dispatcher import (
    HitlContext,
    HitlResult,
    clear_handlers,
    process_expired_questions,
    register_handler,
)
from obsidian_ai_hub.hitl.store import get_question, get_run, list_runs
from obsidian_ai_hub.web.app import create_app

PAST = "2020-01-01T09:00:00+09:00"
FUTURE = "2099-01-01T09:00:00+09:00"


@pytest.fixture(autouse=True)
def _clean_handlers():
    clear_handlers()
    yield
    clear_handlers()


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _register_explicit(conn, run_id, questions_data):
    hitl.register_run_and_questions(
        run_id=run_id,
        handler="test_handler",
        checkpoint="c1",
        question_set_id="qs",
        questions_data=questions_data,
        conn=conn,
        title="Explicit Run",
        display_type="daily_interview",
        completion_mode="explicit",
    )


def test_migration_v101_adds_completion_mode_and_defaults_required(test_memory_db_path):
    conn = get_db_connection()
    try:
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 105
        columns = {
            row["name"]: dict(row)
            for row in conn.execute("PRAGMA table_info(hitl_runs);").fetchall()
        }
        assert "completion_mode" in columns
        assert columns["completion_mode"]["notnull"] == 1
        assert columns["completion_mode"]["dflt_value"] == "'required'"

        hitl.register_run_and_questions(
            run_id="run_default_mode",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 1,
                }
            ],
            conn=conn,
            title="Required Run",
            display_type="other",
        )
        run = get_run("run_default_mode", conn)
        assert run["completion_mode"] == "required"
    finally:
        conn.close()


def test_required_mode_behavior_unchanged(test_memory_db_path):
    conn = get_db_connection()
    try:
        hitl.register_run_and_questions(
            run_id="run_required",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "req",
                    "question_type": "text",
                    "display_text": "Required",
                    "is_required": 1,
                },
                {
                    "question_key": "opt",
                    "question_type": "text",
                    "display_text": "Optional",
                    "is_required": 0,
                },
            ],
            conn=conn,
            title="Required Run",
            display_type="other",
        )

        run = get_run("run_required", conn)
        assert run["completion_mode"] == "required"
        assert run["status"] == "pending_user"

        hitl.submit_answer("run_required", "qs", "opt", "optional answer", conn)
        assert get_run("run_required", conn)["status"] == "pending_user"

        hitl.submit_answer("run_required", "qs", "req", "required answer", conn)
        assert get_run("run_required", conn)["status"] == "ready_to_resume"
    finally:
        conn.close()


def test_explicit_registration_and_submit_stay_pending_user(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_explicit",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": [
                        {"value": "c1", "label": "Choice 1"},
                        {"value": "c2", "label": "Choice 2"},
                    ],
                    "is_required": 0,
                },
                {
                    "question_key": "q2",
                    "question_type": "text",
                    "display_text": "Q2",
                    "is_required": 0,
                },
            ],
        )

        run = get_run("run_explicit", conn)
        assert run["completion_mode"] == "explicit"
        assert run["status"] == "pending_user"

        hitl.submit_answer("run_explicit", "qs", "q1", "c1", conn)
        assert get_run("run_explicit", conn)["status"] == "pending_user"

        hitl.submit_answer("run_explicit", "qs", "q2", "free text", conn)
        # All optional questions are resolved, so an explicit Run can resume
        # even when answered one-by-one.
        assert get_run("run_explicit", conn)["status"] == "ready_to_resume"
    finally:
        conn.close()


def test_complete_run_rejects_expired_question_without_partial_save(
    test_memory_db_path,
):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_expired",
            [
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                    "expires_at": "2020-01-01T09:00:00+09:00",
                },
                {
                    "question_key": "q2",
                    "question_type": "text",
                    "display_text": "Q2",
                    "is_required": 0,
                    "expires_at": "2099-01-01T09:00:00+09:00",
                },
            ],
        )
        with pytest.raises(ValueError, match="expired"):
            hitl.complete_run(
                "run_expired",
                [
                    {"question_key": "q1", "answer": "late"},
                    {"question_key": "q2", "answer": "valid"},
                ],
                conn,
            )
        assert get_run("run_expired", conn)["status"] == "pending_user"
        assert get_question("run_expired", "qs", "q1", conn)["status"] == "pending"
        assert get_question("run_expired", "qs", "q2", conn)["status"] == "pending"
    finally:
        conn.close()


def test_register_completion_mode_update_and_validation(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_mode_update",
            [
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                }
            ],
        )

        # Omitting completion_mode on an existing run preserves the stored value.
        hitl.register_run_and_questions(
            run_id="run_mode_update",
            handler="test_handler",
            checkpoint="c2",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                }
            ],
            conn=conn,
        )
        run = get_run("run_mode_update", conn)
        assert run["completion_mode"] == "explicit"
        assert run["status"] == "pending_user"

        # Explicitly switching to required re-evaluates via the required rules.
        hitl.register_run_and_questions(
            run_id="run_mode_update",
            handler="test_handler",
            checkpoint="c3",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                }
            ],
            conn=conn,
            completion_mode="required",
        )
        run = get_run("run_mode_update", conn)
        assert run["completion_mode"] == "required"
        assert run["status"] == "ready_to_resume"

        with pytest.raises(ValueError):
            hitl.register_run_and_questions(
                run_id="run_bad_mode",
                handler="test_handler",
                checkpoint="c1",
                question_set_id="qs",
                questions_data=[],
                conn=conn,
                title="Bad Mode",
                display_type="other",
                completion_mode="bogus",
            )
        assert get_run("run_bad_mode", conn) is None
    finally:
        conn.close()


def test_complete_run_normal_and_dispatcher_executes_handler(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_complete",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": [
                        {"value": "c1", "label": "Choice 1"},
                        {"value": "c2", "label": "Choice 2"},
                    ],
                    "is_required": 0,
                },
                {
                    "question_key": "q2",
                    "question_type": "text",
                    "display_text": "Q2",
                    "is_required": 0,
                },
            ],
        )

        hitl.complete_run(
            "run_complete",
            [{"question_key": "q1", "answer": "c1", "comment": "memo"}],
            conn,
        )

        run = get_run("run_complete", conn)
        assert run["status"] == "ready_to_resume"

        q1 = get_question("run_complete", "qs", "q1", conn)
        assert q1["status"] == "answered"
        assert q1["answer"] == {"value": "c1", "comment": "memo"}

        q2 = get_question("run_complete", "qs", "q2", conn)
        assert q2["status"] == "skipped"
        assert q2["answer"] is None

        seen = {}

        def handler(ctx: HitlContext) -> HitlResult:
            seen["answers"] = dict(ctx.answers_by_question_key)
            seen["raw"] = dict(ctx.raw_answers_by_question_key)
            return HitlResult.complete(checkpoint="done")

        register_handler("test_handler", handler)
        assert hitl.dispatch_runs(conn) == 1
        assert get_run("run_complete", conn)["status"] == "completed"
        assert seen["answers"]["q1"] == "c1"
        assert seen["answers"]["q2"] is None
        assert seen["raw"]["q1"] == {"value": "c1", "comment": "memo"}
        assert seen["raw"]["q2"] is None
    finally:
        conn.close()


def test_complete_run_rejects_invalid_requests_without_partial_save(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_invalid",
            [
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0},
                {"question_key": "q2", "question_type": "text", "display_text": "Q2", "is_required": 0},
            ],
        )

        for bad_answers in (
            [],
            [{"question_key": "unknown", "answer": "x"}],
            [
                {"question_key": "q1", "answer": "ok"},
                {"question_key": "q1", "answer": "duplicate"},
            ],
            [{"question_key": "q1", "answer": "ok"}, {"question_key": "q2"}],
            [
                {"question_key": "q1", "answer": "ok"},
                {"question_key": "q2", "answer": "valid"},
                {"question_key": "missing", "answer": "x"},
            ],
        ):
            with pytest.raises(ValueError):
                hitl.complete_run("run_invalid", bad_answers, conn)
            run = get_run("run_invalid", conn)
            assert run["status"] == "pending_user"
            assert get_question("run_invalid", "qs", "q1", conn)["status"] == "pending"
            assert get_question("run_invalid", "qs", "q2", conn)["status"] == "pending"

        # Invalid choice with a valid answer earlier in the list must not partially save.
        _register_explicit(
            conn,
            "run_bad_choice",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": ["c1", "c2"],
                    "is_required": 0,
                },
                {"question_key": "q2", "question_type": "text", "display_text": "Q2", "is_required": 0},
            ],
        )
        with pytest.raises(ValueError):
            hitl.complete_run(
                "run_bad_choice",
                [
                    {"question_key": "q2", "answer": "ok"},
                    {"question_key": "q1", "answer": "not-a-choice"},
                ],
                conn,
            )
        assert get_run("run_bad_choice", conn)["status"] == "pending_user"
        assert get_question("run_bad_choice", "qs", "q1", conn)["status"] == "pending"
        assert get_question("run_bad_choice", "qs", "q2", conn)["status"] == "pending"

        # Already answered question is rejected and remaining pending stay pending.
        _register_explicit(
            conn,
            "run_already_answered",
            [
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0},
                {"question_key": "q2", "question_type": "text", "display_text": "Q2", "is_required": 0},
            ],
        )
        hitl.submit_answer("run_already_answered", "qs", "q1", "done", conn)
        with pytest.raises(ValueError):
            hitl.complete_run(
                "run_already_answered",
                [{"question_key": "q1", "answer": "again"}],
                conn,
            )
        assert get_run("run_already_answered", conn)["status"] == "pending_user"
        assert get_question("run_already_answered", "qs", "q2", conn)["status"] == "pending"

        # Non-explicit Runs conflict (409 semantics).
        hitl.register_run_and_questions(
            run_id="run_required_conflict",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 1}
            ],
            conn=conn,
            title="Required Run",
            display_type="other",
        )
        with pytest.raises(hitl.HitlRunConflict):
            hitl.complete_run(
                "run_required_conflict",
                [{"question_key": "q1", "answer": "x"}],
                conn,
            )
        assert get_run("run_required_conflict", conn)["status"] == "pending_user"
        assert get_question("run_required_conflict", "qs", "q1", conn)["status"] == "pending"

        # Completed/ready explicit Run conflicts on a second completion.
        _register_explicit(
            conn,
            "run_completed_conflict",
            [
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0}
            ],
        )
        hitl.complete_run(
            "run_completed_conflict",
            [{"question_key": "q1", "answer": "done"}],
            conn,
        )
        with pytest.raises(hitl.HitlRunConflict):
            hitl.complete_run(
                "run_completed_conflict",
                [{"question_key": "q1", "answer": "again"}],
                conn,
            )

        with pytest.raises(FileNotFoundError):
            hitl.complete_run(
                "run_missing",
                [{"question_key": "q1", "answer": "x"}],
                conn,
            )
    finally:
        conn.close()


def test_process_expired_explicit_skips_all_optional_and_resumes(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_exp_explicit",
            [
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                    "expires_at": PAST,
                },
                {
                    "question_key": "q2",
                    "question_type": "select",
                    "display_text": "Q2",
                    "choices": ["c1", "c2"],
                    "is_required": 0,
                    "expires_at": PAST,
                },
            ],
        )

        process_expired_questions(conn)
        run = get_run("run_exp_explicit", conn)
        assert run["status"] == "ready_to_resume"
        assert get_question("run_exp_explicit", "qs", "q1", conn)["status"] == "skipped"
        assert get_question("run_exp_explicit", "qs", "q2", conn)["status"] == "skipped"

        register_handler("test_handler", lambda ctx: HitlResult.complete())
        assert hitl.dispatch_runs(conn) == 1
        assert get_run("run_exp_explicit", conn)["status"] == "completed"
    finally:
        conn.close()


def test_process_expired_explicit_keeps_pending_until_all_resolved(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_exp_partial",
            [
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "Q1",
                    "is_required": 0,
                    "expires_at": PAST,
                },
                {
                    "question_key": "q2",
                    "question_type": "text",
                    "display_text": "Q2",
                    "is_required": 0,
                    "expires_at": FUTURE,
                },
            ],
        )

        process_expired_questions(conn)
        assert get_run("run_exp_partial", conn)["status"] == "pending_user"
        assert get_question("run_exp_partial", "qs", "q1", conn)["status"] == "skipped"
        assert get_question("run_exp_partial", "qs", "q2", conn)["status"] == "pending"

        conn.execute(
            "UPDATE hitl_questions SET expires_at = ? WHERE run_id = ? AND question_key = ?",
            (PAST, "run_exp_partial", "q2"),
        )
        conn.commit()
        process_expired_questions(conn)
        assert get_run("run_exp_partial", conn)["status"] == "ready_to_resume"
        assert get_question("run_exp_partial", "qs", "q2", conn)["status"] == "skipped"
    finally:
        conn.close()


def test_process_expired_required_mode_behavior_unchanged(test_memory_db_path):
    conn = get_db_connection()
    try:
        hitl.register_run_and_questions(
            run_id="run_req_expired",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "req",
                    "question_type": "text",
                    "display_text": "Required",
                    "is_required": 1,
                    "expires_at": PAST,
                },
                {
                    "question_key": "opt",
                    "question_type": "text",
                    "display_text": "Optional",
                    "is_required": 0,
                    "expires_at": PAST,
                },
            ],
            conn=conn,
            title="Required Expiry",
            display_type="other",
        )
        process_expired_questions(conn)
        run = get_run("run_req_expired", conn)
        assert run["status"] == "cancelled"
        assert get_question("run_req_expired", "qs", "req", conn)["status"] == "cancelled"
        assert get_question("run_req_expired", "qs", "opt", conn)["status"] == "cancelled"

        hitl.register_run_and_questions(
            run_id="run_req_optional_expired",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {
                    "question_key": "opt",
                    "question_type": "text",
                    "display_text": "Optional",
                    "is_required": 0,
                    "expires_at": PAST,
                }
            ],
            conn=conn,
            title="Optional Expiry Required Mode",
            display_type="other",
        )
        process_expired_questions(conn)
        run = get_run("run_req_optional_expired", conn)
        assert run["status"] == "ready_to_resume"
        assert get_question("run_req_optional_expired", "qs", "opt", conn)["status"] == "skipped"
    finally:
        conn.close()


def test_list_runs_display_type_filters(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "run_daily_1",
            [{"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0}],
        )
        _register_explicit(
            conn,
            "run_daily_2",
            [{"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0}],
        )
        hitl.register_run_and_questions(
            run_id="run_other",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 1}
            ],
            conn=conn,
            title="Other Run",
            display_type="other",
        )

        runs, total = list_runs(display_type="daily_interview", conn=conn)
        assert total == 2
        assert {r["run_id"] for r in runs} == {"run_daily_1", "run_daily_2"}

        runs, total = list_runs(exclude_display_type="daily_interview", conn=conn)
        assert total == 1
        assert [r["run_id"] for r in runs] == ["run_other"]

        runs, total = list_runs(
            status="pending_user",
            exclude_display_type="daily_interview",
            conn=conn,
        )
        assert total == 1
        assert [r["run_id"] for r in runs] == ["run_other"]

        runs, total = list_runs(
            status="pending_user",
            display_type="other",
            limit=1,
            offset=0,
            conn=conn,
        )
        assert total == 1
        assert len(runs) == 1
    finally:
        conn.close()


def test_notify_hitl_if_needed_includes_daily_interview_but_suppresses_in_conversation(
    test_memory_db_path,
):
    with patch("obsidian_ai_hub.notifications.publish_notification") as mock_publish:
        hitl_service._notify_hitl_if_needed(
            "run_daily_notify",
            "qs",
            {
                "status": "pending_user",
                "display_type": "daily_interview",
                "title": "今日の振り返り",
            },
        )
        hitl_service._notify_hitl_if_needed(
            "run_conv_notify",
            "qs",
            {
                "status": "pending_user",
                "display_type": "in_conversation_question",
                "title": "質問",
            },
        )
        assert mock_publish.call_count == 1
        event = mock_publish.call_args.args[0]
        assert event.event_type == "hitl"
        assert event.target_id == "run_daily_notify"
        assert event.category == "action_required"
        assert event.relative_link == "/hitl?run_id=run_daily_notify"

        hitl_service._notify_hitl_if_needed(
            "run_other_notify",
            "qs",
            {
                "status": "pending_user",
                "display_type": "other",
                "title": "確認事項",
            },
        )
        assert mock_publish.call_count == 2


def test_complete_api_success_and_error_codes(test_memory_db_path, client):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "api_complete_run",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": ["c1", "c2"],
                    "is_required": 0,
                },
                {"question_key": "q2", "question_type": "text", "display_text": "Q2", "is_required": 0},
            ],
        )
        _register_explicit(
            conn,
            "api_error_run",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": ["c1", "c2"],
                    "is_required": 0,
                },
                {"question_key": "q2", "question_type": "text", "display_text": "Q2", "is_required": 0},
            ],
        )
        hitl.register_run_and_questions(
            run_id="api_required_run",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 1}
            ],
            conn=conn,
            title="Required Run",
            display_type="other",
        )
    finally:
        conn.close()

    res = client.post(
        "/api/v1/hitl/runs/api_complete_run/complete",
        json={"answers": [{"question_key": "q1", "answer": "c1", "comment": "memo"}]},
    )
    assert res.status_code == 200
    assert res.json() == {"success": True, "status": "ready_to_resume"}

    detail = client.get("/api/v1/hitl/runs/api_complete_run")
    assert detail.status_code == 200
    data = detail.json()
    assert data["status"] == "ready_to_resume"
    by_key = {q["question_key"]: q for q in data["questions"]}
    assert by_key["q1"]["status"] == "answered"
    assert by_key["q1"]["answer"] == {"value": "c1", "comment": "memo"}
    assert by_key["q2"]["status"] == "skipped"

    # Second completion conflicts.
    res = client.post(
        "/api/v1/hitl/runs/api_complete_run/complete",
        json={"answers": [{"question_key": "q1", "answer": "c1"}]},
    )
    assert res.status_code == 409

    # Non-explicit run conflicts.
    res = client.post(
        "/api/v1/hitl/runs/api_required_run/complete",
        json={"answers": [{"question_key": "q1", "answer": "x"}]},
    )
    assert res.status_code == 409

    # Empty answers, unknown keys, invalid choices are 400.
    for payload in (
        {"answers": []},
        {"answers": [{"question_key": "unknown", "answer": "x"}]},
        {"answers": [{"question_key": "q1", "answer": "not-a-choice"}]},
    ):
        res = client.post("/api/v1/hitl/runs/api_error_run/complete", json=payload)
        assert res.status_code == 400

    # Missing run is 404.
    res = client.post(
        "/api/v1/hitl/runs/api_missing_run/complete",
        json={"answers": [{"question_key": "q1", "answer": "x"}]},
    )
    assert res.status_code == 404


def test_hitl_runs_api_display_type_filters(test_memory_db_path, client):
    conn = get_db_connection()
    try:
        _register_explicit(
            conn,
            "api_daily_run",
            [{"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 0}],
        )
        hitl.register_run_and_questions(
            run_id="api_other_run",
            handler="test_handler",
            checkpoint="c1",
            question_set_id="qs",
            questions_data=[
                {"question_key": "q1", "question_type": "text", "display_text": "Q1", "is_required": 1}
            ],
            conn=conn,
            title="Other Run",
            display_type="other",
        )
    finally:
        conn.close()

    res = client.get("/api/v1/hitl/runs?exclude_display_type=daily_interview")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert [item["run_id"] for item in data["items"]] == ["api_other_run"]

    res = client.get("/api/v1/hitl/runs?display_type=daily_interview")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert [item["run_id"] for item in data["items"]] == ["api_daily_run"]


def test_complete_api_requires_token(test_memory_db_path):
    app = create_app(host="0.0.0.0", port=0, token="secret-token")
    client = TestClient(app)

    conn = database.get_db_connection()
    try:
        _register_explicit(
            conn,
            "api_auth_run",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": ["c1", "c2"],
                    "is_required": 0,
                }
            ],
        )
    finally:
        conn.close()

    path = "/api/v1/hitl/runs/api_auth_run/complete"
    payload = {"answers": [{"question_key": "q1", "answer": "c1"}]}

    res = client.post(path, json=payload)
    assert res.status_code == 401
    res = client.post(path, json=payload, headers={"Authorization": "Bearer wrong"})
    assert res.status_code == 401
    res = client.post(
        path,
        json=payload,
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200
