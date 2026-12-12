"""Knowledge base / index synchronisation."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "sync", "同期と索引")

    legacy(
        commands,
        "knowledge",
        "Vault を Open WebUI の知識ベースと同期",
        sets={"sync_knowledge": True},
    )

    vault = legacy(
        commands,
        "vault",
        "Vault を md-hybrid-search の索引と同期",
        sets={"sync_vault": True},
    )
    vault.add_argument(
        "--vault", action="append", help="対象 Vault ID（反復可、未指定なら全 Vault）"
    )

    legacy(
        commands,
        "people",
        "人物ノートに基づいて人物候補を既知人物へ統合",
        sets={"sync_people": True},
    )

    legacy(
        commands,
        "retrieval-index",
        "長期記憶の Retrieval 索引を再構築",
        sets={"rebuild_retrieval_index": True},
    )
