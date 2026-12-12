"""Screenshot capture."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "screenshot", "スクリーンショット")
    capture = legacy(
        commands,
        "capture",
        "macOS のスクリーンショットを撮影して Inbox に保存",
        sets={"screenshot": True},
    )
    capture.add_argument(
        "--display", type=int, default=1, help="ディスプレイ番号（既定: 1）"
    )
