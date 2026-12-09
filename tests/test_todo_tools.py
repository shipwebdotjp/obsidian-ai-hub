from __future__ import annotations

import dataclasses
import json

import pytest

from obsidian_ai_hub.agents.registry import (
    todo_add,
    todo_edit_proposal,
    todo_list,
    todo_toggle,
)
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub import hitl
from obsidian_ai_hub.main import register_hitl_handlers
from obsidian_ai_hub.todo.hitl import register_todo_edit_approval
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.services.vault import write_todo_note, write_vault_file

NOTE = """# ToDo

## 急ぎの件

- [ ] 最初のタスク
- [x] もう終わったタスク

## 終わったこと（完了）

- [x] 前の完了

## メモ

* 気づき
"""


@pytest.fixture
def todo_note():
    vault = app_config.PRIMARY_VAULT_PATH
    note = vault / app_config.TODO_NOTE_PATH
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE, encoding="utf-8")
    return note


@pytest.fixture
def main_write(monkeypatch):
    """Registry whose primary Vault allows AI writes (opt-in like production)."""
    base = app_config.VAULT_REGISTRY
    vaults = {
        v.vault_id: {
            "path": str(v.path),
            "display_name": v.display_name,
            "role": v.role,
            "ai_access": "write" if v.vault_id == "main" else v.ai_access,
        }
        for v in base.list_vaults()
    }
    registry = app_config.validate_vault_registry(
        {
            "vaults": vaults,
            "primary_vault": dataclasses.asdict(base.primary_config),
        }
    )
    monkeypatch.setattr(app_config, "VAULT_REGISTRY", registry)
    monkeypatch.setattr(app_config, "PRIMARY_VAULT", registry.get_primary())
    return registry


def _view() -> dict:
    return json.loads(todo_list.invoke({}))


def _first_open_item(view: dict) -> dict:
    return view["sections"][0]["items"][0]


# --- Authorization boundary --------------------------------------------------


def test_main_refuses_generic_ai_write(todo_note, main_write):
    with pytest.raises(PermissionError):
        write_vault_file("other.md", "x", overwrite=True, actor="agent")
    assert not (app_config.PRIMARY_VAULT_PATH / "other.md").exists()


def test_main_allows_configured_todo_target(todo_note, main_write):
    write_todo_note(
        todo_note.read_text(encoding="utf-8"),
        "todo_add",
        actor="agent",
    )


def test_main_todo_path_alone_is_not_enough(todo_note, main_write):
    # The generic writer cannot opt into the bounded exemption.
    with pytest.raises(PermissionError):
        write_vault_file(
            app_config.TODO_NOTE_PATH,
            "x",
            overwrite=True,
            actor="agent",
        )
    # The bounded path accepts only the ToDo service's operations.
    with pytest.raises(ValueError):
        write_todo_note("x", "vault_write", actor="agent")


