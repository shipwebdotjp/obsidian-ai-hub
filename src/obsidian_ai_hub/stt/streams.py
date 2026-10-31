"""In-memory progressive transcription sessions for the agent composer.

The browser sends 16 kHz mono PCM while it records. This module keeps the audio
in memory only, cuts it at silence, transcribes the finished pieces, and returns
the running text. On stop, only the remaining tail has to be transcribed.

Nothing here is persisted: streams expire after ``TTL_SECONDS`` and are removed
on finish/discard. See ``docs/voice/roadmap.md`` P2.
"""

from __future__ import annotations

import logging
import math
import os
import tempfile
import threading
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from obsidian_ai_hub.stt.engine import (
    SttEngineError,
    SttEngineTimeout,
    build_transcriber,
)
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
BYTES_PER_SAMPLE = 2
FRAME_SAMPLES = 320  # 20 ms
FRAME_BYTES = FRAME_SAMPLES * BYTES_PER_SAMPLE

# Silence long enough to end a segment, and the forced cut for non-stop speech.
SILENCE_SAMPLES = int(0.35 * SAMPLE_RATE)
PAD_SAMPLES = int(0.12 * SAMPLE_RATE)
MAX_SEGMENT_SAMPLES = int(6.0 * SAMPLE_RATE)
MIN_TAIL_SAMPLES = int(0.12 * SAMPLE_RATE)

# Simple energy VAD. Quiet rooms sit far below this; normal speech is well above.
VOICE_RMS_THRESHOLD = 250.0

TTL_SECONDS = 60.0
MAX_STREAMS = 4
MAX_PROMPT_CHARS = 200


class StreamNotFound(LookupError):
    """The stream does not exist (unknown or already finished)."""


class StreamExpired(LookupError):
    """The stream was idle for too long and has been dropped."""


class StreamCapacity(RuntimeError):
    """Too many concurrent streams in this process."""


class StreamTooLarge(ValueError):
    """The recording exceeds the configured maximum duration."""


@dataclass
class PartialResult:
    text: str
    revision: int


@dataclass
class FinalResult:
    text: str
    revision: int
    final: bool


@dataclass
class _Stream:
    stream_id: str
    session_id: str
    created_at: float
    last_used: float
    pcm: bytearray = field(default_factory=bytearray)
    processed_samples: int = 0
    committed: str = ""
    revision: int = 0
    pending_byte: bytes = b""
    lock: threading.Lock = field(default_factory=threading.Lock)


_STREAMS: dict[str, _Stream] = {}
_STREAMS_LOCK = threading.Lock()


def _temp_dir() -> Optional[Path]:
    from obsidian_ai_hub.stt import service

    return service.TEMP_DIR


def _max_samples() -> int:
    return int(config.STT_MAX_DURATION_SECONDS) * SAMPLE_RATE


def create_stream(session_id: str) -> dict[str, object]:
    """Open one in-memory stream bound to *session_id*."""
    now = time.monotonic()
    purge_expired(now)
    stream_id = f"stt_{uuid.uuid4().hex}"
    with _STREAMS_LOCK:
        if len(_STREAMS) >= MAX_STREAMS:
            raise StreamCapacity("too many transcription streams")
        _STREAMS[stream_id] = _Stream(
            stream_id=stream_id,
            session_id=session_id,
            created_at=now,
            last_used=now,
        )
    return {
        "stream_id": stream_id,
        # Wall-clock hint for the client; server expiry uses monotonic time.
        "expires_at": time.time() + TTL_SECONDS,
        "ttl_seconds": TTL_SECONDS,
        "sample_rate": SAMPLE_RATE,
    }


def discard_stream(stream_id: str) -> None:
    with _STREAMS_LOCK:
        _STREAMS.pop(stream_id, None)


def purge_expired(now: Optional[float] = None) -> int:
    """Drop idle streams and their audio. Returns how many were removed."""
    cutoff = (now if now is not None else time.monotonic()) - TTL_SECONDS
    with _STREAMS_LOCK:
        expired = [
            stream_id
            for stream_id, stream in _STREAMS.items()
            if stream.last_used < cutoff
        ]
        for stream_id in expired:
            _STREAMS.pop(stream_id, None)
    if expired:
        logger.info("Dropped %d expired STT stream(s)", len(expired))
    return len(expired)


def reset_streams() -> None:
    """Drop every stream (tests and shutdown)."""
    with _STREAMS_LOCK:
        _STREAMS.clear()


def _get(stream_id: str) -> _Stream:
    with _STREAMS_LOCK:
        stream = _STREAMS.get(stream_id)
    if stream is None:
        raise StreamNotFound("stream not found")
    if time.monotonic() - stream.last_used > TTL_SECONDS:
        discard_stream(stream_id)
        raise StreamExpired("stream expired")
    return stream


def _frame_rms(pcm: bytes, offset: int) -> float:
    end = min(offset + FRAME_BYTES, len(pcm))
    if end <= offset:
        return 0.0
    total = 0.0
    count = 0
    for index in range(offset, end - 1, 2):
        value = int.from_bytes(pcm[index : index + 2], "little", signed=True)
        total += value * value
        count += 1
    if count == 0:
        return 0.0
    return math.sqrt(total / count)


