from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from obsidian_ai_hub import hitl
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl.store import get_question, get_run
from obsidian_ai_hub.web.app import create_app


def _register_run(conn, run_id: str, questions: list[dict]) -> None:
    hitl.register_run_and_questions(
        run_id=run_id,
        handler="test_handler",
        checkpoint="c1",
        question_set_id="qs",
        questions_data=questions,
        conn=conn,
        title="Batch Run",
        display_type="other",
    )


def _multi_questions() -> list[dict]:
    return [
        {
            "question_key": "q1",
            "question_type": "select",
            "display_text": "Q1",
            "choices": ["a", "b"],
            "is_required": 1,
        },
        {
            "question_key": "q2",
            "question_type": "text",
            "display_text": "Q2",
            "is_required": 1,
        },
        {
            "question_key": "q3",
            "question_type": "text",
            "display_text": "Q3",
            "is_required": 0,
        },
    ]


def test_submit_answers_answers_multiple_questions_in_one_transaction(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_run(conn, "run_batch_success", _multi_questions())
        hitl.submit_answers(
            "run_batch_success",
            [
                {"question_key": "q1", "answer": "a"},
                {"question_key": "q2", "answer": "free text", "comment": "memo"},
            ],
            conn,
        )

        assert get_run("run_batch_success", conn)["status"] == "ready_to_resume"
        q1 = get_question("run_batch_success", "qs", "q1", conn)
        q2 = get_question("run_batch_success", "qs", "q2", conn)
        q3 = get_question("run_batch_success", "qs", "q3", conn)
        assert q1["status"] == "answered"
        assert q1["answer"] == {"value": "a", "comment": None}
        assert q2["status"] == "answered"
        assert q2["answer"] == {"value": "free text", "comment": "memo"}
        assert q3["status"] == "pending"
    finally:
        conn.close()


def test_submit_answers_is_atomic_when_validation_fails(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_run(conn, "run_batch_invalid", _multi_questions())

        with pytest.raises(ValueError):
            hitl.submit_answers(
                "run_batch_invalid",
                [{"question_key": "q1", "answer": "a"}],
                conn,
            )

        with pytest.raises(ValueError):
            hitl.submit_answers(
                "run_batch_invalid",
                [
                    {"question_key": "q1", "answer": "a"},
                    {"question_key": "q2", "answer": "   "},
                ],
                conn,
            )

        with pytest.raises(ValueError):
            hitl.submit_answers(
                "run_batch_invalid",
                [
                    {"question_key": "q1", "answer": "not-a-choice"},
                    {"question_key": "q2", "answer": "ok"},
                ],
                conn,
            )

        for key in ("q1", "q2"):
            assert get_question("run_batch_invalid", "qs", key, conn)["status"] == "pending"
        assert get_run("run_batch_invalid", conn)["status"] == "pending_user"
    finally:
        conn.close()


def test_submit_answers_preserves_memory_maintenance_comment_requirement(test_memory_db_path):
    conn = get_db_connection()
    try:
        _register_run(
            conn,
            "run_batch_maint",
            [
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "Q1",
                    "choices": ["apply", "feedback"],
                    "is_required": 1,
                    "context_json": {"type": "memory_maintenance"},
                }
            ],
        )

        with pytest.raises(ValueError):
            hitl.submit_answers(
                "run_batch_maint",
                [{"question_key": "q1", "answer": "feedback"}],
                conn,
            )
        assert get_question("run_batch_maint", "qs", "q1", conn)["status"] == "pending"
    finally:
        conn.close()


def test_batch_answers_api_contract(test_memory_db_path, api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    client = TestClient(app, headers=api_auth_headers)

    conn = get_db_connection()
    try:
        _register_run(conn, "run_api_batch", _multi_questions())
        _register_run(conn, "run_api_batch_invalid", _multi_questions())
    finally:
        conn.close()

    res = client.post(
        "/api/v1/hitl/runs/run_api_batch/answers/batch",
        json={
            "answers": [
                {"question_key": "q1", "answer": "a"},
                {"question_key": "q2", "answer": "ok", "comment": "memo"},
            ]
        },
    )
    assert res.status_code == 200
    assert res.json() == {"success": True}

    detail = client.get("/api/v1/hitl/runs/run_api_batch").json()
    assert detail["status"] == "ready_to_resume"
    by_key = {q["question_key"]: q for q in detail["questions"]}
    assert by_key["q1"]["status"] == "answered"
    assert by_key["q2"]["status"] == "answered"
    assert by_key["q3"]["status"] == "pending"

    res = client.post(
        "/api/v1/hitl/runs/run_api_batch_invalid/answers/batch",
        json={"answers": [{"question_key": "q1", "answer": "a"}]},
    )
    assert res.status_code == 400
    detail = client.get("/api/v1/hitl/runs/run_api_batch_invalid").json()
    assert detail["status"] == "pending_user"
    assert all(q["status"] == "pending" for q in detail["questions"])

    res = client.post(
        "/api/v1/hitl/runs/missing_run/answers/batch",
        json={"answers": [{"question_key": "q1", "answer": "a"}]},
    )
    assert res.status_code == 404


def test_batch_answers_api_requires_token(test_memory_db_path):
    app = create_app(host="0.0.0.0", port=0, token="secret-token")
    client = TestClient(app)
    payload = {"answers": [{"question_key": "q1", "answer": "a"}]}

    res = client.post("/api/v1/hitl/runs/any_run/answers/batch", json=payload)
    assert res.status_code == 401
    res = client.post(
        "/api/v1/hitl/runs/any_run/answers/batch",
        json=payload,
        headers={"Authorization": "Bearer wrong"},
    )
    assert res.status_code == 401
