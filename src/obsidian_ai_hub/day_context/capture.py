"""Memo context capture: turn a captured-at moment into a background line."""

from __future__ import annotations

from datetime import datetime

from obsidian_ai_hub.day_context import service


def build_context_line(
    captured_at: datetime,
    *,
    before_minutes: int = service.DEFAULT_BEFORE_MINUTES,
    lookahead_minutes: int = service.DEFAULT_LOOKAHEAD_MINUTES,
) -> str | None:
    """Return the one-line background for a memo captured at *captured_at*.

    Database errors propagate: a failed context lookup must not silently
    degrade into a memo without background while looking successful.
    """
    snapshot = service.build_context_snapshot(
        captured_at,
        before_minutes=before_minutes,
        lookahead_minutes=lookahead_minutes,
    )
    return service.format_context_line(snapshot)
