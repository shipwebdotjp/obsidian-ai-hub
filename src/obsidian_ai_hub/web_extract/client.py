"""Typed wrapper around Tavily Extract shared by Agent tools and Notebook.

The existing Agent ``web_extract`` tool is an LLM-facing JSON wrapper. This
module is the typed service underneath it: callers get structured results and
stable error codes instead of parsing an opaque tool-output string.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from obsidian_ai_hub.utils import config

from .url import normalize_web_url

MAX_WEB_EXTRACT_URLS = 20

ExtractDepth = Literal["basic", "advanced"]


class WebExtractError(RuntimeError):
    """A configured Tavily extraction call failed before/without results."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class WebExtractPage:
    url: str
    raw_content: str


@dataclass(frozen=True)
class WebExtractFailure:
    url: str
    error: str


@dataclass(frozen=True)
class WebExtractResult:
    results: tuple[WebExtractPage, ...]
    failed_results: tuple[WebExtractFailure, ...]
    extract_depth: ExtractDepth = "basic"
    raw_payload: dict[str, Any] = field(
        default_factory=dict, repr=False, compare=False
    )

    @property
    def usage(self) -> Any:
        return self.raw_payload.get("usage")

    @property
    def response_time(self) -> Any:
        return self.raw_payload.get("response_time")


def ensure_web_extract_configured() -> None:
    """Check the external-access gate and Tavily API key."""
    try:
        config.ensure_external_allowed("Web extraction (Tavily)")
    except RuntimeError as exc:
        raise WebExtractError("external_access_blocked", str(exc)) from exc
    if not config.TAVILY_API_KEY:
        raise WebExtractError("provider_not_configured", "TAVILY_API_KEY is not set")


def _validate_urls(urls: Sequence[str]) -> list[str]:
    if isinstance(urls, (str, bytes)) or not isinstance(urls, Sequence):
        raise WebExtractError("invalid_urls", "urls must be a list of URLs")
    if not urls:
        raise WebExtractError("invalid_urls", "at least one URL is required")
    if len(urls) > MAX_WEB_EXTRACT_URLS:
        raise WebExtractError(
            "invalid_urls",
            f"at most {MAX_WEB_EXTRACT_URLS} URLs can be extracted at once",
        )
    cleaned: list[str] = []
    for value in urls:
        if not isinstance(value, str) or not value.strip():
            raise WebExtractError("invalid_urls", "each URL must be a non-empty string")
        try:
            cleaned.append(normalize_web_url(value))
        except ValueError as exc:
            raise WebExtractError("invalid_urls", str(exc)) from exc
    return cleaned


def _get_web_extract_tool(
    *, extract_depth: ExtractDepth = "basic", include_images: bool = False
):
    from langchain_tavily import TavilyExtract

    if not config.TAVILY_API_KEY:
        raise WebExtractError("provider_not_configured", "TAVILY_API_KEY is not set")
    return TavilyExtract(
        tavily_api_key=config.TAVILY_API_KEY,
        extract_depth=extract_depth,
        include_images=include_images,
    )


def extract_web_pages(
    urls: Sequence[str],
    *,
    extract_depth: ExtractDepth = "basic",
    include_images: bool = False,
) -> WebExtractResult:
    """Run Tavily Extract for *urls* and return typed pages/failures."""
    ensure_web_extract_configured()
    cleaned_urls = _validate_urls(urls)
    if extract_depth not in ("basic", "advanced"):
        raise ValueError(f"unsupported extract_depth: {extract_depth!r}")
    client = _get_web_extract_tool(
        extract_depth=extract_depth, include_images=include_images
    )
    try:
        raw = client.invoke({"urls": cleaned_urls})
    except Exception as exc:
        message = str(exc).strip() or type(exc).__name__
        raise WebExtractError("web_extract_unavailable", message) from exc
    if not isinstance(raw, dict):
        raise WebExtractError("web_extract_unavailable", "unexpected Tavily response")
    if "error" in raw:
        error = raw.get("error")
        message = str(error).strip() if error is not None else "unknown error"
        raise WebExtractError("web_extract_unavailable", message or "unknown error")

    results_raw = raw.get("results")
    failed_raw = raw.get("failed_results")
    results: list[WebExtractPage] = []
    if isinstance(results_raw, list):
        for item in results_raw:
            if not isinstance(item, dict):
                continue
            results.append(
                WebExtractPage(
                    url=str(item.get("url") or ""),
                    raw_content=str(
                        item.get("raw_content")
                        if item.get("raw_content") is not None
                        else item.get("content") or ""
                    ),
                )
            )
    failures: list[WebExtractFailure] = []
    if isinstance(failed_raw, list):
        for item in failed_raw:
            if not isinstance(item, dict):
                continue
            failures.append(
                WebExtractFailure(
                    url=str(item.get("url") or ""),
                    error=str(
                        item.get("error")
                        if item.get("error") is not None
                        else item.get("message") or ""
                    ),
                )
            )
    return WebExtractResult(
        results=tuple(results),
        failed_results=tuple(failures),
        extract_depth=extract_depth,
        raw_payload=dict(raw),
    )
