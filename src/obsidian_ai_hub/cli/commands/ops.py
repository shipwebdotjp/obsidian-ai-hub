"""Server and maintenance operations."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "ops", "サーバーと保守")

    serve = legacy(
        commands,
        "serve",
        "Web サーバーを起動",
        sets={"serve": True},
    )
    serve.add_argument("--host", dest="serve_host", help="バインドアドレス（既定: 127.0.0.1）")
    serve.add_argument("--port", dest="serve_port", type=int, help="待ち受けポート（既定: 8765）")
    serve.add_argument("--debug", action="store_true", help="自動リロード + 詳細ログ")

    legacy(
        commands,
        "system-maintenance",
        "実行ログと LLM 履歴から失敗を診断し、改善提案を HITL に登録",
        sets={"system_maintenance": True},
    )
    legacy(
        commands,
        "cleanup-execution-logs",
        "30 日経過した実行ログと一時セッションを削除",
        sets={"cleanup_execution_logs": True},
    )
