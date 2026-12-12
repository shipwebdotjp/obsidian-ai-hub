"""Subcommand-first CLI entry point.

``aihub <group> <command>`` uses the structured surface. Anything else falls
through to the legacy flat flags (``aihub --summerize-day``), which remain
supported for jobs, LaunchAgents and existing scripts.

Imports stay inside ``main`` so that ``obsidian_ai_hub.main`` can import
``obsidian_ai_hub.cli.runtime`` without a circular import.
"""

from __future__ import annotations

import sys


def _groups() -> frozenset[str]:
    """Group names, derived from the registered command modules.

    Module names match their group names, so the routing table cannot drift
    from the registration table.
    """
    from obsidian_ai_hub.cli.commands import COMMAND_MODULES

    return frozenset(module.__name__.rsplit(".", 1)[-1] for module in COMMAND_MODULES)


def main(argv: list[str] | None = None) -> int | None:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Same shortcut as ``python -m obsidian_ai_hub``: the resident worker must
    # not import the heavy CLI graph just to idle.
    if argv == ["hitl", "worker"]:
        from obsidian_ai_hub.hitl.worker import main as hitl_worker_main

        return hitl_worker_main()

    if not argv:
        from obsidian_ai_hub.cli.parser import build_tree

        build_tree().print_help()
        return 0

    if argv[0] in _groups():
        from obsidian_ai_hub.cli.parser import run_subcommand

        return run_subcommand(argv)

    from obsidian_ai_hub.main import main as legacy_main

    return legacy_main(argv)
