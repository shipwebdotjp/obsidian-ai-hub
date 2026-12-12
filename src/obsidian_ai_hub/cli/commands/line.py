"""LINE integration maintenance."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "line", "LINE 連携")
    legacy(
        commands,
        "scan-inbox",
        "LINE の前面ウィンドウをスキャンして未読候補を抽出",
        sets={"scan_line_inbox": True},
    )
    legacy(
        commands,
        "cleanup-webhooks",
        "30 日経過した Webhook 受信記録を削除",
        sets={"cleanup_line_webhooks": True},
    )
