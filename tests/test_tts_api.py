import json
import logging
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store
from obsidian_ai_hub.tts import service as tts_service
from obsidian_ai_hub.tts.engine import (
    EngineIdentity,
    MlxAudioEngine,
    OpenAICompatibleEngine,
    TtsEngineError,
    TtsEngineTimeout,
    engine_identity,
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


def _install_openai_engine(
    monkeypatch,
    handler,
    *,
    api_key: str = "test-api-key",
    base_url: str = "https://tts.example.com/v1",
):
    monkeypatch.setattr(config, "TTS_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config, "TTS_BASE_URL", base_url)
    monkeypatch.setattr(config, "TTS_MODEL", "gpt-4o-mini-tts")
    monkeypatch.setattr(config, "TTS_VOICE", "alloy")
    monkeypatch.setattr(config, "TTS_API_KEY", api_key)
    engine = OpenAICompatibleEngine(
        base_url=base_url.rstrip("/"),
        identity=engine_identity(),
        api_key=api_key,
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(
        "obsidian_ai_hub.web.routes.tts.build_engine", lambda: engine
    )
    return engine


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
    # The message is two segments ("見出し。" and "本文です。"), so the fake
    # engine's chunks appear once per segment.
    assert res.content == b"ID3-audio-1-audio-2" * 2
    assert res.headers["content-type"].startswith("audio/mpeg")
    assert res.headers["x-tts-cache"] == "miss"
    assert res.headers["cache-control"] == "no-store"
    assert engine.calls == 2
    # The engine receives normalized, sentence-sized text, not raw Markdown.
    assert all("#" not in text for text in engine.texts)
    assert engine.texts == ["見出し。", "本文です。"]
    assert len(list(tts_env.rglob("*.mp3"))) == 2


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
    assert body["provider"] == "mlx_audio"
    assert body["norm_version"] == "v1"
    assert body["segment_version"] == "v1"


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


def test_openai_compatible_sends_standard_payload_once_and_caches(
    client, auth_headers, tts_env, monkeypatch
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=b"ID3-openai-audio")

    _install_openai_engine(monkeypatch, handler)
    session_id, message = _create_message("## 見出し\n\n本文です。")

    first = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    second = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert first.status_code == 200
    # Two segments -> two provider requests, concatenated in order.
    assert first.content == b"ID3-openai-audio" * 2
    assert first.headers["x-tts-cache"] == "miss"
    assert second.status_code == 200
    assert second.headers["x-tts-cache"] == "hit"
    # A cache hit must not call the external provider again.
    assert len(requests) == 2

    inputs = []
    for request in requests:
        assert str(request.url) == "https://tts.example.com/v1/audio/speech"
        assert request.headers["authorization"] == "Bearer test-api-key"
        body = json.loads(request.content)
        assert body == {
            "model": "gpt-4o-mini-tts",
            "input": body["input"],
            "voice": "alloy",
            "response_format": "mp3",
        }
        assert "#" not in body["input"]
        input_text = body["input"]
        inputs.append(input_text)
        for mlx_only in ("lang_code", "speed", "stream", "ref_audio", "ref_text"):
            assert mlx_only not in body
    assert set(inputs) == {"見出し。", "本文です。"}
    assert len(list(tts_env.rglob("*.mp3"))) == 2


def test_openai_compatible_allows_missing_key_for_local_server(
    client, auth_headers, tts_env, monkeypatch
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=b"ID3-local")

    _install_openai_engine(
        monkeypatch,
        handler,
        api_key="",
        base_url="http://127.0.0.1:8080/v1",
    )
    session_id, message = _create_message("ローカル互換サーバーです。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 200
    assert len(requests) == 1
    assert "authorization" not in requests[0].headers


def test_mlx_provider_keeps_legacy_payload_and_no_auth(
    client, auth_headers, tts_env, monkeypatch
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=b"ID3-mlx")

    monkeypatch.setattr(config, "TTS_PROVIDER", "mlx_audio")
    monkeypatch.setattr(config, "TTS_BASE_URL", "http://127.0.0.1:8768")
    monkeypatch.setattr(config, "TTS_ENGINE", "kokoro")
    monkeypatch.setattr(config, "TTS_KOKORO_MODEL", "mlx-community/Kokoro-82M-bf16")
    monkeypatch.setattr(config, "TTS_KOKORO_VOICE", "jf_alpha")
    monkeypatch.setattr(config, "TTS_KOKORO_LANG_CODE", "j")
    monkeypatch.setattr(config, "TTS_API_KEY", "must-not-be-sent")
    engine = MlxAudioEngine(
        base_url="http://127.0.0.1:8768",
        identity=engine_identity(),
        lang_code="j",
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(
        "obsidian_ai_hub.web.routes.tts.build_engine", lambda: engine
    )
    session_id, message = _create_message("MLX の本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 200
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "http://127.0.0.1:8768/v1/audio/speech"
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["model"] == "mlx-community/Kokoro-82M-bf16"
    assert body["voice"] == "jf_alpha"
    assert body["lang_code"] == "j"
    assert body["speed"] == 1.0
    assert body["stream"] is True
    assert body["response_format"] == "mp3"


def test_cache_key_separates_provider_and_endpoint_and_ignores_key(
    tts_env, monkeypatch
):
    session_id, message = _create_message("キャッシュ識別の本文です。")

    def plan_key(provider: str, endpoint: str, api_key: str) -> str:
        monkeypatch.setattr(config, "TTS_PROVIDER", provider)
        monkeypatch.setattr(config, "TTS_BASE_URL", endpoint)
        monkeypatch.setattr(config, "TTS_API_KEY", api_key)
        return tts_service.prepare(session_id, message["message_id"]).segments[0].key

    endpoint_a = "https://tts-a.example.com/v1"
    endpoint_b = "https://tts-b.example.com/v1"
    base = plan_key("openai_compatible", endpoint_a, "key-a")
    assert plan_key("openai_compatible", endpoint_a, "key-b") == base
    assert plan_key("openai_compatible", endpoint_b, "key-a") != base
    assert plan_key("mlx_audio", endpoint_a, "key-a") != base


@pytest.mark.parametrize(
    "provider,endpoint",
    [
        ("bogus", "https://tts.example.com/v1"),
        ("openai_compatible", "http://tts.example.com/v1"),
        ("openai_compatible", "https://user:pass@tts.example.com/v1"),
        ("openai_compatible", "not-a-url"),
    ],
)
def test_invalid_provider_configuration_is_503_without_upstream(
    client, auth_headers, tts_env, monkeypatch, provider, endpoint
):
    monkeypatch.setattr(config, "TTS_PROVIDER", provider)
    monkeypatch.setattr(config, "TTS_BASE_URL", endpoint)
    monkeypatch.setattr(
        "obsidian_ai_hub.web.routes.tts.build_engine",
        lambda: pytest.fail("build_engine must not run for invalid config"),
    )
    session_id, message = _create_message("設定不正の本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 503
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_openai_connection_failure_is_502_without_cache(
    client, auth_headers, tts_env, monkeypatch
):
    requests = []

    def handler(request):
        requests.append(request)
        raise httpx.ConnectError("connection refused")

    _install_openai_engine(monkeypatch, handler)
    session_id, message = _create_message("接続できない本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 502
    assert len(requests) == 1
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_openai_upstream_error_does_not_leak_key_or_body(
    client, auth_headers, tts_env, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(500, content=b"upstream-secret-body")

    _install_openai_engine(monkeypatch, handler)
    session_id, message = _create_message("上流エラーの本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 502
    assert len(requests) == 1  # no automatic retry
    assert "test-api-key" not in res.text
    assert "upstream-secret-body" not in res.text
    assert "test-api-key" not in caplog.text
    assert "upstream-secret-body" not in caplog.text
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


def test_openai_redirect_is_not_followed(
    client, auth_headers, tts_env, monkeypatch
):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            302, headers={"location": "https://elsewhere.example.com/audio"}
        )

    _install_openai_engine(monkeypatch, handler)
    session_id, message = _create_message("リダイレクトの本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 502
    assert len(requests) == 1
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []


class FailingAfterFirstChunkEngine:
    identity = EngineIdentity(
        engine="kokoro", model="mlx-community/Kokoro-82M-bf16", voice="jf_alpha"
    )

    def stream(self, text):
        async def gen():
            yield b"ID3-first"
            raise TtsEngineError("upstream stream broke")

        return gen()


@pytest.mark.anyio
async def test_upstream_failure_after_first_chunk_leaves_no_cache(tts_env):
    session_id, message = _create_message("途中で切れる本文です。")
    plan = tts_service.prepare(session_id, message["message_id"])
    stream = tts_service.SpeechStream(plan, FailingAfterFirstChunkEngine())

    await stream.start()
    # The response has already started; the body ends normally so browsers do
    # not surface the failure as a network error. The received audio is kept.
    received = [chunk async for chunk in stream.chunks()]

    assert received == [b"ID3-first"]
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []

def test_text_speech_streams_and_caches(client, auth_headers, engine, tts_env):
    first = client.post(
        "/api/v1/tts/speech", json={"text": "こんにちは。"}, headers=auth_headers
    )
    second = client.post(
        "/api/v1/tts/speech", json={"text": "こんにちは。"}, headers=auth_headers
    )

    assert first.status_code == 200
    assert first.content == b"ID3-audio-1-audio-2"
    assert first.headers["x-tts-cache"] == "miss"
    assert second.status_code == 200
    assert second.headers["x-tts-cache"] == "hit"
    assert second.content == first.content
    assert engine.calls == 1
    assert len(list(tts_env.rglob("*.mp3"))) == 1


def test_text_and_message_playback_share_the_segment_cache(
    client, auth_headers, engine, tts_env
):
    session_id, message = _create_message("一つ目です。二つ目です。")

    first = client.post(
        "/api/v1/tts/speech", json={"text": "一つ目です。"}, headers=auth_headers
    )
    assert first.status_code == 200
    assert engine.calls == 1

    from_message = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )
    assert from_message.status_code == 200
    # Only the second segment had to be synthesized.
    assert engine.calls == 2
    assert from_message.headers["x-tts-cache"] == "miss"

    second = client.post(
        "/api/v1/tts/speech", json={"text": "二つ目です。"}, headers=auth_headers
    )
    assert second.status_code == 200
    assert second.headers["x-tts-cache"] == "hit"
    assert engine.calls == 2
    assert len(list(tts_env.rglob("*.mp3"))) == 2


def test_text_speech_rejects_empty_and_overlong_input(
    client, auth_headers, engine
):
    empty = client.post(
        "/api/v1/tts/speech", json={"text": "   "}, headers=auth_headers
    )
    assert empty.status_code == 400

    overlong = client.post(
        "/api/v1/tts/speech",
        json={"text": "あ" * (config.TTS_MAX_CHARS + 1)},
        headers=auth_headers,
    )
    assert overlong.status_code == 413
    assert engine.calls == 0


def test_text_speech_requires_auth(client, engine):
    res = client.post("/api/v1/tts/speech", json={"text": "本文"})
    assert res.status_code == 401
    assert engine.calls == 0

class SecondSegmentTimeoutEngine(FakeEngine):
    """The first segment succeeds; the next one cannot start."""

    def stream(self, text):
        self.calls += 1
        self.texts.append(text)
        if self.calls >= 2:
            raise TtsEngineTimeout("no first chunk")

        async def gen():
            for chunk in self.chunks:
                yield chunk

        return gen()


class MidSegmentTimeoutEngine(FakeEngine):
    """The first chunk is sent, then the upstream fails mid-segment."""

    def stream(self, text):
        self.calls += 1
        self.texts.append(text)

        async def gen():
            yield b"partial"
            raise TtsEngineTimeout("late")

        return gen()


def test_later_segment_timeout_ends_the_body_without_an_error(
    client, auth_headers, monkeypatch, tts_env
):
    fake = SecondSegmentTimeoutEngine()
    monkeypatch.setattr("obsidian_ai_hub.web.routes.tts.build_engine", lambda: fake)
    session_id, message = _create_message("一つ目です。二つ目です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    # HTTP 200 was already committed for the first segment; the body must end
    # normally instead of aborting (which Safari shows as "Load failed").
    assert res.status_code == 200
    assert res.content == b"ID3-audio-1-audio-2"
    assert fake.calls == 2
    # Only the completed segment is cached; the failed one leaves nothing.
    assert len(list(tts_env.rglob("*.mp3"))) == 1


def test_mid_segment_timeout_keeps_the_received_audio(
    client, auth_headers, monkeypatch, tts_env
):
    fake = MidSegmentTimeoutEngine()
    monkeypatch.setattr("obsidian_ai_hub.web.routes.tts.build_engine", lambda: fake)
    session_id, message = _create_message("途中で止まる本文です。")

    res = client.post(
        _speech_url(session_id, message["message_id"]), headers=auth_headers
    )

    assert res.status_code == 200
    assert res.content == b"partial"
    # The unfinished segment must not be cached.
    assert not tts_env.exists() or list(tts_env.rglob("*.mp3")) == []

