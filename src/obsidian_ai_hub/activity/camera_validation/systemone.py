"""OpenCode Go System One (decision model) client for camera validation.

Decision models such as ``jev-1.14`` and ``gpt-6-luna-decision`` are not chat
models; they accept a ``state`` and typed ``questions`` on the System One
endpoint and return typed ``answers`` with probabilities/confidence.

Images are sent as base64 assets referenced from the state. Per the provider's
image preparation rules, images are rotated upright, kept within 280..1568 px
per side, converted to JPEG, and stripped of metadata.
"""

from __future__ import annotations

import base64
import ipaddress
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageOps

SYSTEMONE_URL = "https://opencode.ai/inference/go/systemone/v1/systemone"
OLLAMA_DEFAULT_BASE_URL = "http://127.0.0.1:11434"
USER_AGENT = "obsidian-ai-hub/1.0"
IMAGE_HEADER = "TypeSafe-Danger-Zone-Images"
MAX_SIDE = 1568
MIN_SIDE = 280


class SystemOneError(RuntimeError):
    """Raised when a System One request or response is unusable."""


def _image_format_for_path(path: Path) -> str:
    return "png" if Path(path).suffix.lower() == ".png" else "jpg"


def prepare_image_for_systemone(source_path: Path, output_path: Path) -> Path:
    """Resize/convert an image to a System One-compatible baseline JPEG."""
    source_path = Path(source_path)
    output_path = Path(output_path)
    with Image.open(source_path) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        width, height = image.size
        if width <= 0 or height <= 0:
            raise ValueError("Image has no pixels")

        longest = max(width, height)
        if longest > MAX_SIDE:
            scale = MAX_SIDE / longest
            image = image.resize(
                (max(1, round(width * scale)), max(1, round(height * scale))),
                Image.Resampling.LANCZOS,
            )

        width, height = image.size
        shortest = min(width, height)
        if shortest < MIN_SIDE:
            scale = MIN_SIDE / shortest
            new_width = max(1, round(width * scale))
            new_height = max(1, round(height * scale))
            if max(new_width, new_height) > MAX_SIDE:
                raise ValueError(
                    "Image aspect ratio is too extreme for System One image limits"
                )
            image = image.resize((new_width, new_height), Image.Resampling.LANCZOS)

        width, height = image.size
        if min(width, height) < MIN_SIDE or max(width, height) > MAX_SIDE:
            raise ValueError("Image dimensions are outside System One limits")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Saving to a new JPEG drops EXIF/color-profile metadata.
        image.save(output_path, "JPEG", quality=90)

    return output_path


def encode_image_base64(image_path: Path) -> str:
    image_path = Path(image_path)
    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")
    return base64.b64encode(image_path.read_bytes()).decode("ascii")


def build_image_asset(image_path: Path) -> tuple[str, dict[str, Any]]:
    """Return a unique reference and an asset entry for a prepared image."""
    image_path = Path(image_path)
    fmt = _image_format_for_path(image_path)
    encoded = encode_image_base64(image_path)
    reference = uuid.uuid4().hex
    return reference, {
        "type": "image",
        "format": fmt,
        "data_base64": encoded,
    }


def call_systemone(
    *,
    model: str,
    state: Any,
    questions: dict[str, Any],
    assets: dict[str, dict[str, Any]] | None = None,
    api_key: str | None = None,
    timeout_seconds: float = 90.0,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """POST a System One decision request and return the decoded JSON body."""
    if not model or not isinstance(model, str):
        raise ValueError("model is required")
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a non-empty mapping")

    headers = {
        "Authorization": f"Bearer {api_key}" if api_key else "",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }

    if http_post is None:
        from obsidian_ai_hub.utils import config

        config.ensure_external_allowed("System One decision request")
        resolved_key = api_key or config.OPENCODE_API_KEY
        if not resolved_key:
            raise SystemOneError("Environment variable OPENCODE_API_KEY is not set")
        headers["Authorization"] = f"Bearer {resolved_key}"
        post = httpx.post
    else:
        resolved_key = api_key or "test-key"
        headers["Authorization"] = f"Bearer {resolved_key}"
        post = http_post

    payload: dict[str, Any] = {
        "model": model,
        "state": state,
        "questions": questions,
    }
    if assets:
        payload["assets"] = assets
        headers[IMAGE_HEADER] = "true"

    try:
        response = post(
            SYSTEMONE_URL,
            headers=headers,
            json=payload,
            timeout=timeout_seconds,
        )
    except httpx.HTTPError as exc:
        raise SystemOneError(f"System One request failed: {exc}") from exc

    status_code = int(getattr(response, "status_code", 0))
    try:
        body = response.json()
    except Exception:
        body = None

    if status_code >= 400:
        detail = ""
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or error.get("type") or "")
            elif error:
                detail = str(error)
        if not detail:
            detail = (getattr(response, "text", "") or "")[:500]
        raise SystemOneError(
            f"System One request failed with HTTP {status_code}: {detail}"
        )

    if not isinstance(body, dict):
        raise SystemOneError("System One response was not a JSON object")
    if not isinstance(body.get("answers"), dict):
        raise SystemOneError("System One response is missing answers")
    return body


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def ollama_systemone_url(base_url: str | None = None) -> str:
    base = (
        base_url
        or os.environ.get("OLLAMA_BASE_URL")
        or OLLAMA_DEFAULT_BASE_URL
    ).strip().rstrip("/")
    if not base:
        raise SystemOneError("Ollama base URL is empty")
    if base.endswith("/v1/systemone"):
        url = base
    elif base.endswith("/v1"):
        url = f"{base}/systemone"
    else:
        url = f"{base}/v1/systemone"

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not _is_loopback_host(
        parsed.hostname
    ):
        raise SystemOneError(
            "Ollama base URL must be a loopback address for local processing"
        )
    return url


