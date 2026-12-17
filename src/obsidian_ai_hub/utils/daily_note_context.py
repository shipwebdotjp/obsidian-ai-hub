"""Marker for machine-generated context lines in daily notes.

A context line records the automatically gathered background of a memo
(what was being done just before it). It is not something the user wrote as
an intention, so planner proposals, memory extraction, and daily summaries
must not treat it as user-authored evidence. The marker lets every such
reader strip these lines with one shared check.

This module is deliberately dependency-free (stdlib only) so low-level
readers such as ``planner.notes`` can import it without cycles.
"""

from __future__ import annotations

CONTEXT_MARKER = "<!-- aihub-context -->"


def is_context_line(line: str) -> bool:
    """Return True when *line* is a machine-generated context line."""
    return CONTEXT_MARKER in line


def strip_context_lines(text: str) -> str:
    """Remove context lines, keeping every other line (and line endings)."""
    if CONTEXT_MARKER not in text:
        return text
    return "".join(
        line for line in text.splitlines(keepends=True) if not is_context_line(line)
    )
