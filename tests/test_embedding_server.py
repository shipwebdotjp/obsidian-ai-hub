"""Contract tests for the local embedding service (fake model, no torch)."""

from __future__ import annotations

import time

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
    assert response.json()["loaded"] is True


def test_bind_address_follows_configured_base_url(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "http://127.0.0.1:9876")
    assert server.bind_address() == ("127.0.0.1", 9876)


def test_bind_address_refuses_non_loopback(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "https://embeddings.example.com")
    with pytest.raises(RuntimeError, match="loopback"):
        server.bind_address()


def test_model_loads_on_first_request(monkeypatch):
    built: list[FakeModel] = []

    def fake_build_model() -> FakeModel:
        built.append(FakeModel())
        return built[-1]

    monkeypatch.setattr(server, "build_model", fake_build_model)
    with TestClient(server.create_app()) as client:
        assert client.get("/health").json()["loaded"] is False
        client.post("/embed", json={"model": config.EMBEDDING_MODEL, "input": ["a"]})
        client.post("/embed", json={"model": config.EMBEDDING_MODEL, "input": ["b"]})

    assert len(built) == 1
    assert built[0].calls == [["a"], ["b"]]


def test_idle_model_is_unloaded_and_reloaded_on_next_request(monkeypatch):
    built: list[FakeModel] = []

    def fake_build_model() -> FakeModel:
        built.append(FakeModel())
        return built[-1]

    monkeypatch.setattr(server, "build_model", fake_build_model)
    monkeypatch.setattr(server, "_release_device_cache", lambda: None)
    holder = server.EmbeddingModelHolder()

    holder.encode(["a"])
    assert holder.loaded is True

    # Pretend the request happened long ago, then reap with a short idle time.
    holder._last_used = time.monotonic() - 100
    assert holder.unload_if_idle(50) is True
    assert holder.loaded is False

    holder.encode(["b"])
    assert holder.loaded is True
    assert len(built) == 2


def test_recently_used_model_is_kept(monkeypatch):
    monkeypatch.setattr(server, "build_model", lambda: FakeModel())
    monkeypatch.setattr(server, "_release_device_cache", lambda: None)
    holder = server.EmbeddingModelHolder()

    holder.encode(["a"])
    assert holder.unload_if_idle(60) is False
    assert holder.loaded is True


def test_zero_idle_seconds_disables_unload(monkeypatch):
    monkeypatch.setattr(server, "build_model", lambda: FakeModel())
    holder = server.EmbeddingModelHolder()

    holder.encode(["a"])
    holder._last_used = 0.0
    assert holder.unload_if_idle(0) is False
    assert holder.loaded is True
