"""Inbox merge."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "inbox", "Inbox の取り込み")
    legacy(
        commands,
        "merge",
        "Inbox を DailyNote にマージ",
        sets={"merge_inbox": True},
    )
