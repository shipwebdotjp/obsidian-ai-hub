"""Image generation via the OpenAI Images API.

This module is the only boundary that talks to the image provider. The OpenAI
client factory is injectable so tests can supply a fake and stay offline; the
Registry tool validates its inputs against ``ImageGenerateInput`` before
calling here, and :mod:`obsidian_ai_hub.media.store` owns the filesystem/DB
writes.

The provider response may carry either ``b64_json`` (gpt-image style) or a
``url`` (DALL-E style); both are normalized to raw bytes here.
"""

from __future__ import annotations

import base64
import io
import ipaddress
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from obsidian_ai_hub.utils import config

_EXTENSION_BY_FORMAT = {"png": "png", "jpeg": "jpg", "webp": "webp"}
_MIME_BY_FORMAT = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}

_ALLOWED_FETCH_SCHEMES = ("http", "https")
_MAX_PROVIDER_IMAGE_BYTES = 64 * 1024 * 1024


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so the scheme allowlist also covers redirects.

    Without this, a provider-supplied ``http(s)`` URL that redirects to a
    link-local/metadata or plain-HTTP host would bypass the check (SSRF).
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_URL_OPENER = urllib.request.build_opener(_NoRedirectHandler)


@dataclass(frozen=True)
class GeneratedImage:
    """One provider-produced image, normalized to raw bytes."""

    data: bytes
    mime_type: str
    output_format: str
    revised_prompt: str | None = None


def extension_for_format(output_format: str) -> str:
    return _EXTENSION_BY_FORMAT.get(output_format, "png")


def mime_for_format(output_format: str) -> str:
    return _MIME_BY_FORMAT.get(output_format, "image/png")


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().rstrip(".")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _validated_base_url(raw: str) -> str:
    """Return the endpoint to call, rejecting unsafe configuration early.

    The OpenAI SDK appends ``/images/generations`` to ``base_url``. A value
    without a path (``http://host:port``) gets the conventional ``/v1`` prefix
    so both forms address the same endpoint.
    """
    value = str(raw or "").strip()
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        raise RuntimeError("image generation base_url is not a valid URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RuntimeError(
            "image generation base_url must be an http(s) URL with a host"
        )
    if parts.username is not None or parts.password is not None:
        raise RuntimeError("image generation base_url must not contain credentials")
    if parts.query or parts.fragment:
        raise RuntimeError(
            "image generation base_url must not contain a query or fragment"
        )
    try:
        parts.port
    except ValueError:
        raise RuntimeError("image generation base_url has an invalid port") from None
    if parts.scheme == "http" and not _is_loopback_host(parts.hostname):
        raise RuntimeError(
            "image generation base_url must use HTTPS unless it points to loopback"
        )
    normalized = value.rstrip("/")
    if not parts.path.strip("/"):
        normalized += "/v1"
    return normalized


def _configured_base_url() -> str | None:
    raw = getattr(config, "IMAGE_GENERATION_BASE_URL", None)
    if not raw:
        return None
    return _validated_base_url(str(raw))


def _provider_api_key(base_url: str | None) -> str:
    """Resolve the key for this endpoint.

    A custom endpoint must not receive the OpenAI key, so it uses the
    environment-only ``IMAGE_GENERATION_API_KEY``. Local servers that need no
    authentication still get a placeholder because the SDK requires one.
    """
    if base_url is None:
        api_key = str(config.OPENAI_API_KEY or "").strip()
        if not api_key:
            raise RuntimeError("Environment variable OPENAI_API_KEY is not set")
        return api_key
    return (
        str(getattr(config, "IMAGE_GENERATION_API_KEY", "") or "").strip()
        or "not-needed"
    )


def _default_client_factory() -> Any:
    base_url = _configured_base_url()
    api_key = _provider_api_key(base_url)
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise RuntimeError(
            "openai is required for image generation. Install with: pip install -U openai"
        ) from exc
    options: dict[str, Any] = {
        "api_key": api_key,
        "timeout": config.IMAGE_GENERATION_TIMEOUT_SECONDS,
    }
    if base_url is not None:
        options["base_url"] = base_url
    return OpenAI(**options)


def _field(item: Any, name: str) -> Any:
    """Read a response field from either a dict-like or object-like item."""
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _decode_item(item: Any) -> bytes:
    b64 = _field(item, "b64_json")
    if b64:
        try:
            data = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Provider returned invalid base64 image data: {exc}") from exc
        if not data:
            raise ValueError("Provider returned an empty image payload")
        return data
    url = _field(item, "url")
    if url:
        scheme = urllib.parse.urlparse(str(url)).scheme.lower()
        if scheme not in _ALLOWED_FETCH_SCHEMES:
            raise ValueError(
                f"Provider image URL uses an unsupported scheme: {scheme or '(none)'}"
            )
        with _URL_OPENER.open(str(url), timeout=60) as resp:  # noqa: S310
            data = resp.read(_MAX_PROVIDER_IMAGE_BYTES + 1)
        if len(data) > _MAX_PROVIDER_IMAGE_BYTES:
            raise ValueError("Provider image payload exceeds the size limit")
        if not data:
            raise ValueError("Provider image URL returned an empty payload")
        return data
    raise ValueError("Provider response item has neither b64_json nor url")


