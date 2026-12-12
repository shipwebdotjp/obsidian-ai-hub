"""Gmail OAuth."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "gmail", "Gmail")
    legacy(
        commands,
        "authorize",
        "OAuth 認証を行いトークンを保存（単独実行専用）",
        sets={"gmail_authorize": True},
    )
