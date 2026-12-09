"""Pure parse/edit operations for the ToDo Markdown note.

The note is the source of truth (see docs/todo/specification.md). This module
only transforms text; file I/O, revision checking and locking live in the web
service layer. All edits are surgical: untouched lines are preserved verbatim.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

__all__ = [
    "TodoConflictError",
    "TodoItem",
    "TodoNotFoundError",
    "TodoSection",
    "TodoStructureError",
    "add_item",
    "delete_item",
    "edit_item",
    "migrate_legacy",
    "move_item",
    "parse_todo",
    "render_lines",
    "toggle_item",
    "validate_item_text",
]

_HEADING_RE = re.compile(r"^##\s+(.*\S)\s*$")
_TASK_RE = re.compile(r"^(\s*)([-*])\s+\[( |x|X)\]\s*(.*)$")

OPEN = "open"
COMPLETED = "completed"
EXCLUDED = "excluded"


class TodoNotFoundError(LookupError):
    """The addressed section or item does not exist."""


class TodoConflictError(ValueError):
    """The addressed item's text no longer matches the caller's expectation."""


class TodoStructureError(ValueError):
    """The note lacks a section required for the operation."""


def validate_item_text(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("text must not be empty")
    if len(cleaned.splitlines()) != 1:
        raise ValueError("text must be a single line")
    if len(cleaned) > 1000:
        raise ValueError("text must be at most 1000 characters")
    return cleaned


@dataclass
class TodoItem:
    item_id: str
    text: str
    checked: bool
    section_ordinal: int
    start_line: int
    end_line: int  # exclusive
    indent: str = ""


@dataclass
class TodoSection:
    ordinal: int
    heading: str
    kind: str  # OPEN | COMPLETED | EXCLUDED
    heading_line: int
    end_line: int  # exclusive: next heading or EOF
    items: list[TodoItem] = field(default_factory=list)


@dataclass
class ParsedTodo:
    lines: list[str]
    sections: list[TodoSection]
    revision: str


def compute_revision(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def render_lines(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _classify(heading: str) -> str:
    if "完了" in heading:
        return COMPLETED
    if "メモ" in heading:
        return EXCLUDED
    return OPEN


def parse_todo(content: str) -> ParsedTodo:
    lines = content.splitlines()
    sections: list[TodoSection] = []
    current: TodoSection | None = None
    pending: TodoItem | None = None

    def flush_pending() -> None:
        nonlocal pending
        if pending is not None and current is not None:
            current.items.append(pending)
        pending = None

    for idx, line in enumerate(lines):
        heading_match = _HEADING_RE.match(line)
        if heading_match:
            flush_pending()
            if current is not None:
                current.end_line = idx
            current = TodoSection(
                ordinal=len(sections),
                heading=heading_match.group(1).strip(),
                kind=_classify(heading_match.group(1)),
                heading_line=idx,
                end_line=len(lines),
            )
            sections.append(current)
            continue

        task_match = _TASK_RE.match(line)
        if task_match and current is not None and current.kind != EXCLUDED:
            if pending is not None and task_match.group(1):
                # Indented sub-task belongs to the parent item's block.
                pending.end_line = idx + 1
                continue
            text = task_match.group(4).strip()
            if text:
                flush_pending()
                pending = TodoItem(
                    item_id=f"{current.ordinal}:{len(current.items)}",
                    text=text,
                    checked=task_match.group(3).lower() == "x",
                    section_ordinal=current.ordinal,
                    start_line=idx,
                    end_line=idx + 1,
                    indent=task_match.group(1),
                )
                continue
            # Empty checkbox line: not an item. It closes any open block.
            flush_pending()
            continue

        if pending is not None:
            if line[:1] in (" ", "\t") and not task_match:
                pending.end_line = idx + 1
                continue
            flush_pending()

    flush_pending()
    return ParsedTodo(lines=lines, sections=sections, revision=compute_revision(content))


def _managed_section(parsed: ParsedTodo, ordinal: int) -> TodoSection:
    for section in parsed.sections:
        if section.ordinal == ordinal:
            if section.kind == EXCLUDED:
                raise TodoNotFoundError(f"Section {ordinal} is not a task section")
            return section
    raise TodoNotFoundError(f"Section {ordinal} not found")


def _find_item(parsed: ParsedTodo, item_id: str) -> tuple[TodoSection, TodoItem]:
    try:
        section_part, _item_part = item_id.split(":", 1)
        ordinal = int(section_part)
    except (ValueError, AttributeError) as exc:
        raise TodoNotFoundError(f"Invalid item id: {item_id!r}") from exc
    section = _managed_section(parsed, ordinal)
    for item in section.items:
        if item.item_id == item_id:
            return section, item
    raise TodoNotFoundError(f"Item {item_id!r} not found")


def _verify_text(item: TodoItem, expected_text: str) -> None:
    if item.text != expected_text:
        raise TodoConflictError(
            f"Item {item.item_id} text changed (expected {expected_text!r}, "
            f"found {item.text!r})"
        )


def _first_section(parsed: ParsedTodo, kind: str) -> TodoSection:
    for section in parsed.sections:
        if section.kind == kind:
            return section
    label = "completed" if kind == COMPLETED else "open"
    raise TodoStructureError(f"No {label} section found in the ToDo note")


def _insert_position(lines: list[str], section: TodoSection) -> int:
    if section.items:
        return section.items[-1].end_line
    pos = section.heading_line + 1
    while pos < section.end_line and lines[pos].strip() == "":
        pos += 1
    return pos


def _task_line(text: str, checked: bool, indent: str = "") -> str:
    mark = "x" if checked else " "
    return f"{indent}- [{mark}] {text}"


def _append_block(
    lines: list[str], target: TodoSection, block: list[str]
) -> list[str]:
    pos = _insert_position(lines, target)
    return lines[:pos] + block + lines[pos:]


def add_item(lines: list[str], section_ordinal: int, text: str) -> list[str]:
    cleaned = validate_item_text(text)
    parsed = parse_todo(render_lines(lines))
    section = _managed_section(parsed, section_ordinal)
    block = [_task_line(cleaned, section.kind == COMPLETED)]
    return _append_block(lines, section, block)


def edit_item(
    lines: list[str], item_id: str, expected_text: str, new_text: str
) -> list[str]:
    cleaned = validate_item_text(new_text)
    parsed = parse_todo(render_lines(lines))
    _section, item = _find_item(parsed, item_id)
    _verify_text(item, expected_text)
    new_lines = list(lines)
    new_lines[item.start_line] = _task_line(cleaned, item.checked, item.indent)
    return new_lines


def delete_item(
    lines: list[str], item_id: str, expected_text: str
) -> list[str]:
    parsed = parse_todo(render_lines(lines))
    _section, item = _find_item(parsed, item_id)
    _verify_text(item, expected_text)
    return lines[: item.start_line] + lines[item.end_line :]


def _move_block(
    lines: list[str], item: TodoItem, target_kind: str, target_ordinal: int | None
) -> list[str]:
    block = list(lines[item.start_line : item.end_line])
    block[0] = _task_line(
        item.text, target_kind == COMPLETED, item.indent
    )
    rest = lines[: item.start_line] + lines[item.end_line :]
    parsed = parse_todo(render_lines(rest))
    if target_ordinal is None:
        target = _first_section(parsed, target_kind)
    else:
        target = _managed_section(parsed, target_ordinal)
    return _append_block(rest, target, block)


def move_item(
    lines: list[str],
    item_id: str,
    expected_text: str,
    target_section_ordinal: int,
) -> list[str]:
    parsed = parse_todo(render_lines(lines))
    _section, item = _find_item(parsed, item_id)
    _verify_text(item, expected_text)
    target = _managed_section(parsed, target_section_ordinal)
    return _move_block(lines, item, target.kind, target_section_ordinal)


def toggle_item(
    lines: list[str], item_id: str, expected_text: str, checked: bool
) -> list[str]:
    parsed = parse_todo(render_lines(lines))
    section, item = _find_item(parsed, item_id)
    _verify_text(item, expected_text)

    if checked:
        if section.kind == COMPLETED and item.checked:
            return list(lines)
        return _move_block(lines, item, COMPLETED, None)

    # Uncheck.
    if section.kind != COMPLETED:
        if not item.checked:
            return list(lines)
        new_lines = list(lines)
        new_lines[item.start_line] = _task_line(item.text, False, item.indent)
        return new_lines
    return _move_block(lines, item, OPEN, None)


def migrate_legacy(content: str) -> tuple[str, int, int]:
    """One-time migration: move checked items in open sections to the completed
    section (in order), and drop empty checkbox lines.

    Returns (new_content, moved_count, removed_empty_count).
    """
    parsed = parse_todo(content)
    lines = list(parsed.lines)

    # Collect blocks to move first, in file order.
    moved_blocks: list[list[str]] = []
    remove_ranges: list[tuple[int, int]] = []
    for section in parsed.sections:
        if section.kind == EXCLUDED:
            continue
        for item in section.items:
            if section.kind == OPEN and item.checked:
                block = [
                    line
                    for line in lines[item.start_line : item.end_line]
                    if not (
                        (m := _TASK_RE.match(line)) and not m.group(4).strip()
                    )
                ]
                block[0] = _task_line(item.text, True, item.indent)
                moved_blocks.append(block)
                remove_ranges.append((item.start_line, item.end_line))

    # Remove empty checkbox lines in managed sections.
    removed_empty = 0
    for section in parsed.sections:
        if section.kind == EXCLUDED:
            continue
        for idx in range(section.heading_line + 1, section.end_line):
            match = _TASK_RE.match(lines[idx])
            if match and not match.group(4).strip():
                remove_ranges.append((idx, idx + 1))
                removed_empty += 1

    if not moved_blocks and removed_empty == 0:
        return content, 0, 0

    remove_set: set[int] = set()
    for start, end in remove_ranges:
        remove_set.update(range(start, end))
    rest = [line for i, line in enumerate(lines) if i not in remove_set]

    if moved_blocks:
        reparsed = parse_todo(render_lines(rest))
        completed = _first_section(reparsed, COMPLETED)
        pos = _insert_position(rest, completed)
        flat = [line for block in moved_blocks for line in block]
        new_lines = rest[:pos] + flat + rest[pos:]
    else:
        # Only empty-line cleanup: no completed section is required.
        new_lines = rest
    return render_lines(new_lines), len(moved_blocks), removed_empty
