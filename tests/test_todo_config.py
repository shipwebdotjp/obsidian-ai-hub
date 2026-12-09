from __future__ import annotations

import pytest

from obsidian_ai_hub.utils.config import VaultValidationError, validate_vault_registry


def _raw(tmp_path, todo=None):
    raw = {
        "vaults": {
            "main": {
                "path": str(tmp_path),
                "display_name": "Test Personal",
                "role": "primary",
                "ai_access": "read",
            }
        }
    }
    if todo is not None:
        raw["todo"] = todo
    return raw


def test_todo_defaults_to_primary_vault_and_default_path(tmp_path):
    registry = validate_vault_registry(_raw(tmp_path))
    assert registry.todo_config.vault_id == "main"
    assert registry.todo_config.path == "moc/ToDo.md"


def test_todo_custom_path_is_normalized(tmp_path):
    registry = validate_vault_registry(_raw(tmp_path, {"path": "./custom/MyToDo.md"}))
    assert registry.todo_config.path == "custom/MyToDo.md"


@pytest.mark.parametrize(
    "todo",
    [
        {"path": "/absolute/ToDo.md"},
        {"path": "../escape/ToDo.md"},
        {"path": "notes/ToDo.txt"},
        {"path": ""},
        {"vault_id": "missing", "path": "moc/ToDo.md"},
        "not-a-dict",
    ],
)
def test_todo_invalid_config_fails_fast(tmp_path, todo):
    with pytest.raises(VaultValidationError):
        validate_vault_registry(_raw(tmp_path, todo))