def call_ollama_systemone(
    *,
    model: str,
    state: Any,
    questions: dict[str, Any],
    images: list[str] | None = None,
    base_url: str | None = None,
    timeout_seconds: float = 180.0,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """POST a local Ollama System One decision request and return JSON body.

    Images are sent as raw base64 strings in the top-level ``images`` field.
    This function only targets the configured local Ollama endpoint.
    """
    if not model or not isinstance(model, str):
        raise ValueError("model is required")
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a non-empty mapping")

    url = ollama_systemone_url(base_url)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    payload: dict[str, Any] = {
        "model": model,
        "state": state,
        "questions": questions,
    }
    if images:
        payload["images"] = images

    if http_post is None:

        def post(*args: Any, **kwargs: Any) -> Any:
            # Local-only: do not route camera images through environment proxies.
            return httpx.post(*args, trust_env=False, **kwargs)

    else:
        post = http_post
    try:
        response = post(
            url,
            headers=headers,
            json=payload,
            timeout=timeout_seconds,
        )
    except httpx.HTTPError as exc:
        raise SystemOneError(f"Ollama System One request failed: {exc}") from exc

    status_code = int(getattr(response, "status_code", 0))
    try:
        body = response.json()
    except Exception:
        body = None

    if status_code >= 400:
        detail = ""
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or error.get("type") or "")
            elif error:
                detail = str(error)
        if not detail:
            detail = (getattr(response, "text", "") or "")[:500]
        raise SystemOneError(
            f"Ollama System One request failed with HTTP {status_code}: {detail}"
        )

    if not isinstance(body, dict):
        raise SystemOneError("Ollama System One response was not a JSON object")
    if not isinstance(body.get("answers"), dict):
        raise SystemOneError("Ollama System One response is missing answers")
    return body


def validate_answers(
    answers: dict[str, Any],
    questions: dict[str, Any],
) -> list[str]:
    """Validate typed System One answers against the request questions."""
    errors: list[str] = []
    if not isinstance(answers, dict):
        return ["answers is not an object"]

    for question_id, question in questions.items():
        question_type = question.get("type") if isinstance(question, dict) else None
        answer = answers.get(question_id)
        if not isinstance(answer, dict):
            errors.append(f"{question_id}: missing answer object")
            continue

        answer_type = answer.get("type")
        if answer_type is not None and answer_type != question_type:
            errors.append(
                f"{question_id}: answer type {answer_type!r} != {question_type!r}"
            )

        if question_type == "choice":
            criteria = question.get("criteria")
            allowed = set(criteria.keys()) if isinstance(criteria, dict) else set()
            choice = answer.get("choice")
            if not isinstance(choice, str) or choice not in allowed:
                errors.append(f"{question_id}: choice {choice!r} is not in criteria")
            probabilities = answer.get("probabilities")
            if not isinstance(probabilities, dict):
                errors.append(f"{question_id}: probabilities missing")
            else:
                probability_values: list[float] = []
                for option, value in probabilities.items():
                    if option not in allowed:
                        errors.append(
                            f"{question_id}: unexpected probability option {option!r}"
                        )
                        continue
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not (0 <= float(value) <= 1)
                    ):
                        errors.append(
                            f"{question_id}: invalid probability for {option!r}"
                        )
                        continue
                    probability_values.append(float(value))
                missing_options = allowed - set(probabilities.keys())
                if missing_options:
                    first_missing = sorted(missing_options)[0]
                    errors.append(
                        f"{question_id}: probability missing for {first_missing!r}"
                    )
                elif len(probability_values) == len(allowed) and not math.isclose(
                    sum(probability_values), 1.0, abs_tol=0.05
                ):
                    errors.append(f"{question_id}: probabilities do not sum to 1")
            confidence = answer.get("confidence")
            if (
                isinstance(confidence, bool)
                or not isinstance(confidence, (int, float))
                or not (0 <= confidence <= 1)
            ):
                errors.append(f"{question_id}: invalid confidence")
        elif question_type == "noul":
            value = answer.get("noul")
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not (0 <= value <= 1)
            ):
                errors.append(f"{question_id}: invalid noul value")
        elif question_type == "score":
            score = answer.get("score")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                errors.append(f"{question_id}: invalid score")
        else:
            errors.append(f"{question_id}: unsupported question type {question_type!r}")

    return errors


def elapsed_seconds(start_monotonic: float) -> float:
    return round(time.monotonic() - start_monotonic, 3)
