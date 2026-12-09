from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app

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
def todo_note(monkeypatch):
    vault = app_config.PRIMARY_VAULT_PATH
    note = vault / app_config.TODO_NOTE_PATH
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE, encoding="utf-8")
    return note


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _first_open_item(view: dict) -> dict:
    return view["sections"][0]["items"][0]


def test_get_todo_returns_sections_and_revision(client, todo_note):
    response = client.get("/api/v1/todo")
    assert response.status_code == 200
    body = response.json()
    assert body["path"] == app_config.TODO_NOTE_PATH
    assert body["file_revision"]
    kinds = [s["kind"] for s in body["sections"]]
    assert kinds == ["open", "completed"]


def test_full_scenario_add_toggle_back_edit_move_delete(client, todo_note):
    view = client.get("/api/v1/todo").json()
    revision = view["file_revision"]

    # Add to first open section.
    response = client.post(
        "/api/v1/todo/items",
        json={"section_ordinal": 0, "text": "追加タスク", "file_revision": revision},
    )
    assert response.status_code == 201
    view = response.json()
    assert _first_open_item(view)["text"] == "最初のタスク"
    assert view["sections"][0]["items"][-1]["text"] == "追加タスク"

    # Toggle the added item to completed.
    added = view["sections"][0]["items"][-1]
    response = client.post(
        f"/api/v1/todo/items/{added['id']}/toggle",
        json={
            "expected_text": added["text"],
            "checked": True,
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 200
    view = response.json()
    completed_items = view["sections"][-1]["items"]
    assert completed_items[-1]["text"] == "追加タスク"
    assert completed_items[-1]["checked"] is True

    # Toggle it back: returns to the first open section (end).
    added = completed_items[-1]
    response = client.post(
        f"/api/v1/todo/items/{added['id']}/toggle",
        json={
            "expected_text": added["text"],
            "checked": False,
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 200
    view = response.json()
    assert view["sections"][0]["items"][-1]["text"] == "追加タスク"

    # Edit.
    added = view["sections"][0]["items"][-1]
    response = client.patch(
        f"/api/v1/todo/items/{added['id']}",
        json={
            "expected_text": added["text"],
            "text": "編集済みタスク",
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 200
    view = response.json()
    assert view["sections"][0]["items"][-1]["text"] == "編集済みタスク"

    # Move to completed section explicitly.
    added = view["sections"][0]["items"][-1]
    completed_ordinal = view["sections"][-1]["ordinal"]
    response = client.post(
        f"/api/v1/todo/items/{added['id']}/move",
        json={
            "expected_text": added["text"],
            "target_section_ordinal": completed_ordinal,
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 200
    view = response.json()
    assert view["sections"][-1]["items"][-1]["text"] == "編集済みタスク"
    assert view["sections"][-1]["items"][-1]["checked"] is True

    # Delete.
    target = view["sections"][-1]["items"][-1]
    response = client.post(
        f"/api/v1/todo/items/{target['id']}/delete",
        json={
            "expected_text": target["text"],
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 200
    view = response.json()
    all_texts = [i["text"] for s in view["sections"] for i in s["items"]]
    assert "編集済みタスク" not in all_texts

    # The file on disk matches the final view (source of truth is Markdown).
    on_disk = todo_note.read_text(encoding="utf-8")
    assert "編集済みタスク" not in on_disk
    assert "* 気づき" in on_disk


def test_stale_revision_conflicts_without_write(client, todo_note):
    before = todo_note.read_text(encoding="utf-8")
    response = client.post(
        "/api/v1/todo/items",
        json={"section_ordinal": 0, "text": "書いてはいけない", "file_revision": "stale"},
    )
    assert response.status_code == 409
    assert todo_note.read_text(encoding="utf-8") == before


def test_expected_text_mismatch_conflicts_without_write(client, todo_note):
    view = client.get("/api/v1/todo").json()
    item = _first_open_item(view)
    before = todo_note.read_text(encoding="utf-8")
    response = client.post(
        f"/api/v1/todo/items/{item['id']}/toggle",
        json={
            "expected_text": "別人の本文",
            "checked": True,
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 409
    assert todo_note.read_text(encoding="utf-8") == before


def test_missing_completed_section_is_422_without_write(client, todo_note):
    todo_note.write_text("# ToDo\n\n## 急ぎの件\n\n- [ ] だけのタスク\n", encoding="utf-8")
    view = client.get("/api/v1/todo").json()
    item = view["sections"][0]["items"][0]
    before = todo_note.read_text(encoding="utf-8")
    response = client.post(
        f"/api/v1/todo/items/{item['id']}/toggle",
        json={
            "expected_text": item["text"],
            "checked": True,
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 422
    assert todo_note.read_text(encoding="utf-8") == before


def test_unknown_item_is_404(client, todo_note):
    view = client.get("/api/v1/todo").json()
    response = client.patch(
        "/api/v1/todo/items/99:0",
        json={
            "expected_text": "x",
            "text": "y",
            "file_revision": view["file_revision"],
        },
    )
    assert response.status_code == 404


def test_custom_todo_path_from_config(client, monkeypatch):
    vault = app_config.PRIMARY_VAULT_PATH
    custom = vault / "custom" / "MyToDo.md"
    custom.parent.mkdir(parents=True, exist_ok=True)
    custom.write_text("# ToDo\n\n## 急ぎの件\n\n- [ ] カスタム\n", encoding="utf-8")
    monkeypatch.setattr(app_config, "TODO_NOTE_PATH", "custom/MyToDo.md")

    response = client.get("/api/v1/todo")
    assert response.status_code == 200
    body = response.json()
    assert body["path"] == "custom/MyToDo.md"
    assert body["sections"][0]["items"][0]["text"] == "カスタム"