def generate_images(
    prompt: str,
    *,
    model: str | None = None,
    size: str | None = None,
    quality: str | None = None,
    output_format: str | None = None,
    background: str | None = None,
    count: int = 1,
    client_factory: Callable[[], Any] | None = None,
) -> list[GeneratedImage]:
    """Generate ``count`` images for *prompt* and return them as bytes.

    ``config.ensure_external_allowed`` is enforced only for the real provider;
    an injected ``client_factory`` (tests) is treated as offline.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if count < 1:
        raise ValueError("count must be at least 1")

    client = _provider_client(client_factory)
    effective_model = model or config.IMAGE_GENERATION_MODEL
    effective_size = size or config.IMAGE_GENERATION_DEFAULT_SIZE
    effective_quality = quality or config.IMAGE_GENERATION_DEFAULT_QUALITY
    effective_format = output_format or "png"

    kwargs: dict[str, Any] = {
        "model": effective_model,
        "prompt": prompt.strip(),
        "n": count,
        "size": effective_size,
        "quality": effective_quality,
        "output_format": effective_format,
    }
    if background:
        kwargs["background"] = background

    response = client.images.generate(**kwargs)
    raw_items = _field(response, "data") or []
    if not raw_items:
        raise ValueError("Provider returned no image data")

    results: list[GeneratedImage] = []
    for item in raw_items[:count]:
        results.append(
            GeneratedImage(
                data=_decode_item(item),
                mime_type=mime_for_format(effective_format),
                output_format=effective_format,
                revised_prompt=_field(item, "revised_prompt"),
            )
        )
    return results


def _mime_to_extension(mime: str | None) -> str:
    mapping = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
    return mapping.get((mime or "").lower(), "png")


def _provider_client(client_factory: Callable[[], Any] | None) -> Any:
    if client_factory is None:
        config.ensure_external_allowed("image generation")
        return _default_client_factory()
    return client_factory()


def edit_images(
    prompt: str,
    image_data: bytes,
    *,
    image_mime: str,
    mask_data: bytes | None = None,
    mask_mime: str | None = None,
    model: str | None = None,
    size: str | None = None,
    quality: str | None = None,
    output_format: str | None = None,
    background: str | None = None,
    input_fidelity: str | None = None,
    count: int = 1,
    client_factory: Callable[[], Any] | None = None,
) -> list[GeneratedImage]:
    """Edit/rework *image_data* with *prompt* and return the produced images.

    ``image_data`` is the already-ingested source bytes (see
    :mod:`obsidian_ai_hub.media.ingest`); ``mask_data`` is an optional
    transparent mask. ``config.ensure_external_allowed`` is enforced only for
    the real provider; an injected ``client_factory`` (tests) is offline.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if not isinstance(image_data, (bytes, bytearray)) or not image_data:
        raise ValueError("image_data must be non-empty bytes")
    if count < 1:
        raise ValueError("count must be at least 1")

    client = _provider_client(client_factory)
    effective_model = model or config.IMAGE_GENERATION_MODEL
    effective_format = output_format or "png"

    kwargs: dict[str, Any] = {
        "model": effective_model,
        "prompt": prompt.strip(),
        "image": (
            f"source.{_mime_to_extension(image_mime)}",
            bytes(image_data),
            image_mime or "image/png",
        ),
        "n": count,
    }
    # Match generate_images: apply the configured defaults so an omitted
    # size/quality does not silently fall back to the provider default.
    kwargs["size"] = size or config.IMAGE_GENERATION_DEFAULT_SIZE
    kwargs["quality"] = quality or config.IMAGE_GENERATION_DEFAULT_QUALITY
    if output_format:
        kwargs["output_format"] = output_format
    if background:
        kwargs["background"] = background
    if input_fidelity:
        kwargs["input_fidelity"] = input_fidelity
    if mask_data is not None:
        kwargs["mask"] = (
            f"mask.{_mime_to_extension(mask_mime)}",
            bytes(mask_data),
            mask_mime or "image/png",
        )

    response = client.images.edit(**kwargs)
    raw_items = _field(response, "data") or []
    if not raw_items:
        raise ValueError("Provider returned no image data")

    results: list[GeneratedImage] = []
    for item in raw_items[:count]:
        results.append(
            GeneratedImage(
                data=_decode_item(item),
                mime_type=mime_for_format(effective_format),
                output_format=effective_format,
                revised_prompt=_field(item, "revised_prompt"),
            )
        )
    return results


def image_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """Best-effort ``(width, height)`` for *data*; never raises."""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a dependency
        return None, None
    try:
        with Image.open(io.BytesIO(data)) as img:
            return int(img.width), int(img.height)
    except Exception:  # noqa: BLE001 - dimensions are metadata, not correctness
        return None, None
