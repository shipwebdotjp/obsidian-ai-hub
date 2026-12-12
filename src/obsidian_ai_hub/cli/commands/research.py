"""Research agent and research themes."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "research", "リサーチ")

    run = legacy(
        commands,
        "run",
        "テーマを即時調査して保存",
        sets={"research_agent": True},
    )
    run.add_argument("--theme", required=True, help="調査テーマ")
    run.add_argument("--context", help="補足文脈（前提知識・調べたい理由）")
    run.add_argument(
        "--output-style", dest="output_style", choices=("short", "medium", "long")
    )
    run.add_argument(
        "--mode",
        dest="research_mode",
        choices=("auto", "internal", "web", "deep", "project"),
    )
    run.add_argument("--project-id", dest="project_id", type=int)

    theme_add = legacy(
        commands,
        "theme-add",
        "候補テーマリストに追記して即時調査し、Vault へ保存・承認",
        sets={"add_research_theme": True},
    )
    theme_add.add_argument("--theme", required=True, help="調査テーマ")
    theme_add.add_argument("--direction", help="調査方向（任意）")

    legacy(
        commands,
        "theme-suggest",
        "Task Agent に最適リサーチテーマの選定を投入",
        sets={"suggest_research_theme": True},
    )
