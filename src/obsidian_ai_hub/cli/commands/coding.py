"""Coding orchestrator."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "coding", "コーディング")

    run = legacy(
        commands,
        "run",
        "Coding Orchestrator を単発実行（新規は --project-id、再開は --resume）",
        sets={"coding": True},
    )
    run.add_argument("--project-id", dest="project_id", type=int, help="新規セッションのプロジェクト")
    run.add_argument("--resume", dest="resume_session", help="再開するセッション ID")
    run.add_argument("--json", action="store_true", help="JSON で出力")
    run.add_argument(
        "prompt_args",
        nargs="*",
        metavar="PROMPT",
        help="プロンプト本文（未指定なら stdin）",
    )
