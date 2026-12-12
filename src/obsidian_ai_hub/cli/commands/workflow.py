"""Workflow definition lifecycle."""

from __future__ import annotations

import argparse

from obsidian_ai_hub.cli.args import positive_seconds
from obsidian_ai_hub.cli.parser import group, legacy


def register(sub: argparse._SubParsersAction) -> None:
    commands = group(sub, "workflow", "Workflow")

    import_cmd = legacy(commands, "import", "定義パッケージを取り込む")
    import_cmd.add_argument("workflow_import", metavar="PATH")

    validate = legacy(commands, "validate", "Revision を静的検証する")
    validate.add_argument("workflow_validate", metavar="REVISION")

    publish = legacy(commands, "publish", "検証済み draft Revision を公開する")
    publish.add_argument("workflow_publish", metavar="REVISION")

    run = legacy(commands, "run", "published Revision から Run を作成する")
    run.add_argument("workflow_run", metavar="REVISION")
    run.add_argument(
        "--input",
        dest="workflow_inputs",
        action="append",
        metavar="NAME=VALUE",
        help="Run 入力（反復可、値は JSON）",
    )
    run.add_argument(
        "--approve", dest="workflow_approve", action="store_true", help="作成後すぐ承認"
    )
    run.add_argument(
        "--wait", dest="workflow_wait", action="store_true", help="終端まで待つ"
    )
    run.add_argument(
        "--execute",
        dest="workflow_execute",
        action="store_true",
        help="このプロセスで実行（隔離環境向け）",
    )
    run.add_argument(
        "--timeout",
        dest="workflow_timeout",
        type=positive_seconds,
        metavar="SECONDS",
        help="--wait の最大待機秒（既定: 1800、--wait と併用）",
    )
