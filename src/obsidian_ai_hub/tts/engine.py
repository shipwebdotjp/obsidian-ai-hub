"""Clients for the configured speech provider.

Two providers are supported:

- ``mlx_audio`` (default): the local ``mlx_audio.server`` process. Its HTTP
  shape is ``POST {base_url}/v1/audio/speech`` and it is unauthenticated.
- ``openai_compatible``: any OpenAI-compatible ``POST {base_url}/audio/speech``
  endpoint. ``base_url`` includes the API version (for example ``/v1``).

Both implementations share the same streaming and timeout handling so the
service and the HTTP route do not need to know which provider is in use.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

SPEECH_PATH = "/v1/audio/speech"
OPENAI_SPEECH_PATH = "/audio/speech"
WARMUP_PATH = "/v1/models"

PROVIDER_MLX_AUDIO = "mlx_audio"
PROVIDER_OPENAI_COMPATIBLE = "openai_compatible"
SUPPORTED_PROVIDERS = {PROVIDER_MLX_AUDIO, PROVIDER_OPENAI_COMPATIBLE}


class TtsConfigError(RuntimeError):
    """The configured provider or endpoint is not usable."""


class TtsEngineError(RuntimeError):
    """The speech engine could not be reached or refused the request."""


class TtsEngineTimeout(TtsEngineError):
    """The engine did not produce the first audio chunk in time."""


@dataclass(frozen=True)
class EngineIdentity:
    """Non-secret values that identify a synthesized result for caching.

    The API key is deliberately absent: rotating a credential must not change
    which cached audio is served.
    """

    engine: str
    model: str
    voice: str
    provider: str = PROVIDER_MLX_AUDIO
    endpoint: str = ""
    settings: str = ""


@runtime_checkable
class SpeechEngine(Protocol):
    identity: EngineIdentity

    def stream(self, text: str) -> AsyncIterator[bytes]:
        """Yield encoded audio chunks for *text*."""
        ...


async def _stream_speech(
    *,
    url: str,
    payload: dict,
    first_chunk_timeout: float,
    request_timeout: float,
    headers: Optional[dict[str, str]] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    include_error_body: bool = False,
) -> AsyncIterator[bytes]:
    """POST *payload* and relay the audio response as it arrives.

    Redirects are not followed: a provider must answer at the configured URL.
    Provider error bodies are omitted by default so that a remote service
    cannot echo credentials or message content into logs.
    """
    timeout = httpx.Timeout(request_timeout, connect=min(first_chunk_timeout, 10.0))
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        ) as client:
            async with client.stream(
                "POST", url, json=payload, headers=headers
            ) as response:
                if response.status_code >= 300:
                    if include_error_body:
                        body = (await response.aread()).decode("utf-8", "replace")
                        raise TtsEngineError(
                            f"speech engine returned {response.status_code}: {body[:500]}"
                        )
                    raise TtsEngineError(
                        f"speech provider returned {response.status_code}"
                    )
                iterator = response.aiter_bytes()
                try:
                    async with asyncio.timeout(first_chunk_timeout):
                        first = await iterator.__anext__()
                except StopAsyncIteration:
                    raise TtsEngineError("speech engine returned no audio") from None
                except TimeoutError:
                    raise TtsEngineTimeout(
                        "speech engine produced no audio within "
                        f"{first_chunk_timeout:.0f}s"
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


class MlxAudioEngine:
    """Speaks through ``POST {base_url}/v1/audio/speech`` of the local server."""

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
        transport: Optional[httpx.AsyncBaseTransport] = None,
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
        self._transport = transport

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
        # ``first_chunk_timeout`` is a streaming deadline. When the engine
        # returns one complete file (Irodori), the first byte is the whole
        # generation, so only the request timeout is meaningful.
        async for chunk in _stream_speech(
            url=f"{self._base_url}{SPEECH_PATH}",
            payload=self._payload(text),
            first_chunk_timeout=(
                self._first_chunk_timeout if self._stream else self._request_timeout
            ),
            request_timeout=self._request_timeout,
            include_error_body=True,
            transport=self._transport,
        ):
            yield chunk


class OpenAICompatibleEngine:
    """Speaks through an OpenAI-compatible ``POST {base_url}/audio/speech``."""

    def __init__(
        self,
        *,
        base_url: str,
        identity: EngineIdentity,
        api_key: str = "",
        first_chunk_timeout: float = 10.0,
        request_timeout: float = 120.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self.identity = identity
        self._api_key = api_key.strip()
        self._first_chunk_timeout = first_chunk_timeout
        self._request_timeout = request_timeout
        self._transport = transport

    def _headers(self) -> Optional[dict[str, str]]:
        if not self._api_key:
            # Local compatible servers may not require authentication.
            return None
        return {"Authorization": f"Bearer {self._api_key}"}

    def _payload(self, text: str) -> dict:
        # Only the standard OpenAI speech fields. MLX-only parameters such as
        # lang_code, speed, stream, ref_audio and ref_text are not sent.
        return {
            "model": self.identity.model,
            "input": text,
            "voice": self.identity.voice,
            "response_format": "mp3",
        }

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        # The OpenAI-compatible API returns one complete audio file, so the
        # first byte only arrives after generation; use the request timeout.
        async for chunk in _stream_speech(
            url=f"{self._base_url}{OPENAI_SPEECH_PATH}",
            payload=self._payload(text),
            headers=self._headers(),
            first_chunk_timeout=self._request_timeout,
            request_timeout=self._request_timeout,
            include_error_body=False,
            transport=self._transport,
        ):
            yield chunk


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().rstrip(".")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _validated_base_url(raw: str) -> str:
    """Return the endpoint to call, rejecting unsafe configuration early."""
    value = str(raw or "").strip()
    if not value:
        raise TtsConfigError("tts base_url is not configured")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise TtsConfigError("tts base_url is not a valid URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TtsConfigError("tts base_url must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None:
        raise TtsConfigError("tts base_url must not contain credentials")
    if parts.query or parts.fragment:
        raise TtsConfigError("tts base_url must not contain a query or fragment")
    try:
        parts.port
    except ValueError:
        raise TtsConfigError("tts base_url has an invalid port") from None
    if parts.scheme == "http" and not _is_loopback_host(parts.hostname):
        raise TtsConfigError(
            "tts base_url must use HTTPS unless it points to loopback"
        )
    return value.rstrip("/")


def configured_provider() -> str:
    """Return the validated provider name from configuration."""
    provider = str(
        getattr(config, "TTS_PROVIDER", PROVIDER_MLX_AUDIO) or PROVIDER_MLX_AUDIO
    ).strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise TtsConfigError("unknown tts provider")
    return provider


async def warm_up(identity: EngineIdentity) -> bool:
    """Load *identity*'s model so the first user press is not the slow one.

    Only the MLX server has a model-loading endpoint; remote providers are not
    called for a warm-up.
    """
    if identity.provider != PROVIDER_MLX_AUDIO:
        return True
    url = f"{identity.endpoint or config.TTS_BASE_URL.rstrip('/')}{WARMUP_PATH}"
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
    """Resolve the provider and everything that changes the audio output."""
    provider = configured_provider()
    endpoint = _validated_base_url(str(getattr(config, "TTS_BASE_URL", "")))

    if provider == PROVIDER_OPENAI_COMPATIBLE:
        return EngineIdentity(
            provider=provider,
            engine=PROVIDER_OPENAI_COMPATIBLE,
            model=str(config.TTS_MODEL),
            voice=str(config.TTS_VOICE),
            endpoint=endpoint,
            settings="response_format=mp3",
        )

    configured = str(getattr(config, "TTS_ENGINE", "kokoro") or "kokoro").strip().lower()
    if configured == "irodori":
        return EngineIdentity(
            provider=provider,
            engine="irodori",
            model=str(config.TTS_IRODORI_MODEL),
            voice=str(config.TTS_IRODORI_REF_AUDIO or "default"),
            endpoint=endpoint,
            settings=f"ref_text={config.TTS_IRODORI_REF_TEXT or ''}",
        )
    return EngineIdentity(
        provider=provider,
        engine="kokoro",
        model=str(config.TTS_KOKORO_MODEL),
        voice=str(config.TTS_KOKORO_VOICE),
        endpoint=endpoint,
        settings=f"lang_code={config.TTS_KOKORO_LANG_CODE}",
    )


def build_engine() -> SpeechEngine:
    """Create the engine described by configuration."""
    identity = engine_identity()
    if identity.provider == PROVIDER_OPENAI_COMPATIBLE:
        return OpenAICompatibleEngine(
            base_url=identity.endpoint,
            identity=identity,
            api_key=str(getattr(config, "TTS_API_KEY", "") or ""),
            first_chunk_timeout=float(config.TTS_FIRST_CHUNK_TIMEOUT_SECONDS),
            request_timeout=float(config.TTS_REQUEST_TIMEOUT_SECONDS),
        )
    if identity.engine == "irodori":
        return MlxAudioEngine(
            base_url=identity.endpoint,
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
        base_url=identity.endpoint,
        identity=identity,
        lang_code=str(config.TTS_KOKORO_LANG_CODE),
        first_chunk_timeout=float(config.TTS_FIRST_CHUNK_TIMEOUT_SECONDS),
        request_timeout=float(config.TTS_REQUEST_TIMEOUT_SECONDS),
    )
