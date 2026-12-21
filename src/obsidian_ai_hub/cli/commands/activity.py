"""Activity log: build/interpret segments and search them."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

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
    """Refresh sealed/provisional segments and interpret newly sealed ones.

    The command name predates segment-based logging; without dates it runs an
    incremental pass over yesterday (closing its tail) and today (default for
    the frequent scheduler job).
    """
    from obsidian_ai_hub.activity.interpretation import run_interpretation

    start_date = date.fromisoformat(args.start_date) if args.start_date else None
    end_date = date.fromisoformat(args.end_date) if args.end_date else None
    scheduled_default = start_date is None and end_date is None
    if scheduled_default:
        today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        start_date = today - timedelta(days=1)
        end_date = today
    elif start_date is None:
        start_date = end_date
    elif end_date is None:
        end_date = start_date
    if start_date > end_date:
        fail("start_date cannot be after end_date", "invalid_argument", 2)

    counts = run_interpretation(start_date, end_date)
    retention_result = None
    if scheduled_default:
        from pathlib import Path

        from obsidian_ai_hub.activity.screenshot_retention import run_daily_retention
        from obsidian_ai_hub.utils import config

        retention_result = run_daily_retention(
            Path(config.SCREENSHOT_PATH),
            Path(config.ACTIVITY_PILOT_DIR) / "screenshot_retention_state.json",
        )
    if args.json:
        payload = {"counts": counts}
        if retention_result is not None:
            payload["screenshot_retention"] = retention_result
        emit_json(payload)
        return
    print(
        f"区間を更新・解釈しました: built={counts['built']} "
        f"sealed={counts.get('sealed', 0)} provisional={counts.get('provisional', 0)} "
        f"interpreted={counts['interpreted']} failed={counts['failed']}"
    )
    if retention_result is not None and not retention_result.get("skipped"):
        from obsidian_ai_hub.activity.screenshot_retention import (
            format_retention_summary,
        )

        print(format_retention_summary(retention_result))


def _activity_prune_screenshots(args: argparse.Namespace) -> None:
    from pathlib import Path

    from obsidian_ai_hub.activity.screenshot_retention import (
        format_retention_summary,
        run_retention,
    )
    from obsidian_ai_hub.utils import config

    result = run_retention(Path(config.SCREENSHOT_PATH), apply=bool(args.apply))
    if args.json:
        emit_json(result)
        return
    print(format_retention_summary(result))


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "activity", "アクティビティログ")

    log = native(
        commands,
        "log",
        "アクティビティ区間を更新・解釈する（既定: 前日と当日）",
        handler=_activity_log,
    )
    log.add_argument("--from", dest="start_date", type=validate_date, metavar="YYYY-MM-DD")
    log.add_argument("--to", dest="end_date", type=validate_date, metavar="YYYY-MM-DD")
    log.add_argument("--json", action="store_true", help="JSON で出力")

    prune = native(
        commands,
        "prune-screenshots",
        "画面スクリーンショットを保持ルールで間引く（既定はdry-run）",
        handler=_activity_prune_screenshots,
    )
    prune.add_argument(
        "--apply",
        action="store_true",
        help="実際に削除とJPEG変換を実行する",
    )
    prune.add_argument("--json", action="store_true", help="JSON で出力")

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
