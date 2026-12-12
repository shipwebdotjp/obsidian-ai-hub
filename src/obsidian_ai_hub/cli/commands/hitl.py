"""HITL dispatcher and resident worker."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "hitl", "HITL")
    legacy(
        commands,
        "dispatch",
        "実行可能な HITL run を claim して実行",
        sets={"hitl_dispatch": True},
    )
    legacy(
        commands,
        "worker",
        "常駐 HITL ワーカーを起動",
        sets={"hitl_worker": True},
    )
