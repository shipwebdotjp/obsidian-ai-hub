"""Clients for the configured speech-to-text provider.

Two providers are supported:

- ``local_whisper`` (default): ``openai-whisper`` loaded in the Web server
  process. The model is loaded lazily on the first request and unloaded after
  ``idle_unload_seconds`` without use.
- ``openai_compatible``: any OpenAI-compatible ``POST {base_url}/audio/transcriptions``
  endpoint. ``base_url`` includes the API version (for example ``/v1``).

Both implementations are synchronous. Whisper inference blocks, so the HTTP
route always calls the transcriber from a worker thread.

Device selection is explicit: ``mps`` is the default and an MPS failure is
surfaced as an error. It is never retried on CPU, because a silent fallback
would change latency and output without the user knowing.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx

from obsidian_ai_hub.stt.hallucination import filter_segment_texts, is_known_outro
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

TRANSCRIPTION_PATH = "/audio/transcriptions"
MODELS_PATH = "/models"
CAPABILITY_TIMEOUT_SECONDS = 10.0

PROVIDER_LOCAL_WHISPER = "local_whisper"
PROVIDER_OPENAI_COMPATIBLE = "openai_compatible"
SUPPORTED_PROVIDERS = {PROVIDER_LOCAL_WHISPER, PROVIDER_OPENAI_COMPATIBLE}

SUPPORTED_DEVICES = {"mps", "cpu"}

# Options shared by every local Whisper call (Web STT, Inbox audio, YouTube).
# ``condition_on_previous_text=False`` is the important one: with the default
# the decoder feeds its own last window back in, so one invented outro is
# repeated for the rest of the recording.
WHISPER_TRANSCRIBE_OPTIONS: dict[str, object] = {
    "condition_on_previous_text": False,
    "no_speech_threshold": 0.6,
    "logprob_threshold": -1.0,
    "compression_ratio_threshold": 2.4,
    "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
}

# Remote endpoints need a filename with an extension to infer the container.
MIME_EXTENSIONS = {
    "audio/mp4": ".m4a",
    "audio/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
}


class SttConfigError(RuntimeError):
    """The configured provider or endpoint is not usable."""


class SttEngineError(RuntimeError):
    """The transcription engine failed."""


class SttEngineTimeout(SttEngineError):
    """The transcription endpoint did not answer in time."""


@runtime_checkable
class Transcriber(Protocol):
    def transcribe(
        self, audio_path: Path, mime_type: str, prompt: Optional[str] = None
    ) -> str:
        """Return the transcript for *audio_path*, or raise on failure.

        *prompt* is previous text used as context for the next window; it is
        only a hint and never stored.
        """
        ...


def transcribe_local_file(
    model,
    audio_path: Path,
    *,
    language: str,
    prompt: Optional[str] = None,
) -> str:
    """Run one local Whisper pass with the shared anti-hallucination settings.

    Segments are filtered before they are joined, because ``result["text"]``
    hides the per-window confidence the filter needs.
    """
    result = model.transcribe(
        str(audio_path),
        language=language,
        initial_prompt=prompt or None,
        # ``None`` (not ``False``): whisper disables its tqdm bar only when
        # verbose is not literally False.
        verbose=None,
        **WHISPER_TRANSCRIBE_OPTIONS,
    )
    segments = result.get("segments") or []
    if not segments:
        return str(result.get("text") or "").strip()
    texts, dropped = filter_segment_texts(segments)
    if dropped:
        logger.info("Dropped %d hallucinated STT segment(s)", dropped)
    return "".join(texts).strip()


class LocalWhisperTranscriber:
    """Whisper running inside the Web process.

    A single lock guards model load, inference, and idle unload. The idle
    reaper therefore never frees the model while a request is using it, and a
    second request waits instead of loading a second copy.
    """

    def __init__(
        self,
        *,
        model_name: str,
        device: str,
        language: str,
    ) -> None:
        if device not in SUPPORTED_DEVICES:
            raise SttConfigError("stt local_device must be 'mps' or 'cpu'")
        self.model_name = model_name
        self.device = device
        self.language = language
        self._lock = threading.Lock()
        self._model = None
        self._last_used = 0.0

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load_model(self):
        if self._model is not None:
            return self._model
        import whisper

        logger.info(
            "Loading STT model %s on %s (first use)", self.model_name, self.device
        )
        try:
            self._model = whisper.load_model(self.model_name, device=self.device)
        except Exception as exc:  # noqa: BLE001 - surface provider failures as 502
            # Never retry on CPU: a silent device change would alter latency and
            # output without the user knowing.
            raise SttEngineError(f"whisper model load failed: {exc}") from exc
        self._last_used = time.monotonic()
        return self._model

    def warm_up(self) -> None:
        """Load the model now so the next transcription starts immediately."""
        with self._lock:
            self._load_model()

    def transcribe(
        self, audio_path: Path, mime_type: str, prompt: Optional[str] = None
    ) -> str:
        with self._lock:
            model = self._load_model()
            try:
                text = transcribe_local_file(
                    model, audio_path, language=self.language, prompt=prompt
                )
            except Exception as exc:  # noqa: BLE001 - surface provider failures as 502
                raise SttEngineError(f"whisper transcription failed: {exc}") from exc
            finally:
                self._last_used = time.monotonic()
            return text

    def unload_if_idle(self, idle_seconds: int) -> bool:
        """Release the model when no request used it for *idle_seconds*.

        The lock is tried non-blocking: while an inference runs the loop must
        not wait, and the next reaper tick will retry.
        """
        if idle_seconds <= 0:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._model is None:
                return False
            if time.monotonic() - self._last_used < idle_seconds:
                return False
            self._model = None
            _release_device_cache()
            logger.info("Unloaded idle STT model %s", self.model_name)
            return True
        finally:
            self._lock.release()

    def release(self) -> None:
        """Drop the model immediately (used by tests and shutdown)."""
        with self._lock:
            self._model = None
            _release_device_cache()


def _release_device_cache() -> None:
    """Return MPS memory to the system after unloading, when available."""
    try:
        import torch
    except ImportError:  # pragma: no cover - torch ships with openai-whisper
        return
    try:
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001 - cache release is best effort
        logger.debug("Failed to release MPS cache", exc_info=True)


# ``(base_url, model)`` -> whether the endpoint accepts the optional ``prompt``.
# Remote transcribers are rebuilt for every stream segment, so a probe result is
# kept for the life of the process instead of asking on each request.
_PROMPT_SUPPORT: dict[tuple[str, str], bool] = {}
_PROMPT_SUPPORT_LOCK = threading.Lock()


def reset_prompt_support_cache() -> None:
    """Forget probed model capabilities (tests and configuration reloads)."""
    with _PROMPT_SUPPORT_LOCK:
        _PROMPT_SUPPORT.clear()


class OpenAICompatibleTranscriber:
    """Transcribes through an OpenAI-compatible ``/audio/transcriptions``."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        language: str,
        api_key: str = "",
        request_timeout: float = 300.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._language = language
        self._api_key = api_key.strip()
        self._request_timeout = request_timeout
        self._transport = transport

    def _headers(self) -> Optional[dict[str, str]]:
        if not self._api_key:
            return None
        return {"Authorization": f"Bearer {self._api_key}"}

    def _probe_prompt_support(self) -> bool:
        """Return whether the configured model advertises ``prompt`` support.

        speech.cpp lists each model's accepted options at ``/models`` and
        rejects unknown options with 400. Endpoints that do not publish model
        details are assumed to follow the OpenAI API, which takes ``prompt``.
        """
        timeout = httpx.Timeout(min(CAPABILITY_TIMEOUT_SECONDS, self._request_timeout))
        try:
            with httpx.Client(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = client.get(
                    f"{self._base_url}{MODELS_PATH}", headers=self._headers()
                )
        except httpx.HTTPError:
            logger.info(
                "Could not read STT model capabilities; assuming prompt is supported"
            )
            return True
        if response.status_code != 200:
            return True
        try:
            payload = response.json()
        except ValueError:
            return True
        models = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            return True
        for model in models:
            if not isinstance(model, dict) or model.get("id") != self._model:
                continue
            speech = model.get("speech")
            options = speech.get("options") if isinstance(speech, dict) else None
            if not isinstance(options, list):
                return True
            return any(
                isinstance(option, dict) and option.get("name") == "prompt"
                for option in options
            )
        # The endpoint did not describe this model; keep the default.
        return True

    def _prompt_supported(self) -> bool:
        key = (self._base_url, self._model)
        with _PROMPT_SUPPORT_LOCK:
            known = _PROMPT_SUPPORT.get(key)
        if known is not None:
            return known
        supported = self._probe_prompt_support()
        with _PROMPT_SUPPORT_LOCK:
            _PROMPT_SUPPORT[key] = supported
        if not supported:
            logger.info(
                "STT model %s does not advertise prompt support; omitting prompt",
                self._model,
            )
        return supported

    def transcribe(
        self, audio_path: Path, mime_type: str, prompt: Optional[str] = None
    ) -> str:
        data = {"model": self._model}
        if self._language:
            data["language"] = self._language
        if prompt and self._prompt_supported():
            data["prompt"] = prompt
        filename = f"audio{MIME_EXTENSIONS.get(mime_type, '.bin')}"
        timeout = httpx.Timeout(self._request_timeout, connect=min(10.0, self._request_timeout))
        try:
            with audio_path.open("rb") as handle:
                files = {"file": (filename, handle, mime_type)}
                with httpx.Client(
                    timeout=timeout,
                    follow_redirects=False,
                    transport=self._transport,
                ) as client:
                    response = client.post(
                        f"{self._base_url}{TRANSCRIPTION_PATH}",
                        data=data,
                        files=files,
                        headers=self._headers(),
                    )
        except httpx.TimeoutException as exc:
            raise SttEngineTimeout(f"stt endpoint timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise SttEngineError(f"stt endpoint unavailable: {exc}") from exc

        if response.status_code >= 300:
            # Provider bodies are not logged: a remote service could echo audio
            # metadata or credentials back into the log.
            raise SttEngineError(f"stt provider returned {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SttEngineError("stt provider returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise SttEngineError("stt provider returned an unexpected payload")
        text = str(payload.get("text") or "").strip()
        if is_known_outro(text):
            # A remote provider gives no segment confidence, so only a whole
            # transcript that is exactly an outro is treated as hallucinated.
            logger.info("Dropped a hallucinated remote STT transcript")
            return ""
        return text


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
        raise SttConfigError("stt base_url is not configured")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise SttConfigError("stt base_url is not a valid URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SttConfigError("stt base_url must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None:
        raise SttConfigError("stt base_url must not contain credentials")
    if parts.query or parts.fragment:
        raise SttConfigError("stt base_url must not contain a query or fragment")
    try:
        parts.port
    except ValueError:
        raise SttConfigError("stt base_url has an invalid port") from None
    if parts.scheme == "http" and not _is_loopback_host(parts.hostname):
        raise SttConfigError("stt base_url must use HTTPS unless it points to loopback")
    return value.rstrip("/")


def configured_provider() -> str:
    """Return the validated provider name from configuration."""
    provider = str(
        getattr(config, "STT_PROVIDER", PROVIDER_LOCAL_WHISPER) or PROVIDER_LOCAL_WHISPER
    ).strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise SttConfigError("unknown stt provider")
    return provider


_local_transcriber: Optional[LocalWhisperTranscriber] = None
_local_transcriber_lock = threading.Lock()


def local_transcriber() -> LocalWhisperTranscriber:
    """Return the process-wide local Whisper instance."""
    global _local_transcriber
    with _local_transcriber_lock:
        if _local_transcriber is None:
            _local_transcriber = LocalWhisperTranscriber(
                model_name=str(config.STT_MODEL),
                device=str(config.STT_LOCAL_DEVICE),
                language=str(config.STT_LANGUAGE),
            )
        return _local_transcriber


def reset_local_transcriber() -> None:
    """Drop the singleton (tests and configuration reloads)."""
    global _local_transcriber
    with _local_transcriber_lock:
        if _local_transcriber is not None:
            _local_transcriber.release()
        _local_transcriber = None


def build_transcriber() -> Transcriber:
    """Create the transcriber described by configuration."""
    provider = configured_provider()
    if provider == PROVIDER_OPENAI_COMPATIBLE:
        return OpenAICompatibleTranscriber(
            base_url=_validated_base_url(str(getattr(config, "STT_BASE_URL", ""))),
            model=str(config.STT_MODEL),
            language=str(config.STT_LANGUAGE),
            api_key=str(getattr(config, "STT_API_KEY", "") or ""),
            request_timeout=float(config.STT_REQUEST_TIMEOUT_SECONDS),
        )
    return local_transcriber()


def warm_up() -> None:
    """Prepare the configured transcriber ahead of the first request.

    Only the local provider has anything to load; remote providers are a no-op.
    Raises SttConfigError / SttEngineError like a transcription would.
    """
    if configured_provider() != PROVIDER_LOCAL_WHISPER:
        return
    local_transcriber().warm_up()


def release_if_idle(idle_seconds: int) -> bool:
    """Release the local model when it has been unused for *idle_seconds*.

    Remote providers hold no local state, so this is a no-op for them.
    """
    if configured_provider() != PROVIDER_LOCAL_WHISPER:
        return False
    return local_transcriber().unload_if_idle(idle_seconds)
