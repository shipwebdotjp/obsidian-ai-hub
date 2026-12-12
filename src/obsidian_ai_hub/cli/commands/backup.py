"""Backup."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "backup", "バックアップ")
    legacy(
        commands,
        "run",
        "設定されたフォルダを rsync でバックアップ",
        sets={"backup": True},
    )
