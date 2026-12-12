"""Daily note operations."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "daily", "デイリーノート")
    legacy(
        commands,
        "target",
        "過去の DailyNote から今日の目標を作成して書き込む",
        sets={"make_target": True},
    )
    legacy(
        commands,
        "schedule-write",
        "予定・タスクを今日のノートに書き込む",
        sets={"write_today_schedule": True},
    )
    legacy(
        commands,
        "schedule-notify",
        "今日の予定を LINE に通知する",
        sets={"notify_today_schedule": True},
    )
