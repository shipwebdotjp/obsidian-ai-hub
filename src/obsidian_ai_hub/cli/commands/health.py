"""Healthcare import and period summaries."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import positive_int
from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "health", "ヘルスケア")

    import_cmd = legacy(
        commands,
        "import",
        "Apple Health export を healthcare.sqlite3 にインポート",
        sets={"import_apple_health": True},
    )
    import_cmd.add_argument(
        "--export-dir",
        dest="healthcare_export_dir",
        help="export ディレクトリ（既定: config の healthcare.export_dir）",
    )
    import_cmd.add_argument(
        "--batch-size",
        dest="healthcare_batch_size",
        type=positive_int,
        help="コミット件数",
    )
    import_cmd.add_argument(
        "--dry-run", dest="healthcare_dry_run", action="store_true", help="書き込まず件数のみ"
    )

    summaries = legacy(
        commands,
        "summaries",
        "未生成の期間要約（暦月・四半期・年）を作成",
        sets={"health_summaries": True},
    )
    summaries.add_argument(
        "--from", dest="health_summaries_from", metavar="YYYY-MM", help="遡及開始月"
    )
    summaries.add_argument(
        "--force", dest="health_summaries_force", action="store_true", help="既存も再生成"
    )
    summaries.add_argument(
        "--dry-run",
        dest="health_summaries_dry_run",
        action="store_true",
        help="LLM を呼ばず入力だけ表示",
    )
