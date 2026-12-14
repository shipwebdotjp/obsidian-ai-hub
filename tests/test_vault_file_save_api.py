"""Human Vault note editor save API (docs/notebook/plan.md Phase 3 item 1).

Drives the real FastAPI app against the per-test Vault workspace from
``tests/conftest.py``. Pins the contract the frontend editor builds against:
``GET /vault-file`` returns the raw-byte ``revision``, ``PUT /vault-file`` is
a human-only compare-and-swap that never creates files, a stale revision is a
409 with the current revision and no write, and newlines/BOM survive the
round trip byte-for-byte.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app


@pytest.fixture
def client(api_token):
    return TestClient(create_app(host="127.0.0.1", port=0, token=api_token))


@pytest.fixture
def auth_headers(api_token):
    return {"Authorization": f"Bearer {api_token}"}


def _vault_dir(vault_id: str = "blog") -> Path:
    return app_config.VAULT_REGISTRY.get(vault_id).path


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _create_note(client, headers, path: str, content: str, vault_id: str = "blog") -> dict:
    response = client.post(
        "/api/v1/vault-files",
        json={"vault_id": vault_id, "relative_path": path, "content": content},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _read_note(client, headers, path: str, vault_id: str = "blog") -> dict:
    response = client.get(
        "/api/v1/vault-file",
        params={"path": path, "vault": vault_id},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _save_note(
    client,
    headers,
    path: str,
    content: str,
    expected_revision: str,
    vault_id: str = "blog",
):
    return client.put(
        "/api/v1/vault-file",
        json={
            "vault_id": vault_id,
            "path": path,
            "content": content,
            "expected_revision": expected_revision,
        },
        headers=headers,
    )


def _no_tmp_leftovers(vault_id: str = "blog") -> None:
    assert list(_vault_dir(vault_id).rglob(".oaihub-tmp-*.part")) == []


def test_save_requires_bearer_token(client):
    response = client.put(
        "/api/v1/vault-file",
        json={"path": "note.md", "content": "x", "expected_revision": "deadbeef"},
    )
    assert response.status_code == 401


def test_create_then_update_round_trip(client, auth_headers):
    created = _create_note(client, auth_headers, "editor/note.md", "# v1\n")
    original = _read_note(client, auth_headers, "editor/note.md")

    assert original["content"] == "# v1\n"
    assert original["vault_id"] == "blog"
    assert original["relative_path"] == "editor/note.md"
    assert original["revision"] == _sha256("# v1\n".encode("utf-8"))
    assert created["revision"] == original["revision"]

    new_content = "# v2\n\nupdated body"
    response = _save_note(
        client, auth_headers, "editor/note.md", new_content, original["revision"]
    )

    assert response.status_code == 200, response.text
    body = response.json()
    new_bytes = new_content.encode("utf-8")
    assert body == {
        "vault_id": "blog",
        "relative_path": "editor/note.md",
        "bytes_written": len(new_bytes),
        "revision": _sha256(new_bytes),
    }
    assert (_vault_dir() / "editor/note.md").read_bytes() == new_bytes

    reread = _read_note(client, auth_headers, "editor/note.md")
    assert reread["content"] == new_content
    assert reread["revision"] == body["revision"]
    _no_tmp_leftovers()


def test_stale_revision_after_successful_save_returns_409_without_writing(
    client, auth_headers
):
    _create_note(client, auth_headers, "cas/note.md", "v1")
    first = _read_note(client, auth_headers, "cas/note.md")

    saved = _save_note(client, auth_headers, "cas/note.md", "v2", first["revision"])
    assert saved.status_code == 200, saved.text
    current_revision = saved.json()["revision"]

    stale = _save_note(client, auth_headers, "cas/note.md", "v3", first["revision"])

    assert stale.status_code == 409, stale.text
    body = stale.json()
    assert body["detail"]
    assert body["revision_current"] == current_revision
    assert (_vault_dir() / "cas/note.md").read_bytes() == b"v2"
    _no_tmp_leftovers()


def test_external_edit_then_save_returns_409(client, auth_headers):
    _create_note(client, auth_headers, "external/note.md", "from the editor")
    read = _read_note(client, auth_headers, "external/note.md")

    # Obsidian (or any other writer) changes the file outside the API.
    external_bytes = "edited in obsidian\r\nsecond line".encode("utf-8")
    (_vault_dir() / "external/note.md").write_bytes(external_bytes)

    response = _save_note(
        client, auth_headers, "external/note.md", "editor wins", read["revision"]
    )

    assert response.status_code == 409, response.text
    assert response.json()["revision_current"] == _sha256(external_bytes)
    assert (_vault_dir() / "external/note.md").read_bytes() == external_bytes
    _no_tmp_leftovers()


def test_missing_file_is_404_and_not_created(client, auth_headers):
    response = _save_note(
        client, auth_headers, "missing/note.md", "new body", _sha256(b"")
    )

    assert response.status_code == 404, response.text
    assert not (_vault_dir() / "missing").exists()


def test_non_markdown_path_is_400_and_not_written(client, auth_headers):
    response = _save_note(
        client, auth_headers, "note.txt", "body", _sha256(b"")
    )

    assert response.status_code == 400, response.text
    assert not (_vault_dir() / "note.txt").exists()


def test_directory_named_like_markdown_is_400(client, auth_headers):
    target = _vault_dir() / "folder.md"
    target.mkdir()

    response = _save_note(client, auth_headers, "folder.md", "body", _sha256(b""))

    assert response.status_code == 400, response.text
    assert target.is_dir()


def test_path_escape_is_400(client, auth_headers):
    response = _save_note(
        client, auth_headers, "../outside.md", "body", _sha256(b"")
    )

    assert response.status_code == 400, response.text


def test_crlf_and_bom_are_preserved_through_save(client, auth_headers):
    original_content = "\ufeff# 見出し\r\n本文\r\n"
    _create_note(client, auth_headers, "encoding/bom.md", original_content)
    original_raw = (_vault_dir() / "encoding/bom.md").read_bytes()
    assert original_raw == original_content.encode("utf-8")
    assert original_raw.startswith(b"\xef\xbb\xbf")

    read = _read_note(client, auth_headers, "encoding/bom.md")
    assert read["content"] == original_content
    assert read["revision"] == _sha256(original_raw)

    updated_content = "\ufeff# 変更\r\n新しい本文\r\n"
    response = _save_note(
        client, auth_headers, "encoding/bom.md", updated_content, read["revision"]
    )

    assert response.status_code == 200, response.text
    saved_raw = (_vault_dir() / "encoding/bom.md").read_bytes()
    assert saved_raw == updated_content.encode("utf-8")
    assert saved_raw.startswith(b"\xef\xbb\xbf")
    assert saved_raw.count(b"\r\n") == 2
    assert response.json()["bytes_written"] == len(updated_content.encode("utf-8"))

    reread = _read_note(client, auth_headers, "encoding/bom.md")
    assert reread["content"] == updated_content
    assert reread["revision"] == _sha256(saved_raw)
    _no_tmp_leftovers()


def test_duplicate_create_still_conflicts_without_overwriting(client, auth_headers):
    _create_note(client, auth_headers, "unique/note.md", "first")

    response = client.post(
        "/api/v1/vault-files",
        json={
            "vault_id": "blog",
            "relative_path": "unique/note.md",
            "content": "second",
        },
        headers=auth_headers,
    )

    assert response.status_code == 409, response.text
    assert (_vault_dir() / "unique/note.md").read_bytes() == b"first"


def test_actor_and_bounded_operation_cannot_be_supplied(client, auth_headers):
    _create_note(client, auth_headers, "boundary/note.md", "body")
    read = _read_note(client, auth_headers, "boundary/note.md")

    response = client.put(
        "/api/v1/vault-file",
        json={
            "vault_id": "blog",
            "path": "boundary/note.md",
            "content": "changed",
            "expected_revision": read["revision"],
            "actor": "agent",
        },
        headers=auth_headers,
    )

    assert response.status_code == 422, response.text
    assert (_vault_dir() / "boundary/note.md").read_bytes() == b"body"


def test_expected_revision_is_required(client, auth_headers):
    _create_note(client, auth_headers, "required/note.md", "body")

    response = client.put(
        "/api/v1/vault-file",
        json={"vault_id": "blog", "path": "required/note.md", "content": "changed"},
        headers=auth_headers,
    )

    assert response.status_code == 422, response.text
    assert (_vault_dir() / "required/note.md").read_bytes() == b"body"
