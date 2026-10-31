"""Local text-to-speech for agent messages.

The browser cannot attach a Bearer token to an ``<audio src>`` request, so it
streams this endpoint with ``fetch`` and feeds the chunks to MediaSource. The
message body is never supplied by the client: ``agent_messages.content`` is the
single source of truth.

See ``docs/tts/specification.md``.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from obsidian_ai_hub.tts import cache as tts_cache
from obsidian_ai_hub.tts import service as tts_service
from obsidian_ai_hub.tts.engine import (
    TtsConfigError,
    TtsEngineError,
    TtsEngineTimeout,
    build_engine,
)
from obsidian_ai_hub.tts.normalize import NORM_VERSION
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
    }


@router.get("/tts/status")
def tts_status() -> dict[str, object]:
    return {
        "enabled": bool(config.TTS_ENABLED),
        "provider": str(getattr(config, "TTS_PROVIDER", "mlx_audio") or "mlx_audio"),
        "norm_version": NORM_VERSION,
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

    if plan.cache_hit:
        # Open the file before committing to a 200 + "hit": if it was evicted in
        # the meantime, fall through to synthesis so engine errors still map to
        # 502/504 and the header reflects what actually happened.
        handle = tts_service.open_cached(plan)
        if handle is not None:
            return StreamingResponse(
                tts_service.stream_cached(handle),
                media_type="audio/mpeg",
                headers=_speech_headers(cache_hit=True),
            )

    try:
        stream = tts_service.SpeechStream(plan, build_engine())
        # Pull the first chunk before the response starts so engine problems
        # still reach the client as HTTP errors instead of a silent body.
        await stream.start()
    except TtsConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="tts provider is not configured",
        ) from exc
    except TtsEngineTimeout as exc:
        logger.warning("TTS timed out for %s: %s", message_id, exc)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="tts engine timed out"
        ) from exc
    except TtsEngineError as exc:
        logger.warning("TTS engine failed for %s: %s", message_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="tts engine unavailable"
        ) from exc

    return StreamingResponse(
        stream.chunks(),
        media_type="audio/mpeg",
        headers=_speech_headers(cache_hit=False),
    )
