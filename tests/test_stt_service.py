"""Speech-to-text service: upload validation, temp-file cleanup, provider call."""

import io
import math
import struct
import wave
from pathlib import Path

import pytest

from obsidian_ai_hub.stt import service as stt_service
from obsidian_ai_hub.stt.engine import (
    SttEngineError,
    SttEngineTimeout,
)
from obsidian_ai_hub.utils import config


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


def _silent_wav_bytes(seconds: float, rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


def _wav_with_silence(
    lead: float, speech: float, trail: float, rate: int = 8000
) -> bytes:
    frames = int(rate * lead)
    tone = b"".join(
        struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / rate)))
        for i in range(int(rate * speech))
    )
    silent = b"\x00\x00" * int(rate * trail)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames + tone + silent)
    return buffer.getvalue()


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    directory = tmp_path / "stt-temp"
    directory.mkdir()
    monkeypatch.setattr(stt_service, "TEMP_DIR", directory)
    return directory


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", True)
    monkeypatch.setattr(config, "STT_MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 300)


class FakeTranscriber:
    def __init__(self, text: str = "こんにちは", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls: list[tuple[Path, str]] = []

    def transcribe(self, audio_path: Path, mime_type: str) -> str:
        self.calls.append((audio_path, mime_type))
        if self.error is not None:
            raise self.error
        return self.text


def _patch_transcriber(monkeypatch, transcriber) -> None:
    monkeypatch.setattr(stt_service, "build_transcriber", lambda: transcriber)


def test_normalize_mime_type_strips_parameters():
    assert stt_service.normalize_mime_type("audio/webm;codecs=opus") == "audio/webm"
    assert stt_service.normalize_mime_type(" Audio/MP4 ") == "audio/mp4"
    assert stt_service.normalize_mime_type(None) == ""


def test_save_upload_writes_a_server_named_file(temp_dir):
    path = stt_service.save_upload(io.BytesIO(_wav_bytes(0.1)), "audio/wav", 10_000)
    try:
        assert path.parent == temp_dir
        assert path.name.startswith("obsidian-stt-")
        assert path.suffix == ".wav"
        assert path.stat().st_size > 0
    finally:
        path.unlink(missing_ok=True)


def test_save_upload_rejects_oversized_stream_without_leaving_files(temp_dir):
    with pytest.raises(stt_service.SttAudioTooLarge):
        stt_service.save_upload(io.BytesIO(b"x" * 2048), "audio/wav", 1024)
    assert list(temp_dir.iterdir()) == []


def test_save_upload_rejects_empty_stream(temp_dir):
    with pytest.raises(stt_service.SttInvalidAudio):
        stt_service.save_upload(io.BytesIO(b""), "audio/wav", 1024)
    assert list(temp_dir.iterdir()) == []


def test_probe_duration_reads_the_container(temp_dir):
    audio = temp_dir / "a.wav"
    audio.write_bytes(_wav_bytes(0.5))
    assert stt_service.probe_duration(audio) == pytest.approx(0.5, abs=0.05)


def test_probe_duration_rejects_undecodable_input(temp_dir):
    audio = temp_dir / "junk.webm"
    audio.write_bytes(b"not really audio")
    with pytest.raises(stt_service.SttInvalidAudio):
        stt_service.probe_duration(audio)


def test_transcribe_upload_returns_text_and_removes_the_audio(monkeypatch, temp_dir):
    transcriber = FakeTranscriber("  話した内容  ")
    _patch_transcriber(monkeypatch, transcriber)

    text = stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.2)), "audio/wav")

    assert text == "話した内容"
    assert len(transcriber.calls) == 1
    assert transcriber.calls[0][1] == "audio/wav"
    assert not transcriber.calls[0][0].exists()
    assert list(temp_dir.iterdir()) == []


def test_transcribe_upload_accepts_a_mime_with_codecs(monkeypatch, temp_dir):
    transcriber = FakeTranscriber("ok")
    _patch_transcriber(monkeypatch, transcriber)

    stt_service.transcribe_upload(
        io.BytesIO(_wav_bytes(0.1)), "audio/wav; codecs=1"
    )
    assert transcriber.calls[0][1] == "audio/wav"


