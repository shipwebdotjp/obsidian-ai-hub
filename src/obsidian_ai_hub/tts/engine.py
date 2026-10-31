"""Client for the local ``mlx_audio.server`` speech endpoint.

The TTS server is a separate process (its own uv tool venv and Python) that is
never exposed beyond loopback. This module is the only place that knows its
HTTP shape, so tests can substitute a fake engine without touching the service
or the route.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional, Protocol, runtime_checkable

import httpx

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

SPEECH_PATH = "/v1/audio/speech"
WARMUP_PATH = "/v1/models"


class TtsEngineError(RuntimeError):
    """The speech engine could not be reached or refused the request."""


class TtsEngineTimeout(TtsEngineError):
    """The engine did not produce the first audio chunk in time."""


@dataclass(frozen=True)
class EngineIdentity:
    """Values that identify a synthesized result for caching."""

    engine: str
    model: str
    voice: str


@runtime_checkable
class SpeechEngine(Protocol):
    identity: EngineIdentity

    def stream(self, text: str) -> AsyncIterator[bytes]:
        """Yield encoded audio chunks for *text*."""
        ...


class MlxAudioEngine:
    """Speaks through ``POST /v1/audio/speech`` of the local engine server."""

    def __init__(
        self,
        *,
        base_url: str,
        identity: EngineIdentity,
        lang_code: str = "j",
        ref_audio: Optional[str] = None,
        ref_text: Optional[str] = None,
        first_chunk_timeout: float = 10.0,
        request_timeout: float = 120.0,
        speed: float = 1.0,
        stream: bool = True,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self.identity = identity
        self._lang_code = lang_code
        self._ref_audio = ref_audio
        self._ref_text = ref_text
        self._first_chunk_timeout = first_chunk_timeout
        self._request_timeout = request_timeout
        self._speed = speed
        self._stream = stream

    def _payload(self, text: str) -> dict:
        payload: dict = {
            "model": self.identity.model,
            "input": text,
            # Generation speed stays 1.0; playback rate is applied in the browser
            # so one cached file serves every listening speed.
            "speed": self._speed,
            "voice": self.identity.voice,
            "lang_code": self._lang_code,
            "response_format": "mp3",
            "stream": self._stream,
        }
        if self._ref_audio:
            payload["ref_audio"] = self._ref_audio
        if self._ref_text:
            payload["ref_text"] = self._ref_text
        return payload

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        timeout = httpx.Timeout(
            self._request_timeout, connect=min(self._first_chunk_timeout, 10.0)
        )
        url = f"{self._base_url}{SPEECH_PATH}"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, json=self._payload(text)) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "replace")
                        raise TtsEngineError(
                            f"speech engine returned {response.status_code}: {body[:500]}"
                        )
                    iterator = response.aiter_bytes()
                    try:
                        async with asyncio.timeout(self._first_chunk_timeout):
                            first = await iterator.__anext__()
                    except StopAsyncIteration:
                        raise TtsEngineError("speech engine returned no audio") from None
                    except TimeoutError:
                        raise TtsEngineTimeout(
                            "speech engine produced no audio within "
                            f"{self._first_chunk_timeout:.0f}s"
                        ) from None
                    if first:
                        yield first
                    async for chunk in iterator:
                        if chunk:
                            yield chunk
        except httpx.TimeoutException as exc:
            raise TtsEngineTimeout(f"speech engine timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise TtsEngineError(f"speech engine unavailable: {exc}") from exc


async def warm_up(identity: EngineIdentity) -> bool:
    """Load *identity*'s model so the first user press is not the slow one."""
    url = f"{config.TTS_BASE_URL.rstrip('/')}{WARMUP_PATH}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            response = await client.post(url, json={"model": identity.model})
        if response.status_code >= 400:
            logger.warning(
                "TTS warm-up returned %s: %s",
                response.status_code,
                response.text[:200],
            )
            return False
        return True
    except httpx.HTTPError:
        logger.warning("TTS warm-up failed", exc_info=True)
        return False


def engine_identity() -> EngineIdentity:
    configured = str(getattr(config, "TTS_ENGINE", "kokoro") or "kokoro").strip().lower()
    if configured == "irodori":
        return EngineIdentity(
            engine="irodori",
            model=str(config.TTS_IRODORI_MODEL),
            voice=str(config.TTS_IRODORI_REF_AUDIO or "default"),
        )
    return EngineIdentity(
        engine="kokoro",
        model=str(config.TTS_KOKORO_MODEL),
        voice=str(config.TTS_KOKORO_VOICE),
    )


def build_engine() -> SpeechEngine:
    """Create the engine described by configuration."""
    identity = engine_identity()
    if identity.engine == "irodori":
        return MlxAudioEngine(
            base_url=str(config.TTS_BASE_URL),
            identity=identity,
            # Irodori-TTS has no streaming implementation in mlx-audio yet, so
            # the response arrives as one complete file.
            stream=False,
            ref_audio=config.TTS_IRODORI_REF_AUDIO,
            ref_text=config.TTS_IRODORI_REF_TEXT,
            first_chunk_timeout=float(config.TTS_FIRST_CHUNK_TIMEOUT_SECONDS),
            request_timeout=float(config.TTS_REQUEST_TIMEOUT_SECONDS),
        )
    return MlxAudioEngine(
        base_url=str(config.TTS_BASE_URL),
        identity=identity,
        lang_code=str(config.TTS_KOKORO_LANG_CODE),
        first_chunk_timeout=float(config.TTS_FIRST_CHUNK_TIMEOUT_SECONDS),
        request_timeout=float(config.TTS_REQUEST_TIMEOUT_SECONDS),
    )
