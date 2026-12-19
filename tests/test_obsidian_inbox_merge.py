from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from obsidian_ai_hub import obsidian_inbox_merge


def test_merge_content_into_daily_note_completes_successfully(tmp_path: Path):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value='{"category":"memo"}',
        ),
        patch.object(obsidian_inbox_merge.add_research_theme, "append_research_theme"),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "some content", daily_file, "08:30"
        )

    assert result is not None
    assert "some content" in daily_file.read_text(encoding="utf-8")


def test_merge_content_with_location_completes_successfully(tmp_path: Path):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📍今日の移動\n", encoding="utf-8")
    content = "---\nlocation: home\n---\nmoving"

    with patch.object(
        obsidian_inbox_merge.config, "LOCATION_MAP", {"home": "Home"}, create=True
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            content, daily_file, "07:45"
        )

    assert result == "location"
    assert "07:45" in daily_file.read_text(encoding="utf-8")
    assert "Home" in daily_file.read_text(encoding="utf-8")


def test_merge_content_calendar_registers_hitl_and_keeps_memo(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value=(
                '{"category":"calendar","calendar_event":{'
                '"title":"歯医者","start_time":"2026-05-10T14:00:00",'
                '"end_time":"2026-05-10T15:00:00","location":"駅前クリニック"}}'
            ),
        ),
        patch.object(obsidian_inbox_merge.add_research_theme, "append_research_theme"),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "明日14時から歯医者", daily_file, "08:30"
        )

    assert result == "calendar"
    merged = daily_file.read_text(encoding="utf-8")
    assert "[calendar]" in merged
    assert "明日14時から歯医者" in merged

    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.hitl.store import list_runs

    conn = get_db_connection()
    try:
        runs, _ = list_runs(conn=conn)
        calendar_runs = [
            r for r in runs if r["handler"] == "calendar.add_approved_event"
        ]
    finally:
        conn.close()
    assert len(calendar_runs) == 1
    assert calendar_runs[0]["status"] == "pending_user"


def test_repeated_calendar_merge_does_not_duplicate_approval_run(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value=(
            '{"category":"calendar","calendar_event":{'
            '"title":"歯医者","start_time":"2026-05-10T14:00:00",'
            '"end_time":"2026-05-10T15:00:00","location":"駅前クリニック"}}'
        ),
    ):
        obsidian_inbox_merge.merge_content_into_daily_note(
            "明日14時から歯医者", daily_file, "08:30"
        )
        obsidian_inbox_merge.merge_content_into_daily_note(
            "明日14時から歯医者", daily_file, "08:30"
        )

    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.hitl.store import list_runs

    conn = get_db_connection()
    try:
        runs, _ = list_runs(conn=conn)
        calendar_runs = [
            r for r in runs if r["handler"] == "calendar.add_approved_event"
        ]
    finally:
        conn.close()
    assert len(calendar_runs) == 1


def test_merge_content_reminder_registers_hitl_and_keeps_memo(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value=(
                '{"category":"reminder","reminder":{'
                '"title":"本の返却","due_date":"2026-05-15T18:00:00"}}'
            ),
        ),
        patch.object(obsidian_inbox_merge.add_research_theme, "append_research_theme"),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )

    assert result == "reminder"
    merged = daily_file.read_text(encoding="utf-8")
    assert "# Daily" in merged
    assert "## 📝メモ" in merged
    assert "- 08:30 [reminder] 明日までに本を返す" in merged

    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.hitl.store import list_runs

    conn = get_db_connection()
    try:
        runs, _ = list_runs(conn=conn)
        reminder_runs = [
            r for r in runs if r["handler"] == "reminders.add_approved_reminder"
        ]
    finally:
        conn.close()
    assert len(reminder_runs) == 1
    assert reminder_runs[0]["status"] == "pending_user"


def test_repeated_reminder_merge_does_not_duplicate_approval_run(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value=(
            '{"category":"reminder","reminder":{'
            '"title":"本の返却","due_date":"2026-05-15T18:00:00"}}'
        ),
    ):
        obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )
        obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )

    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.hitl.store import list_runs

    conn = get_db_connection()
    try:
        runs, _ = list_runs(conn=conn)
        reminder_runs = [
            r for r in runs if r["handler"] == "reminders.add_approved_reminder"
        ]
    finally:
        conn.close()
    assert len(reminder_runs) == 1


def _count_reminder_runs() -> int:
    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.hitl.store import list_runs

    conn = get_db_connection()
    try:
        runs, _ = list_runs(conn=conn)
        reminder_runs = [
            r for r in runs if r["handler"] == "reminders.add_approved_reminder"
        ]
    finally:
        conn.close()
    return len(reminder_runs)


def test_merge_content_reminder_missing_title_falls_back_to_memo(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value=(
            '{"category":"reminder","reminder":{"due_date":"2026-05-15T18:00:00"}}'
        ),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )

    assert result == "memo"
    merged = daily_file.read_text(encoding="utf-8")
    assert "[memo]" in merged
    assert _count_reminder_runs() == 0


