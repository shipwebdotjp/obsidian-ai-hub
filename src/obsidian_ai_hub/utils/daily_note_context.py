"""Markers for machine-generated blocks in daily notes.

Two kinds of generated content live in daily notes but are not user-authored
intentions:

- a context line records the background of a memo (what was being done just
  before it); it is a single marked line.
- the morning focus is an AI proposal block written under ``## 🚩今日の目標``;
  it spans from a start marker to an end marker.

Planner proposals, memory extraction, daily summaries, and daily interview
context must not treat either as user-authored evidence. The markers let every
reader strip them with one shared check.

This module is deliberately dependency-free (stdlib only) so low-level
readers such as ``planner.notes`` can import it without cycles.
"""

from __future__ import annotations

import re

CONTEXT_MARKER = "<!-- aihub-context -->"
MORNING_FOCUS_START_MARKER = "<!-- aihub-morning-focus -->"
MORNING_FOCUS_END_MARKER = "<!-- /aihub-morning-focus -->"
_HEADING_RE = re.compile(r"^(#{1,6})\s")
_FENCE_RE = re.compile(r"^(```+|~~~+)")
_PLACEHOLDER_RE = re.compile(r"^[-*]\s*\[\s*\]\s*$")


def find_section_header_index(text: str, header: str) -> int | None:
    """Return the line index of *header* outside fenced code blocks."""
    if not text:
        return None
    target = header.strip()
    lines = text.splitlines()
    in_fence = False
    fence_char = ""
    for index, line in enumerate(lines):
        stripped = line.strip()
        fence_match = _FENCE_RE.match(stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif fence_char == marker:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue
        if stripped == target:
            return index
    return None


def has_section_heading(text: str, header: str) -> bool:
    """True when *header* exists as an exact line outside fenced code blocks."""
    return find_section_header_index(text, header) is not None


def insert_lines_in_section(text: str, header: str, new_lines: list[str]) -> str | None:
    """Insert *new_lines* at the end of *header*'s section, fence-aware.

    Returns ``None`` when the exact heading is absent outside code fences.
    Trailing blank lines before the next heading stay after the inserted block.
    """
    if not text:
        return None
    lines = text.splitlines()
    header_index = find_section_header_index(text, header)
    if header_index is None:
        return None
    target = header.strip()
    header_match = _HEADING_RE.match(target)
    target_level = len(header_match.group(1)) if header_match else 2
    boundary = len(lines)
    in_fence = False
    fence_char = ""
    for index in range(header_index + 1, len(lines)):
        line = lines[index]
        stripped = line.strip()
        fence_match = _FENCE_RE.match(stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif fence_char == marker:
                in_fence = False
                fence_char = ""
            continue
        if in_fence:
            continue
        heading = _HEADING_RE.match(line.lstrip())
        if heading and len(heading.group(1)) <= target_level:
            boundary = index
            break
    insert_pos = boundary
    while insert_pos > header_index + 1 and lines[insert_pos - 1].strip() == "":
        insert_pos -= 1
    lines[insert_pos:insert_pos] = list(new_lines)
    return "\n".join(lines) + "\n"


def extract_section_body(text: str, header: str) -> str:
    """Return the body under an exact heading line, up to the next heading.

    A deeper subheading (for example ``###`` inside a ``##`` section) stays in
    the body; only a heading at the same or a higher level ends the section.
    Lines inside fenced code blocks are never treated as headings. Unlike a
    regex that consumes the newline after the header, this also handles an
    empty section immediately followed by the next heading (the daily
    template's ``## 🚩今日の目標`` is followed directly by ``## ✅今日のタスク``).
    """
    if not text:
        return ""
    target = header.strip()
    header_match = _HEADING_RE.match(target)
    target_level = len(header_match.group(1)) if header_match else 2
    lines = text.splitlines()
    header_index = find_section_header_index(text, target)
    if header_index is None:
        return ""
    body: list[str] = []
    in_fence = False
    fence_char = ""
    for line in lines[header_index + 1 :]:
        stripped = line.strip()
        fence_match = _FENCE_RE.match(stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif fence_char == marker:
                in_fence = False
                fence_char = ""
            body.append(line)
            continue
        if not in_fence:
            heading = _HEADING_RE.match(line.lstrip())
            if heading and len(heading.group(1)) <= target_level:
                break
        body.append(line)
    return "\n".join(body).strip()


def section_has_user_content(section_body: str) -> bool:
    """True when a section carries anything beyond blanks/comments/placeholder.

    An empty task placeholder (``- [ ]``) from the daily template does not count
    as user-written content, and an existing AI-generated block is stripped
    first. Shared by the pre-generation check and the in-lock writer guard so
    both agree on what "user wrote something" means.
    """
    body = strip_morning_focus_blocks(section_body)
    for line in strip_html_comment_lines(body).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _PLACEHOLDER_RE.match(stripped):
            continue
        return True
    return False


def is_context_line(line: str) -> bool:
    """Return True when *line* is a machine-generated context line."""
    return CONTEXT_MARKER in line


def _is_comment_only_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("<!--") and stripped.endswith("-->")


def strip_morning_focus_blocks(text: str) -> str:
    """Remove complete morning-focus blocks (markers included).

    If a start marker has no matching end marker, the remainder of the text is
    dropped: an unclosed generated block is corrupt and must not leak into
    extraction inputs. A stray end marker line is dropped as well.
    """
    if (
        MORNING_FOCUS_START_MARKER not in text
        and MORNING_FOCUS_END_MARKER not in text
    ):
        return text
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if not inside and MORNING_FOCUS_START_MARKER in stripped:
            inside = True
            continue
        if inside:
            if MORNING_FOCUS_END_MARKER in stripped:
                inside = False
            continue
        if MORNING_FOCUS_END_MARKER in stripped:
            continue
        kept.append(line)
    return "".join(kept)


def strip_html_comment_lines(text: str) -> str:
    """Remove HTML-comment-only lines while keeping all other lines."""
    return "".join(
        line for line in text.splitlines(keepends=True) if not _is_comment_only_line(line)
    )


def strip_context_lines(text: str) -> str:
    """Remove context lines and AI-generated morning-focus blocks.

    Keeps every other line and its line endings.
    """
    text = strip_morning_focus_blocks(text)
    if CONTEXT_MARKER not in text:
        return text
    return "".join(
        line for line in text.splitlines(keepends=True) if not is_context_line(line)
    )
