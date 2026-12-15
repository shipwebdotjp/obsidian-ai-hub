"""User-pasted text Source ingest and provider capability contracts.

These tests exercise the real Web API against the isolated SQLite DB and
content store. No external network or embedding provider is used; passage
indexing takes the documented FTS5 fallback path.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import notebook_context
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import (
    content_store,
    fetch,
    ingest,
    notebook_index,
    passages,
)
from obsidian_ai_hub.notebooks.providers import registry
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


def _create_notebook(client, token, name="講演準備") -> str:
    response = client.post(
        "/api/v1/notebooks", json={"name": name}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]["notebook_id"]


def _paste(client, token, notebook_id, text, **overrides):
    payload = {"text": text, **overrides}
    return client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/pasted-text",
        json=payload,
        headers=_auth(token),
    )


def _stored_files():
    root = content_store.content_root()
    if not root.exists():
        return []
    return [path for path in root.rglob("*") if path.is_file()]


def test_provider_capabilities_split_search_fetch_and_ingest():
    vector = registry.capabilities_for("vectorsearch")
    manual = registry.capabilities_for("manual")
    pasted = registry.capabilities_for("pasted_text")

    assert vector is not None
    assert vector.supports_search is True
    assert vector.supports_fetch is True
    assert vector.supports_registration is True
    assert vector.supports_ingest is False

    assert manual is not None
    assert manual.supports_registration is True
    assert manual.supports_search is False
    assert manual.supports_fetch is False
    assert manual.supports_ingest is False

    assert pasted is not None
    assert pasted.supports_ingest is True
    assert pasted.supports_registration is False
    assert pasted.supports_fetch is False

    assert registry.registrable_provider_kinds() == {"manual", "vectorsearch"}
    assert registry.ingestible_provider_kinds() == {"pasted_text", "uploaded_file"}
    assert fetch.provider_supports_fetch("pasted_text") is False
    assert fetch.provider_supports_fetch("uploaded_file") is False
    assert fetch.provider_supports_fetch("manual") is False
    assert fetch.provider_supports_fetch("vectorsearch") is True


def test_paste_creates_ready_full_text_source_and_indexes(client, api_token, no_embedder):
    notebook_id = _create_notebook(client, api_token)
    text = "alpha-key 第一段落の本文。\n\n第二段落の本文。"

    response = _paste(
        client,
        api_token,
        notebook_id,
        text,
        title="貼り付け資料",
        context_policy="retrievable",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    source = body["source"]
    representation = body["representation"]
    membership = body["notebook_source"]

    assert source["provider_kind"] == "pasted_text"
    assert source["canonical_key"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert source["normalized_url"] is None
    assert source["title"] == "貼り付け資料"
    assert representation["kind"] == "full_text"
    assert representation["status"] == "ready"
    assert representation["representation_id"].startswith("rep_")
    assert membership["context_policy"] == "retrievable"

    stored = content_store.content_root() / content_store.content_relative_path(
        source["canonical_key"]
    )
    assert stored.read_bytes() == text.encode("utf-8")

    rep_id = representation["representation_id"]
    assert passages.count_passages(rep_id) >= 1

    detail = client.get(
        f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token)
    ).json()
    assert len(detail["sources"]) == 1
    item = detail["sources"][0]
    assert item["representation"]["representation_id"] == rep_id
    assert item["capabilities"] == {"search": False, "fetch": False, "ingest": True}

    found = notebook_index.search_notebook_passages(notebook_id, "alpha-key")
    assert found["items"]
    assert any("alpha-key" in entry["text"] for entry in found["items"])
    assert found["sources"][0]["title"] == "貼り付け資料"

    # The pasted text can be explicitly referenced with or without the
    # representation id (the fallback prefers ready full text).
    for ref in (
        {
            "kind": "notebook_source",
            "notebook_source_id": membership["notebook_source_id"],
            "representation_id": rep_id,
        },
        {
            "kind": "notebook_source",
            "notebook_source_id": membership["notebook_source_id"],
        },
    ):
        block = notebook_context.build_source_block(
            [ref], notebook_id=notebook_id
        )
        assert "alpha-key 第一段落の本文。" in block

    with pytest.raises(fetch.FetchValidationError) as excinfo:
        fetch.enqueue_fetch(source["source_id"])
    assert excinfo.value.code == "provider_unsupported"


def test_paste_is_idempotent_per_content_and_shared_across_notebooks(
    client, api_token, no_embedder
):
    first_notebook = _create_notebook(client, api_token, name="A")
    second_notebook = _create_notebook(client, api_token, name="B")
    text = "same pasted snapshot text"

    first = _paste(client, api_token, first_notebook, text, title="資料").json()
    again = _paste(client, api_token, first_notebook, text, title="別題名").json()
    other = _paste(client, api_token, second_notebook, text).json()

    assert again["source"]["source_id"] == first["source"]["source_id"]
    assert (
        again["representation"]["representation_id"]
        == first["representation"]["representation_id"]
    )
    assert (
        again["notebook_source"]["notebook_source_id"]
        == first["notebook_source"]["notebook_source_id"]
    )
    assert other["source"]["source_id"] == first["source"]["source_id"]
    assert (
        other["representation"]["representation_id"]
        == first["representation"]["representation_id"]
    )
    assert (
        other["notebook_source"]["notebook_source_id"]
        != first["notebook_source"]["notebook_source_id"]
    )

    conn = get_db_connection()
    try:
        source_count = conn.execute(
            "SELECT COUNT(*) FROM sources WHERE provider_kind = 'pasted_text'"
        ).fetchone()[0]
        representations = conn.execute(
            "SELECT COUNT(*) FROM source_representations WHERE source_id = ?",
            (first["source"]["source_id"],),
        ).fetchone()[0]
        passage_ids = {
            row[0]
            for row in conn.execute(
                "SELECT passage_id FROM source_passages WHERE representation_id = ?",
                (first["representation"]["representation_id"],),
            ).fetchall()
        }
    finally:
        conn.close()
    assert source_count == 1
    assert representations == 1
    assert len(passage_ids) >= 1

    different = _paste(client, api_token, first_notebook, "different text").json()
    assert different["source"]["source_id"] != first["source"]["source_id"]
    assert len(_stored_files()) >= 2


def test_paste_rejects_invalid_input_and_archived_notebook(
    client, api_token, monkeypatch
):
    notebook_id = _create_notebook(client, api_token)

    assert _paste(client, api_token, notebook_id, "   ").status_code == 400
    assert _paste(client, api_token, notebook_id, "bad\x00control").status_code == 400
    assert (
        _paste(
            client,
            api_token,
            notebook_id,
            "text",
            context_policy="pinned",
        ).status_code
        == 422
    )

    monkeypatch.setattr(ingest, "MAX_PASTED_TEXT_BYTES", 4)
    assert _paste(client, api_token, notebook_id, "12345").status_code == 400
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
        ).json()["items"]
        == []
    )

    paste_candidate = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "pasted_text",
                "canonical_key": "abc",
                "title": "x",
            }
        },
        headers=_auth(api_token),
    )
    assert paste_candidate.status_code == 400

    assert _paste(client, api_token, "nb_missing", "text").status_code == 404

    monkeypatch.setattr(ingest, "MAX_PASTED_TEXT_BYTES", 1024 * 1024)
    client.post(
        f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token)
    )
    assert _paste(client, api_token, notebook_id, "text").status_code == 409


def test_paste_default_title_comes_from_first_non_empty_line(client, api_token):
    notebook_id = _create_notebook(client, api_token)
    response = _paste(client, api_token, notebook_id, "\n  最初の行  \n本文")
    assert response.status_code == 201, response.text
    assert response.json()["source"]["title"] == "最初の行"
