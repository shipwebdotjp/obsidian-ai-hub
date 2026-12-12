"""Long-term memory: search, propose, review and maintenance."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import validate_date
from obsidian_ai_hub.cli.parser import group, legacy, native
from obsidian_ai_hub.cli.runtime import emit_json, fail

KIND_CHOICES = (
    "preference",
    "decision_policy",
    "fact",
    "commitment",
    "pattern",
    "episode",
)


def _split_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _memory_search(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.memory.agent_tools import search_memories

    try:
        result = search_memories(query=args.query, kind=args.kind, limit=args.limit)
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json(result)
        return

    memories = result.get("memories", [])
    if not memories:
        print("該当する承認済み記憶はありません。")
        return
    for item in memories:
        print(
            f"- [{item.get('memory_id')}] ({item.get('kind')}) "
            f"{(item.get('content') or '')[:100]}"
        )


def _memory_propose(args: argparse.Namespace) -> None:
    from obsidian_ai_hub.memory.external import create_external_memory_candidate

    try:
        result = create_external_memory_candidate(
            content=args.content,
            kind=args.kind,
            client=args.client,
            session_id=args.session,
            topics=args.topics,
            tags=args.tags,
            rationale=args.rationale,
        )
    except ValueError as exc:
        fail(str(exc), "invalid_argument", 2)

    if args.json:
        emit_json(result)
        return
    print(result.get("message", ""))


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "memory", "長期記憶")

    extract = legacy(
        commands,
        "extract",
        "対象週から長期記憶候補を抽出",
        sets={"memory_extract": True},
    )
    extract.add_argument("--week", type=validate_date, metavar="YYYY-MM-DD")

    interview = legacy(
        commands,
        "interview",
        "対象週からインタビュー質問を生成して HITL に登録",
        sets={"memory_interview": True},
    )
    interview.add_argument(
        "--week", dest="memory_interview_week", type=validate_date, metavar="YYYY-MM-DD"
    )

    review = legacy(
        commands,
        "review",
        "長期記憶候補を承認・却下・編集承認する",
        sets={"memory_review": True},
    )
    review.add_argument("id", metavar="MEMORY_ID")
    action = review.add_mutually_exclusive_group(required=True)
    action.add_argument("--approve", action="store_true", help="承認")
    action.add_argument("--reject", action="store_true", help="却下")
    action.add_argument("--edit", action="store_true", help="編集して承認")
    review.add_argument("--content", help="--edit 時の新しい本文")

    delete = legacy(
        commands,
        "delete",
        "長期記憶を完全に削除",
        sets={"memory_delete": True},
    )
    delete.add_argument("id", metavar="MEMORY_ID")
    delete.add_argument("--yes", action="store_true", help="確認プロンプトを省略")

    compile_cmd = legacy(
        commands,
        "compile",
        "長期記憶コンテキストをコンパイル（診断用）",
        sets={"memory_compile": True},
    )
    compile_cmd.add_argument(
        "--for", dest="for_purpose", required=True, help="用途 (e.g. make-target)"
    )

    legacy(
        commands,
        "maintain",
        "承認済み長期記憶の保守・診断",
        sets={"memory_maintain": True},
    )
    legacy(
        commands,
        "profile",
        "承認済み長期記憶から Copilot 説明書を生成",
        sets={"render_copilot_profile": True},
    )

    search = native(
        commands,
        "search",
        "承認済みの長期記憶を検索する",
        handler=_memory_search,
    )
    search.add_argument("--query", required=True, help="検索クエリ")
    search.add_argument("--kind", choices=KIND_CHOICES, help="種別で絞る")
    search.add_argument(
        "--limit", type=int, default=5, help="件数（1〜10、既定: 5）"
    )
    search.add_argument("--json", action="store_true", help="JSON で出力")

    propose = native(
        commands,
        "propose",
        "外部エージェントとして長期記憶の候補を提案する（承認は HITL）",
        handler=_memory_propose,
    )
    propose.add_argument("--content", required=True, help="記憶の本文")
    propose.add_argument("--kind", required=True, choices=KIND_CHOICES)
    propose.add_argument("--client", default="opencode", help="提案元クライアント名")
    propose.add_argument("--session", help="提案元セッション ID")
    propose.add_argument("--topics", type=_split_list, help="トピックをカンマ区切り")
    propose.add_argument("--tags", type=_split_list, help="タグをカンマ区切り")
    propose.add_argument("--rationale", help="提案理由")
    propose.add_argument("--json", action="store_true", help="JSON で出力")
