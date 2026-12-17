"""Daily note operations."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import validate_date
from obsidian_ai_hub.cli.parser import group, legacy, native
from obsidian_ai_hub.cli.runtime import emit_json, fail


def _daily_interview(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.daily_interview.service import generate_daily_interview

    try:
        result = generate_daily_interview(args.date)
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    status = result.get("status")
    if status == "error":
        fail(
            str(result.get("error") or "日次インタビューの生成に失敗しました"),
            str(result.get("reason") or "error"),
            1,
        )

    if args.json:
        emit_json(result)
        return

    run_id = result.get("run_id")
    target_date = result.get("target_date")
    if status == "created":
        print(
            f"日次インタビューを作成しました: {run_id}"
            f"（{target_date}、{result.get('question_count', 0)}問）"
        )
    elif status == "existing":
        print(f"日次インタビューは既に存在します: {run_id}（{target_date}）")
    elif status == "skipped":
        reason = result.get("reason")
        if reason == "no_context":
            print(f"文脈がないため日次インタビューを作成しませんでした: {target_date}")
        else:
            print(f"質問がないため日次インタビューを作成しませんでした: {target_date}")
    else:
        print(f"日次インタビューの処理をスキップしました: {target_date}")


def _daily_interview_apply(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.daily_interview.service import apply_answers_for_run

    try:
        result = apply_answers_for_run(args.run_id)
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)
    except RuntimeError as exc:
        fail(str(exc), "error", 1)

    if args.json:
        emit_json(result)
        return

    print(
        f"日次インタビューを再適用しました: {result.get('run_id')}"
        f"（回答 {result.get('answer_count', 0)}件、"
        f"追記: {'あり' if result.get('written') else 'なし（既存マーカー）'}）"
    )


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "daily", "デイリーノート")
    legacy(
        commands,
        "target",
        "過去の DailyNote から今日の目標を作成して書き込む",
        sets={"make_target": True},
    )
    legacy(
        commands,
        "schedule-write",
        "予定・タスクを今日のノートに書き込む",
        sets={"write_today_schedule": True},
    )
    legacy(
        commands,
        "schedule-notify",
        "今日の予定を LINE に通知する",
        sets={"notify_today_schedule": True},
    )

    interview = native(
        commands,
        "interview",
        "その日の活動から任意の振り返り質問を生成し HITL に登録する",
        handler=_daily_interview,
    )
    interview.add_argument(
        "--date",
        type=validate_date,
        metavar="YYYY-MM-DD",
        help="対象日（既定: 今日 JST）",
    )
    interview.add_argument("--json", action="store_true", help="JSON で出力")

    interview_sub = interview.add_subparsers(
        dest="daily_interview_command", metavar="<command>"
    )
    apply_parser = interview_sub.add_parser(
        "apply",
        help="失敗した日次インタビューの回答をデイリーノートへ再適用する",
        description="失敗した日次インタビューの回答をデイリーノートへ再適用する",
    )
    apply_parser.set_defaults(handler=_daily_interview_apply)
    apply_parser.add_argument("--run-id", required=True, help="対象の HITL Run ID")
    apply_parser.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="JSON で出力",
    )
