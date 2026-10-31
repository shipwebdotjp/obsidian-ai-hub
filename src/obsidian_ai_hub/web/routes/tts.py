"""Local text-to-speech for agent messages and progressive playback.

The browser cannot attach a Bearer token to an ``<audio src>`` request, so it
streams these endpoints with ``fetch`` and feeds the chunks to MediaSource.
Message bodies are never supplied by the client: ``agent_messages.content`` is
the single source of truth for the message endpoint. The text endpoint only
takes streamed text that is not (yet) a message, and never stores it.

Audio is cached per sentence-sized segment, so message playback and progressive
playback share entries. See ``docs/tts/specification.md``.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from obsidian_ai_hub.tts import cache as tts_cache
from obsidian_ai_hub.tts import service as tts_service
from obsidian_ai_hub.tts.engine import (
    TtsConfigError,
    TtsEngineError,
    TtsEngineTimeout,
    build_engine,
)
from obsidian_ai_hub.tts.normalize import NORM_VERSION, SEGMENT_VERSION
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.routes.deps import require_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_bearer_token)])


def _speech_headers(cache_hit: bool) -> dict[str, str]:
    return {
        # The server-side cache is the only cache; clients must not keep audio.
        "Cache-Control": "no-store",
        "X-TTS-Cache": "hit" if cache_hit else "miss",
        "X-TTS-Norm-Version": NORM_VERSION,
        "X-TTS-Segment-Version": SEGMENT_VERSION,
    }


async def _start_stream(
    plan: tts_service.SpeechPlan, label: str
) -> tts_service.SpeechStream:
    """Initialize a stream, mapping engine failures to HTTP before the body."""
    try:
        stream = tts_service.SpeechStream(plan, build_engine())
        # Pull the first chunk before the response starts so engine problems
        # still reach the client as HTTP errors instead of a silent body.
        await stream.start()
        return stream
    except TtsConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tts provider is not configured",
        ) from exc
    except TtsEngineTimeout as exc:
        logger.warning("TTS timed out for %s: %s", label, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="tts engine timed out"
        ) from exc
    except TtsEngineError as exc:
        logger.warning("TTS engine failed for %s: %s", label, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="tts engine unavailable"
        ) from exc


@router.get("/tts/status")
def tts_status() -> dict[str, object]:
    return {
        "enabled": bool(config.TTS_ENABLED),
        "provider": str(getattr(config, "TTS_PROVIDER", "mlx_audio") or "mlx_audio"),
        "norm_version": NORM_VERSION,
        "segment_version": SEGMENT_VERSION,
        "max_chars": int(config.TTS_MAX_CHARS),
    }


@router.post("/agent-sessions/{session_id}/messages/{message_id}/speech")
async def speak_message(session_id: str, message_id: str) -> StreamingResponse:
    try:
        plan = tts_service.prepare(session_id, message_id)
    except tts_service.TtsDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="tts is disabled"
        ) from exc
    except tts_service.SpeechMessageNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="message not found"
        ) from exc
    except tts_service.SpeechMessageNotAssistant as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="only assistant messages can be spoken",
        ) from exc
    except tts_service.SpeechNotSpeakable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="no speakable text"
        ) from exc
    except tts_cache.TtsCacheUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="tts cache is not configured",
        ) from exc
    except TtsConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tts provider is not configured",
        ) from exc

    stream = await _start_stream(plan, f"message {message_id}")
    return StreamingResponse(
        stream.chunks(),
        media_type="audio/mpeg",
        headers=_speech_headers(cache_hit=plan.cache_hit),
    )


class TtsSpeechRequest(BaseModel):
    text: str


@router.post("/tts/speech")
async def speak_text(req: TtsSpeechRequest) -> StreamingResponse:
    """Synthesize client text (progressive playback).

    No message is read or written: this is the text entry reserved in the TTS
    specification, using the same normalization, segmentation and cache keys as
    message playback. The body is not persisted.
    """
    raw = req.text
    if not raw.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="text must not be empty"
        )
    if len(raw) > int(config.TTS_MAX_CHARS):
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="text exceeds the limit",
        )
    try:
        plan = tts_service.prepare_text(raw)
    except tts_service.TtsDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="tts is disabled"
        ) from exc
    except tts_service.SpeechNotSpeakable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="no speakable text"
        ) from exc
    except tts_cache.TtsCacheUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="tts cache is not configured",
        ) from exc
    except TtsConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tts provider is not configured",
        ) from exc

    stream = await _start_stream(plan, "text")
    return StreamingResponse(
        stream.chunks(),
        media_type="audio/mpeg",
        headers=_speech_headers(cache_hit=plan.cache_hit),
    )
