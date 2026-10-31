import uuid

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store
from obsidian_ai_hub.tts import service as tts_service
from obsidian_ai_hub.tts.engine import (
    EngineIdentity,
    TtsEngineError,
    TtsEngineTimeout,
)
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.app import create_app


class FakeEngine:
    identity = EngineIdentity(
        engine="kokoro", model="mlx-community/Kokoro-82M-bf16", voice="jf_alpha"
    )

    def __init__(self, chunks=(b"ID3-audio-1", b"-audio-2"), error=None):
        self.chunks = chunks
        self.error = error
        self.calls = 0
        self.texts = []

    def stream(self, text):
        self.calls += 1
        self.texts.append(text)
        if self.error is not None:
            raise self.error

        async def gen():
            for chunk in self.chunks:
                yield chunk

        return gen()


@pytest.fixture
def client(api_token):
    return TestClient(create_app(host="127.0.0.1", port=0, token=api_token))


@pytest.fixture
def auth_headers(api_token):
    return {"Authorization": f"Bearer {api_token}"}


@pytest.fixture(autouse=True)
def tts_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TTS_CACHE_DIR", tmp_path / "tts-cache")
    monkeypatch.setattr(config, "TTS_ENABLED", True)
    monkeypatch.setattr(config, "TTS_CACHE_MAX_BYTES", 64 * 1024 * 1024)
    monkeypatch.setattr(config, "TTS_MAX_CHARS", 12000)
    return tmp_path / "tts-cache"


@pytest.fixture
def engine(monkeypatch):
    fake = FakeEngine()
    monkeypatch.setattr("obsidian_ai_hub.web.routes.tts.build_engine", lambda: fake)
    return fake


def _create_message(content: str, role: str = "assistant"):
    agent = store.create_agent(
        name=f"__tts_test_{uuid.uuid4().hex[:8]}", system_prompt="test"
    )
    session = store.create_session(agent["agent_id"])
    user_message, run = store.start_user_run(session["session_id"], "教えてください")
    if role == "user":
        return session["session_id"], user_message
    assistant, _ = store.complete_run(run["run_id"], content)
    return session["session_id"], assistant


def _speech_url(session_id: str, message_id: str) -> str:
    return f"/api/v1/agent-sessions/{session_id}/messages/{message_id}/speech"


def test_speech_requires_auth(client, engine):
    session_id, message = _create_message("本文です。")
    res = client.post(_speech_url(session_id, message["message_id"]))
    assert res.status_code == 401
    assert engine.calls == 0


def test_speech_streams_audio_and_caches(client, auth_headers, engine, tts_env):
    session_id, message = _create_message("## 見出し\n\n本文です。")
    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 200
    assert res.content == b"ID3-audio-1-audio-2"
    assert res.headers["content-type"].startswith("audio/mpeg")
    assert res.headers["x-tts-cache"] == "miss"
    assert res.headers["cache-control"] == "no-store"
    assert engine.calls == 1
    # The engine receives normalized text, not raw Markdown.
    assert "#" not in engine.texts[0]
    assert "本文です。" in engine.texts[0]
    assert len(list(tts_env.rglob("*.mp3"))) == 1


def test_second_request_is_served_from_cache(client, auth_headers, engine, tts_env):
    session_id, message = _create_message("同じ本文です。")
    first = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    second = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.headers["x-tts-cache"] == "hit"
    assert second.content == first.content
    assert engine.calls == 1


def test_user_message_is_rejected(client, auth_headers, engine):
    session_id, message = _create_message("ユーザーの発話", role="user")
    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert res.status_code == 400
    assert engine.calls == 0


def test_unknown_message_and_session_mismatch_are_404(client, auth_headers, engine):
    session_id, message = _create_message("本文です。")

    unknown = client.post(
        _speech_url(session_id, "amsg_doesnotexist"), headers=auth_headers
    )
    assert unknown.status_code == 404

    other_session, _ = _create_message("別の会話です。")
    mismatched = client.post(
        _speech_url(other_session, message["message_id"]), headers=auth_headers
    )
    assert mismatched.status_code == 404
    assert engine.calls == 0


def test_code_only_message_is_409(client, auth_headers, engine):
    session_id, message = _create_message("```python\nprint('x')\n```")
    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert res.status_code == 409
    assert engine.calls == 0


def test_engine_timeout_is_504_and_leaves_no_cache(
    client, auth_headers, monkeypatch, tts_env
):
    fake = FakeEngine(error=TtsEngineTimeout("no first chunk"))
    monkeypatch.setattr("obsidian_ai_hub.web.routes.tts.build_engine", lambda: fake)
    session_id, message = _create_message("本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert res.status_code == 504
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_engine_failure_is_502(client, auth_headers, monkeypatch, tts_env):
    fake = FakeEngine(error=TtsEngineError("boom"))
    monkeypatch.setattr("obsidian_ai_hub.web.routes.tts.build_engine", lambda: fake)
    session_id, message = _create_message("本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert res.status_code == 502
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_disabled_returns_503(client, auth_headers, monkeypatch, engine):
    monkeypatch.setattr(config, "TTS_ENABLED", False)
    session_id, message = _create_message("本文です。")
    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert res.status_code == 503
    assert engine.calls == 0


def test_status_reports_enabled_and_norm_version(client, auth_headers):
    res = client.get("/api/v1/tts/status", headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True
    assert body["norm_version"] == "v1"


@pytest.mark.anyio
async def test_aborted_stream_writes_no_cache(tts_env):
    session_id, message = _create_message("止められる本文です。")
    plan = tts_service.prepare(session_id, message["message_id"])
    stream = tts_service.SpeechStream(plan, FakeEngine())

    await stream.start()
    chunks = stream.chunks()
    first = await chunks.__anext__()
    assert first == b"ID3-audio-1"
    await chunks.aclose()  # client disconnect

    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_missing_cache_file_falls_back_to_synthesis(
    client, auth_headers, engine, tts_env, monkeypatch
):
    session_id, message = _create_message("消えたキャッシュの本文です。")
    gone = tts_env / "gone.mp3"
    monkeypatch.setattr(
        "obsidian_ai_hub.tts.service.cache.lookup", lambda root, key: gone
    )

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 200
    assert res.content == b"ID3-audio-1-audio-2"
    assert engine.calls == 1
