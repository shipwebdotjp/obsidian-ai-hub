"""AI planner."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "planner", "AI プランナー")

    legacy(
        commands,
        "proposals",
        "プランナー提案を生成して保存",
        sets={"generate_planner_proposals": True},
    )
    legacy(
        commands,
        "dry-run",
        "プランナー提案を生成して検証結果だけ表示",
        sets={"planner_dry_run": True},
    )
    legacy(
        commands,
        "materialize",
        "終了済みの定期予定を時間ログへ記録",
        sets={"materialize_planner_recurring": True},
    )
