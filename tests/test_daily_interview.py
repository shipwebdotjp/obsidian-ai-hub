"""Daily interview generation, validation, handler, recovery, and CLI tests."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from obsidian_ai_hub import hitl
from obsidian_ai_hub.cli.parser import build_tree
from obsidian_ai_hub.daily_interview import generator as daily_generator
from obsidian_ai_hub.daily_interview import handler as daily_handler
from obsidian_ai_hub.daily_interview import service as daily_service
from obsidian_ai_hub.daily_interview.context import (
    DailyInterviewContext,
    build_context_pack,
    extract_daily_note_excerpt,
)
from obsidian_ai_hub.daily_interview.handler import apply_answers
from obsidian_ai_hub.daily_interview.models import (
    clamp_max_questions,
    validate_generated_questions,
)
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.hitl.dispatcher import HitlContext
from obsidian_ai_hub.memory.extraction import _extract_memory_source_content
from obsidian_ai_hub.planner import notes as planner_notes
from obsidian_ai_hub.utils import config, prompt, reader

JST = ZoneInfo("Asia/Tokyo")
DAY = date(2026, 12, 17)
RUN_ID = "dint_2026-12-17"
EXPIRES_AT = datetime(2026, 12, 18, 9, 0, tzinfo=JST).isoformat()


def _capture_notifications(monkeypatch):
    import obsidian_ai_hub.notifications as notifications_pkg

    events = []

    def fake_publish(event):
        events.append(event)
        return notifications_pkg.NotificationPublishResult(
            inbox_created=True, delivered=False
        )

    monkeypatch.setattr(
        notifications_pkg, "publish_notification_result", fake_publish
    )
    return events


def _fake_llm(monkeypatch, response):
    calls = []

    def fake_generate(*, provider=None, model=None, prompt=None, **kwargs):
        calls.append(
            {
                "provider": provider,
                "model": model,
                "prompt": prompt,
                **kwargs,
            }
        )
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(
        daily_generator.llm_client, "generate_llm_response", fake_generate
    )
    return calls


def _non_empty_context(day: date = DAY) -> DailyInterviewContext:
    return DailyInterviewContext(
        target_date=day,
        day_timeline=[
            {
                "start_at": f"{day.isoformat()}T10:00:00+09:00",
                "end_at": f"{day.isoformat()}T11:00:00+09:00",
                "source": "time_entry",
                "kind": "actual",
                "title": "設計作業",
                "detail": "設計資料を読む",
            }
        ],
    )


def _patch_context(monkeypatch, context=None):
    ctx = context or _non_empty_context()
    monkeypatch.setattr(
        daily_service,
        "build_context_pack",
        lambda target_date=None, conn=None: ctx,
    )
    return ctx


def _default_questions_data():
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


def _register_run(
    run_id: str = RUN_ID,
    target_date: str = "2026-12-17",
    questions_data=None,
    display_type: str = "daily_interview",
    completion_mode: str = "explicit",
):
    conn = get_db_connection()
    try:
        hitl.register_run_and_questions(
            run_id=run_id,
            handler="daily_interview.apply_answers",
            checkpoint=json.dumps({"target_date": target_date}),
            question_set_id="daily",
            questions_data=questions_data or _default_questions_data(),
            conn=conn,
            title="今日の振り返り",
            description=f"{target_date} の振り返り（任意）",
            display_type=display_type,
            completion_mode=completion_mode,
        )
    finally:
        conn.close()


def _create_daily_note(day: date = DAY, content: str | None = None):
    path = reader.get_daily_note_path(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        content = "# Daily\n## 📝メモ\n\n## 💡 今日の気づき・振り返り\n"
    path.write_text(content, encoding="utf-8")
    return path


def _set_run_status(run_id: str, status: str, error_message: str | None = None):
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE hitl_runs SET status = ?, error_message = ? WHERE run_id = ?",
                (status, error_message, run_id),
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Context pack and prompt
# ---------------------------------------------------------------------------


def test_extract_daily_note_excerpt_keeps_user_sections_and_excludes_generated():
    note = (
        "---\n"
        "tags: [daily]\n"
        "---\n"
        "# 2026-12-17\n"
        "## 🚩今日の目標\n"
        "- 設計を固める\n"
        "## ✅ 今日のタスク\n"
        "- [ ] 資料を読む\n"
        "## 📝メモ\n"
        "- 認証の設計がまだ曖昧\n"
        "  - <!-- aihub-context --> 背景(AI): 10:00 設計\n"
        "## 💡 今日の気づき・振り返り\n"
        "- 焦らず進めたい\n"
        "## 🗣️ 日次インタビュー\n"
        "<!-- daily-interview:2026-12-17 -->\n"
        "- 質問: 昨日の質問\n"
        "  - 回答: 昨日の回答\n"
    )

    excerpt = extract_daily_note_excerpt(note)

    assert "設計を固める" in excerpt
    assert "資料を読む" in excerpt
    assert "認証の設計がまだ曖昧" in excerpt
    assert "焦らず進めたい" in excerpt
    assert "aihub-context" not in excerpt
    assert "日次インタビュー" not in excerpt
    assert "昨日の回答" not in excerpt


def test_extract_daily_note_excerpt_truncates_to_limit():
    note = "## 📝メモ\n" + ("あ" * 500)
    excerpt = extract_daily_note_excerpt(note, max_chars=100)
    assert len(excerpt) <= 100
    assert excerpt.endswith("…")


def test_build_context_pack_collects_timeline_note_and_recent_interviews(
    test_memory_db_path, monkeypatch
):
    from obsidian_ai_hub.day_context import service as day_context_service

    monkeypatch.setattr(
        day_context_service,
        "build_day_timeline",
        lambda day, max_items=30: {
            "date": str(day),
            "events": [
                {
                    "start_at": "2026-12-17T10:00:00+09:00",
                    "end_at": "2026-12-17T11:00:00+09:00",
                    "kind": "actual",
                    "source": "time_entry",
                    "title": "設計作業",
                    "detail": "設計資料を読む",
                }
            ],
            "truncated": False,
        },
    )
    _create_daily_note(DAY, "# Daily\n## 📝メモ\n- 今日のメモ\n")

    conn = get_db_connection()
    try:
        # 2 days ago: question + answered
        hitl.register_run_and_questions(
            run_id="dint_2026-12-15",
            handler="daily_interview.apply_answers",
            checkpoint=json.dumps({"target_date": "2026-12-15"}),
            question_set_id="daily",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "select",
                    "display_text": "前日の質問",
                    "choices": [
                        {"value": "c1", "label": "固まった"},
                        {"value": "c2", "label": "残った"},
                    ],
                    "is_required": 0,
                    "sequence": 0,
                    "prompt": "前日の質問",
                    "expires_at": EXPIRES_AT,
                }
            ],
            conn=conn,
            title="今日の振り返り",
            display_type="daily_interview",
            completion_mode="explicit",
        )
        hitl.submit_answer(
            "dint_2026-12-15",
            "daily",
            "q1",
            {"value": "c1", "comment": "補足あり"},
            conn,
        )
        # 5 days ago: question only
        hitl.register_run_and_questions(
            run_id="dint_2026-12-12",
            handler="daily_interview.apply_answers",
            checkpoint=json.dumps({"target_date": "2026-12-12"}),
            question_set_id="daily",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "範囲内の未回答質問",
                    "is_required": 0,
                    "sequence": 0,
                    "prompt": "範囲内の未回答質問",
                    "expires_at": EXPIRES_AT,
                }
            ],
            conn=conn,
            title="今日の振り返り",
            display_type="daily_interview",
            completion_mode="explicit",
        )
        # 8 days ago: outside 7-day window
        hitl.register_run_and_questions(
            run_id="dint_2026-12-09",
            handler="daily_interview.apply_answers",
            checkpoint=json.dumps({"target_date": "2026-12-09"}),
            question_set_id="daily",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "範囲外の質問",
                    "is_required": 0,
                    "sequence": 0,
                    "prompt": "範囲外の質問",
                    "expires_at": EXPIRES_AT,
                }
            ],
            conn=conn,
            title="今日の振り返り",
            display_type="daily_interview",
            completion_mode="explicit",
        )
        # Other display type is excluded
        hitl.register_run_and_questions(
            run_id="other_run_1",
            handler="other.handler",
            checkpoint=json.dumps({"target_date": "2026-12-16"}),
            question_set_id="daily",
            questions_data=[
                {
                    "question_key": "q1",
                    "question_type": "text",
                    "display_text": "別種の質問",
                    "is_required": 0,
                    "sequence": 0,
                    "prompt": "別種の質問",
                    "expires_at": EXPIRES_AT,
                }
            ],
            conn=conn,
            title="別の確認",
            display_type="other",
            completion_mode="explicit",
        )
    finally:
        conn.close()

    pack = build_context_pack(DAY)

    assert pack.target_date == DAY
    assert len(pack.day_timeline) == 1
    assert "設計作業" in pack.day_timeline_text
    assert pack.daily_note.strip() == "## 📝メモ\n- 今日のメモ"
    prompts = [item["prompt"] for item in pack.recent_questions]
    assert "前日の質問" in prompts
    assert "範囲内の未回答質問" in prompts
    assert "範囲外の質問" not in prompts
    assert "別種の質問" not in prompts
    assert len(pack.recent_answers) == 1
    assert pack.recent_answers[0]["answer"] == "固まった ／ 補足あり"
    assert "前日の質問" in pack.recent_interviews
    assert "範囲内の未回答質問" in pack.recent_interviews
    assert "固まった ／ 補足あり" in pack.recent_interviews
    assert pack.is_empty() is False


def test_context_empty_definition():
    empty = DailyInterviewContext(target_date=DAY)
    assert empty.is_empty() is True
    question_only = DailyInterviewContext(
        target_date=DAY,
        recent_questions=[{"date": "2026-12-16", "prompt": "質問"}],
    )
    assert question_only.is_empty() is True
    with_note = DailyInterviewContext(target_date=DAY, daily_note="## 📝メモ\n- x")
    assert with_note.is_empty() is False
    with_answer = DailyInterviewContext(
        target_date=DAY,
        recent_answers=[
            {"date": "2026-12-16", "prompt": "質問", "answer": "回答"}
        ],
    )
    assert with_answer.is_empty() is False
    with_timeline = _non_empty_context()
    assert with_timeline.is_empty() is False


def test_generation_prompt_receives_context_and_recent_interviews(
    test_memory_db_path, monkeypatch
):
    ctx = DailyInterviewContext(
        target_date=DAY,
        day_timeline=[
            {
                "start_at": "2026-12-17T10:00:00+09:00",
                "end_at": "2026-12-17T11:00:00+09:00",
                "kind": "actual",
                "title": "設計作業",
                "detail": "設計資料を読む",
            }
        ],
        daily_note="## 📝メモ\n- 認証の設計がまだ曖昧",
        recent_questions=[{"date": "2026-12-16", "prompt": "昨日の質問文"}],
        recent_answers=[
            {
                "date": "2026-12-16",
                "prompt": "昨日の質問文",
                "answer": "昨日の回答文",
            }
        ],
    )
    _patch_context(monkeypatch, ctx)
    _fake_llm(monkeypatch, "[]")
    _capture_notifications(monkeypatch)

    captured = {}

    def fake_render(template_path, render_context):
        captured["path"] = template_path
        captured["context"] = dict(render_context)
        return "rendered prompt"

    monkeypatch.setattr(daily_generator.prompt, "render_prompt", fake_render)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "skipped"
    assert captured["path"] == config.DAILY_INTERVIEW_PROMPT_PATH
    values = captured["context"]
    assert values["target_date"] == "2026-12-17"
    assert "設計作業" in values["day_timeline"]
    assert "設計資料を読む" in values["day_timeline"]
    assert "認証の設計がまだ曖昧" in values["daily_note"]
    assert "昨日の質問文" in values["recent_interviews"]
    assert "昨日の回答文" in values["recent_interviews"]
    assert str(values["max_questions"]) == str(config.DAILY_INTERVIEW_MAX_QUESTIONS)


def test_default_prompt_template_renders_all_variables():
    rendered = prompt.render_prompt(
        config.DAILY_INTERVIEW_PROMPT_PATH,
        {
            "target_date": "2026-12-17",
            "day_timeline": "設計作業",
            "daily_note": "メモ",
            "recent_interviews": "最近の質問",
            "max_questions": 3,
        },
    )
    assert "2026-12-17" in rendered
    assert "設計作業" in rendered
    assert "最近の質問" in rendered


# ---------------------------------------------------------------------------
# Output validation
# ---------------------------------------------------------------------------


def test_validate_generated_questions_filters_invalid_and_duplicates():
    payload = [
        {
            "prompt": " 有効な選択 ",
            "type": "choice",
            "choices": [" A ", "B"],
            "context": " 理由 ",
        },
        {"prompt": "有効な自由記述", "type": "text"},
        {"prompt": "有効な自由記述", "type": "text"},
        {"prompt": "", "type": "text"},
        {"prompt": "あ" * 301, "type": "text"},
        {"prompt": "選択肢1件", "type": "choice", "choices": ["A"]},
        {
            "prompt": "選択肢5件",
            "type": "choice",
            "choices": ["A", "B", "C", "D", "E"],
        },
        {
            "prompt": "選択肢長すぎ",
            "type": "choice",
            "choices": ["A", "い" * 41],
        },
        {"prompt": "選択肢空", "type": "choice", "choices": ["A", " "]},
        {"prompt": "選択肢重複", "type": "choice", "choices": ["A", "A"]},
        {
            "prompt": "textにchoices",
            "type": "text",
            "choices": ["A", "B"],
        },
        {"prompt": "文脈長すぎ", "type": "text", "context": "あ" * 301},
        {"prompt": "未知のtype", "type": "other"},
        "not-an-object",
    ]

    result = validate_generated_questions(payload, max_questions=3)

    assert [q.prompt for q in result] == ["有効な選択", "有効な自由記述"]
    assert result[0].type == "choice"
    assert result[0].choices == ["A", "B"]
    assert result[0].context == "理由"
    assert result[1].choices is None


def test_validate_generated_questions_enforces_max_clamp():
    valid = [
        {"prompt": f"質問{i}", "type": "text"} for i in range(5)
    ]
    assert clamp_max_questions(0) == 1
    assert clamp_max_questions(2) == 2
    assert clamp_max_questions(99) == 3
    assert len(validate_generated_questions(valid, max_questions=99)) == 3
    assert len(validate_generated_questions(valid, max_questions=2)) == 2
    assert len(validate_generated_questions(valid, max_questions=0)) == 1


def test_validate_generated_questions_rejects_non_array_top_level():
    with pytest.raises(ValueError):
        validate_generated_questions({"prompt": "x", "type": "text"})


# ---------------------------------------------------------------------------
# Generation, idempotency, registration, notification
# ---------------------------------------------------------------------------


def test_generate_registers_hitl_run_and_notifies_once(
    test_memory_db_path, monkeypatch
):
    _patch_context(monkeypatch)
    llm_response = json.dumps(
        [
            {
                "prompt": "午後は設計資料を読んでいましたが、引っかかったことは？",
                "type": "choice",
                "choices": ["まだ曖昧な点がある", "おおむね固まった"],
                "context": "設計資料の閲覧が長かったことから",
            },
            {
                "prompt": "他に気になっていることはありますか？",
                "type": "text",
            },
            {
                "prompt": "",
                "type": "text",
            },
        ],
        ensure_ascii=False,
    )
    llm_calls = _fake_llm(monkeypatch, llm_response)
    events = _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)
    assert result["status"] == "created"
    assert result["created"] is True
    assert result["run_id"] == RUN_ID
    assert result["target_date"] == "2026-12-17"
    assert result["question_count"] == 2
    assert len(llm_calls) == 1

    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        assert run is not None
        assert run["handler"] == "daily_interview.apply_answers"
        assert run["display_type"] == "daily_interview"
        assert run["completion_mode"] == "explicit"
        assert run["status"] == "pending_user"
        assert run["active_question_set_id"] == "daily"
        assert json.loads(run["checkpoint"]) == {"target_date": "2026-12-17"}
        assert "2026-12-17" in (run["description"] or "")

        questions = hitl_store.get_questions_by_set(RUN_ID, "daily", conn)
        assert [q["question_key"] for q in questions] == ["q1", "q2"]
        assert [q["question_type"] for q in questions] == ["select", "text"]
        assert [q["sequence"] for q in questions] == [0, 1]
        for q in questions:
            assert q["is_required"] == 0
            assert q["status"] == "pending"
            assert q["expires_at"] == EXPIRES_AT
            assert q["display_text"] == q["prompt"]
        q1, q2 = questions
        assert q1["prompt"] == "午後は設計資料を読んでいましたが、引っかかったことは？"
        assert q1["choices"] == [
            {"value": "c1", "label": "まだ曖昧な点がある"},
            {"value": "c2", "label": "おおむね固まった"},
        ]
        assert q1["context_json"] == {"reason": "設計資料の閲覧が長かったことから"}
        assert q2["choices"] is None
        assert q2["prompt"] == "他に気になっていることはありますか？"
    finally:
        conn.close()

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "daily_interview"
    assert event.target_id == RUN_ID
    assert event.category == "reminder"
    assert event.relative_link == f"/daily-interview?run_id={RUN_ID}"
    assert "引っかかった" not in event.body
    assert "気になっている" not in event.body

    # Idempotent re-run: no LLM call, no new questions, no second notification.
    second = daily_service.generate_daily_interview(DAY)
    assert second["status"] == "existing"
    assert second["created"] is False
    assert second["run_id"] == RUN_ID
    assert len(llm_calls) == 1
    assert len(events) == 1

    conn = get_db_connection()
    try:
        assert len(hitl_store.get_questions_by_set(RUN_ID, "daily", conn)) == 2
    finally:
        conn.close()


def test_generate_skips_when_context_empty(test_memory_db_path, monkeypatch):
    from obsidian_ai_hub.day_context import service as day_context_service

    monkeypatch.setattr(
        day_context_service,
        "build_day_timeline",
        lambda day, max_items=30: {"date": str(day), "events": [], "truncated": False},
    )
    llm_calls = _fake_llm(monkeypatch, "[]")
    events = _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "skipped"
    assert result["created"] is False
    assert result["reason"] == "no_context"
    assert llm_calls == []
    assert events == []
    conn = get_db_connection()
    try:
        assert hitl_store.get_run(RUN_ID, conn) is None
    finally:
        conn.close()


def test_generate_does_not_create_run_when_llm_fails(
    test_memory_db_path, monkeypatch
):
    _patch_context(monkeypatch)
    _fake_llm(monkeypatch, RuntimeError("LLM down"))
    events = _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "error"
    assert result["reason"] == "llm_error"
    assert "LLM down" in result["error"]
    assert events == []
    conn = get_db_connection()
    try:
        assert hitl_store.get_run(RUN_ID, conn) is None
    finally:
        conn.close()


@pytest.mark.parametrize(
    "response",
    ["not json", '{"prompt": "質問", "type": "text"}'],
)
def test_generate_does_not_create_run_on_invalid_json(
    test_memory_db_path, monkeypatch, response
):
    _patch_context(monkeypatch)
    _fake_llm(monkeypatch, response)
    events = _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "error"
    assert result["reason"] == "invalid_json"
    assert events == []
    conn = get_db_connection()
    try:
        assert hitl_store.get_run(RUN_ID, conn) is None
    finally:
        conn.close()


def test_generate_does_not_create_run_when_no_valid_questions(
    test_memory_db_path, monkeypatch
):
    _patch_context(monkeypatch)
    _fake_llm(monkeypatch, json.dumps([{"prompt": "", "type": "text"}]))
    events = _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "no_questions"
    assert events == []
    conn = get_db_connection()
    try:
        assert hitl_store.get_run(RUN_ID, conn) is None
    finally:
        conn.close()


def test_generate_keeps_run_when_notification_fails(
    test_memory_db_path, monkeypatch
):
    _patch_context(monkeypatch)
    _fake_llm(
        monkeypatch,
        json.dumps([{"prompt": "質問です", "type": "text"}], ensure_ascii=False),
    )
    import obsidian_ai_hub.notifications as notifications_pkg

    def failing_publish(event):
        raise RuntimeError("notification down")

    monkeypatch.setattr(
        notifications_pkg, "publish_notification_result", failing_publish
    )

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "created"
    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        assert run is not None
        assert len(hitl_store.get_questions_by_set(RUN_ID, "daily", conn)) == 1
    finally:
        conn.close()


def test_generate_respects_max_questions_config(
    test_memory_db_path, monkeypatch
):
    _patch_context(monkeypatch)
    monkeypatch.setattr(config, "DAILY_INTERVIEW_MAX_QUESTIONS", 99)
    response = json.dumps(
        [{"prompt": f"質問{i}", "type": "text"} for i in range(5)],
        ensure_ascii=False,
    )
    _fake_llm(monkeypatch, response)
    _capture_notifications(monkeypatch)

    result = daily_service.generate_daily_interview(DAY)

    assert result["status"] == "created"
    assert result["question_count"] == 3


# ---------------------------------------------------------------------------
# Handler and daily-note formatting
# ---------------------------------------------------------------------------


def test_handler_writes_qa_block_once_with_label_and_comment(
    test_memory_db_path, monkeypatch
):
    _register_run()
    note_path = _create_daily_note(DAY)
    conn = get_db_connection()
    try:
        hitl.submit_answer(
            RUN_ID,
            "daily",
            "q1",
            {"value": "c1", "comment": "補足あり"},
            conn,
        )
        hitl.submit_answer(
            RUN_ID,
            "daily",
            "q2",
            {"value": "本文の回答", "comment": None},
            conn,
        )
        run = hitl_store.get_run(RUN_ID, conn)
        ctx = HitlContext(
            run_id=RUN_ID,
            checkpoint=run["checkpoint"],
            answers_by_question_key={"q1": "c1", "q2": "本文の回答"},
            conn=conn,
            raw_answers_by_question_key={
                "q1": {"value": "c1", "comment": "補足あり"},
                "q2": {"value": "本文の回答", "comment": None},
            },
        )

        result = apply_answers(ctx)
        assert result.status == "completed"

        content = note_path.read_text(encoding="utf-8")
        assert "## 🗣️ 日次インタビュー" in content
        assert "<!-- daily-interview:2026-12-17 -->" in content
        assert "- 質問: 午後は設計資料を読んでいましたが、引っかかったことは？" in content
        assert "  - 回答: まだ曖昧な点がある ／ 補足あり" in content
        assert "- 質問: 他に気になっていることはありますか？" in content
        assert "  - 回答: 本文の回答" in content
        assert "c1" not in content

        # Re-running the handler must not duplicate the block.
        again = apply_answers(ctx)
        assert again.status == "completed"
        content_again = note_path.read_text(encoding="utf-8")
        assert content_again == content
        assert content_again.count("<!-- daily-interview:2026-12-17 -->") == 1
        assert content_again.count("## 🗣️ 日次インタビュー") == 1
    finally:
        conn.close()


def test_handler_with_no_answers_writes_nothing(
    test_memory_db_path, monkeypatch
):
    _register_run()
    note_path = reader.get_daily_note_path(DAY)
    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        ctx = HitlContext(
            run_id=RUN_ID,
            checkpoint=run["checkpoint"],
            answers_by_question_key={},
            conn=conn,
            raw_answers_by_question_key={},
        )
        result = apply_answers(ctx)
        assert result.status == "completed"
        assert not note_path.exists()
    finally:
        conn.close()


def test_handler_ignores_non_answered_and_empty_answers(
    test_memory_db_path, monkeypatch
):
    _register_run()
    note_path = reader.get_daily_note_path(DAY)
    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        # q1 is still pending, q2 is answered with only whitespace.
        ctx = HitlContext(
            run_id=RUN_ID,
            checkpoint=run["checkpoint"],
            answers_by_question_key={"q1": "c1", "q2": "   "},
            conn=conn,
            raw_answers_by_question_key={
                "q1": {"value": "c1", "comment": "x"},
                "q2": {"value": "   ", "comment": None},
            },
        )
        result = apply_answers(ctx)
        assert result.status == "completed"
        assert not note_path.exists()
    finally:
        conn.close()


def test_handler_failure_returns_fail_and_keeps_answers(
    test_memory_db_path, monkeypatch
):
    _register_run()
    conn = get_db_connection()
    try:
        hitl.submit_answer(
            RUN_ID,
            "daily",
            "q1",
            {"value": "c1", "comment": None},
            conn,
        )
        run = hitl_store.get_run(RUN_ID, conn)
        ctx = HitlContext(
            run_id=RUN_ID,
            checkpoint=run["checkpoint"],
            answers_by_question_key={"q1": "c1"},
            conn=conn,
            raw_answers_by_question_key={"q1": {"value": "c1", "comment": None}},
        )
        monkeypatch.setattr(
            daily_handler,
            "write_daily_interview_answers",
            lambda target_date, pairs: (_ for _ in ()).throw(OSError("disk full")),
        )

        result = apply_answers(ctx)

        assert result.status == "failed"
        assert "disk full" in (result.error_message or "")
        questions = hitl_store.get_questions_by_set(RUN_ID, "daily", conn)
        q1 = next(q for q in questions if q["question_key"] == "q1")
        assert q1["status"] == "answered"
        assert q1["answer"]["value"] == "c1"
    finally:
        conn.close()


def test_handler_fails_on_missing_or_invalid_checkpoint(test_memory_db_path):
    conn = get_db_connection()
    try:
        ctx = HitlContext(
            run_id="missing",
            checkpoint=None,
            answers_by_question_key={},
            conn=conn,
            raw_answers_by_question_key={},
        )
        assert apply_answers(ctx).status == "failed"

        ctx2 = HitlContext(
            run_id="missing",
            checkpoint="not json",
            answers_by_question_key={},
            conn=conn,
            raw_answers_by_question_key={},
        )
        assert apply_answers(ctx2).status == "failed"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Recovery apply_answers_for_run
# ---------------------------------------------------------------------------


def _answered_failed_run():
    _register_run()
    conn = get_db_connection()
    try:
        hitl.submit_answer(
            RUN_ID,
            "daily",
            "q1",
            {"value": "c1", "comment": "補足"},
            conn,
        )
        hitl.submit_answer(
            RUN_ID,
            "daily",
            "q2",
            {"value": "本文", "comment": None},
            conn,
        )
    finally:
        conn.close()
    _set_run_status(RUN_ID, "failed", "write failed")


def test_apply_answers_for_run_recovers_failed_run(test_memory_db_path, monkeypatch):
    _answered_failed_run()
    note_path = _create_daily_note(DAY)

    result = daily_service.apply_answers_for_run(RUN_ID)

    assert result["status"] == "completed"
    assert result["run_id"] == RUN_ID
    assert result["target_date"] == "2026-12-17"
    assert result["answer_count"] == 2
    assert result["written"] is True

    content = note_path.read_text(encoding="utf-8")
    assert "## 🗣️ 日次インタビュー" in content
    assert "  - 回答: まだ曖昧な点がある ／ 補足" in content
    assert "  - 回答: 本文" in content

    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        assert run["status"] == "completed"
        assert run["error_message"] is None
    finally:
        conn.close()

    with pytest.raises(ValueError):
        daily_service.apply_answers_for_run(RUN_ID)


def test_apply_answers_for_run_rejects_pending_and_missing(test_memory_db_path):
    _register_run()
    with pytest.raises(ValueError):
        daily_service.apply_answers_for_run(RUN_ID)
    with pytest.raises(ValueError):
        daily_service.apply_answers_for_run("dint_2099-01-01")


def test_apply_answers_for_run_marks_completed_even_with_existing_marker(
    test_memory_db_path,
):
    _answered_failed_run()
    note_path = _create_daily_note(
        DAY,
        "# Daily\n## 🗣️ 日次インタビュー\n<!-- daily-interview:2026-12-17 -->\n"
        "- 質問: 既存\n  - 回答: 既存回答\n",
    )
    before = note_path.read_text(encoding="utf-8")

    result = daily_service.apply_answers_for_run(RUN_ID)

    assert result["status"] == "completed"
    assert result["written"] is False
    assert note_path.read_text(encoding="utf-8") == before
    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        assert run["status"] == "completed"
    finally:
        conn.close()


def test_apply_answers_for_run_write_failure_keeps_failed(
    test_memory_db_path, monkeypatch
):
    _answered_failed_run()
    monkeypatch.setattr(
        daily_service,
        "write_daily_interview_answers",
        lambda target_date, pairs: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(RuntimeError):
        daily_service.apply_answers_for_run(RUN_ID)

    conn = get_db_connection()
    try:
        run = hitl_store.get_run(RUN_ID, conn)
        assert run["status"] == "failed"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Memory extraction and planner notes
# ---------------------------------------------------------------------------


def test_memory_extraction_includes_interview_and_planner_excludes_it():
    note = (
        "# 2026-12-17\n"
        "## 📝メモ\n"
        "- メモの内容\n"
        "## 🗣️ 日次インタビュー\n"
        "<!-- daily-interview:2026-12-17 -->\n"
        "- 質問: 午後はどうでしたか？\n"
        "  - 回答: おおむね進んだ\n"
    )

    extracted = _extract_memory_source_content(note)
    assert "## 🗣️ 日次インタビュー" in extracted
    assert "おおむね進んだ" in extracted
    assert "メモの内容" in extracted

    assert planner_notes.extract_citable_lines(note) == ["メモの内容"]
    interview_only = (
        "## 🗣️ 日次インタビュー\n"
        "<!-- daily-interview:2026-12-17 -->\n"
        "- 質問: 質問\n"
        "  - 回答: 回答\n"
    )
    assert planner_notes.extract_citable_lines(interview_only) == []


# ---------------------------------------------------------------------------
# CLI parsing
# ---------------------------------------------------------------------------


def _parse_cli(argv):
    return build_tree().parse_args(argv, namespace=argparse.Namespace())


def test_cli_parses_daily_interview_and_apply():
    interview = _parse_cli(
        ["daily", "interview", "--date", "2026-12-17", "--json"]
    )
    assert interview.daily_command == "interview"
    assert interview.daily_interview_command is None
    assert interview.date == "2026-12-17"
    assert interview.json is True
    assert callable(interview.handler)

    apply_ns = _parse_cli(
        ["daily", "interview", "apply", "--run-id", RUN_ID, "--json"]
    )
    assert apply_ns.daily_command == "interview"
    assert apply_ns.daily_interview_command == "apply"
    assert apply_ns.run_id == RUN_ID
    assert apply_ns.json is True
    assert callable(apply_ns.handler)
    assert apply_ns.handler is not interview.handler

    parent_json_before_apply = _parse_cli(
        ["daily", "interview", "--json", "apply", "--run-id", RUN_ID]
    )
    assert parent_json_before_apply.daily_interview_command == "apply"
    assert parent_json_before_apply.json is True


def test_cli_apply_rejects_invalid_run_id_with_exit_2(monkeypatch):
    def fake_apply(run_id):
        raise ValueError(f"Run {run_id} not found")

    monkeypatch.setattr(daily_service, "apply_answers_for_run", fake_apply)
    args = _parse_cli(["daily", "interview", "apply", "--run-id", "missing"])
    with pytest.raises(SystemExit) as exc_info:
        args.handler(args)
    assert exc_info.value.code == 2


def test_cli_interview_invalid_date_fails_parse():
    with pytest.raises(SystemExit):
        _parse_cli(["daily", "interview", "--date", "2026/12/17"])
