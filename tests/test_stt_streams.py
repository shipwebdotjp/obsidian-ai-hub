"""Progressive (in-memory) STT streams: VAD, tail, expiry, and the HTTP shape."""

import math
import struct
import time

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store
from obsidian_ai_hub.stt import streams
from obsidian_ai_hub.stt.engine import SttConfigError, SttEngineError
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web.routes.stt import MAX_CHUNK_BYTES

RATE = streams.SAMPLE_RATE


def pcm(seconds: float, amplitude: int = 0) -> bytes:
    frames = int(RATE * seconds)
    if amplitude == 0:
        return b"\x00\x00" * frames
    return b"".join(
        struct.pack("<h", int(amplitude * math.sin(2 * math.pi * 440 * i / RATE)))
        for i in range(frames)
    )


def chunks(data: bytes, size: int = 3200):
    for offset in range(0, len(data), size):
        yield data[offset : offset + size]


@pytest.fixture(autouse=True)
def clean_streams():
    streams.reset_streams()
    yield
    streams.reset_streams()


@pytest.fixture
def auth_headers(api_token):
    return {"Authorization": f"Bearer {api_token}"}


@pytest.fixture
def client(api_token):
    return TestClient(create_app(host="127.0.0.1", port=0, token=api_token))


@pytest.fixture
def session():
    agent = store.create_agent(name="STT Stream Agent", system_prompt="x")
    return store.create_session(agent["agent_id"])


def _fake_texts(monkeypatch, *texts):
    calls: list[str] = []

    def fake(pcm_bytes: bytes, prompt: str) -> str:
        calls.append(prompt)
        return texts[min(len(calls) - 1, len(texts) - 1)]

    monkeypatch.setattr(streams, "_transcribe_pcm", fake)
    return calls


def test_append_text_keeps_latin_word_boundaries():
    assert streams._append_text("あ", "い") == "あい"
    assert streams._append_text("hello.", "world") == "hello. world"
    assert streams._append_text("word", "next") == "word next"
    assert streams._append_text("の", "Vault") == "のVault"


def test_commits_each_utterance_and_returns_cumulative_text(monkeypatch):
    calls = _fake_texts(monkeypatch, "あ", "い")
    stream_id = streams.create_stream("asess_test")["stream_id"]
    audio = (
        pcm(0.5)
        + pcm(1.0, 3000)
        + pcm(0.5)
        + pcm(1.0, 3000)
        + pcm(0.5)
    )

    result = None
    for chunk in chunks(audio):
        result = streams.append_chunk(stream_id, chunk)

    assert result is not None
    assert result.text == "あい"
    assert result.revision == 2
    # The first window has no context; the second gets the committed text.
    assert calls == ["", "あ"]


def test_unfinished_tail_is_transcribed_only_on_finish(monkeypatch):
    _fake_texts(monkeypatch, "おわり")
    stream_id = streams.create_stream("asess_test")["stream_id"]

    partial = streams.append_chunk(stream_id, pcm(1.0, 3000))
    assert partial.text == ""
    assert partial.revision == 0

    result = streams.finish_stream(stream_id)

    assert result.final is True
    assert result.text == "おわり"
    with pytest.raises(streams.StreamNotFound):
        streams.append_chunk(stream_id, pcm(0.1))


def test_silent_tail_is_not_sent_to_whisper(monkeypatch):
    calls = _fake_texts(monkeypatch, "本文")
    stream_id = streams.create_stream("asess_test")["stream_id"]

    for chunk in chunks(pcm(1.0, 3000) + pcm(1.0)):
        streams.append_chunk(stream_id, chunk)
    result = streams.finish_stream(stream_id)

    assert result.final is True
    assert result.text == "本文"
    # Only the voiced segment reached the provider; the silent tail did not.
    assert calls == [""]


def test_silence_only_stream_finishes_without_calling_whisper(monkeypatch):
    calls = _fake_texts(monkeypatch, "幻覚")
    stream_id = streams.create_stream("asess_test")["stream_id"]
    streams.append_chunk(stream_id, pcm(1.0))

    result = streams.finish_stream(stream_id)

    assert calls == []
    assert result.text == ""
    assert result.final is True


def test_failed_tail_keeps_committed_text_and_reports_not_final(monkeypatch):
    calls = {"count": 0}

    def fake(_pcm: bytes, _prompt: str) -> str:
        calls["count"] += 1
        if calls["count"] > 1:
            raise SttEngineError("boom")
        return "みとめ"

    monkeypatch.setattr(streams, "_transcribe_pcm", fake)
    stream_id = streams.create_stream("asess_test")["stream_id"]
    audio = pcm(0.5) + pcm(1.0, 3000) + pcm(0.5) + pcm(1.0, 3000)
    for chunk in chunks(audio):
        streams.append_chunk(stream_id, chunk)

    result = streams.finish_stream(stream_id)

    assert result.final is False
    assert result.text == "みとめ"


def test_finish_releases_the_stream_on_unexpected_errors(monkeypatch):
    def fake(_pcm: bytes, _prompt: str) -> str:
        raise SttConfigError("provider changed")

    monkeypatch.setattr(streams, "_transcribe_pcm", fake)
    stream_id = streams.create_stream("asess_test")["stream_id"]
    streams.append_chunk(stream_id, pcm(1.0, 3000))

    with pytest.raises(SttConfigError):
        streams.finish_stream(stream_id)

    assert stream_id not in streams._STREAMS


