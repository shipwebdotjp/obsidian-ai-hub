"""Context timeline CLI: inspect a day or the moment around a timestamp."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import validate_date
from obsidian_ai_hub.cli.parser import group, native
from obsidian_ai_hub.cli.runtime import emit_json, fail


def _print_events(payload: dict) -> None:
    events = payload.get("events") or []
    if not events:
        print("文脈イベントはありません。")
        return
    for event in events:
        start = str(event.get("start_at") or "")[11:16]
        end_value = event.get("end_at")
        end = f"〜{str(end_value)[11:16]}" if end_value else ""
        detail = event.get("detail") or ""
        suffix = f"（{detail}）" if detail else ""
        print(
            f"- {start}{end} [{event.get('kind')}] "
            f"{event.get('title') or ''}{suffix}"
        )


def _context_day(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.day_context.service import build_day_timeline

    try:
        payload = build_day_timeline(args.date, max_items=args.max_items)
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json(payload)
        return
    print(payload["date"])
    _print_events(payload)


def _context_around(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.day_context.service import build_context_around

    try:
        payload = build_context_around(
            args.at,
            before_minutes=args.before_minutes,
            lookahead_minutes=args.lookahead_minutes,
            max_items=args.max_items,
        )
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json(payload)
        return
    print(payload["target_at"])
    _print_events(payload)


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "context", "文脈タイムライン")

    day = native(
        commands,
        "day",
        "指定日（既定: 今日）の文脈タイムラインを表示する",
        handler=_context_day,
    )
    day.add_argument("--date", type=validate_date, metavar="YYYY-MM-DD", help="対象日（既定: 今日）")
    day.add_argument("--max-items", type=int, default=30, help="最大件数（1〜30、既定: 30）")
    day.add_argument("--json", action="store_true", help="JSON で出力")

    around = native(
        commands,
        "around",
        "指定時刻の前後の文脈を表示する",
        handler=_context_around,
    )
    around.add_argument("--at", required=True, help="基準時刻（ISO 8601、タイムゾーンなしは JST）")
    around.add_argument("--before-minutes", type=int, default=60, help="遡り幅（分、1〜240、既定: 60）")
    around.add_argument("--lookahead-minutes", type=int, default=120, help="先読み幅（分、0〜240、既定: 120）")
    around.add_argument("--max-items", type=int, default=30, help="最大件数（1〜30、既定: 30）")
    around.add_argument("--json", action="store_true", help="JSON で出力")
