"""Audio transcription endpoint and the run boundary it feeds.

The endpoint returns text only. Persistence starts only when the composer sends
the confirmed message through the existing run API.
"""

import io
import math
import struct
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store
from obsidian_ai_hub.stt import service as stt_service
from obsidian_ai_hub.stt.engine import SttEngineError
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.app import create_app


def _wav_bytes(seconds: float, rate: int = 8000) -> bytes:
    frames = int(rate * seconds)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(
            b"".join(
                struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(frames)
            )
        )
    return buffer.getvalue()


class FakeTranscriber:
    def __init__(self, text: str = "音声の内容", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls: list[tuple[Path, str]] = []

    def transcribe(self, audio_path: Path, mime_type: str) -> str:
        self.calls.append((audio_path, mime_type))
        if self.error is not None:
            raise self.error
        return self.text


@pytest.fixture
def auth_headers(api_token):
    return {"Authorization": f"Bearer {api_token}"}


@pytest.fixture
def client(api_token):
    return TestClient(create_app(host="127.0.0.1", port=0, token=api_token))


@pytest.fixture
def session():
    agent = store.create_agent(name="STT Agent", system_prompt="x")
    return store.create_session(agent["agent_id"])


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    directory = tmp_path / "stt-temp"
    directory.mkdir()
    monkeypatch.setattr(stt_service, "TEMP_DIR", directory)
    return directory


@pytest.fixture(autouse=True)
def _limits(monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    monkeypatch.setattr(config, "STT_MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 300)


def _post(client, session, headers, *, body: bytes | None = None, mime="audio/wav"):
    payload = body if body is not None else _wav_bytes(0.2)
    return client.post(
        f"/api/v1/agent-sessions/{session['session_id']}/audio-transcriptions",
        files={"audio": ("recording.wav", payload, mime)},
        headers=headers,
    )


def test_transcribes_audio_and_returns_only_text(
    client, session, auth_headers, temp_dir, monkeypatch
):
    transcriber = FakeTranscriber("  明日の会議の資料を作って  ")
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(client, session, auth_headers)

    assert response.status_code == 200
    assert response.json() == {"text": "明日の会議の資料を作って"}
    assert len(transcriber.calls) == 1
    assert list(temp_dir.iterdir()) == []


def test_transcription_persists_no_message_run_or_audio(
    client, session, auth_headers, temp_dir, monkeypatch
):
    monkeypatch.setattr(
        stt_service, "build_transcriber", lambda: FakeTranscriber("メモ")
    )

    assert _post(client, session, auth_headers).status_code == 200

    assert store.list_messages(session["session_id"]) == []
    assert store.list_runs(session["session_id"]) == []
    assert list(temp_dir.iterdir()) == []


def test_rejects_empty_audio(client, session, auth_headers, temp_dir, monkeypatch):
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(client, session, auth_headers, body=b"")

    assert response.status_code == 400
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_rejects_non_audio_mime_before_the_provider(
    client, session, auth_headers, temp_dir, monkeypatch
):
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(client, session, auth_headers, mime="text/plain")

    assert response.status_code == 400
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_rejects_oversized_upload(
    client, session, auth_headers, temp_dir, monkeypatch
):
    monkeypatch.setattr(config, "STT_MAX_UPLOAD_BYTES", 256)
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(client, session, auth_headers, body=_wav_bytes(1.0))

    assert response.status_code == 413
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_rejects_audio_longer_than_the_limit(
    client, session, auth_headers, temp_dir, monkeypatch
):
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 1)
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(client, session, auth_headers, body=_wav_bytes(2.5))

    assert response.status_code == 413
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_rejects_undecodable_audio(
    client, session, auth_headers, temp_dir, monkeypatch
):
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = _post(
        client, session, auth_headers, body=b"not really audio", mime="audio/webm"
    )

    assert response.status_code == 400
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_empty_transcript_is_not_returned(
    client, session, auth_headers, temp_dir, monkeypatch
):
    monkeypatch.setattr(
        stt_service, "build_transcriber", lambda: FakeTranscriber("   ")
    )

    response = _post(client, session, auth_headers)

    assert response.status_code == 422
    assert list(temp_dir.iterdir()) == []


def test_provider_failure_is_reported_without_leaking_the_body(
    client, session, auth_headers, temp_dir, monkeypatch
):
    monkeypatch.setattr(
        stt_service,
        "build_transcriber",
        lambda: FakeTranscriber(error=SttEngineError("secret provider detail")),
    )

    response = _post(client, session, auth_headers)

    assert response.status_code == 502
    assert "secret provider detail" not in response.text
    assert list(temp_dir.iterdir()) == []


def test_unknown_session_is_not_found(client, auth_headers, temp_dir, monkeypatch):
    transcriber = FakeTranscriber()
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)

    response = client.post(
        "/api/v1/agent-sessions/asess_missing/audio-transcriptions",
        files={"audio": ("recording.wav", _wav_bytes(0.2), "audio/wav")},
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert transcriber.calls == []


def test_requires_a_bearer_token(client, session, temp_dir, monkeypatch):
    monkeypatch.setattr(
        stt_service, "build_transcriber", lambda: FakeTranscriber()
    )

    response = client.post(
        f"/api/v1/agent-sessions/{session['session_id']}/audio-transcriptions",
        files={"audio": ("recording.wav", _wav_bytes(0.2), "audio/wav")},
    )

    assert response.status_code == 401


def test_status_reports_limits_without_secrets(client, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_MAX_UPLOAD_BYTES", 1234)
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 42)
    monkeypatch.setattr(config, "STT_PROVIDER", "local_whisper")

    body = client.get("/api/v1/stt/status", headers=auth_headers).json()

    assert body == {
        "enabled": True,
        "provider": "local_whisper",
        "max_upload_bytes": 1234,
        "max_duration_seconds": 42,
    }


def test_status_surfaces_an_unknown_provider(client, auth_headers, monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "whisper_typo")

    body = client.get("/api/v1/stt/status", headers=auth_headers).json()

    assert body["provider"] == "whisper_typo"


def test_transcript_and_draft_become_the_only_stored_message(
    client, session, auth_headers, temp_dir, monkeypatch
):
    """縦断: 文字起こし → composer 相当の結合 → 既存 Run 作成。

    Only the combined text may reach ``agent_messages.content``; the audio is
    input to the transcription and is never persisted.
    """
    monkeypatch.setattr(
        stt_service, "build_transcriber", lambda: FakeTranscriber("今日の予定を教えて")
    )
    draft = "補足: 明日の分も"

    transcription = _post(client, session, auth_headers)
    assert transcription.status_code == 200
    spoken = transcription.json()["text"]

    combined = f"{draft}\n{spoken}"
    started = client.post(
        f"/api/v1/agent-sessions/{session['session_id']}/runs",
        json={"content": combined},
        headers={**auth_headers, "Idempotency-Key": "stt-vertical-1"},
    )
    assert started.status_code == 202

    messages = store.list_messages(session["session_id"])
    assert [m["content"] for m in messages] == [combined]
    assert messages[0]["attachments"] in (None, [])
    assert list(temp_dir.iterdir()) == []


def test_warmup_prepares_the_provider_without_audio(
    client, auth_headers, monkeypatch
):
    calls: list[bool] = []
    monkeypatch.setattr(stt_service, "warm_up", lambda: calls.append(True))

    res = client.post("/api/v1/stt/warmup", headers=auth_headers)

    assert res.status_code == 200
    assert res.json() == {"ready": True}
    assert calls == [True]


def test_warmup_requires_a_bearer_token(client, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(stt_service, "warm_up", lambda: calls.append(True))

    res = client.post("/api/v1/stt/warmup")

    assert res.status_code == 401
    assert calls == []