def test_idle_stream_expires(monkeypatch):
    stream_id = streams.create_stream("asess_test")["stream_id"]
    now = time.monotonic()
    monkeypatch.setattr(
        streams.time, "monotonic", lambda: now + streams.TTL_SECONDS + 1
    )

    with pytest.raises(streams.StreamExpired):
        streams.append_chunk(stream_id, b"")
    assert stream_id not in streams._STREAMS


def test_purge_expired_drops_idle_streams():
    stream_id = streams.create_stream("asess_test")["stream_id"]
    streams._STREAMS[stream_id].last_used -= streams.TTL_SECONDS + 1

    assert streams.purge_expired() == 1
    with pytest.raises(streams.StreamNotFound):
        streams.append_chunk(stream_id, b"")


def test_capacity_is_bounded():
    for _ in range(streams.MAX_STREAMS):
        streams.create_stream("asess_test")

    with pytest.raises(streams.StreamCapacity):
        streams.create_stream("asess_test")


def test_recording_length_is_bounded(monkeypatch):
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 1)
    stream_id = streams.create_stream("asess_test")["stream_id"]

    with pytest.raises(streams.StreamTooLarge):
        streams.append_chunk(stream_id, pcm(2.0))

    # The oversized stream is dropped, freeing its slot.
    assert stream_id not in streams._STREAMS
    with pytest.raises(streams.StreamNotFound):
        streams.append_chunk(stream_id, pcm(0.1))


def test_create_stream_needs_a_real_session(client, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)

    res = client.post(
        "/api/v1/stt/streams",
        json={"session_id": "asess_missing"},
        headers=auth_headers,
    )

    assert res.status_code == 404


def test_stream_http_flow(client, session, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    _fake_texts(monkeypatch, "本文")

    created = client.post(
        "/api/v1/stt/streams",
        json={"session_id": session["session_id"]},
        headers=auth_headers,
    )
    assert created.status_code == 201
    stream_id = created.json()["stream_id"]

    chunked = client.post(
        f"/api/v1/stt/streams/{stream_id}/chunks",
        content=pcm(1.0, 3000),
        headers={**auth_headers, "Content-Type": "application/octet-stream"},
    )
    assert chunked.status_code == 200
    assert chunked.json() == {"text": "", "revision": 0}

    finished = client.post(
        f"/api/v1/stt/streams/{stream_id}/finish", headers=auth_headers
    )
    assert finished.status_code == 200
    assert finished.json() == {"text": "本文", "revision": 1, "final": True}

    # A finished stream cannot be finished twice.
    again = client.post(
        f"/api/v1/stt/streams/{stream_id}/finish", headers=auth_headers
    )
    assert again.status_code == 404


def test_discard_makes_the_stream_unusable(client, session, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    stream_id = client.post(
        "/api/v1/stt/streams",
        json={"session_id": session["session_id"]},
        headers=auth_headers,
    ).json()["stream_id"]

    discarded = client.delete(
        f"/api/v1/stt/streams/{stream_id}", headers=auth_headers
    )
    assert discarded.status_code == 204

    res = client.post(
        f"/api/v1/stt/streams/{stream_id}/chunks",
        content=pcm(0.2, 3000),
        headers={**auth_headers, "Content-Type": "application/octet-stream"},
    )
    assert res.status_code == 404


def test_chunk_size_is_bounded(client, session, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    stream_id = client.post(
        "/api/v1/stt/streams",
        json={"session_id": session["session_id"]},
        headers=auth_headers,
    ).json()["stream_id"]

    res = client.post(
        f"/api/v1/stt/streams/{stream_id}/chunks",
        content=b"\x00" * (MAX_CHUNK_BYTES + 2),
        headers={**auth_headers, "Content-Type": "application/octet-stream"},
    )

    assert res.status_code == 413


def test_stream_routes_require_a_bearer_token(client, session):
    assert (
        client.post(
            "/api/v1/stt/streams", json={"session_id": session["session_id"]}
        ).status_code
        == 401
    )
    assert client.post("/api/v1/stt/streams/stt_x/chunks", content=b"x").status_code == 401
    assert client.post("/api/v1/stt/streams/stt_x/finish").status_code == 401
    assert client.delete("/api/v1/stt/streams/stt_x").status_code == 401


def test_stream_creation_surfaces_capacity(client, session, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    for _ in range(streams.MAX_STREAMS):
        assert (
            client.post(
                "/api/v1/stt/streams",
                json={"session_id": session["session_id"]},
                headers=auth_headers,
            ).status_code
            == 201
        )

    res = client.post(
        "/api/v1/stt/streams",
        json={"session_id": session["session_id"]},
        headers=auth_headers,
    )
    assert res.status_code == 429


def test_empty_stream_is_unprocessable(client, session, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    stream_id = client.post(
        "/api/v1/stt/streams",
        json={"session_id": session["session_id"]},
        headers=auth_headers,
    ).json()["stream_id"]

    res = client.post(f"/api/v1/stt/streams/{stream_id}/finish", headers=auth_headers)

    assert res.status_code == 422
