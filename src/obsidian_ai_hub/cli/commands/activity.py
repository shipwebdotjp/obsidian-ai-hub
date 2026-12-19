"""Activity log: build/interpret segments and search them."""

from __future__ import annotations

import argparse
from datetime import date, timedelta

from obsidian_ai_hub.cli.args import validate_date
from obsidian_ai_hub.cli.parser import group, native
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


def _activity_log(args: argparse.Namespace) -> None:
    """Build segments from observations and interpret pending ones.

    The command name predates segment-based logging; it now runs the nightly
    interpretation batch for the requested range (default: yesterday).
    """
    from obsidian_ai_hub.activity.interpretation import run_interpretation

    start_date = date.fromisoformat(args.start_date) if args.start_date else None
    end_date = date.fromisoformat(args.end_date) if args.end_date else None
    if start_date is None and end_date is None:
        yesterday = date.today() - timedelta(days=1)
        start_date = end_date = yesterday
    elif start_date is None:
        start_date = end_date
    elif end_date is None:
        end_date = start_date
    if start_date > end_date:
        fail("start_date cannot be after end_date", "invalid_argument", 2)

    counts = run_interpretation(start_date, end_date)
    if args.json:
        emit_json({"counts": counts})
        return
    print(
        f"区間を構築・解釈しました: built={counts['built']} "
        f"interpreted={counts['interpreted']} failed={counts['failed']}"
    )


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "activity", "アクティビティログ")

    log = native(
        commands,
        "log",
        "アクティビティ区間を構築・解釈する（既定: 前日）",
        handler=_activity_log,
    )
    log.add_argument("--from", dest="start_date", type=validate_date, metavar="YYYY-MM-DD")
    log.add_argument("--to", dest="end_date", type=validate_date, metavar="YYYY-MM-DD")
    log.add_argument("--json", action="store_true", help="JSON で出力")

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