def _next_segment(
    pcm: bytearray, start_sample: int, total_samples: int
) -> Optional[tuple[int, int]]:
    """Return the next silence-terminated (start, end) sample range.

    ``None`` means the current speech either has not started or is still open
    (no silence long enough yet).
    """
    start_byte = start_sample * BYTES_PER_SAMPLE
    frame_start: Optional[int] = None
    last_voice_end = 0
    silence = 0
    index = start_byte
    while index + FRAME_BYTES <= len(pcm):
        sample = index // BYTES_PER_SAMPLE
        if sample >= total_samples:
            break
        rms = _frame_rms(pcm, index)
        if rms >= VOICE_RMS_THRESHOLD:
            if frame_start is None:
                frame_start = sample
            last_voice_end = sample + FRAME_SAMPLES
            silence = 0
        elif frame_start is not None:
            silence += FRAME_SAMPLES
        if frame_start is not None:
            if silence >= SILENCE_SAMPLES:
                end = min(last_voice_end + PAD_SAMPLES, total_samples)
                return frame_start, end
            if last_voice_end - frame_start >= MAX_SEGMENT_SAMPLES:
                return frame_start, min(sample + FRAME_SAMPLES, total_samples)
        index += FRAME_BYTES
    return None


def _write_wav(pcm: bytes) -> Path:
    fd, name = tempfile.mkstemp(
        prefix="obsidian-stt-stream-", suffix=".wav", dir=_temp_dir()
    )
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            with wave.open(handle, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(BYTES_PER_SAMPLE)
                wav.setframerate(SAMPLE_RATE)
                wav.writeframes(pcm)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _transcribe_pcm(pcm: bytes, prompt: str) -> str:
    """Transcribe one PCM slice through the configured provider."""
    path = _write_wav(pcm)
    started = time.perf_counter()
    try:
        return build_transcriber().transcribe(
            path, "audio/wav", prompt=prompt or None
        )
    finally:
        path.unlink(missing_ok=True)
        seconds = len(pcm) / (SAMPLE_RATE * BYTES_PER_SAMPLE)
        logger.info(
            "STT stream segment: audio=%.2fs inference=%.0fms provider=%s model=%s",
            seconds,
            (time.perf_counter() - started) * 1000,
            getattr(config, "STT_PROVIDER", "?"),
            getattr(config, "STT_MODEL", "?"),
        )


def _is_cjk(character: str) -> bool:
    return ord(character) >= 0x2E80


def _append_text(previous: str, text: str) -> str:
    """Join two windows without losing word boundaries in Latin text."""
    text = text.strip()
    if not text:
        return previous
    if not previous:
        return text
    last = previous[-1]
    first = text[0]
    if _is_cjk(last) and _is_cjk(first):
        return previous + text
    if last in ".!?;:," or first in ".!?;:,":
        return f"{previous} {text}"
    if (
        last.isascii()
        and last.isalnum()
        and first.isascii()
        and first.isalnum()
    ):
        return f"{previous} {text}"
    return previous + text


def _prompt(stream: _Stream) -> str:
    return stream.committed[-MAX_PROMPT_CHARS:]


def _commit_ready_segments(stream: _Stream, total_samples: int) -> None:
    """Transcribe every complete segment; leaves an unfinished tail alone."""
    while True:
        segment = _next_segment(stream.pcm, stream.processed_samples, total_samples)
        if segment is None:
            return
        start, end = segment
        if end <= start:
            return
        text = _transcribe_pcm(
            bytes(stream.pcm[start * BYTES_PER_SAMPLE : end * BYTES_PER_SAMPLE]),
            _prompt(stream),
        )
        stream.committed = _append_text(stream.committed, text)
        stream.processed_samples = end
        stream.revision += 1


def append_chunk(stream_id: str, pcm: bytes) -> PartialResult:
    """Append PCM and transcribe any newly completed segments."""
    stream = _get(stream_id)
    with stream.lock:
        data = stream.pending_byte + pcm
        if len(data) % BYTES_PER_SAMPLE:
            # Keep half a sample for the next request instead of shifting
            # every later sample by one byte.
            stream.pending_byte = data[-1:]
            data = data[:-1]
        else:
            stream.pending_byte = b""
        stream.pcm.extend(data)
        total_samples = len(stream.pcm) // BYTES_PER_SAMPLE
        if total_samples > _max_samples():
            # Drop the whole stream: keeping a cleared buffer with stale
            # processed_samples/revision would leave a stream that can never
            # finish, and it would hold one of the MAX_STREAMS slots until TTL.
            discard_stream(stream_id)
            raise StreamTooLarge("recording exceeds the duration limit")
        # A long inference must not make an actively-used stream look idle.
        stream.last_used = time.monotonic()
        try:
            _commit_ready_segments(stream, total_samples)
        finally:
            stream.last_used = time.monotonic()
        return PartialResult(text=stream.committed.strip(), revision=stream.revision)


def finish_stream(stream_id: str) -> FinalResult:
    """Transcribe the remaining tail and close the stream.

    If only the tail fails, the committed text is returned with ``final=False``
    so the caller can keep it without sending an incomplete message.
    """
    stream = _get(stream_id)
    try:
        with stream.lock:
            total_samples = len(stream.pcm) // BYTES_PER_SAMPLE
            final = True
            if total_samples - stream.processed_samples >= MIN_TAIL_SAMPLES:
                tail = bytes(
                    stream.pcm[stream.processed_samples * BYTES_PER_SAMPLE :]
                )
                try:
                    text = _transcribe_pcm(tail, _prompt(stream))
                except (SttEngineError, SttEngineTimeout):
                    logger.warning("STT stream tail failed for %s", stream_id)
                    final = False
                else:
                    stream.committed = _append_text(stream.committed, text)
                    stream.processed_samples = total_samples
                    stream.revision += 1
            text = stream.committed.strip()
            revision = stream.revision
    finally:
        # Any exit from finish (success, config error, temp-file failure) must
        # release the MAX_STREAMS slot; the client falls back to the batch path.
        discard_stream(stream_id)
    return FinalResult(text=text, revision=revision, final=final)

