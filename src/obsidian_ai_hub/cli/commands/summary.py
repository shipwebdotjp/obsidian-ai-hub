"""Daily / weekly / monthly summaries and summary search."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import validate_date, validate_month
from obsidian_ai_hub.cli.parser import group, legacy, native
from obsidian_ai_hub.cli.runtime import emit_json, fail


def _split_topics(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _summary_search(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.summary.search import search_summaries

    try:
        result = search_summaries(
            start_date=args.start_date,
            end_date=args.end_date,
            query=args.query,
            topics=args.topics,
            granularity="auto",
        )
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json(result)
        return

    entries = result.get("entries", [])
    if not entries:
        print("該当するサマリーはありません。")
        return
    for entry in entries:
        print(
            f"- [{entry.get('period_start')}〜{entry.get('period_end')}] "
            f"{(entry.get('summary') or '')[:100]}"
        )


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "summary", "日次・週次・月次サマリー")

    day = legacy(
        commands,
        "day",
        "日次レビューを生成",
        sets={"summerize_day": True},
    )
    day.add_argument("--date", dest="day_date", type=validate_date, metavar="YYYY-MM-DD")

    week = legacy(
        commands,
        "week",
        "週次レビューを生成",
        sets={"summerize_week": True},
    )
    week.add_argument(
        "--date", dest="week_date", type=validate_date, metavar="YYYY-MM-DD"
    )

    month = legacy(
        commands,
        "month",
        "月次レビューを生成",
        sets={"summerize_month": True},
    )
    month.add_argument("--month", dest="month", type=validate_month, metavar="YYYY-MM")

    review = legacy(
        commands,
        "review-draft",
        "週次ノートにレビュー下書きを保存し、週次チェックインを HITL に登録",
        sets={"review_draft": True},
    )
    review.add_argument(
        "--date", dest="review_week_date", type=validate_date, metavar="YYYY-MM-DD"
    )

    search = native(
        commands,
        "search",
        "期間内のサマリーを検索する",
        handler=_summary_search,
    )
    search.add_argument(
        "--from", dest="start_date", required=True, type=validate_date, metavar="YYYY-MM-DD"
    )
    search.add_argument(
        "--to", dest="end_date", required=True, type=validate_date, metavar="YYYY-MM-DD"
    )
    search.add_argument("--query", help="キーワード（任意）")
    search.add_argument("--topics", type=_split_topics, help="トピックをカンマ区切りで指定")
    search.add_argument("--json", action="store_true", help="JSON で出力")
