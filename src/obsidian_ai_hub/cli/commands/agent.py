"""Agent chat and agent creation."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "agent", "エージェント")

    chat = legacy(
        commands,
        "chat",
        "エージェントへ 1 ターンのメッセージを送信",
        sets={"agent_chat": True},
    )
    chat.add_argument("--agent-id", dest="agent_id", required=True, help="対象エージェント ID")
    chat.add_argument("--prompt", dest="agent_prompt", help="本文（未指定なら stdin）")
    chat.add_argument("--resume", dest="resume_session", help="再開するセッション ID")
    chat.add_argument(
        "--output",
        dest="agent_output",
        choices=("text", "json"),
        default="text",
        help="出力形式（既定: text）",
    )

    create = legacy(
        commands,
        "create",
        "JSON ファイルから Agent を作成",
    )
    create.add_argument("agent_create", metavar="PATH")
