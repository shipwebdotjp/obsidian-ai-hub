"""Speech-to-text endpoint for the agent composer.

The endpoint returns plain text. It never creates a run, a message, a media
row, or an audio file: the composer attaches the transcript to the existing
message and the existing run API stores it.

See ``docs/stt/specification.md``.
"""

from __future__ import annotations

import logging
from typing import Optional

import anyio
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel

from obsidian_ai_hub.stt import service as stt_service
from obsidian_ai_hub.stt import streams as stt_streams
from obsidian_ai_hub.stt.engine import (
    SttConfigError,
    configured_provider,
)
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.routes.deps import require_bearer_token
from obsidian_ai_hub.web.services import agents as agent_service

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_bearer_token)])


@router.get("/stt/status")
def stt_status() -> dict[str, object]:
    """Non-secret limits the composer needs before recording."""
    try:
        provider = configured_provider()
    except SttConfigError:
        # Surface the misconfiguration instead of pretending local_whisper
        # works: the composer would otherwise offer a mic that always fails.
        provider = str(getattr(config, "STT_PROVIDER", "") or "").strip().lower()
    return {
        "enabled": bool(config.STT_ENABLED),
        "provider": provider,
        "max_upload_bytes": int(config.STT_MAX_UPLOAD_BYTES),
        "max_duration_seconds": int(config.STT_MAX_DURATION_SECONDS),
    }


@router.post("/stt/warmup")
async def stt_warmup() -> dict[str, object]:
    """Load the local model ahead of the first recording.

    Called fire-and-forget when the mic opens. No audio is sent and nothing is
    persisted; a remote provider is a no-op. Failures are surfaced to the
    client, which ignores them: the next transcription reports the real error.
    """
    try:
        await anyio.to_thread.run_sync(stt_service.warm_up)
    except stt_service.SttDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stt is disabled"
        ) from exc
    except SttConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt provider is not configured",
        ) from exc
    except stt_service.SttEngineError as exc:
        logger.warning("STT warmup failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="stt engine unavailable"
        ) from exc
    return {"ready": True}


# --- Progressive transcription (docs/voice/roadmap.md P2) ---

MAX_CHUNK_BYTES = 1_000_000


class CreateSttStreamRequest(BaseModel):
    session_id: str


@router.post("/stt/streams", status_code=status.HTTP_201_CREATED)
def create_stt_stream(req: CreateSttStreamRequest) -> dict[str, object]:
    if not config.STT_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stt is disabled"
        )
    try:
        configured_provider()
    except SttConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt provider is not configured",
        ) from exc
    try:
        agent_service.get_session_detail(req.session_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="session not found"
        ) from exc
    try:
        return stt_streams.create_stream(req.session_id)
    except stt_streams.StreamCapacity as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many transcription streams",
        ) from exc


@router.post("/stt/streams/{stream_id}/chunks")
async def append_stt_chunk(stream_id: str, request: Request) -> dict[str, object]:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_CHUNK_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="chunk exceeds the size limit",
        )
    # Read incrementally: a missing or lying Content-Length must not let the
    # request buffer an unbounded body before the size check.
    body = bytearray()
    async for part in request.stream():
        body.extend(part)
        if len(body) > MAX_CHUNK_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="chunk exceeds the size limit",
            )
    try:
        result = await anyio.to_thread.run_sync(
            stt_streams.append_chunk, stream_id, bytes(body)
        )
    except stt_streams.StreamNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="stream not found"
        ) from exc
    except stt_streams.StreamExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail="stream expired"
        ) from exc
    except stt_streams.StreamTooLarge as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        ) from exc
    except SttConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt provider is not configured",
        ) from exc
    except stt_service.SttEngineTimeout as exc:
        logger.warning("STT stream timed out for %s: %s", stream_id, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="stt engine timed out"
        ) from exc
    except stt_service.SttEngineError as exc:
        logger.warning("STT stream failed for %s: %s", stream_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="stt engine unavailable"
        ) from exc
    return {"text": result.text, "revision": result.revision}


@router.post("/stt/streams/{stream_id}/finish")
async def finish_stt_stream(stream_id: str) -> dict[str, object]:
    try:
        result = await anyio.to_thread.run_sync(stt_streams.finish_stream, stream_id)
    except stt_streams.StreamNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="stream not found"
        ) from exc
    except stt_streams.StreamExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail="stream expired"
        ) from exc
    except SttConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt provider is not configured",
        ) from exc
    except stt_service.SttEngineTimeout as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="stt engine timed out"
        ) from exc
    except stt_service.SttEngineError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="stt engine unavailable"
        ) from exc
    if result.final and not result.text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="no speech detected",
        )
    return {"text": result.text, "revision": result.revision, "final": result.final}


@router.delete("/stt/streams/{stream_id}", status_code=status.HTTP_204_NO_CONTENT)
def discard_stt_stream(stream_id: str) -> None:
    stt_streams.discard_stream(stream_id)


@router.post("/agent-sessions/{session_id}/audio-transcriptions")
async def transcribe_audio(
    session_id: str,
    audio: UploadFile = File(..., description="Recorded audio (mp4/webm/mpeg/wav)"),
) -> dict[str, str]:
    try:
        agent_service.get_session_detail(session_id)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="session not found"
        ) from exc

    max_bytes = int(config.STT_MAX_UPLOAD_BYTES)
    declared_size: Optional[int] = getattr(audio, "size", None)
    if declared_size is not None and declared_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="audio exceeds the size limit",
        )

    try:
        text = await anyio.to_thread.run_sync(
            stt_service.transcribe_upload, audio.file, audio.content_type
        )
    except stt_service.SttDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stt is disabled"
        ) from exc
    except stt_service.SttToolUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt requires ffprobe",
        ) from exc
    except SttConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stt provider is not configured",
        ) from exc
    except stt_service.SttAudioTooLarge as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        ) from exc
    except stt_service.SttInvalidAudio as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except stt_service.SttEmptyTranscript as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except stt_service.SttEngineTimeout as exc:
        logger.warning("STT timed out for session %s: %s", session_id, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="stt engine timed out"
        ) from exc
    except stt_service.SttEngineError as exc:
        logger.warning("STT engine failed for session %s: %s", session_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="stt engine unavailable"
        ) from exc

    return {"text": text}
