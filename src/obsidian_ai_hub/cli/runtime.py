"""Output contract shared by every CLI surface.

Machine-readable output has one rule: with ``--json`` the standard output
contains exactly one JSON document. Progress lines (``[START]``/``[END]``) and
logs go to standard error instead, so an agent can pipe stdout straight into a
JSON parser.
"""

from __future__ import annotations

import json
import sys
from contextvars import ContextVar
from typing import Any, NoReturn

_JSON_MODE: ContextVar[bool] = ContextVar("cli_json_mode", default=False)


def set_json_mode(enabled: bool) -> None:
    """Switch progress output from stdout to stderr."""
    _JSON_MODE.set(bool(enabled))


def is_json_mode() -> bool:
    return _JSON_MODE.get()


def emit_progress(message: str) -> None:
    """Print a human progress line on stdout, or stderr in JSON mode."""
    print(message, file=sys.stderr if is_json_mode() else sys.stdout)


def emit_json(payload: Any) -> None:
    """Write a single JSON document to stdout."""
    json.dump(payload, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    sys.stdout.flush()


def fail(message: str, code: str = "error", exit_code: int = 1) -> NoReturn:
    """Report a machine-readable error on stderr and exit."""
    json.dump({"error": message, "code": code}, sys.stderr, ensure_ascii=False)
    sys.stderr.write("\n")
    sys.stderr.flush()
    raise SystemExit(exit_code)
