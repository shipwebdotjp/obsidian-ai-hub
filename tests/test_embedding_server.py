"""Contract tests for the local embedding service app (fake model, no torch)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.embedding import server
from obsidian_ai_hub.utils import config


class FakeModel:
    def __init__(self, dimension: int = 3):
        self.dimension = dimension
        self.calls: list[list[str]] = []

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[1.0, 0.0, 0.0] for _ in texts]


@pytest.fixture
def fake_client():
    model = FakeModel()
    with TestClient(server.create_app(model)) as client:
        yield client, model


def test_embed_returns_one_vector_per_input(fake_client):
    client, model = fake_client
    response = client.post(
        "/embed", json={"model": config.EMBEDDING_MODEL, "input": ["a", "b"]}
    )

    assert response.status_code == 200
    assert response.json() == {"embeddings": [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]}
    assert model.calls == [["a", "b"]]


def test_embed_accepts_a_single_string(fake_client):
    client, model = fake_client
    response = client.post(
        "/embed", json={"model": config.EMBEDDING_MODEL, "input": "hello"}
    )

    assert response.status_code == 200
    assert model.calls == [["hello"]]


def test_embed_rejects_unknown_model(fake_client):
    client, model = fake_client
    response = client.post("/embed", json={"model": "other-model", "input": ["a"]})

    assert response.status_code == 400
    assert model.calls == []


def test_health_reports_model(fake_client):
    client, _ = fake_client
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["model"] == config.EMBEDDING_MODEL


def test_bind_address_follows_configured_base_url(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "http://127.0.0.1:9876")
    assert server.bind_address() == ("127.0.0.1", 9876)


def test_bind_address_refuses_non_loopback(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "https://embeddings.example.com")
    with pytest.raises(RuntimeError, match="loopback"):
        server.bind_address()
