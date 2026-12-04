"""CLI for the LINE conversation store, candidates and memory extraction.

Run from the repository root:

    uv run -m obsidian_ai_hub.line.cli sync
    uv run -m obsidian_ai_hub.line.cli stats
    uv run -m obsidian_ai_hub.line.cli identities suggest
    uv run -m obsidian_ai_hub.line.cli identities add --person-id peo_x \
        --room-key <room_key> --sender "山田太郎"
    uv run -m obsidian_ai_hub.line.cli inventory --person-id peo_x
    uv run -m obsidian_ai_hub.line.cli inventory --room <room_key>
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from typing import Any, Optional

from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line import ingest as ingest_store
from obsidian_ai_hub.line import memory as memory_store
from obsidian_ai_hub.line.bundles import build_bundles_for_rooms
from obsidian_ai_hub.line.candidates import extract_candidates_for_bundle
from obsidian_ai_hub.line.identity import (
    add_identity,
    confirmed_room_keys,
    delete_identity,
    list_identities,
    set_status,
    suggest_identities,
)
from obsidian_ai_hub.line.memory import extract_memories_for_rooms
from obsidian_ai_hub.line.tools import message_context, search_messages


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _cmd_sync(args: argparse.Namespace) -> int:
    stats = ingest_store.sync_from_bridge(
        room_keys=args.room or None, full=args.full
    )
    _print(stats)
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    _print(ingest_store.stats_snapshot())
    return 0


def _cmd_rooms(args: argparse.Namespace) -> int:
    _print({"rooms": ingest_store.list_rooms()})
    return 0


def _cmd_identities(args: argparse.Namespace) -> int:
    if args.action == "list":
        _print(
            {
                "identities": list_identities(
                    person_id=args.person_id, status=args.status
                )
            }
        )
    elif args.action == "suggest":
        _print({"created": suggest_identities()})
    elif args.action == "add":
        _print(
            add_identity(
                person_id=args.person_id,
                room_key=args.room_key,
                sender_name=args.sender,
                status="confirmed" if args.confirm else "unresolved",
                note=args.note,
            )
        )
    elif args.action == "confirm":
        _print(set_status(args.identity_id, "confirmed"))
    elif args.action == "ignore":
        _print(set_status(args.identity_id, "ignored"))
    elif args.action == "reopen":
        _print(set_status(args.identity_id, "unresolved"))
    elif args.action == "delete":
        _print({"deleted": delete_identity(args.identity_id)})
    else:
        raise SystemExit(f"unknown identities action: {args.action}")
    return 0


def _cmd_bundles(args: argparse.Namespace) -> int:
    if args.all_rooms and (args.person_id or args.room):
        raise SystemExit("--all-rooms は --person-id / --room と併用できません")

    closed_before = None if args.include_current else dt.date.today()
    if args.all_rooms:
        _print(
            build_bundles_for_rooms(
                room_keys=confirmed_room_keys(),
                period_months=args.months,
                rebuild=args.rebuild,
                closed_before=closed_before,
                since=args.since,
                until=args.until,
            )
        )
    elif args.person_id:
        _print(
            bundle_store.build_bundles(
                person_id=args.person_id,
                period_months=args.months,
                room_keys=args.room or None,
                rebuild=args.rebuild,
                closed_before=closed_before,
                since=args.since,
                until=args.until,
            )
        )
    elif args.room:
        _print(
            build_bundles_for_rooms(
                room_keys=args.room,
                period_months=args.months,
                rebuild=args.rebuild,
                closed_before=closed_before,
                since=args.since,
                until=args.until,
            )
        )
    else:
        raise SystemExit("--all-rooms、--person-id、--room のいずれかが必要です")
    return 0


def _cmd_extract(args: argparse.Namespace) -> int:
    if args.bundle_id:
        _print(
            extract_candidates_for_bundle(args.bundle_id, dry_run=args.dry_run)
        )
        return 0
    if not args.person_id and not args.room:
        raise SystemExit("--bundle-id、--person-id、--room のいずれかが必要です")

    pending = bundle_store.pending_bundles(
        person_id=args.person_id,
        room_keys=args.room or None,
        stage="candidates",
        limit=args.limit,
    )
    results = [
        extract_candidates_for_bundle(b["bundle_id"], dry_run=args.dry_run)
        for b in pending
    ]
    _print(
        {
            "person_id": args.person_id,
            "room_keys": args.room or [],
            "bundles": len(pending),
            "results": results,
        }
    )
    return 0


def _cmd_memory(args: argparse.Namespace) -> int:
    if args.bundle_id:
        _print(
            memory_store.extract_memories_for_bundle(
                args.bundle_id, dry_run=args.dry_run
            )
        )
        return 0
    if not args.person_id and not args.room:
        raise SystemExit("--bundle-id、--person-id、--room のいずれかが必要です")
    if args.person_id:
        _print(
            memory_store.extract_memories_for_person(
                args.person_id,
                room_keys=args.room or None,
                limit=args.limit,
                dry_run=args.dry_run,
            )
        )
    else:
        _print(
            extract_memories_for_rooms(
                args.room, limit=args.limit, dry_run=args.dry_run
            )
        )
    return 0


def _cmd_inventory(args: argparse.Namespace) -> int:
    if args.all_rooms and (args.person_id or args.room):
        raise SystemExit("--all-rooms は --person-id / --room と併用できません")
    if not args.all_rooms and not args.person_id and not args.room:
        raise SystemExit("--all-rooms、--person-id、--room のいずれかが必要です")

    closed_before = None if args.include_current else dt.date.today()

    resolved_room_keys: list[str] = []
    if args.all_rooms:
        room_keys = confirmed_room_keys()
        resolved_room_keys = room_keys
        built = build_bundles_for_rooms(
            room_keys=room_keys,
            period_months=args.months,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
        )
        candidate_bundles = bundle_store.pending_bundles(
            room_keys=room_keys,
            stage="candidates",
            limit=args.limit,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )
    elif args.person_id:
        built = bundle_store.build_bundles(
            person_id=args.person_id,
            period_months=args.months,
            room_keys=args.room or None,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
        )
        candidate_bundles = bundle_store.pending_bundles(
            person_id=args.person_id,
            room_keys=args.room or None,
            stage="candidates",
            limit=args.limit,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )
    else:
        built = build_bundles_for_rooms(
            room_keys=args.room,
            period_months=args.months,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
        )
        candidate_bundles = bundle_store.pending_bundles(
            room_keys=args.room,
            stage="candidates",
            limit=args.limit,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )

    candidate_results = [
        extract_candidates_for_bundle(bundle["bundle_id"], dry_run=args.dry_run)
        for bundle in candidate_bundles
    ]
    if args.all_rooms:
        memory_result = extract_memories_for_rooms(
            room_keys,
            limit=args.limit,
            dry_run=args.dry_run,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )
    elif args.person_id:
        memory_result = memory_store.extract_memories_for_person(
            args.person_id,
            room_keys=args.room or None,
            limit=args.limit,
            dry_run=args.dry_run,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )
    else:
        memory_result = extract_memories_for_rooms(
            args.room,
            limit=args.limit,
            dry_run=args.dry_run,
            closed_before=closed_before,
            since=args.since,
            until=args.until,
            period_months=args.months,
        )
    _print(
        {
            "person_id": args.person_id,
            "all_rooms": args.all_rooms,
            "room_keys": args.room or resolved_room_keys,
            "build": built,
            "candidates": {
                "bundles": len(candidate_bundles),
                "results": candidate_results,
            },
            "memories": memory_result,
        }
    )
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    if args.context:
        _print(message_context(args.context, before=args.before, after=args.after))
        return 0
    _print(
        search_messages(
            query=args.query,
            person_id=args.person_id,
            room=args.room,
            since=args.since,
            until=args.until,
            limit=args.limit,
            include_deleted=args.include_deleted,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LINE conversation store")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="line-bridge DB を取り込む")
    sync.add_argument("--room", action="append", help="room_key（反復可）")
    sync.add_argument("--full", action="store_true", help="同一エクスポートも再取り込み")
    sync.set_defaults(func=_cmd_sync)

    stats = sub.add_parser("stats", help="取り込み件数を表示")
    stats.set_defaults(func=_cmd_stats)

    rooms = sub.add_parser("rooms", help="取り込んだ部屋一覧")
    rooms.set_defaults(func=_cmd_rooms)

    identities = sub.add_parser("identities", help="LINE送信者と人物の対応")
    identities.add_argument(
        "action",
        choices=["list", "suggest", "add", "confirm", "ignore", "reopen", "delete"],
    )
    identities.add_argument("--person-id")
    identities.add_argument("--room-key")
    identities.add_argument("--sender")
    identities.add_argument("--identity-id")
    identities.add_argument(
        "--status", choices=["unresolved", "confirmed", "ignored"]
    )
    identities.add_argument("--note")
    identities.add_argument("--confirm", action="store_true", help="add 時に確定にする")
    identities.set_defaults(func=_cmd_identities)

    bundles = sub.add_parser("bundles", help="会話束を作る（既定は完了月のみ）")
    bundles.add_argument("--person-id")
    bundles.add_argument("--months", type=int, default=1)
    bundles.add_argument("--room", action="append")
    bundles.add_argument(
        "--all-rooms",
        action="store_true",
        help="確定人物がいる全部屋を対象にする",
    )
    bundles.add_argument("--rebuild", action="store_true")
    bundles.add_argument(
        "--since",
        type=dt.date.fromisoformat,
        help="この日以降の期間だけを対象にする（YYYY-MM-DD）",
    )
    bundles.add_argument(
        "--until",
        type=dt.date.fromisoformat,
        help="この日以前に終わる期間だけを対象にする（YYYY-MM-DD）",
    )
    bundles.add_argument(
        "--include-current",
        action="store_true",
        help="現在進行中の期間も対象にする（既定は完了した期間のみ）",
    )
    bundles.set_defaults(func=_cmd_bundles)

    extract = sub.add_parser("extract", help="人物属性・関係の候補を抽出")
    extract.add_argument("--bundle-id")
    extract.add_argument("--person-id")
    extract.add_argument("--room", action="append")
    extract.add_argument("--limit", type=int)
    extract.add_argument("--dry-run", action="store_true")
    extract.set_defaults(func=_cmd_extract)

    memory = sub.add_parser("memory", help="長期記憶の候補を抽出")
    memory.add_argument("--bundle-id")
    memory.add_argument("--person-id")
    memory.add_argument("--room", action="append")
    memory.add_argument("--limit", type=int)
    memory.add_argument("--dry-run", action="store_true")
    memory.set_defaults(func=_cmd_memory)

    inventory = sub.add_parser(
        "inventory", help="1人・1部屋・全部屋の棚卸しを実行（既定は完了月のみ）"
    )
    inventory.add_argument("--person-id")
    inventory.add_argument("--room", action="append")
    inventory.add_argument(
        "--all-rooms",
        action="store_true",
        help="確定人物がいる全部屋を対象にする",
    )
    inventory.add_argument("--months", type=int, default=1)
    inventory.add_argument("--limit", type=int)
    inventory.add_argument("--dry-run", action="store_true")
    inventory.add_argument(
        "--since",
        type=dt.date.fromisoformat,
        help="この日以降の期間だけを対象にする（YYYY-MM-DD）",
    )
    inventory.add_argument(
        "--until",
        type=dt.date.fromisoformat,
        help="この日以前に終わる期間だけを対象にする（YYYY-MM-DD）",
    )
    inventory.add_argument(
        "--include-current",
        action="store_true",
        help="現在進行中の期間も対象にする（既定は完了した期間のみ）",
    )
    inventory.set_defaults(func=_cmd_inventory)

    search = sub.add_parser("search", help="会話を検索（確認用）")
    search.add_argument("--query")
    search.add_argument("--person-id")
    search.add_argument("--room")
    search.add_argument("--since")
    search.add_argument("--until")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--include-deleted", action="store_true")
    search.add_argument("--context", help="message_ref の前後を表示")
    search.add_argument("--before", type=int, default=10)
    search.add_argument("--after", type=int, default=10)
    search.set_defaults(func=_cmd_search)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
