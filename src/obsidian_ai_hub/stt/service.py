"""Turn one uploaded recording into a transcript.

Nothing here is persisted. The audio is written to a server-generated temporary
file, transcribed, and removed on every exit path; the transcript is returned
to the browser and stored only when the user confirms the message through the
existing agent run API.

Operation-scenario contract (see ``docs/development-quality-playbook.md``):

| 段階 | 入力と正本 | 識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 受信 | multipart の ``audio`` と ``session_id`` | ``session_id``（存在確認のみ） | なし | 検証 | 未知セッションは 404 | なし |
| 形式・サイズ | 宣言 MIME とストリーム | — | なし | 一時化 | 許可外 MIME・0 バイト・上限超過は provider 前に停止 | なし |
| 一時化 | 検証済みストリーム | サーバー生成名 | 一時ファイル | ffprobe | ``finally`` で必ず削除 | 一時ファイル書込み・削除 |
| 時間・デコード | 一時ファイル | — | なし | VAD / 文字起こし | 5 分超過・デコード不能・発話なしは provider 前に停止 | なし |
| 文字起こし | 発話区間だけの一時 WAV | — | 一時ファイル | 応答 | 空・timeout・上流失敗ではテキストを返さない | remote 選択時のみ音声送信 |
| 応答 | 生テキスト | — | なし | ブラウザの draft | 失敗時は draft を変更しない | なし |
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import BinaryIO, Optional

import anyio

from obsidian_ai_hub.stt import vad
from obsidian_ai_hub.stt.engine import (
    MIME_EXTENSIONS,
    SttEngineError,
    SttEngineTimeout,
    build_transcriber,
    release_if_idle,
    warm_up as warm_up_engine,
)
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

READ_CHUNK_BYTES = 256 * 1024
PROBE_TIMEOUT_SECONDS = 30
DECODE_TIMEOUT_SECONDS = 60
REAPER_INTERVAL_SECONDS = 60

# Tests point this at a temporary directory to assert cleanup.
TEMP_DIR: Optional[Path] = None


class SttDisabled(RuntimeError):
    """STT is turned off in configuration."""


class SttInvalidAudio(ValueError):
    """The upload is not a supported, decodable recording."""


class SttAudioTooLarge(ValueError):
    """The upload exceeds the size or duration limit."""


class SttEmptyTranscript(ValueError):
    """The provider returned no speech."""


class SttToolUnavailable(RuntimeError):
    """A required local tool (ffprobe) is not installed."""


def normalize_mime_type(raw: Optional[str]) -> str:
    """Strip parameters from a Content-Type (``audio/webm;codecs=opus``)."""
    return str(raw or "").split(";", 1)[0].strip().lower()


def _ffprobe_path() -> str:
    path = shutil.which("ffprobe")
    if not path:
        raise SttToolUnavailable("ffprobe is not installed")
    return path


def _ffmpeg_path() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise SttToolUnavailable("ffmpeg is not installed")
    return path


def decode_pcm(audio_path: Path) -> bytes:
    """Decode *audio_path* to 16 kHz mono s16le PCM for the energy VAD.

    Whisper's own loader shells out to ffmpeg, so this adds no new runtime
    requirement. A failure here is a decode failure, not a provider failure.
    """
    try:
        completed = subprocess.run(
            [
                _ffmpeg_path(),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(audio_path),
                "-f",
                "s16le",
                "-ac",
                "1",
                "-ar",
                str(vad.SAMPLE_RATE),
                "-",
            ],
            capture_output=True,
            timeout=DECODE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise SttInvalidAudio("audio decode timed out") from None
    if completed.returncode != 0:
        raise SttInvalidAudio("audio could not be decoded")
    if not completed.stdout:
        raise SttInvalidAudio("audio is empty")
    return completed.stdout


def probe_duration(audio_path: Path) -> float:
    """Return the container duration in seconds, validating decodability."""
    try:
        completed = subprocess.run(
            [
                _ffprobe_path(),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nokey=1:noprint_wrappers=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise SttInvalidAudio("audio probe timed out") from None
    if completed.returncode != 0:
        raise SttInvalidAudio("audio could not be decoded")
    try:
        duration = float(completed.stdout.strip().splitlines()[0])
    except (IndexError, ValueError):
        raise SttInvalidAudio("audio duration is unknown") from None
    if duration <= 0:
        raise SttInvalidAudio("audio duration is zero")
    return duration


def save_upload(stream: BinaryIO, mime_type: str, max_bytes: int) -> Path:
    """Copy *stream* into a server-named temporary file, enforcing *max_bytes*."""
    suffix = MIME_EXTENSIONS[mime_type]
    fd, name = tempfile.mkstemp(prefix="obsidian-stt-", suffix=suffix, dir=TEMP_DIR)
    path = Path(name)
    try:
        total = 0
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = stream.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise SttAudioTooLarge("audio exceeds the size limit")
                out.write(chunk)
        if total == 0:
            raise SttInvalidAudio("audio is empty")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def warm_up() -> None:
    """Prepare the STT engine (local model load) without sending any audio."""
    if not config.STT_ENABLED:
        raise SttDisabled("stt is disabled")
    warm_up_engine()


def transcribe_upload(stream: BinaryIO, content_type: Optional[str]) -> str:
    """Validate one upload and return its transcript. Never persists audio."""
    if not config.STT_ENABLED:
        raise SttDisabled("stt is disabled")

    mime_type = normalize_mime_type(content_type)
    if mime_type not in MIME_EXTENSIONS:
        raise SttInvalidAudio("unsupported audio type")

    started = time.perf_counter()
    audio_path = save_upload(stream, mime_type, int(config.STT_MAX_UPLOAD_BYTES))
    saved = time.perf_counter()
    try:
        duration = probe_duration(audio_path)
        probed = time.perf_counter()
        if duration > int(config.STT_MAX_DURATION_SECONDS):
            raise SttAudioTooLarge("audio exceeds the duration limit")
        pcm = decode_pcm(audio_path)
        decoded = time.perf_counter()
        span = vad.speech_span(pcm)
        if span is None:
            # Never hand a silent upload to the provider: that is the input
            # Whisper answers with "ご視聴ありがとうございました".
            raise SttEmptyTranscript("no speech detected")
        start, end = span
        trimmed_path = vad.write_wav(
            pcm[start * vad.BYTES_PER_SAMPLE : end * vad.BYTES_PER_SAMPLE], TEMP_DIR
        )
        try:
            text = build_transcriber().transcribe(trimmed_path, "audio/wav")
        finally:
            trimmed_path.unlink(missing_ok=True)
        inferred = time.perf_counter()
    finally:
        audio_path.unlink(missing_ok=True)

    text = text.strip()
    if not text:
        raise SttEmptyTranscript("no speech detected")
    # Operational timing (never the transcript): audio length, where the time
    # went, and the real-time factor used to judge progressive transcription.
    inference_seconds = inferred - decoded
    logger.info(
        "STT transcription: audio=%.2fs upload=%.0fms probe=%.0fms decode=%.0fms "
        "inference=%.0fms rtf=%.2f provider=%s model=%s",
        duration,
        (saved - started) * 1000,
        (probed - saved) * 1000,
        (decoded - probed) * 1000,
        inference_seconds * 1000,
        inference_seconds / duration if duration else 0.0,
        getattr(config, "STT_PROVIDER", "?"),
        getattr(config, "STT_MODEL", "?"),
    )
    return text


async def _reaper_loop() -> None:
    while True:
        await asyncio.sleep(REAPER_INTERVAL_SECONDS)
        try:
            await anyio.to_thread.run_sync(
                release_if_idle, int(config.STT_IDLE_UNLOAD_SECONDS)
            )
        except Exception:  # noqa: BLE001 - the reaper must outlive one failure
            logger.warning("STT idle unload failed", exc_info=True)
        try:
            from obsidian_ai_hub.stt import streams

            streams.purge_expired()
        except Exception:  # noqa: BLE001 - never stop the reaper for this
            logger.warning("STT stream purge failed", exc_info=True)


@asynccontextmanager
async def reaper_lifespan():
    """Release the idle local model while the Web server runs."""
    task = asyncio.create_task(_reaper_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


__all__ = [
    "SttAudioTooLarge",
    "SttDisabled",
    "SttEmptyTranscript",
    "SttEngineError",
    "SttEngineTimeout",
    "SttInvalidAudio",
    "SttToolUnavailable",
    "decode_pcm",
    "probe_duration",
    "reaper_lifespan",
    "save_upload",
    "transcribe_upload",
    "warm_up",
]
