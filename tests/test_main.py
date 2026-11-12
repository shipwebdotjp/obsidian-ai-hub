from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

from obsidian_ai_hub import main as main_module


def test_workflow_wait_requires_workflow_run(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--workflow-wait"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "requires --workflow-run" in mock_error.call_args[0][0]


def test_workflow_ops_are_exclusive(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--workflow-run", "wrev_1", "--workflow-import", "x.json"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "同時に指定できません" in mock_error.call_args[0][0]


def test_workflow_timeout_requires_wait_even_at_default(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--workflow-run", "wrev_1", "--workflow-timeout", "1800"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "requires --workflow-wait" in mock_error.call_args[0][0]


def test_workflow_publish_dispatches_to_cli(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--workflow-publish", "wrev_1"])

    with patch(
        "obsidian_ai_hub.workflow.cli.publish_revision", return_value=0
    ) as mock_publish:
        with patch.object(sys, "exit") as mock_exit:
            main_module.main()
    mock_publish.assert_called_once_with("wrev_1")
    mock_exit.assert_called_once_with(0)


def test_vault_write_dispatches_with_file_and_overwrite(monkeypatch, tmp_path):
    content_file = tmp_path / "note.md"
    content_file.write_text("body", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            "--vault-write",
            "project/x.md",
            "--vault-content",
            str(content_file),
            "--vault-overwrite",
        ],
    )

    with patch(
        "obsidian_ai_hub.vault_ops.main_vault_write", return_value=0
    ) as mock_write:
        with patch.object(sys, "exit") as mock_exit:
            main_module.main()
    mock_write.assert_called_once_with(
        "project/x.md", str(content_file), overwrite=True, vault_id=None
    )
    mock_exit.assert_called_once_with(0)


def test_vault_write_and_workflow_ops_are_exclusive(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--vault-write", "a.md", "--workflow-publish", "wrev_1"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "併用できません" in mock_error.call_args[0][0]


def test_agent_create_dispatches(monkeypatch, tmp_path):
    spec = tmp_path / "agent.json"
    spec.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prog", "--agent-create", str(spec)])

    with patch(
        "obsidian_ai_hub.agents.cli.main_agent_create", return_value=0
    ) as mock_create:
        with patch.object(sys, "exit") as mock_exit:
            main_module.main()
    mock_create.assert_called_once_with(str(spec))
    mock_exit.assert_called_once_with(0)


def test_task_agent_rejects_new_operation_flags(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--task-agent", "do it", "--workflow-publish", "wrev_1"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "cannot be combined" in mock_error.call_args[0][0]


def test_workflow_op_rejects_blank_value(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["prog", "--workflow-import", "", "--workflow-run", "wrev_1"]
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "空でない値" in mock_error.call_args[0][0]


def test_workflow_input_requires_name_value(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--workflow-run", "wrev_1", "--workflow-input", "bad"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "NAME=VALUE" in mock_error.call_args[0][0]


def test_research_agent_cli_requires_theme(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--research-agent"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--research-agent requires --theme" in mock_error.call_args[0][0]


def test_research_agent_project_mode_requires_project_id(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--research-agent", "--theme", "テーマ", "--research-mode", "project"],
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--project-id が必要" in mock_error.call_args[0][0]


def test_research_mode_requires_research_agent(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--research-mode", "deep"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--research-mode requires --research-agent" in mock_error.call_args[0][0]


def test_project_id_requires_coding_or_research_agent(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--project-id", "1"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--project-id requires --coding or --research-agent" in mock_error.call_args[0][0]


def test_research_agent_cli_passes_mode_and_project_id(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            "--research-agent",
            "--theme",
            "テーマ",
            "--research-mode",
            "project",
            "--project-id",
            "42",
            "--context",
            "文脈",
            "--output-style",
            "long",
        ],
    )

    with patch.object(main_module.research_agent, "main", return_value=None) as mock_run:
        main_module.main()

    mock_run.assert_called_once_with(
        "テーマ",
        mode="project",
        project_id=42,
        context="文脈",
        output_style="long",
    )


def test_vault_search_cli_requires_query(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--vault-search"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--vault-search requires --query" in mock_error.call_args[0][0]


def test_query_requires_vault_search(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--query", "test"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--query requires --vault-search" in mock_error.call_args[0][0]


def test_serve_without_token_fails_closed(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--serve"])
    monkeypatch.delenv("OBSIDIAN_AI_HUB_API_TOKEN", raising=False)

    with pytest.raises(RuntimeError, match="OBSIDIAN_AI_HUB_API_TOKEN is required"):
        main_module.main()


def test_serve_without_debug_uses_no_reload_info_log(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--serve"])
    monkeypatch.setenv("OBSIDIAN_AI_HUB_API_TOKEN", "test-api-token")

    with (
        patch("uvicorn.run") as mock_uvicorn,
        patch("obsidian_ai_hub.web.app.create_app"),
    ):
        main_module.main()

    mock_uvicorn.assert_called_once()
    kwargs = mock_uvicorn.call_args[1]
    assert kwargs.get("log_level") == "info"
    assert kwargs.get("reload") is None or kwargs.get("reload") is False


def test_serve_with_debug_uses_reload_and_debug_log(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--serve", "--debug"])
    monkeypatch.setenv("OBSIDIAN_AI_HUB_API_TOKEN", "test-api-token")

    with patch("uvicorn.run") as mock_uvicorn:
        main_module.main()

    mock_uvicorn.assert_called_once()
    args, kwargs = mock_uvicorn.call_args
    assert args[0] == "obsidian_ai_hub.web.app:create_app"
    assert kwargs.get("log_level") == "debug"
    assert kwargs.get("reload") is True
    assert kwargs.get("factory") is True


def test_cli_execution_logging_success_and_failure(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--sync-vault"])

    from obsidian_ai_hub.utils import execution_logger

    with patch.object(main_module.sync_valut, "main", return_value="done") as mock_sync:
        main_module.main()

    mock_sync.assert_called_once()

    items, total = execution_logger.list_execution_logs(kind="command")
    assert total >= 1
    assert items[0]["name"] == "sync_vault"
    assert items[0]["status"] == "succeeded"
    assert items[0]["summary"] == "done"


def test_cli_execution_logging_failure(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--sync-vault"])

    from obsidian_ai_hub.utils import execution_logger

    with patch.object(main_module.sync_valut, "main", side_effect=ValueError("Sync failed")) as mock_sync:
        try:
            main_module.main()
        except ValueError:
            pass

    mock_sync.assert_called_once()

    items, total = execution_logger.list_execution_logs(kind="command")
    assert total >= 1
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["status"] == "failed"
    assert detail["exception_type"] == "ValueError"
    assert "Sync failed" in detail["exception_message"]
    assert detail["traceback"] is not None


def test_agent_chat_cli_requires_agent_id(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--agent-chat"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--agent-chat requires --agent-id AGENT_ID" in mock_error.call_args[0][0]


def test_agent_chat_cli_disallows_other_execution_flags(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["prog", "--agent-chat", "--agent-id", "agent_123", "--sync-vault"]
    )

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit
        with patch.object(sys, "exit"):
            try:
                main_module.main()
            except SystemExit:
                pass
        mock_error.assert_called_once()
        assert "--agent-chat cannot be combined" in mock_error.call_args[0][0]


def test_agent_chat_cli_delegates_to_cli_module(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            "--agent-chat",
            "--agent-id",
            "agent_123",
            "--agent-prompt",
            "Hello",
            "--agent-output",
            "json",
        ],
    )

    from obsidian_ai_hub.agents import cli as agent_cli

    with patch.object(agent_cli, "main_agent_chat", return_value=None) as mock_chat:
        main_module.main()

    mock_chat.assert_called_once_with(
        agent_id="agent_123",
        prompt="Hello",
        resume_session=None,
        output_format="json",
    )


def test_backup_failure_is_recorded_in_execution_log(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--backup"])

    from obsidian_ai_hub.utils import execution_logger

    error = RuntimeError(
        "Backup failed:\nrsync failed for '/source' -> '/destination' "
        "(exit 1): Permission denied"
    )
    with patch.object(main_module.do_backup, "main", side_effect=error):
        try:
            main_module.main()
        except RuntimeError as exc:
            assert exc is error

    items, _ = execution_logger.list_execution_logs(kind="command")
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["command"] == "backup"
    assert detail["status"] == "failed"
    assert "rsync failed" in detail["exception_message"]
    assert "Permission denied" in detail["exception_message"]


def test_backup_partial_failure_records_targets_and_summary(
    monkeypatch, test_memory_db_path
):
    monkeypatch.setattr(sys, "argv", ["prog", "--backup"])

    from obsidian_ai_hub.backup.service import (
        BackupError,
        BackupReport,
        BackupTargetResult,
    )
    from obsidian_ai_hub.utils import execution_logger

    report = BackupReport(
        targets=(
            BackupTargetResult(
                source="/source-one",
                destination="/dest-one",
                status="failed",
                error_message="rsync failed (exit 1): Permission denied",
            ),
            BackupTargetResult(
                source="/source-two",
                destination="/dest-two",
                status="succeeded",
            ),
        )
    )
    error = BackupError("Backup failed:\nrsync failed", report=report)
    with patch.object(main_module.do_backup, "main", side_effect=error):
        with pytest.raises(BackupError):
            main_module.main()

    items, _ = execution_logger.list_execution_logs(kind="command")
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["command"] == "backup"
    assert detail["status"] == "failed"
    assert detail["summary"] == "1/2 対象完了"
    assert [
        (target["source"], target["destination"], target["status"])
        for target in detail["backup_targets"]
    ] == [
        ("/source-one", "/dest-one", "failed"),
        ("/source-two", "/dest-two", "succeeded"),
    ]
    assert "Permission denied" in detail["backup_targets"][0]["error_message"]


def test_backup_success_records_targets(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--backup"])

    from obsidian_ai_hub.backup.service import BackupReport, BackupTargetResult
    from obsidian_ai_hub.utils import execution_logger

    report = BackupReport(
        targets=(
            BackupTargetResult(
                source="/source-one",
                destination="/dest-one",
                status="succeeded",
            ),
        )
    )
    with patch.object(main_module.do_backup, "main", return_value=report):
        main_module.main()

    items, _ = execution_logger.list_execution_logs(kind="command")
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["status"] == "succeeded"
    assert detail["summary"] == "1/1 対象完了"
    assert len(detail["backup_targets"]) == 1


def test_backup_keyboard_interrupt_is_recorded_as_failed(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--backup"])

    from obsidian_ai_hub.utils import execution_logger

    with patch.object(main_module.do_backup, "main", side_effect=KeyboardInterrupt()):
        with pytest.raises(KeyboardInterrupt):
            main_module.main()

    items, _ = execution_logger.list_execution_logs(kind="command")
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["command"] == "backup"
    assert detail["status"] == "failed"
    assert detail["exception_type"] == "KeyboardInterrupt"


def test_backup_clean_exit_is_recorded_as_succeeded(monkeypatch, test_memory_db_path):
    monkeypatch.setattr(sys, "argv", ["prog", "--backup"])

    from obsidian_ai_hub.utils import execution_logger

    with patch.object(main_module.do_backup, "main", side_effect=SystemExit(0)):
        with pytest.raises(SystemExit):
            main_module.main()

    items, _ = execution_logger.list_execution_logs(kind="command")
    detail = execution_logger.get_command_run_detail(items[0]["id"])
    assert detail is not None
    assert detail["command"] == "backup"
    assert detail["status"] == "succeeded"


# --- Coding CLI tests ---

def test_coding_new_session_delegates_to_cli_module(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "42", "hello", "world"])

    from obsidian_ai_hub.coding import cli as coding_cli

    with patch.object(coding_cli, "main_coding", return_value=None) as mock_coding:
        main_module.main()

    mock_coding.assert_called_once()
    kwargs = mock_coding.call_args[1]
    assert kwargs["project_id"] == 42
    assert kwargs["resume_session"] is None
    assert kwargs["prompt"] == "hello world"
    assert kwargs["json_output"] is False


def test_coding_resume_session_delegates_without_project_id(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--resume-session", "cses_abc123", "続きの作業"])

    from obsidian_ai_hub.coding import cli as coding_cli

    with patch.object(coding_cli, "main_coding", return_value=None) as mock_coding:
        main_module.main()

    mock_coding.assert_called_once()
    kwargs = mock_coding.call_args[1]
    assert kwargs["project_id"] is None
    assert kwargs["resume_session"] == "cses_abc123"
    assert kwargs["prompt"] == "続きの作業"


def test_coding_rejects_both_project_and_resume(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "1", "--resume-session", "cses_xxx", "prompt"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        try:
            main_module.main()
        except SystemExit as e:
            assert e.code == 2
        mock_error.assert_called_once()
        assert "併用できません" in mock_error.call_args[0][0]


def test_coding_new_requires_project_id(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "prompt text"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        try:
            main_module.main()
        except SystemExit as e:
            assert e.code == 2
        mock_error.assert_called_once()
        assert "--project-id が必要" in mock_error.call_args[0][0]


def test_coding_positional_plus_stdin_combined(monkeypatch):
    import io

    stdin_data = "stdin line1\nstdin line2\n"
    fake_stdin = io.StringIO(stdin_data)
    fake_stdin.isatty = lambda: False  # type: ignore[attr-defined]
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "42", "pos1", "pos2"])

    from obsidian_ai_hub.coding import cli as coding_cli

    with patch.object(coding_cli, "main_coding", return_value=None) as mock_coding:
        main_module.main()

    mock_coding.assert_called_once()
    kwargs = mock_coding.call_args[1]
    # positional joined with space, then \n\n + stdin
    assert kwargs["prompt"] == "pos1 pos2\n\nstdin line1\nstdin line2"


def test_coding_stdin_only_when_not_tty(monkeypatch):
    import io

    stdin_data = "only stdin\n"
    fake_stdin = io.StringIO(stdin_data)
    fake_stdin.isatty = lambda: False  # type: ignore[attr-defined]
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "42"])

    from obsidian_ai_hub.coding import cli as coding_cli

    with patch.object(coding_cli, "main_coding", return_value=None) as mock_coding:
        main_module.main()

    kwargs = mock_coding.call_args[1]
    assert kwargs["prompt"] == "only stdin"


def test_coding_empty_prompt_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "42"])
    # Ensure stdin is TTY so no read
    import io

    fake_stdin = io.StringIO("")
    fake_stdin.isatty = lambda: True  # type: ignore[attr-defined]
    monkeypatch.setattr(sys, "stdin", fake_stdin)

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        try:
            main_module.main()
        except SystemExit as e:
            assert e.code == 2
        mock_error.assert_called_once()
        assert "プロンプトが空" in mock_error.call_args[0][0]


def test_coding_whitespace_prompt_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--coding", "--project-id", "42", "   "])
    import io

    fake_stdin = io.StringIO("   \n")
    fake_stdin.isatty = lambda: False  # type: ignore[attr-defined]
    monkeypatch.setattr(sys, "stdin", fake_stdin)

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        try:
            main_module.main()
        except SystemExit as e:
            assert e.code == 2
        mock_error.assert_called_once()


def test_non_coding_positional_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["prog", "--sync-vault", "unexpected_arg"])

    with patch("argparse.ArgumentParser.error") as mock_error:
        mock_error.side_effect = SystemExit(2)
        try:
            main_module.main()
        except SystemExit as e:
            assert e.code == 2
        mock_error.assert_called_once()
        assert "unexpected positional arguments" in mock_error.call_args[0][0]
        assert "unexpected_arg" in mock_error.call_args[0][0]
