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
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from obsidian_ai_hub.stt import service as stt_service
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
