"""Activity log: record and search."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import validate_date
from obsidian_ai_hub.cli.parser import group, legacy, native
from obsidian_ai_hub.cli.runtime import emit_json, fail


def _activity_search(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.research.capabilities import search_activities

    if args.start_date and args.end_date and args.start_date > args.end_date:
        fail("start_date cannot be after end_date", "invalid_argument", 2)

    try:
        items = search_activities(
            query=args.query,
            start_date=args.start_date,
            end_date=args.end_date,
            category=args.category,
            limit=args.limit,
        )
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json({"activities": items})
        return

    if not items:
        print("該当するアクティビティはありません。")
        return
    for item in items:
        print(
            f"- [{item.get('activity_date')}] ({item.get('category') or '-'}) "
            f"{(item.get('summary') or '')[:100]}"
        )


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "activity", "アクティビティログ")

    legacy(
        commands,
        "log",
        "アクティビティを記録（画面・OCR・要約）",
        sets={"log_activity": True},
    )

    search = native(
        commands,
        "search",
        "アクティビティを期間・キーワード・カテゴリで検索する",
        handler=_activity_search,
    )
    search.add_argument("--query", help="キーワード")
    search.add_argument("--from", dest="start_date", type=validate_date, metavar="YYYY-MM-DD")
    search.add_argument("--to", dest="end_date", type=validate_date, metavar="YYYY-MM-DD")
    search.add_argument("--category", help="カテゴリ")
    search.add_argument("--limit", type=int, default=10, help="件数（1〜20、既定: 10）")
    search.add_argument("--json", action="store_true", help="JSON で出力")