def test_todo_write_refused_when_main_is_read_only(todo_note):
    view = _view()
    result = json.loads(
        todo_add.invoke(
            {
                "section_ordinal": 0,
                "text": "書けないタスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    assert "error" in result
    assert "書けないタスク" not in todo_note.read_text(encoding="utf-8")


def test_todo_tools_reject_target_arguments(todo_note, main_write):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        todo_add.invoke(
            {
                "section_ordinal": 0,
                "text": "x",
                "file_revision": "r",
                "relative_path": "other.md",
            }
        )


def test_todo_add_resolves_with_todo_list():
    from obsidian_ai_hub.agents import registry as agent_registry

    names = {t.name for t in agent_registry.resolve_tools(["todo_add"])}
    assert {"todo_add", "todo_list"} <= names


# --- Read / direct write tools ----------------------------------------------


def test_todo_list_returns_sections_without_memo(todo_note, main_write):
    view = _view()
    assert view["path"] == app_config.TODO_NOTE_PATH
    assert [s["kind"] for s in view["sections"]] == ["open", "completed"]
    headings = [s["heading"] for s in view["sections"]]
    assert "メモ" not in headings
    assert _first_open_item(view)["text"] == "最初のタスク"


def test_todo_add_appends_and_rejects_stale_revision(todo_note, main_write):
    view = _view()
    result = json.loads(
        todo_add.invoke(
            {
                "section_ordinal": 0,
                "text": "追加されたタスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    assert result["sections"][0]["items"][-1]["text"] == "追加されたタスク"
    assert todo_note.read_text(encoding="utf-8").count("追加されたタスク") == 1

    stale = json.loads(
        todo_add.invoke(
            {
                "section_ordinal": 0,
                "text": "重複タスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    assert "error" in stale
    assert "重複タスク" not in todo_note.read_text(encoding="utf-8")


def test_todo_toggle_moves_between_sections(todo_note, main_write):
    view = _view()
    item = _first_open_item(view)
    result = json.loads(
        todo_toggle.invoke(
            {
                "item_id": item["id"],
                "expected_text": item["text"],
                "checked": True,
                "file_revision": view["file_revision"],
            }
        )
    )
    open_texts = [i["text"] for s in result["sections"] if s["kind"] == "open" for i in s["items"]]
    completed_texts = [
        i["text"] for s in result["sections"] if s["kind"] == "completed" for i in s["items"]
    ]
    assert "最初のタスク" not in open_texts
    assert "最初のタスク" in completed_texts


# --- HITL edit proposal ------------------------------------------------------


def test_edit_proposal_does_not_write_and_applies_once(
    todo_note, main_write, test_memory_db_path
):
    register_hitl_handlers()
    view = _view()
    item = _first_open_item(view)
    result = json.loads(
        todo_edit_proposal.invoke(
            {
                "item_id": item["id"],
                "expected_text": item["text"],
                "new_text": "変更後のタスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    assert result["status"] == "proposed"
    run_id = result["hitl_run_id"]
    assert "変更後のタスク" not in todo_note.read_text(encoding="utf-8")

    conn = get_db_connection()
    try:
        hitl.submit_answer(run_id, "confirm_todo", "action", "approve", conn)
        assert hitl.dispatch_runs(conn) == 1
        assert "変更後のタスク" in todo_note.read_text(encoding="utf-8")

        assert hitl.dispatch_runs(conn) == 0
        run = hitl.get_run(run_id, conn)
        assert run["status"] == "completed"
        assert json.loads(run["checkpoint"])["phase"] == "applied"
    finally:
        conn.close()

    # Re-registering the completed run keeps the same id and does not re-apply.
    again = register_todo_edit_approval(
        item["id"], item["text"], "変更後のタスク", view["file_revision"]
    )
    assert again is not None
    assert again.run_id == run_id
    assert again.created is False
    assert todo_note.read_text(encoding="utf-8").count("変更後のタスク") == 1


def test_edit_proposal_fails_without_write_when_text_drifted(
    todo_note, main_write, test_memory_db_path
):
    register_hitl_handlers()
    view = _view()
    item = _first_open_item(view)
    result = json.loads(
        todo_edit_proposal.invoke(
            {
                "item_id": item["id"],
                "expected_text": item["text"],
                "new_text": "変更後のタスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    run_id = result["hitl_run_id"]

    drifted = todo_note.read_text(encoding="utf-8").replace(
        item["text"], item["text"] + "（改）"
    )
    todo_note.write_text(drifted, encoding="utf-8")

    conn = get_db_connection()
    try:
        hitl.submit_answer(run_id, "confirm_todo", "action", "approve", conn)
        hitl.dispatch_runs(conn)
        run = hitl.get_run(run_id, conn)
        assert run["status"] == "failed"
        assert run["error_message"]
    finally:
        conn.close()
    assert "変更後のタスク" not in todo_note.read_text(encoding="utf-8")

    # Re-proposing the identical edit must not re-arm the failed run with the
    # preserved approval answer.
    again = register_todo_edit_approval(
        item["id"], item["text"], "変更後のタスク", view["file_revision"]
    )
    assert again is not None
    assert again.run_id == run_id
    assert again.created is False
    conn = get_db_connection()
    try:
        assert hitl.dispatch_runs(conn) == 0
    finally:
        conn.close()
    assert "変更後のタスク" not in todo_note.read_text(encoding="utf-8")

    # With the note restored, the same proposal reuses the finalized run and
    # the tool reports that no new approval request was created.
    todo_note.write_text(NOTE, encoding="utf-8")
    again_result = json.loads(
        todo_edit_proposal.invoke(
            {
                "item_id": item["id"],
                "expected_text": item["text"],
                "new_text": "変更後のタスク",
                "file_revision": view["file_revision"],
            }
        )
    )
    assert again_result["status"] == "not_registered"
