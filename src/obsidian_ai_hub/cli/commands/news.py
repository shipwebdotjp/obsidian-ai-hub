"""NEWS maintenance commands."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, native
from obsidian_ai_hub.cli.runtime import emit_json


def _backfill_picks(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.news.marks import NewsMarkStore
    from obsidian_ai_hub.news.source_marks import (
        SourceMarkSync,
        backfill_source_picks,
    )

    result = backfill_source_picks(
        NewsMarkStore().get_marks(),
        sync=SourceMarkSync.from_config(),
        apply=bool(args.apply),
    )
    if args.json:
        emit_json(result)
    else:
        print(
            f"NEWS ピックのバックフィル ({result['mode']}): "
            f"対象={result['total']}件"
        )
        for item in result["items"]:
            note = f" note={item['note']!r}" if item["note"] else ""
            detail = f" ({item['detail']})" if item.get("detail") else ""
            print(
                f"- [{item['status']}] {item['article_id']}{note}{detail}"
            )
        if result["mode"] == "dry-run":
            if result["total"]:
                print(
                    "dry-run のため変更していません。"
                    "実行するには --apply を指定してください。"
                )
        else:
            print(
                f"成功={result['ok']} 失敗={result['failed']} "
                f"スキップ={result['skipped']}"
            )
            if result["failed"] or result["skipped"]:
                print("失敗またはスキップした記事があります。")
    if args.apply and (result["failed"] or result["skipped"]):
        raise SystemExit(1)


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "news", "NEWS 記事の保守")

    backfill = native(
        commands,
        "backfill-picks",
        "ローカルのスターを ai-news-brief-ja のピックへ同期する（既定はdry-run）",
        handler=_backfill_picks,
    )
    backfill.add_argument(
        "--apply",
        action="store_true",
        help="実際にピックを作成・更新する",
    )
    backfill.add_argument("--json", action="store_true", help="JSON で出力")
