"""Vault search, write and index rebuild."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "vault", "Obsidian Vault")

    search = legacy(
        commands,
        "search",
        "Vault を検索する",
        sets={"vault_search": True},
    )
    search.add_argument("--query", required=True, help="検索クエリ")
    search.add_argument("--k", type=int, default=10, help="結果件数（既定: 10）")
    search.add_argument(
        "--mode",
        dest="search_mode",
        choices=("similarity", "keyword", "hybrid"),
        default="hybrid",
        help="検索モード（既定: hybrid）",
    )
    search.add_argument(
        "--vault", action="append", help="対象 Vault ID（反復可、未指定なら全 Vault）"
    )
    search.add_argument("--json", action="store_true", help="JSON で出力")

    write = legacy(
        commands,
        "write",
        "Vault 内の Markdown へ書き込む",
    )
    write.add_argument("vault_write", metavar="PATH", help="Vault 内の相対パス")
    write.add_argument(
        "--content",
        dest="vault_content",
        help="内容ファイル（'-' または未指定で stdin）",
    )
    write.add_argument(
        "--overwrite", dest="vault_overwrite", action="store_true", help="既存を上書き"
    )
    write.add_argument("--vault", action="append", help="対象 Vault ID（最大 1 件）")

    rebuild = legacy(
        commands,
        "rebuild",
        "Vault の索引を再構築",
        sets={"rebuild_vault": True},
    )
    rebuild.add_argument(
        "--vault", action="append", help="対象 Vault ID（反復可、未指定なら全 Vault）"
    )
