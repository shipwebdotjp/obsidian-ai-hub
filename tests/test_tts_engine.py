"""Engine timeout policy: streaming vs one-shot audio responses."""

import pytest

from obsidian_ai_hub.tts import engine as tts_engine
from obsidian_ai_hub.tts.engine import (
    EngineIdentity,
    MlxAudioEngine,
    OpenAICompatibleEngine,
)

IDENTITY = EngineIdentity(engine="irodori", model="test-model", voice="test-voice")


def _capture(monkeypatch):
    captured: dict = {}

    async def fake_stream_speech(**kwargs):
        captured.update(kwargs)
        yield b"audio"

    monkeypatch.setattr(tts_engine, "_stream_speech", fake_stream_speech)
    return captured


@pytest.mark.anyio
async def test_non_streaming_mlx_uses_the_request_timeout(monkeypatch):
    captured = _capture(monkeypatch)
    engine = MlxAudioEngine(
        base_url="http://127.0.0.1:8768",
        identity=IDENTITY,
        stream=False,
        first_chunk_timeout=10.0,
        request_timeout=120.0,
    )

    chunks = [chunk async for chunk in engine.stream("本文")]

    assert chunks == [b"audio"]
    assert captured["first_chunk_timeout"] == 120.0


@pytest.mark.anyio
async def test_streaming_mlx_keeps_the_first_chunk_timeout(monkeypatch):
    captured = _capture(monkeypatch)
    engine = MlxAudioEngine(
        base_url="http://127.0.0.1:8768",
        identity=IDENTITY,
        stream=True,
        first_chunk_timeout=10.0,
        request_timeout=120.0,
    )

    chunks = [chunk async for chunk in engine.stream("本文")]

    assert chunks == [b"audio"]
    assert captured["first_chunk_timeout"] == 10.0


@pytest.mark.anyio
async def test_openai_compatible_uses_the_request_timeout(monkeypatch):
    captured = _capture(monkeypatch)
    engine = OpenAICompatibleEngine(
        base_url="https://tts.example.com/v1",
        identity=IDENTITY,
        first_chunk_timeout=10.0,
        request_timeout=120.0,
    )

    chunks = [chunk async for chunk in engine.stream("本文")]

    assert chunks == [b"audio"]
    assert captured["first_chunk_timeout"] == 120.0
