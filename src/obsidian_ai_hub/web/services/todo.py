"""Web service for the no-deadline ToDo note.

The configured Markdown file is the source of truth; nothing is stored in the
database. Every mutation re-reads the file, verifies the caller's revision
(SHA-256 of the whole file) and then writes the surgically edited content back
through the existing atomic Vault write (actor="human").
"""

from __future__ import annotations

import threading

from obsidian_ai_hub.todo import markdown as todo_md
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.services.vault import get_vault_file, write_vault_file

_lock = threading.Lock()


class TodoRevisionConflict(ValueError):
    """The file changed since the caller read it."""


def _resolve_target() -> tuple[str, str]:
    vault_id = str(getattr(config, "TODO_VAULT_ID", "main") or "main")
    relative_path = str(getattr(config, "TODO_NOTE_PATH", "moc/ToDo.md"))
    if config.VAULT_REGISTRY is not None:
        # Raises KeyError for an unknown vault id.
        config.VAULT_REGISTRY.get(vault_id)
    return vault_id, relative_path


def _read_parsed() -> tuple[todo_md.ParsedTodo, str, str]:
    vault_id, relative_path = _resolve_target()
    result = get_vault_file(relative_path, vault_id=vault_id, actor="human")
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


def get_todo() -> dict:
    parsed, _vault_id, _path = _read_parsed()
    return _view(parsed)


def _mutate(operation) -> dict:
    with _lock:
        parsed, vault_id, relative_path = _read_parsed()
        new_lines = operation(parsed)
        new_content = todo_md.render_lines(new_lines)
        write_vault_file(
            relative_path,
            new_content,
            overwrite=True,
            vault_id=vault_id,
            actor="human",
        )
        return _view(todo_md.parse_todo(new_content))


def _check_revision(parsed: todo_md.ParsedTodo, file_revision: str) -> None:
    if parsed.revision != file_revision:
        raise TodoRevisionConflict(
            "The ToDo file changed since it was read; reload and retry."
        )


def add_item(section_ordinal: int, text: str, file_revision: str) -> dict:
    cleaned = todo_md.validate_item_text(text)

    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.add_item(parsed.lines, section_ordinal, cleaned)

    return _mutate(operation)


def edit_item(
    item_id: str, expected_text: str, text: str, file_revision: str
) -> dict:
    cleaned = todo_md.validate_item_text(text)

    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.edit_item(parsed.lines, item_id, expected_text, cleaned)

    return _mutate(operation)


def toggle_item(
    item_id: str, expected_text: str, checked: bool, file_revision: str
) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.toggle_item(parsed.lines, item_id, expected_text, checked)

    return _mutate(operation)


def move_item(
    item_id: str,
    expected_text: str,
    target_section_ordinal: int,
    file_revision: str,
) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.move_item(
            parsed.lines, item_id, expected_text, target_section_ordinal
        )

    return _mutate(operation)


def delete_item(item_id: str, expected_text: str, file_revision: str) -> dict:
    def operation(parsed: todo_md.ParsedTodo) -> list[str]:
        _check_revision(parsed, file_revision)
        return todo_md.delete_item(parsed.lines, item_id, expected_text)

    return _mutate(operation)
