"""Subcommand tree and dispatch.

Every subcommand ultimately populates the legacy argparse namespace and calls
``obsidian_ai_hub.main.dispatch``. That keeps one implementation of each
operation while the surface moves to ``aihub <group> <command>``.

Native commands (``memory search`` and friends) do not import
``obsidian_ai_hub.main`` at all, so they avoid the heavy feature-module graph
(embeddings, torch, Whisper).
"""

from __future__ import annotations

import argparse
from typing import Any, Callable

from obsidian_ai_hub.cli.runtime import set_json_mode

Handler = Callable[[argparse.Namespace], Any]

_LEGACY_PARSER: argparse.ArgumentParser | None = None


def _legacy_handler(ns: argparse.Namespace) -> Any:
    from obsidian_ai_hub.main import build_parser, dispatch, register_hitl_handlers

    global _LEGACY_PARSER
    register_hitl_handlers()
    if _LEGACY_PARSER is None:
        _LEGACY_PARSER = build_parser()
    # Merge onto the full legacy default namespace so dispatch can read every
    # attribute unconditionally.
    merged = _LEGACY_PARSER.parse_args([])
    for key, value in vars(ns).items():
        setattr(merged, key, value)
    return dispatch(_LEGACY_PARSER, merged)


def group(
    sub: argparse._SubParsersAction,
    name: str,
    help_text: str,
) -> argparse._SubParsersAction:
    """Register a top-level group whose commands are all required."""
    parser = sub.add_parser(name, help=help_text, description=help_text)
    return parser.add_subparsers(
        dest=f"{name}_command", metavar="<command>", required=True
    )


def legacy(
    sub: argparse._SubParsersAction,
    name: str,
    help_text: str,
    *,
    sets: dict[str, Any] | None = None,
) -> argparse.ArgumentParser:
    """Register a subcommand that reuses the legacy dispatch path."""
    parser = sub.add_parser(name, help=help_text, description=help_text)
    parser.set_defaults(handler=_legacy_handler, **(sets or {}))
    return parser


def native(
    sub: argparse._SubParsersAction,
    name: str,
    help_text: str,
    *,
    handler: Handler,
) -> argparse.ArgumentParser:
    """Register a subcommand with its own implementation."""
    parser = sub.add_parser(name, help=help_text, description=help_text)
    parser.set_defaults(handler=handler)
    return parser


def build_tree() -> argparse.ArgumentParser:
    from obsidian_ai_hub.cli.commands import COMMAND_MODULES

    parser = argparse.ArgumentParser(
        prog="aihub",
        description="Obsidian AI Hub CLI. Use a subcommand, or the legacy flags.",
    )
    sub = parser.add_subparsers(dest="group", metavar="<group>")
    for module in COMMAND_MODULES:
        module.register(sub)
    return parser


def wants_json(args: argparse.Namespace) -> bool:
    """True when the command asked for the machine-readable contract.

    ``agent chat --output json`` is the same contract as ``--json``.
    """
    return bool(getattr(args, "json", False)) or getattr(args, "agent_output", None) == "json"


def run_subcommand(argv: list[str]) -> int | None:
    tree = build_tree()
    args = tree.parse_args(argv, namespace=argparse.Namespace())

    set_json_mode(wants_json(args))

    handler = getattr(args, "handler", None)
    if handler is None:
        tree.print_help()
        return 1
    return handler(args)
