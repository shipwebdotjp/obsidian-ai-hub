"""Web service for the no-deadline ToDo note.

The configured Markdown file is the source of truth; nothing is stored in the
database. Every mutation re-reads the file, verifies the caller's revision
(SHA-256 of the whole file) and then writes the surgically edited content back
through the existing atomic Vault write.

``actor`` is the trusted execution actor: ``human`` for the Web UI, ``agent``
for the AI tools, ``internal`` for an approved HITL change. AI writes to the
configured ToDo note are the bounded exception allowed by
``check_ai_write_access``; ``main`` stays closed for generic AI writes.
"""

from __future__ import annotations

import threading

from obsidian_ai_hub.todo import markdown as todo_md
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.services.vault import (
    TODO_OPERATION_ADD,
    TODO_OPERATION_TOGGLE,
    ActorKind,
    get_vault_file,
    write_todo_note,
    write_vault_file,
)

_lock = threading.Lock()

_AI_ACTORS = frozenset({"agent", "task", "workflow"})


def _bounded_operation(actor: ActorKind, operation: str) -> str | None:
    """Name the bounded write only for AI actors; humans/internal bypass the gate."""
    return operation if actor in _AI_ACTORS else None


class TodoRevisionConflict(ValueError):
    """The file changed since the caller read it."""


def _resolve_target() -> tuple[str, str]:
    vault_id = str(getattr(config, "TODO_VAULT_ID", "main") or "main")
    relative_path = str(getattr(config, "TODO_NOTE_PATH", "moc/ToDo.md"))
    if config.VAULT_REGISTRY is not None:
        # Raises KeyError for an unknown vault id.
        config.VAULT_REGISTRY.get(vault_id)
    return vault_id, relative_path


def _read_parsed(actor: ActorKind = "human") -> tuple[todo_md.ParsedTodo, str, str]:
    vault_id, relative_path = _resolve_target()
    result = get_vault_file(relative_path, vault_id=vault_id, actor=actor)
    parsed = todo_md.parse_todo(result["content"])
    return parsed, vault_id, relative_path


def _view(parsed: todo_md.ParsedTodo) -> dict:
    vault_id, relative_path = _resolve_target()
    sections = []
    for section in parsed.sections:
        if section.kind == todo_md.EXCLUDED:
            continue
        sections.append(
            {
                "ordinal": section.ordinal,
                "heading": section.heading,
                "kind": section.kind,
                "items": [
                    {
                        "id": item.item_id,
                        "text": item.text,
                        "checked": item.checked,
                    }
                    for item in section.items
                ],
            }
        )
    return {
        "vault_id": vault_id,
        "path": relative_path,
        "file_revision": parsed.revision,
        "sections": sections,
    }


def get_todo(actor: ActorKind = "human") -> dict:
    parsed, _vault_id, _path = _read_parsed(actor)
    return _view(parsed)


def _mutate(
    operation,
    actor: ActorKind = "human",
    bounded_operation: str | None = None,
) -> dict:
    with _lock:
        parsed, vault_id, relative_path = _read_parsed(actor)
        new_lines = operation(parsed)
        new_content = todo_md.render_lines(new_lines)
        if bounded_operation:
            write_todo_note(new_content, bounded_operation, actor=actor)
        else:
            write_vault_file(
                relative_path,
                new_content,
                overwrite=True,
                vault_id=vault_id,
                actor=actor,
            )
        return _view(todo_md.parse_todo(new_content))


def _check_revision(parsed: todo_md.ParsedTodo, file_revision: str) -> None:
    if parsed.revision != file_revision:
        raise TodoRevisionConflict(
            "The ToDo file changed since it was read; reload and retry."
        )


def add_item(
    section_ordinal: int,
    text: str,
    file_revision: str,
    actor: ActorKind = "human",
) -> dict:
    cleaned = todo_md.validate_item_text(text)

    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.add_item(parsed.lines, section_ordinal, cleaned)

    return _mutate(operation, actor, _bounded_operation(actor, TODO_OPERATION_ADD))


def edit_item(
    item_id: str,
    expected_text: str,
    text: str,
    file_revision: str,
    actor: ActorKind = "human",
) -> dict:
    cleaned = todo_md.validate_item_text(text)

    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.edit_item(parsed.lines, item_id, expected_text, cleaned)

    return _mutate(operation, actor)


def apply_approved_edit(item_id: str, expected_text: str, text: str) -> dict:
    """Apply a HITL-approved text edit.

    The revision is intentionally not checked: the human approved this
    transition, and the item identity plus ``expected_text`` are re-verified so
    a changed or vanished target fails without writing.
    """
    cleaned = todo_md.validate_item_text(text)

    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        return todo_md.edit_item(parsed.lines, item_id, expected_text, cleaned)

    return _mutate(operation, actor="internal")


def toggle_item(
    item_id: str,
    expected_text: str,
    checked: bool,
    file_revision: str,
    actor: ActorKind = "human",
) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.toggle_item(parsed.lines, item_id, expected_text, checked)

    return _mutate(
        operation, actor, _bounded_operation(actor, TODO_OPERATION_TOGGLE)
    )


def move_item(
    item_id: str,
    expected_text: str,
    target_section_ordinal: int,
    file_revision: str,
    actor: ActorKind = "human",
) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.move_item(
            parsed.lines, item_id, expected_text, target_section_ordinal
        )

    return _mutate(operation, actor)


def delete_item(
    item_id: str,
    expected_text: str,
    file_revision: str,
    actor: ActorKind = "human",
) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.delete_item(parsed.lines, item_id, expected_text)

    return _mutate(operation, actor)
