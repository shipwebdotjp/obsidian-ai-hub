"""Task Agent intake."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "task", "Task Agent")

    run = legacy(
        commands,
        "run",
        "Task Agent へ自由文の依頼を投入し、Task ID と状態を表示",
    )
    run.add_argument("task_agent", metavar="TEXT")
