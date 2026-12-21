"""Subcommand surface: parsing maps onto the legacy dispatch namespace."""

from __future__ import annotations

import pytest

from obsidian_ai_hub.cli import runtime
from obsidian_ai_hub.cli.parser import build_tree
from obsidian_ai_hub.main import default_namespace


def parse(argv: list[str]):
    return build_tree().parse_args(argv, namespace=default_namespace())


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["summary", "day", "--date", "2026-12-01"], {"summerize_day": True, "day_date": "2026-12-01"}),
        (["summary", "month", "--month", "2026-11"], {"summerize_month": True, "month": "2026-11"}),
        (["memory", "review", "mem_1", "--approve"], {"memory_review": True, "id": "mem_1", "approve": True}),
        (["memory", "delete", "mem_1", "--yes"], {"memory_delete": True, "id": "mem_1", "yes": True}),
        (["vault", "write", "notes/a.md", "--overwrite"], {"vault_write": "notes/a.md", "vault_overwrite": True}),
        (["vault", "search", "--query", "q", "--json"], {"vault_search": True, "query": "q", "json": True}),
        (["coding", "run", "--project-id", "3", "hello"], {"coding": True, "project_id": 3, "prompt_args": ["hello"]}),
        (["task", "run", "本文"], {"task_agent": "本文"}),
        (["health", "import", "--dry-run"], {"import_apple_health": True, "healthcare_dry_run": True}),
        (["health", "summaries", "--from", "2025-01", "--force"], {"health_summaries": True, "health_summaries_from": "2025-01", "health_summaries_force": True}),
        (["hitl", "worker"], {"hitl_worker": True}),
        (["ops", "serve", "--port", "8765"], {"serve": True, "serve_port": 8765}),
        (["news", "backfill-picks", "--apply"], {"news_command": "backfill-picks", "apply": True}),
        (["workflow", "run", "rev_1", "--input", "a=1", "--wait"], {"workflow_run": "rev_1", "workflow_inputs": ["a=1"], "workflow_wait": True}),
    ],
)
def test_subcommand_sets_legacy_attributes(argv, expected):
    namespace = parse(argv)
    for key, value in expected.items():
        assert getattr(namespace, key) == value


def test_group_without_command_fails():
    with pytest.raises(SystemExit):
        parse(["memory"])


def test_progress_moves_to_stderr_in_json_mode(capsys):
    runtime.set_json_mode(True)
    try:
        runtime.emit_progress("[START] demo")
    finally:
        runtime.set_json_mode(False)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[START] demo" in captured.err


def test_wants_json_covers_agent_output():
    from obsidian_ai_hub.cli.parser import wants_json

    assert wants_json(parse(["memory", "search", "--query", "q", "--json"])) is True
    assert wants_json(parse(["agent", "chat", "--agent-id", "a", "--output", "json"])) is True
    assert wants_json(parse(["agent", "chat", "--agent-id", "a"])) is False


def test_health_import_rejects_non_positive_batch_size():
    with pytest.raises(SystemExit):
        parse(["health", "import", "--batch-size", "0"])


def test_context_subcommands_parse():
    day = parse(["context", "day", "--date", "2026-12-17", "--json"])
    assert day.context_command == "day"
    assert day.date == "2026-12-17"
    assert day.json is True
    assert callable(day.handler)

    around = parse(
        [
            "context",
            "around",
            "--at",
            "2026-12-17T14:32:00+09:00",
            "--before-minutes",
            "30",
        ]
    )
    assert around.context_command == "around"
    assert around.at == "2026-12-17T14:32:00+09:00"
    assert around.before_minutes == 30
    assert around.lookahead_minutes == 120
