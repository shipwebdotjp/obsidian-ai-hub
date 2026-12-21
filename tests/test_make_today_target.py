from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from obsidian_ai_hub.daily_interview.context import extract_daily_note_excerpt
from obsidian_ai_hub.line_notification.builder import build_daily_message_text
from obsidian_ai_hub.morning_focus.models import MorningFocusSuggestion
from obsidian_ai_hub.morning_focus.service import run_morning_focus
from obsidian_ai_hub.planner import notes as planner_notes
from obsidian_ai_hub.utils import config, reader
from obsidian_ai_hub.utils.daily_note_context import (
    MORNING_FOCUS_END_MARKER,
    MORNING_FOCUS_START_MARKER,
    extract_section_body,
    section_has_user_content,
    strip_context_lines,
)
from obsidian_ai_hub.utils.daily_note_writer import DailyNoteBusy

DAY = date(2026, 12, 21)


def _write_template() -> None:
    config.TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.TEMPLATE_PATH.write_text(
        "## 🚩今日の目標\n## 📝メモ\n",
        encoding="utf-8",
    )


def _write_note(day: date, text: str) -> Path:
    path = reader.get_daily_note_path(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _material_note() -> str:
    return (
        "# 2026/12/21\n"
        "## 🚩今日の目標\n"
        "\n"
        "## 📅 今日の予定\n"
        "10:00 設計レビュー\n"
        "## ✅今日のタスク\n"
        "- [ ] 設計メモを書く\n"
        "## 📝メモ\n"
        "認証設計の曖昧点が残っている\n"
    )


def _llm_response(**overrides: str) -> str:
    payload = {
        "focus": "午前中は設計の曖昧点を1つに絞る",
        "reason": "午後は予定が詰まっているため",
        "question": "認証設計のうち、今日決めなくてもいい部分はどこ？",
        "alternative": "5分だけ論点をメモする",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def test_run_morning_focus_writes_block_and_excludes_it_from_consumers(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())

    calls = []

    def fake_llm(**kwargs):
        calls.append(kwargs)
        return _llm_response()

    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        fake_llm,
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "written"
    assert result["written"] is True
    assert result["suggestion"]["focus"] == "午前中は設計の曖昧点を1つに絞る"
    assert len(calls) == 1
    assert "認証設計の曖昧点が残っている" in calls[0]["prompt"]
    assert "午前中は設計の曖昧点を1つに絞る" in calls[0]["prompt"]

    written = path.read_text(encoding="utf-8")
    assert MORNING_FOCUS_START_MARKER in written
    assert MORNING_FOCUS_END_MARKER in written
    assert "- おすすめ焦点: 午前中は設計の曖昧点を1つに絞る" in written
    assert "  - 理由: 午後は予定が詰まっているため" in written
    assert "  - 問い: 認証設計のうち、今日決めなくてもいい部分はどこ？" in written
    assert "  - 軽い代替: 5分だけ論点をメモする" in written
    assert "- [ ] 午前中は" not in written

    # Existing 8:30 LINE notification reads the section and hides HTML markers.
    line_text = build_daily_message_text(datetime(2026, 12, 21))
    assert "午前中は設計の曖昧点を1つに絞る" in line_text
    assert "認証設計のうち、今日決めなくてもいい部分はどこ？" in line_text
    assert MORNING_FOCUS_START_MARKER not in line_text
    assert MORNING_FOCUS_END_MARKER not in line_text

    # AI output is not citable user intent for planner proposals.
    citable = planner_notes.extract_citable_lines_with_sections(written)
    citable_text = [text for text, _section in citable]
    assert "設計メモを書く" in citable_text
    assert all("おすすめ焦点" not in text for text in citable_text)
    assert all("午前中は設計の曖昧点" not in text for text in citable_text)

    # Daily interview context and generic stripping exclude the AI block.
    interview_excerpt = extract_daily_note_excerpt(written)
    assert "認証設計の曖昧点が残っている" in interview_excerpt
    assert "おすすめ焦点" not in interview_excerpt
    stripped = strip_context_lines(written)
    assert "おすすめ焦点" not in stripped
    assert "認証設計の曖昧点が残っている" in stripped


def test_run_morning_focus_is_idempotent_and_never_calls_llm_again(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())

    responses = iter([_llm_response(), _llm_response(focus="別の焦点")])
    calls = []

    def fake_llm(**kwargs):
        calls.append(kwargs)
        return next(responses)

    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        fake_llm,
    )

    first = run_morning_focus(DAY)
    content_after_first = path.read_text(encoding="utf-8")
    second = run_morning_focus(DAY)

    assert first["status"] == "written"
    assert second["status"] == "skipped"
    assert second["reason"] == "already_generated"
    assert len(calls) == 1
    assert path.read_text(encoding="utf-8") == content_after_first
    assert content_after_first.count(MORNING_FOCUS_START_MARKER) == 1


def test_run_morning_focus_skips_when_user_already_wrote_goal(monkeypatch):
    _write_template()
    path = _write_note(
        DAY,
        _material_note().replace(
            "## 🚩今日の目標\n", "## 🚩今日の目標\n- 自分の決めた目標\n"
        ),
    )
    before = path.read_text(encoding="utf-8")
    called = []
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: called.append(kwargs),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "user_written"
    assert called == []
    assert path.read_text(encoding="utf-8") == before


def test_line_notification_omits_empty_goal_without_swallowing_next_section():
    _write_template()
    _write_note(
        DAY,
        "## 🚩今日の目標\n## ✅今日のタスク\n- [ ] タスクA\n",
    )

    line_text = build_daily_message_text(datetime(2026, 12, 21))

    assert "🚩今日の目標" not in line_text
    assert "タスクA" in line_text


def test_run_morning_focus_skips_when_no_material(monkeypatch):
    _write_template()
    path = _write_note(
        DAY,
        "## 🚩今日の目標\n\n## ✅今日のタスク\n- [ ] \n## 📝メモ\n",
    )
    before = path.read_text(encoding="utf-8")
    called = []
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: called.append(kwargs),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "no_material"
    assert called == []
    assert path.read_text(encoding="utf-8") == before


def test_run_morning_focus_empty_suggestion_skips_write(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: _llm_response(
            focus="", reason="", question="", alternative=""
        ),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "no_focus"
    assert path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("response", "expected_reason"),
    [
        ("not json", "invalid_json"),
        ("[]", "invalid_json"),
        (json.dumps({"focus": "焦点だけ"}), "invalid_output"),
        (_llm_response(question=""), "invalid_output"),
    ],
)
def test_run_morning_focus_invalid_llm_output_leaves_note_unchanged(
    monkeypatch, response: str, expected_reason: str
):
    _write_template()
    path = _write_note(DAY, _material_note())
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: response,
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "error"
    assert result["reason"] == expected_reason
    assert path.read_text(encoding="utf-8") == before


def test_run_morning_focus_does_not_overwrite_concurrent_user_write(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())

    def fake_generate(context):
        path.write_text(
            _material_note().replace(
                "## 🚩今日の目標\n", "## 🚩今日の目標\n- 本人が書いた\n"
            ),
            encoding="utf-8",
        )
        return MorningFocusSuggestion(
            focus="焦点",
            reason="理由",
            question="問い",
        )

    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.service.generate_suggestion",
        fake_generate,
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "existing_block_or_user_content"
    content = path.read_text(encoding="utf-8")
    assert "- 本人が書いた" in content
    assert MORNING_FOCUS_START_MARKER not in content


def test_extract_section_body_keeps_subheadings_and_fenced_hash_lines():
    note = (
        "## 🚩今日の目標\n"
        "### 午前\n"
        "- 本人の目標\n"
        "```\n# not a heading\n```\n"
        "## ✅今日のタスク\n"
        "- タスクA\n"
    )

    body = extract_section_body(note, "## 🚩今日の目標")
    assert "### 午前" in body
    assert "- 本人の目標" in body
    assert "# not a heading" in body
    assert "タスクA" not in body
    assert extract_section_body(note, "## ✅今日のタスク") == "- タスクA"


def test_extract_section_body_ignores_fake_header_in_code_fence():
    note = (
        "```markdown\n"
        "## 🚩今日の目標\n"
        "fake\n"
        "```\n"
        "## 🚩今日の目標\n"
        "real body\n"
        "## ✅今日のタスク\n"
        "- task\n"
    )

    assert extract_section_body(note, "## 🚩今日の目標") == "real body"
    assert section_has_user_content(
        f"{MORNING_FOCUS_START_MARKER}\n- おすすめ焦点: ai\n{MORNING_FOCUS_END_MARKER}\n"
    ) is False


def test_run_morning_focus_inserts_under_real_heading_not_code_fence(monkeypatch):
    _write_template()
    note = (
        "```markdown\n"
        "## 🚩今日の目標\n"
        "fake example\n"
        "```\n"
        "## 🚩今日の目標\n"
        "## ✅今日のタスク\n"
        "- [ ] 設計メモを書く\n"
    )
    path = _write_note(DAY, note)
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: _llm_response(),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "written"
    content = path.read_text(encoding="utf-8")
    assert "```markdown\n## 🚩今日の目標\nfake example\n```\n" in content
    assert content.index(MORNING_FOCUS_START_MARKER) > content.rfind(
        "## 🚩今日の目標"
    )
    assert extract_section_body(content, "## 🚩今日の目標").startswith(
        MORNING_FOCUS_START_MARKER
    )


def test_run_morning_focus_skips_when_goal_heading_missing(monkeypatch):
    _write_template()
    note = "## 📝メモ\n認証設計の曖昧点が残っている\n"
    path = _write_note(DAY, note)
    called = []
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: called.append(kwargs) or _llm_response(),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert path.read_text(encoding="utf-8") == note
    assert len(called) == 1


def test_run_morning_focus_does_not_write_marker_inside_generated_line(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: _llm_response(
            focus=f"焦点 {MORNING_FOCUS_END_MARKER} 注入"
        ),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert path.read_text(encoding="utf-8") == before


def test_run_morning_focus_skips_when_user_goal_is_under_subheading(monkeypatch):
    _write_template()
    path = _write_note(
        DAY,
        _material_note().replace(
            "## 🚩今日の目標\n",
            "## 🚩今日の目標\n### 午前\n- 自分の決めた目標\n",
        ),
    )
    before = path.read_text(encoding="utf-8")
    called = []
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: called.append(kwargs),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "user_written"
    assert called == []
    assert path.read_text(encoding="utf-8") == before


def test_run_morning_focus_returns_error_on_context_error(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.service.build_morning_focus_context",
        lambda day: (_ for _ in ()).throw(RuntimeError("context broke")),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "error"
    assert result["reason"] == "context_error"
    assert path.read_text(encoding="utf-8") == before


def test_run_morning_focus_skips_on_daily_note_busy(monkeypatch):
    _write_template()
    path = _write_note(DAY, _material_note())
    before = path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.generator.llm_client.generate_llm_response",
        lambda **kwargs: _llm_response(),
    )
    monkeypatch.setattr(
        "obsidian_ai_hub.morning_focus.service.write_ai_block_if_section_empty",
        lambda *args, **kwargs: (_ for _ in ()).throw(DailyNoteBusy("busy")),
    )

    result = run_morning_focus(DAY)

    assert result["status"] == "skipped"
    assert result["reason"] == "daily_note_busy"
    assert path.read_text(encoding="utf-8") == before


def test_main_raises_on_generation_error_and_returns_result(monkeypatch):
    from obsidian_ai_hub import make_today_target

    monkeypatch.setattr(
        "obsidian_ai_hub.make_today_target.run_morning_focus",
        lambda target_date=None: {"status": "skipped", "reason": "no_material"},
    )
    assert make_today_target.main()["status"] == "skipped"

    monkeypatch.setattr(
        "obsidian_ai_hub.make_today_target.run_morning_focus",
        lambda target_date=None: {"status": "error", "error": "boom"},
    )
    with pytest.raises(RuntimeError):
        make_today_target.main()
