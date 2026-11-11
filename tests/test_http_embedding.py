"""Contract tests for the embedding HTTP client (fake transport, no network)."""

from __future__ import annotations

import json

import httpx
import pytest

from obsidian_ai_hub.utils.http_embedding import (
    EmbeddingError,
    HttpEmbedder,
    validated_base_url,
)


def _embedder(handler, **overrides) -> HttpEmbedder:
    kwargs = {
        "base_url": "http://127.0.0.1:8770",
        "model_name": "cl-nagoya/ruri-v3-310m",
        "embedding_dim": 3,
        "transport": httpx.MockTransport(handler),
    }
    kwargs.update(overrides)
    return HttpEmbedder(**kwargs)


def _payload(texts: list[str]) -> dict:
    return {
        "embeddings": [[float(i + 1), 0.0, 0.0] for i, _ in enumerate(texts)],
    }


def test_embed_documents_sends_model_input_and_prefixes_in_batches():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/embed"
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(200, json=_payload(body["input"]))

    embedder = _embedder(handler, batch_size=2, document_prefix="文章: ")
    vectors = embedder.embed_documents(["a", "b", "c"])

    assert [body["model"] for body in calls] == ["cl-nagoya/ruri-v3-310m"] * 2
    assert calls[0]["input"] == ["文章: a", "文章: b"]
    assert calls[1]["input"] == ["文章: c"]
    assert len(vectors) == 3


def test_embed_query_applies_query_prefix_and_returns_one_vector():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["input"] == ["クエリ: hello"]
        return httpx.Response(200, json=_payload(body["input"]))

    embedder = _embedder(handler, query_prefix="クエリ: ")
    vector = embedder.embed_query("hello")

    assert len(vector) == 3
    assert pytest.approx(sum(value * value for value in vector)) == 1.0


def test_vectors_are_l2_normalized():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0, 0.0]]})

    vector = _embedder(handler).embed_query("x")

    assert vector == pytest.approx([0.6, 0.8, 0.0])


def test_dimension_mismatch_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0]]})

    with pytest.raises(EmbeddingError, match="dimension mismatch"):
        _embedder(handler).embed_query("x")


def test_provider_error_status_is_reported_without_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="secret text fragment")

    with pytest.raises(EmbeddingError, match="returned 500") as excinfo:
        _embedder(handler).embed_query("x")

    assert "secret text fragment" not in str(excinfo.value)


def test_invalid_payload_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": "nope"})

    with pytest.raises(EmbeddingError, match="unexpected payload"):
        _embedder(handler).embed_query("x")


def test_connection_failure_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(EmbeddingError, match="unavailable"):
        _embedder(handler).embed_query("x")


def test_plain_http_is_only_allowed_for_loopback():
    assert validated_base_url("http://127.0.0.1:8770") == "http://127.0.0.1:8770"
    assert validated_base_url("http://localhost:8769") == "http://localhost:8769"
    with pytest.raises(EmbeddingError, match="HTTPS"):
        validated_base_url("http://embeddings.example.com")
    with pytest.raises(EmbeddingError, match="credentials"):
        validated_base_url("https://user:pass@embeddings.example.com")


def test_empty_input_skips_the_provider():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    assert _embedder(handler).embed_documents([]) == []
