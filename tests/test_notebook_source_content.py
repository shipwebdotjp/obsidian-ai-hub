"""Notebook source content reader (inline source viewer).

Drives the real Web API against the isolated SQLite DB and content store.
The viewer reads the newest ready representation: indexed full-text
passages, an excerpt body, or no body for reference-only sources. Reading
stays allowed on archived Notebooks, but the membership must be active.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.notebooks import content_store
from obsidian_ai_hub.retrieval import service as retrieval_service
from obsidian_ai_hub.retrieval.service import reset_embedder_cache
from obsidian_ai_hub.web.app import create_app


@pytest.fixture
def client(api_token):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


@pytest.fixture
def no_embedder(monkeypatch):
    monkeypatch.setattr(
        retrieval_service, "get_embedder_for_model", lambda model: None
    )
    reset_embedder_cache()
    yield
    reset_embedder_cache()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_notebook(client, token) -> str:
    response = client.post(
        "/api/v1/notebooks", json={"name": "講演準備"}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]["notebook_id"]


def _content(client, token, notebook_id, notebook_source_id):
    return client.get(
        f"/api/v1/notebooks/{notebook_id}/sources/"
        f"{notebook_source_id}/content",
        headers=_auth(token),
    )


def test_excerpt_and_reference_sources_expose_their_readable_content(
    client, api_token
):
    notebook_id = _create_notebook(client, api_token)

    excerpt = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "vectorsearch",
                "canonical_key": "2026001",
                "normalized_url": "https://example.test/2026001",
                "title": "祈りを学ぶ",
                "excerpt": "祈りは神との親しい関係を保つ助けになります。",
            }
        },
        headers=_auth(api_token),
    )
    assert excerpt.status_code == 201, excerpt.text
    excerpt_link = excerpt.json()["notebook_source"]
    response = _content(
        client, api_token, notebook_id, excerpt_link["notebook_source_id"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["representation"]["kind"] == "excerpt"
    assert body["representation"]["status"] == "ready"
    assert body["body"] == "祈りは神との親しい関係を保つ助けになります。"
    assert body["passages"] == []

    manual = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "manual",
                "canonical_key": "https://example.test/ref-only",
                "normalized_url": "https://example.test/ref-only",
                "title": "参照のみ",
            }
        },
        headers=_auth(api_token),
    )
    assert manual.status_code == 201, manual.text
    manual_link = manual.json()["notebook_source"]
    manual_body = _content(
        client, api_token, notebook_id, manual_link["notebook_source_id"]
    ).json()
    assert manual_body["representation"]["kind"] == "reference"
    assert manual_body["body"] is None
    assert manual_body["passages"] == []


def test_pasted_full_text_returns_passages_that_can_be_pinned(
    client, api_token, no_embedder
):
    notebook_id = _create_notebook(client, api_token)
    pasted = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/pasted-text",
        json={"title": "貼り付け資料", "text": "第一段落の本文。\n\n第二段落の本文。"},
        headers=_auth(api_token),
    )
    assert pasted.status_code == 201, pasted.text
    payload = pasted.json()
    link = payload["notebook_source"]
    representation = payload["representation"]

    response = _content(
        client, api_token, notebook_id, link["notebook_source_id"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["representation"]["representation_id"] == representation[
        "representation_id"
    ]
    assert body["representation"]["kind"] == "full_text"
    assert body["body"] is None
    assert body["passages"]
    assert "第一段落の本文。" in body["passages"][0]["text"]
    passage_id = body["passages"][0]["passage_id"]
    assert body["passages"][0]["position_label"]

    pinned = client.post(
        f"/api/v1/notebooks/{notebook_id}/pins",
        json={"passage_id": passage_id},
        headers=_auth(api_token),
    )
    assert pinned.status_code == 201, pinned.text
    assert pinned.json()["pin"]["passage_id"] == passage_id


def test_archived_notebook_still_reads_sources_but_removed_membership_is_missing(
    client, api_token, no_embedder
):
    notebook_id = _create_notebook(client, api_token)
    pasted = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/pasted-text",
        json={"text": "保存済み本文。"},
        headers=_auth(api_token),
    )
    link = pasted.json()["notebook_source"]
    notebook_source_id = link["notebook_source_id"]

    archived = client.post(
        f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token)
    )
    assert archived.status_code == 200, archived.text

    readable = _content(client, api_token, notebook_id, notebook_source_id)
    assert readable.status_code == 200, readable.text
    assert readable.json()["passages"][0]["text"] == "保存済み本文。"

    removed = client.delete(
        f"/api/v1/notebooks/{notebook_id}/sources/{notebook_source_id}",
        headers=_auth(api_token),
    )
    assert removed.status_code == 200, removed.text
    missing = _content(client, api_token, notebook_id, notebook_source_id)
    assert missing.status_code == 404, missing.text


def test_source_content_requires_auth_and_a_known_membership(client, api_token):
    notebook_id = _create_notebook(client, api_token)
    unauthorized = client.get(
        f"/api/v1/notebooks/{notebook_id}/sources/nbs_missing/content"
    )
    assert unauthorized.status_code == 401
    missing = _content(client, api_token, notebook_id, "nbs_missing")
    assert missing.status_code == 404, missing.text


def test_unreadable_stored_content_is_a_path_free_404(client, api_token):
    notebook_id = _create_notebook(client, api_token)
    excerpt = "消える抜粋"
    registered = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "vectorsearch",
                "canonical_key": "2026002",
                "normalized_url": "https://example.test/2026002",
                "title": "抜粋資料",
                "excerpt": excerpt,
            }
        },
        headers=_auth(api_token),
    )
    assert registered.status_code == 201, registered.text
    link = registered.json()["notebook_source"]
    stored = content_store.content_root() / content_store.content_relative_path(
        hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
    )
    stored.unlink()

    response = _content(
        client, api_token, notebook_id, link["notebook_source_id"]
    )
    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail == "stored representation content is unreadable"
    assert str(content_store.content_root()) not in detail
