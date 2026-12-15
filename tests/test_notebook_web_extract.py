"""Notebook ``web_extract`` Source registration, fetch worker, and indexing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import notebook_context
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import (
    fetch,
    fetch_worker,
    notebook_index,
    passages,
    representations,
)
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.notebooks import web_extract_source
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.retrieval import service as retrieval_service
from obsidian_ai_hub.retrieval.service import reset_embedder_cache
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web_extract import (
    WebExtractError,
    WebExtractFailure,
    WebExtractPage,
    WebExtractResult,
)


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


@pytest.fixture(autouse=True)
def _reset_loaders():
    fetch_worker.reset_fetch_loaders()
    yield
    fetch_worker.reset_fetch_loaders()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_notebook(client, token, name="講演準備") -> str:
    response = client.post(
        "/api/v1/notebooks", json={"name": name}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]["notebook_id"]


def _register(client, token, notebook_id, url, **extra):
    return client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/web-extract",
        json={"url": url, **extra},
        headers=_auth(token),
    )


def _web_source(url: str) -> SourceCandidate:
    return SourceCandidate(
        provider_kind="web_extract",
        canonical_key=url,
        normalized_url=url,
        title="",
    )


def test_web_extract_adapter_returns_matching_page_and_maps_errors(monkeypatch):
    url = "https://example.com/article"
    monkeypatch.setattr(
        web_extract_source,
        "extract_web_pages",
        lambda urls, **kwargs: WebExtractResult(
            results=(
                WebExtractPage(url=url, raw_content="alpha-key extracted text"),
            ),
            failed_results=(),
        ),
    )
    assert (
        web_extract_source.fetch_web_extract_text(_web_source(url))
        == b"alpha-key extracted text"
    )

    monkeypatch.setattr(
        web_extract_source,
        "extract_web_pages",
        lambda urls, **kwargs: WebExtractResult(
            results=(
                WebExtractPage(
                    url="https://example.com/other", raw_content="wrong page"
                ),
            ),
            failed_results=(),
        ),
    )
    with pytest.raises(fetch.FetchValidationError) as excinfo:
        web_extract_source.fetch_web_extract_text(_web_source(url))
    assert excinfo.value.code == "url_mismatch"

    monkeypatch.setattr(
        web_extract_source,
        "extract_web_pages",
        lambda urls, **kwargs: WebExtractResult(
            results=(),
            failed_results=(
                WebExtractFailure(url=url, error="blocked by site"),
            ),
        ),
    )
    with pytest.raises(fetch.FetchValidationError) as excinfo:
        web_extract_source.fetch_web_extract_text(_web_source(url))
    assert excinfo.value.code == "web_extract_failed"
    assert "blocked by site" in excinfo.value.message

    def failing(urls, **kwargs):
        raise WebExtractError("provider_not_configured", "TAVILY_API_KEY is not set")

    monkeypatch.setattr(web_extract_source, "extract_web_pages", failing)
    with pytest.raises(fetch.FetchValidationError) as excinfo:
        web_extract_source.fetch_web_extract_text(_web_source(url))
    assert excinfo.value.code == "provider_not_configured"


def test_register_web_source_auto_enqueues_and_worker_indexes(
    client, api_token, monkeypatch, no_embedder
):
    monkeypatch.setattr(config, "TAVILY_API_KEY", "test-key")
    notebook_id = _create_notebook(client, api_token)

    response = _register(
        client,
        api_token,
        notebook_id,
        "HTTPS://Example.COM:443/article#section",
        title="Web記事",
        context_policy="retrievable",
    )
    assert response.status_code == 202, response.text
    body = response.json()
    source = body["source"]
    membership = body["notebook_source"]
    job = body["fetch_job"]
    assert source["provider_kind"] == "web_extract"
    assert source["canonical_key"] == "https://example.com/article"
    assert source["canonical_key"] == source["normalized_url"]
    assert source["title"] == "Web記事"
    assert body["representation"]["kind"] == "full_text"
    assert body["representation"]["status"] == "pending"
    assert membership["context_policy"] == "retrievable"
    assert job["job_id"].startswith("ftch_")
    assert job["state"] == "pending"
    pending_rep_id = body["representation"]["representation_id"]

    queued = fetch.list_queued_fetch_jobs()
    assert [item["job_id"] for item in queued] == [job["job_id"]]
    assert queued[0]["provider_kind"] == "web_extract"

    seen = {}

    def loader(candidate):
        seen["candidate"] = candidate
        return b"alpha-key Tavily extracted body"

    fetch_worker.configure_fetch_loader("web_extract", loader)
    assert fetch_worker.process_queued_fetch_jobs() == 1

    candidate = seen["candidate"]
    assert candidate.provider_kind == "web_extract"
    assert candidate.canonical_key == "https://example.com/article"
    assert candidate.normalized_url == candidate.canonical_key

    done = fetch.get_fetch_job(job["job_id"])
    assert done["status"] == "done"
    assert done["error"] is None
    conn = get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["state"] == "ready"
    assert progress["ready_representation_id"] == pending_rep_id
    assert passages.count_passages(pending_rep_id) >= 1

    search = notebook_index.search_notebook_passages(notebook_id, "alpha-key")
    assert any("Tavily extracted body" in item["text"] for item in search["items"])

    block = notebook_context.build_source_block(
        [
            {
                "kind": "notebook_source",
                "notebook_source_id": membership["notebook_source_id"],
                "representation_id": pending_rep_id,
            }
        ],
        notebook_id=notebook_id,
    )
    assert "alpha-key Tavily extracted body" in block

    detail = client.get(
        f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token)
    ).json()
    item = detail["sources"][0]
    assert item["representation"]["status"] == "ready"
    assert item["capabilities"] == {"search": False, "fetch": True, "ingest": False}

    # Re-adding a URL whose Source already has a ready full text reuses it and
    # does not queue another external request.
    again = _register(
        client,
        api_token,
        notebook_id,
        "https://example.com/article",
    )
    assert again.status_code == 202, again.text
    again_body = again.json()
    assert again_body["source"]["source_id"] == source["source_id"]
    assert again_body["notebook_source"]["notebook_source_id"] == (
        membership["notebook_source_id"]
    )
    assert again_body["fetch_job"] is None
    assert again_body["representation"]["status"] == "ready"
    assert fetch.list_queued_fetch_jobs() == []


def test_web_fetch_failure_keeps_source_and_allows_retry(
    client, api_token, monkeypatch, no_embedder
):
    monkeypatch.setattr(config, "TAVILY_API_KEY", "test-key")
    notebook_id = _create_notebook(client, api_token)
    body = _register(
        client,
        api_token,
        notebook_id,
        "https://example.com/fail",
        context_policy="retrievable",
    ).json()
    source_id = body["source"]["source_id"]
    first_job_id = body["fetch_job"]["job_id"]

    def failing_loader(candidate):
        raise fetch.FetchValidationError(
            "web_extract_failed", "site blocked extraction"
        )

    fetch_worker.configure_fetch_loader("web_extract", failing_loader)
    assert fetch_worker.process_queued_fetch_jobs() == 1
    failed_job = fetch.get_fetch_job(first_job_id)
    assert failed_job["status"] == "failed"
    assert "web_extract_failed" in failed_job["error"]

    detail = client.get(
        f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token)
    ).json()
    assert len(detail["sources"]) == 1
    assert detail["sources"][0]["representation"]["status"] == "failed"

    def ok_loader(candidate):
        return b"alpha-key retry body"

    fetch_worker.configure_fetch_loader("web_extract", ok_loader)
    retry = fetch.enqueue_fetch(source_id, actor="human")
    assert retry["job_id"] != first_job_id
    assert fetch_worker.process_queued_fetch_jobs() == 1
    retry_job = fetch.get_fetch_job(retry["job_id"])
    assert retry_job["status"] == "done"

    conn = get_db_connection()
    try:
        progress = representations.build_progress(conn, source_id)
    finally:
        conn.close()
    assert progress["state"] == "ready"
    statuses = [r["fetch_status"] for r in progress["representations"]]
    assert "failed" in statuses
    assert progress["ready_representation_id"] == progress["latest_representation"][
        "representation_id"
    ]
    search = notebook_index.search_notebook_passages(notebook_id, "alpha-key")
    assert any("retry body" in item["text"] for item in search["items"])


def test_web_extract_registration_gates_and_configuration(
    client, api_token, monkeypatch
):
    notebook_id = _create_notebook(client, api_token)
    monkeypatch.setattr(config, "TAVILY_API_KEY", None)
    not_configured = _register(client, api_token, notebook_id, "https://example.com/")
    assert not_configured.status_code == 503
    assert list(notebook_store.list_notebook_sources(notebook_id)) == []

    monkeypatch.setattr(config, "TAVILY_API_KEY", "test-key")
    for url in (
        "ftp://example.com/a",
        "http://localhost:8000/",
        "http://127.0.0.1/",
        "https://user:pass@example.com/",
    ):
        response = _register(client, api_token, notebook_id, url)
        assert response.status_code == 400, (url, response.text)
    assert list(notebook_store.list_notebook_sources(notebook_id)) == []

    bad_policy = _register(
        client,
        api_token,
        notebook_id,
        "https://example.com/ok",
        context_policy="pinned",
    )
    assert bad_policy.status_code == 422
    assert _register(client, api_token, "nb_missing", "https://example.com/").status_code == 404

    client.post(f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token))
    assert _register(client, api_token, notebook_id, "https://example.com/").status_code == 409


def test_worker_fails_job_when_provider_loader_is_missing(client, api_token):
    source = notebook_store.add_source(
        "vectorsearch",
        "2026001",
        normalized_url="https://wol.jw.org/ja/wol/d/r7/lp-j/2026001",
        title="doc",
    )
    job = fetch.enqueue_fetch(source["source_id"])
    assert fetch_worker.process_queued_fetch_jobs() == 1
    failed = fetch.get_fetch_job(job["job_id"])
    assert failed["status"] == "failed"
    assert "provider_fetch_unavailable" in failed["error"]
