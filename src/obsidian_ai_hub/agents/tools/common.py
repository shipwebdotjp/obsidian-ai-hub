"""Shared constants and helpers for built-in agent tools."""

from __future__ import annotations

from typing import Any, Dict, Optional

EXPECTED_TOOL_EXCEPTIONS = (
    FileNotFoundError,
    ValueError,
    KeyError,
    TypeError,
    PermissionError,
)


def _sanitize_unexpected_error(exc: Exception) -> str:
    """Return a generic, sanitized message for unexpected tool failures.

    Unexpected DB/IO errors can leak paths, SQL, or other internals. Keep
    detail in the server log (via logger.exception at the call site) and
    return a Japanese, user-safe message for the LLM/end user.
    """
    return "ツール実行中に予期しないエラーが発生しました。しばらく待って再試行してください。"


def _trusted_notebook_id(trusted_ctx: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(trusted_ctx, dict):
        return None
    raw = trusted_ctx.get("notebook_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None