def test_merge_content_reminder_invalid_due_date_falls_back_to_memo(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value=(
            '{"category":"reminder","reminder":{'
            '"title":"本の返却","due_date":"not-a-date"}}'
        ),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )

    assert result == "memo"
    merged = daily_file.read_text(encoding="utf-8")
    assert "[memo]" in merged
    assert _count_reminder_runs() == 0


def test_merge_content_reminder_empty_due_date_is_accepted(
    tmp_path: Path, test_memory_db_path
):
    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value=(
            '{"category":"reminder","reminder":{"title":"本の返却","due_date":""}}'
        ),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "明日までに本を返す", daily_file, "08:30"
        )

    assert result == "reminder"
    merged = daily_file.read_text(encoding="utf-8")
    assert "[reminder]" in merged
    assert _count_reminder_runs() == 1


def _count_task_agent_tasks() -> int:
    from obsidian_ai_hub.tasks import store as task_store

    return len(task_store.list_tasks())


def test_merge_content_task_submits_via_task_agent_intake(
    tmp_path: Path, test_memory_db_path
):
    from obsidian_ai_hub.tasks import intake as task_intake

    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value='{"category":"task"}',
        ),
        patch.object(
            task_intake, "submit_request", wraps=task_intake.submit_request
        ) as submit_spy,
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "xxxを実行して", daily_file, "08:30"
        )

    assert result == "task"
    submit_spy.assert_called_once_with("xxxを実行して")
    assert _count_task_agent_tasks() == 1
    merged = daily_file.read_text(encoding="utf-8")
    assert "- 08:30 [task] xxxを実行して" in merged


def test_merge_content_non_task_does_not_submit_to_task_agent(
    tmp_path: Path, test_memory_db_path
):
    from obsidian_ai_hub.tasks import intake as task_intake

    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value='{"category":"memo"}',
        ),
        patch.object(task_intake, "submit_request") as submit_mock,
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "just a memo", daily_file, "08:30"
        )

    assert result == "memo"
    submit_mock.assert_not_called()
    assert _count_task_agent_tasks() == 0
    assert "[memo]" in daily_file.read_text(encoding="utf-8")


def test_merge_content_task_submit_failure_keeps_existing_behavior(
    tmp_path: Path, test_memory_db_path
):
    from obsidian_ai_hub.tasks import intake as task_intake

    daily_file = tmp_path / "2026-05-09.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with (
        patch.object(
            obsidian_inbox_merge.llm_client,
            "generate_llm_response",
            return_value='{"category":"task"}',
        ),
        patch.object(
            task_intake, "submit_request", side_effect=RuntimeError("boom")
        ),
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "xxxを実行して", daily_file, "08:30"
        )

    assert result == "task"
    assert _count_task_agent_tasks() == 0
    merged = daily_file.read_text(encoding="utf-8")
    assert "- 08:30 [task] xxxを実行して" in merged


def test_merge_content_attaches_context_line_from_captured_at(
    tmp_path: Path, test_memory_db_path
):
    from datetime import datetime, timedelta, timezone

    from obsidian_ai_hub import memory
    from obsidian_ai_hub.activity import segment_store as activity_store

    conn = memory.get_db_connection()
    try:
        activity_store.add_segment(
            conn=conn,
            activity_date="2026-12-17",
            start_at="2026-12-17T14:15:00",
            app_name="Code",
            summary="設計資料を読む",
            category="設計",
        )
        conn.commit()
    finally:
        conn.close()

    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")
    captured_at = datetime(2026, 12, 17, 14, 32, tzinfo=timezone(timedelta(hours=9)))

    with patch.object(
        obsidian_inbox_merge.llm_client,
        "generate_llm_response",
        return_value='{"category":"memo"}',
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "音声と画面の組み合わせが大事かも",
            daily_file,
            "14:32",
            captured_at=captured_at,
        )

    assert result == "memo"
    merged = daily_file.read_text(encoding="utf-8")
    assert "音声と画面の組み合わせが大事かも" in merged
    assert "<!-- aihub-context --> 背景(AI):" in merged
    assert "14:15" in merged


def test_merge_content_location_branch_has_no_context_line(
    tmp_path: Path, test_memory_db_path
):
    from datetime import datetime, timedelta, timezone

    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n## 📍今日の移動\n", encoding="utf-8")
    captured_at = datetime(2026, 12, 17, 7, 45, tzinfo=timezone(timedelta(hours=9)))

    with patch.object(
        obsidian_inbox_merge.config, "LOCATION_MAP", {"home": "Home"}, create=True
    ):
        result = obsidian_inbox_merge.merge_content_into_daily_note(
            "---\nlocation: home\n---\nmoving",
            daily_file,
            "07:45",
            captured_at=captured_at,
        )

    assert result == "location"
    assert "aihub-context" not in daily_file.read_text(encoding="utf-8")