def test_silent_audio_never_reaches_the_provider(monkeypatch, temp_dir):
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttEmptyTranscript):
        stt_service.transcribe_upload(
            io.BytesIO(_silent_wav_bytes(1.0)), "audio/wav"
        )

    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_silence_around_speech_is_trimmed(monkeypatch, temp_dir):
    seen: dict[str, float] = {}

    class Inspect(FakeTranscriber):
        def transcribe(self, audio_path: Path, mime_type: str) -> str:
            with wave.open(str(audio_path), "rb") as handle:
                seen["seconds"] = handle.getnframes() / handle.getframerate()
            return super().transcribe(audio_path, mime_type)

    _patch_transcriber(monkeypatch, Inspect("ok"))
    payload = _wav_with_silence(lead=1.0, speech=1.0, trail=1.0)

    assert stt_service.transcribe_upload(io.BytesIO(payload), "audio/wav") == "ok"

    # 1 s of speech plus 0.3 s of padding on each side, not the full 3 s.
    assert 1.3 <= seen["seconds"] <= 1.9


def test_transcribe_upload_removes_the_audio_when_the_provider_fails(
    monkeypatch, temp_dir
):
    _patch_transcriber(monkeypatch, FakeTranscriber(error=SttEngineError("boom")))

    with pytest.raises(SttEngineError):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.2)), "audio/wav")
    assert list(temp_dir.iterdir()) == []


def test_transcribe_upload_propagates_timeouts_and_cleans_up(monkeypatch, temp_dir):
    _patch_transcriber(monkeypatch, FakeTranscriber(error=SttEngineTimeout("slow")))

    with pytest.raises(SttEngineTimeout):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.2)), "audio/wav")
    assert list(temp_dir.iterdir()) == []


def test_unsupported_mime_never_reaches_the_provider(monkeypatch, temp_dir):
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttInvalidAudio):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.1)), "audio/ogg")
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_oversized_upload_never_reaches_the_provider(monkeypatch, temp_dir):
    monkeypatch.setattr(config, "STT_MAX_UPLOAD_BYTES", 128)
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttAudioTooLarge):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.5)), "audio/wav")
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_too_long_audio_never_reaches_the_provider(monkeypatch, temp_dir):
    monkeypatch.setattr(config, "STT_MAX_DURATION_SECONDS", 1)
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttAudioTooLarge):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(2.0)), "audio/wav")
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_undecodable_audio_never_reaches_the_provider(monkeypatch, temp_dir):
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttInvalidAudio):
        stt_service.transcribe_upload(io.BytesIO(b"not audio"), "audio/webm")
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_empty_transcript_is_not_returned(monkeypatch, temp_dir):
    _patch_transcriber(monkeypatch, FakeTranscriber("   "))

    with pytest.raises(stt_service.SttEmptyTranscript):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.2)), "audio/wav")
    assert list(temp_dir.iterdir()) == []


def test_disabled_stt_does_not_touch_the_disk(monkeypatch, temp_dir):
    monkeypatch.setattr(config, "STT_ENABLED", False)
    transcriber = FakeTranscriber()
    _patch_transcriber(monkeypatch, transcriber)

    with pytest.raises(stt_service.SttDisabled):
        stt_service.transcribe_upload(io.BytesIO(_wav_bytes(0.2)), "audio/wav")
    assert transcriber.calls == []
    assert list(temp_dir.iterdir()) == []


def test_warm_up_delegates_to_the_engine(monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(config, "STT_ENABLED", True)
    monkeypatch.setattr(
        "obsidian_ai_hub.stt.service.warm_up_engine", lambda: calls.append(True)
    )

    stt_service.warm_up()

    assert calls == [True]


def test_warm_up_is_disabled_with_stt(monkeypatch):
    monkeypatch.setattr(config, "STT_ENABLED", False)

    with pytest.raises(stt_service.SttDisabled):
        stt_service.warm_up()
