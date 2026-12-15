"""Notebook workspace Web API (docs/notebook/plan.md Phase 2 items 1, 3).

These tests drive the real FastAPI app against the per-test SQLite database
from ``tests/conftest.py`` and the test Vault workspace. They pin the API
contract the frontend builds against: opaque ids, archived-Notebook gating,
soft removal that re-adds with a new membership id, the unconfigured provider
search refusal, Vault note links that never touch the file, and chat sessions
bound to the Notebook.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store as agents_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web.services import notebooks as notebook_service

FIXTURES = Path(__file__).parent / "fixtures" / "vectorsearch"
SEARCH_JSON = FIXTURES / "search_results.json"
BASE_URL = "https://wol.jw.org/ja/wol/d/r7/lp-j"

CANDIDATE = {
    "provider_kind": "vectorsearch",
    "canonical_key": "2026001",
    "normalized_url": f"{BASE_URL}/2026001",
    "title": "祈りを学ぶ",
    "language": "ja",
    "excerpt": "祈りは神との親しい関係を保つ助けになります。",
    "position_label": "15",
}


@pytest.fixture
def client(api_token):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_vectorsearch():
    notebook_service.reset_vectorsearch_search()
    yield
    notebook_service.reset_vectorsearch_search()


def _auth(api_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_token}"}


def _create_notebook(client, token, name="講演準備", **extra) -> dict:
    response = client.post(
        "/api/v1/notebooks", json={"name": name, **extra}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]


def _register_source(client, token, notebook_id, **overrides) -> dict:
    candidate = {**CANDIDATE, **overrides}
    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={"candidate": candidate},
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_agent(client, token, name="Notebook Assistant") -> str:
    response = client.post(
        "/api/v1/agents",
        json={"name": name, "system_prompt": "You help with notebooks."},
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["agent"]["agent_id"]


def _write_vault_note(relative_path: str, content: str) -> Path:
    path = app_config.PRIMARY_VAULT_PATH / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Auth and Notebook CRUD
# ---------------------------------------------------------------------------


def test_notebook_routes_require_auth(client):
    assert client.get("/api/v1/notebooks").status_code == 401
    assert client.post("/api/v1/notebooks", json={"name": "x"}).status_code == 401


def test_notebook_crud_and_status_filter(client, api_token):
    notebook = _create_notebook(
        client,
        api_token,
        name="講演準備",
        description="祈りについて",
        default_vault_id="main",
        default_note_dir="talks/prayer",
    )
    notebook_id = notebook["notebook_id"]
    assert notebook["status"] == "active"
    assert notebook["default_note_dir"] == "talks/prayer"

    listing = client.get("/api/v1/notebooks", headers=_auth(api_token))
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert [item["notebook_id"] for item in body["items"]] == [notebook_id]

    detail = client.get(f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token))
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["notebook"]["name"] == "講演準備"
    assert detail_body["sources"] == []
    assert detail_body["notes"] == []
    assert detail_body["chats"] == []

    patched = client.patch(
        f"/api/v1/notebooks/{notebook_id}",
        json={"name": "講演準備 v2", "description": None},
        headers=_auth(api_token),
    )
    assert patched.status_code == 200
    patched_notebook = patched.json()["notebook"]
    assert patched_notebook["name"] == "講演準備 v2"
    assert patched_notebook["description"] is None
    assert patched_notebook["default_note_dir"] == "talks/prayer"

    missing = client.get("/api/v1/notebooks/nb_missing", headers=_auth(api_token))
    assert missing.status_code == 404


def test_notebook_create_rejects_unknown_vault_and_unsafe_dir(client, api_token):
    bad_vault = client.post(
        "/api/v1/notebooks",
        json={"name": "x", "default_vault_id": "no-such-vault"},
        headers=_auth(api_token),
    )
    assert bad_vault.status_code == 400

    bad_dir = client.post(
        "/api/v1/notebooks",
        json={"name": "x", "default_note_dir": "../outside"},
        headers=_auth(api_token),
    )
    assert bad_dir.status_code == 400

    unknown_field = client.post(
        "/api/v1/notebooks",
        json={"name": "x", "status": "archive"},
        headers=_auth(api_token),
    )
    assert unknown_field.status_code == 422


def test_archive_and_unarchive(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    archived = client.post(
        f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token)
    )
    assert archived.status_code == 200
    assert archived.json()["notebook"]["status"] == "archive"

    active = client.get("/api/v1/notebooks?status=active", headers=_auth(api_token))
    assert active.json()["total"] == 0
    archived_list = client.get(
        "/api/v1/notebooks?status=archive", headers=_auth(api_token)
    )
    assert archived_list.json()["total"] == 1

    restored = client.post(
        f"/api/v1/notebooks/{notebook_id}/unarchive", headers=_auth(api_token)
    )
    assert restored.status_code == 200
    assert restored.json()["notebook"]["status"] == "active"

    bad_status = client.get("/api/v1/notebooks?status=bogus", headers=_auth(api_token))
    assert bad_status.status_code == 400


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def test_register_source_and_change_policy(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    registered = _register_source(client, api_token, notebook_id)
    assert registered["source"]["canonical_key"] == "2026001"
    assert registered["source"]["provider_kind"] == "vectorsearch"
    assert registered["representation"] == {
        "representation_id": registered["representation"]["representation_id"],
        "kind": "excerpt",
        "status": "ready",
    }
    assert registered["notebook_source"]["context_policy"] == "retrievable"
    membership_id = registered["notebook_source"]["notebook_source_id"]

    detail = client.get(f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token))
    sources = detail.json()["sources"]
    assert len(sources) == 1
    assert sources[0]["notebook_source_id"] == membership_id
    assert sources[0]["source"]["source_id"] == registered["source"]["source_id"]
    assert sources[0]["representation"] == {
        "representation_id": registered["representation"]["representation_id"],
        "kind": "excerpt",
        "status": "ready",
    }

    policy = client.patch(
        f"/api/v1/notebooks/{notebook_id}/sources/{membership_id}",
        json={"context_policy": "retrievable"},
        headers=_auth(api_token),
    )
    assert policy.status_code == 200
    assert policy.json()["notebook_source"]["context_policy"] == "retrievable"

    # Phase 5 accepts ``pinned`` as a policy value, but the store refuses it
    # until the Notebook has a brief or a pinned passage (400, not 422).
    invalid_policy = client.patch(
        f"/api/v1/notebooks/{notebook_id}/sources/{membership_id}",
        json={"context_policy": "pinned"},
        headers=_auth(api_token),
    )
    assert invalid_policy.status_code == 400
    assert "pinned" in invalid_policy.text

    unknown_policy = client.patch(
        f"/api/v1/notebooks/{notebook_id}/sources/{membership_id}",
        json={"context_policy": "auto"},
        headers=_auth(api_token),
    )
    assert unknown_policy.status_code == 422


def test_register_source_validates_candidate(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    wrong_provider = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={"candidate": {**CANDIDATE, "provider_kind": "jw_vectorsearch"}},
        headers=_auth(api_token),
    )
    assert wrong_provider.status_code == 400

    unsafe_key = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={"candidate": {**CANDIDATE, "canonical_key": "../etc/passwd"}},
        headers=_auth(api_token),
    )
    assert unsafe_key.status_code == 400

    missing_url = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={"candidate": {**CANDIDATE, "normalized_url": None}},
        headers=_auth(api_token),
    )
    assert missing_url.status_code == 400


def test_soft_remove_then_readd_creates_new_membership(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    first = _register_source(client, api_token, notebook_id)
    first_membership = first["notebook_source"]["notebook_source_id"]

    removed = client.delete(
        f"/api/v1/notebooks/{notebook_id}/sources/{first_membership}",
        headers=_auth(api_token),
    )
    assert removed.status_code == 200
    assert removed.json()["notebook_source"]["removed_at"] is not None
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
        ).json()["items"]
        == []
    )

    second = _register_source(client, api_token, notebook_id)
    assert second["notebook_source"]["notebook_source_id"] != first_membership
    # The Source itself is shared: removal never deletes the library row.
    assert second["source"]["source_id"] == first["source"]["source_id"]

    items = client.get(
        f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
    ).json()["items"]
    assert [item["notebook_source_id"] for item in items] == [
        second["notebook_source"]["notebook_source_id"]
    ]

    unknown_membership = client.delete(
        f"/api/v1/notebooks/{notebook_id}/sources/nbs_missing",
        headers=_auth(api_token),
    )
    assert unknown_membership.status_code == 404


def test_archive_blocks_writes_but_keeps_reads(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    registered = _register_source(client, api_token, notebook_id)
    membership_id = registered["notebook_source"]["notebook_source_id"]
    note = _write_vault_note("notebook-test/archived.md", "# note\n")

    client.post(f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token))

    assert (
        client.post(
            f"/api/v1/notebooks/{notebook_id}/sources/register",
            json={"candidate": CANDIDATE},
            headers=_auth(api_token),
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/notebooks/{notebook_id}/sources/{membership_id}",
            json={"context_policy": "retrievable"},
            headers=_auth(api_token),
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/notebooks/{notebook_id}/notes",
            json={"vault_id": "main", "relative_path": note.name},
            headers=_auth(api_token),
        ).status_code
        == 409
    )
    agent_id = _create_agent(client, api_token)
    assert (
        client.post(
            f"/api/v1/notebooks/{notebook_id}/chats",
            json={"agent_id": agent_id},
            headers=_auth(api_token),
        ).status_code
        == 409
    )
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/provider-search?q=祈り",
            headers=_auth(api_token),
        ).status_code
        == 409
    )

    # Reads stay available while archived.
    detail = client.get(f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token))
    assert detail.status_code == 200
    assert len(detail.json()["sources"]) == 1
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/chats", headers=_auth(api_token)
        ).status_code
        == 200
    )


# ---------------------------------------------------------------------------
# Provider search
# ---------------------------------------------------------------------------


def test_provider_search_is_unconfigured_by_default(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    response = client.get(
        f"/api/v1/notebooks/{notebook_id}/provider-search?q=祈り",
        headers=_auth(api_token),
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "vectorsearch not configured"


def test_provider_search_parses_injected_payload(client, api_token):
    payload = json.loads(SEARCH_JSON.read_text(encoding="utf-8"))
    notebook_service.configure_vectorsearch_search(
        BASE_URL, lambda query, limit: payload
    )
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    response = client.get(
        f"/api/v1/notebooks/{notebook_id}/provider-search?q=祈り&k=10",
        headers=_auth(api_token),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "vectorsearch"
    # The fixture's third result has no docid and is not registrable.
    assert [item["canonical_key"] for item in body["items"]] == [
        "2026001",
        "2026001",
    ]
    first = body["items"][0]
    assert first["normalized_url"] == f"{BASE_URL}/2026001"
    assert first["excerpt"]
    assert first["position_label"] == "15"


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


def test_note_link_and_unlink_leave_vault_file_untouched(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    relative_path = "notebook-test/outline.md"
    content = "# 筋書き\n\n- 導入\n- 本文\n"
    path = _write_vault_note(relative_path, content)

    added = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={"vault_id": "main", "relative_path": relative_path},
        headers=_auth(api_token),
    )
    assert added.status_code == 201, added.text
    note = added.json()["note"]
    assert note["vault_id"] == "main"
    assert note["relative_path"] == relative_path
    assert path.read_text(encoding="utf-8") == content

    detail = client.get(f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token))
    assert [item["notebook_note_id"] for item in detail.json()["notes"]] == [
        note["notebook_note_id"]
    ]

    removed = client.delete(
        f"/api/v1/notebooks/{notebook_id}/notes/{note['notebook_note_id']}",
        headers=_auth(api_token),
    )
    assert removed.status_code == 200
    assert path.exists()
    assert path.read_text(encoding="utf-8") == content
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/notes", headers=_auth(api_token)
        ).json()["items"]
        == []
    )


def test_note_link_rejects_non_markdown_and_missing_file(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    _write_vault_note("notebook-test/plain.txt", "not markdown")

    non_markdown = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={"vault_id": "main", "relative_path": "notebook-test/plain.txt"},
        headers=_auth(api_token),
    )
    assert non_markdown.status_code == 400

    missing = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={"vault_id": "main", "relative_path": "notebook-test/missing.md"},
        headers=_auth(api_token),
    )
    assert missing.status_code == 404

    traversal = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={"vault_id": "main", "relative_path": "../outside.md"},
        headers=_auth(api_token),
    )
    assert traversal.status_code == 400


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


def test_chat_creation_binds_session_to_notebook(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    agent_id = _create_agent(client, api_token)

    created = client.post(
        f"/api/v1/notebooks/{notebook_id}/chats",
        json={"agent_id": agent_id, "title": "祈りの構成"},
        headers=_auth(api_token),
    )
    assert created.status_code == 201, created.text
    session = created.json()["session"]
    assert session["agent_id"] == agent_id
    assert session["title"] == "祈りの構成"

    # The binding is persisted with source='notebook' and the trusted id.
    stored = agents_store.get_session(session["session_id"])
    assert stored["source"] == "notebook"
    connection = get_db_connection()
    try:
        row = connection.execute(
            "SELECT notebook_id FROM agent_sessions WHERE session_id = ?",
            (session["session_id"],),
        ).fetchone()
    finally:
        connection.close()
    assert row["notebook_id"] == notebook_id

    listed = client.get(
        f"/api/v1/notebooks/{notebook_id}/chats", headers=_auth(api_token)
    ).json()["items"]
    assert [item["session_id"] for item in listed] == [session["session_id"]]

    # A regular chat session never appears in the Notebook chat list.
    agents_store.create_session(agent_id, title="regular", source="chat")
    listed_again = client.get(
        f"/api/v1/notebooks/{notebook_id}/chats", headers=_auth(api_token)
    ).json()["items"]
    assert len(listed_again) == 1

    other_notebook = _create_notebook(client, api_token, name="別Notebook")
    other_chats = client.get(
        f"/api/v1/notebooks/{other_notebook['notebook_id']}/chats",
        headers=_auth(api_token),
    ).json()["items"]
    assert other_chats == []


def test_chat_creation_rejects_unknown_agent(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/chats",
        json={"agent_id": "agent_missing"},
        headers=_auth(api_token),
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Vault file creation seam
# ---------------------------------------------------------------------------


def test_create_vault_file_is_human_create_only(client, api_token):
    relative_path = "notebook-test/new-empty.md"
    created = client.post(
        "/api/v1/vault-files",
        json={"vault_id": "main", "relative_path": relative_path, "content": ""},
        headers=_auth(api_token),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["relative_path"] == relative_path
    assert body["bytes_written"] == 0
    assert body["revision"]
    assert (app_config.PRIMARY_VAULT_PATH / relative_path).exists()

    conflict = client.post(
        "/api/v1/vault-files",
        json={
            "vault_id": "main",
            "relative_path": relative_path,
            "content": "replacement",
        },
        headers=_auth(api_token),
    )
    assert conflict.status_code == 409
    assert (app_config.PRIMARY_VAULT_PATH / relative_path).read_text() == ""

    non_markdown = client.post(
        "/api/v1/vault-files",
        json={"vault_id": "main", "relative_path": "x.txt", "content": ""},
        headers=_auth(api_token),
    )
    assert non_markdown.status_code == 400


# ---------------------------------------------------------------------------
# Contract clarifications from the Phase 2b UI
# ---------------------------------------------------------------------------


def test_register_manual_source_derives_identity_from_input(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]

    url_only = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "manual",
                "normalized_url": "https://example.test/ref/1",
                "title": "手入力資料",
            }
        },
        headers=_auth(api_token),
    )
    assert url_only.status_code == 201, url_only.text
    body = url_only.json()
    assert body["source"]["provider_kind"] == "manual"
    assert body["source"]["canonical_key"] == "https://example.test/ref/1"
    # No excerpt means a reference snapshot, not an excerpt.
    assert body["representation"] == {
        "representation_id": body["representation"]["representation_id"],
        "kind": "reference",
        "status": "ready",
    }

    text_only = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "manual",
                "title": "手元の参照",
                "excerpt": "参照したい一節",
                "context_policy": "retrievable",
            },
            "context_policy": "retrievable",
        },
        headers=_auth(api_token),
    )
    assert text_only.status_code == 201, text_only.text
    second = text_only.json()
    assert second["source"]["canonical_key"] == "手元の参照"
    assert second["representation"] == {
        "representation_id": second["representation"]["representation_id"],
        "kind": "excerpt",
        "status": "ready",
    }
    assert second["notebook_source"]["context_policy"] == "retrievable"

    no_identity = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={"candidate": {"provider_kind": "manual"}},
        headers=_auth(api_token),
    )
    assert no_identity.status_code == 400


def test_note_accepts_display_name_and_manual_policy(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    relative_path = "notebook-test/with-meta.md"
    _write_vault_note(relative_path, "# meta\n")

    added = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={
            "vault_id": "main",
            "relative_path": relative_path,
            "display_name": "筋書き",
            "context_policy": "manual",
            "ui_only_field": "ignored",
        },
        headers=_auth(api_token),
    )
    assert added.status_code == 201, added.text
    note = added.json()["note"]
    assert note["display_name"] == "筋書き"
    assert note["context_policy"] == "manual"

    rejected = client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={
            "vault_id": "main",
            "relative_path": relative_path,
            "context_policy": "retrievable",
        },
        headers=_auth(api_token),
    )
    assert rejected.status_code == 400


def test_notebook_list_includes_member_counts(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    empty_id = _create_notebook(client, api_token, name="空のNotebook")["notebook_id"]
    _register_source(client, api_token, notebook_id)
    _write_vault_note("notebook-test/counted.md", "# counted\n")
    client.post(
        f"/api/v1/notebooks/{notebook_id}/notes",
        json={"vault_id": "main", "relative_path": "notebook-test/counted.md"},
        headers=_auth(api_token),
    )
    agent_id = _create_agent(client, api_token)
    client.post(
        f"/api/v1/notebooks/{notebook_id}/chats",
        json={"agent_id": agent_id},
        headers=_auth(api_token),
    )

    items = client.get("/api/v1/notebooks", headers=_auth(api_token)).json()["items"]
    by_id = {item["notebook_id"]: item for item in items}
    counted = by_id[notebook_id]
    assert counted["source_count"] == 1
    assert counted["note_count"] == 1
    assert counted["chat_count"] == 1
    empty = by_id[empty_id]
    assert (empty["source_count"], empty["note_count"], empty["chat_count"]) == (0, 0, 0)


def test_bind_refuses_sessions_that_are_not_notebook_sessions(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    agent_id = _create_agent(client, api_token)
    chat_session = agents_store.create_session(
        agent_id, title="regular", source="chat"
    )

    with pytest.raises(ValueError):
        notebook_store.bind_session_to_notebook(
            chat_session["session_id"], notebook_id
        )


def test_failed_bind_removes_the_unbound_session(client, api_token, monkeypatch):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    agent_id = _create_agent(client, api_token)

    def _boom(*args, **kwargs):
        raise RuntimeError("bind failed")

    monkeypatch.setattr(notebook_store, "bind_session_to_notebook", _boom)
    with pytest.raises(RuntimeError):
        notebook_service.create_chat(notebook_id, agent_id)

    connection = get_db_connection()
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM agent_sessions WHERE agent_id = ?", (agent_id,)
        ).fetchone()
    finally:
        connection.close()
    assert row[0] == 0
