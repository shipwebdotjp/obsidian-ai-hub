"""Notebook Source Provider adapter for Tavily Web-Extract.

Registration, the first fetch job, and provenance share the typed
:mod:`obsidian_ai_hub.web_extract` client used by the Agent ``web_extract``
tool. This module only adapts the stored Source identity to the fetch job
loader contract; it never calls the LLM-facing tool wrapper.
"""

from __future__ import annotations

from obsidian_ai_hub.web_extract import (
    WebExtractError,
    extract_web_pages,
    normalize_web_url,
)

from .providers import SourceCandidate
from .providers.registry import WEB_EXTRACT_PROVIDER_KIND


def _fetch_validation_error(code: str, message: str):
    from .fetch import FetchValidationError

    return FetchValidationError(code, message)


def fetch_web_extract_text(source: SourceCandidate) -> bytes:
    """Return extracted UTF-8 bytes for one stored ``web_extract`` Source.

    The request URL is always re-derived from the stored canonical URL, the
    returned page URL must match it, and Tavily failures map to fetch job
    error codes so an unsuccessful re-fetch leaves an older ready version
    searchable.
    """
    if not isinstance(source, SourceCandidate):
        raise ValueError("source must be a SourceCandidate")
    if source.provider_kind != WEB_EXTRACT_PROVIDER_KIND:
        raise ValueError(
            f"expected a {WEB_EXTRACT_PROVIDER_KIND} source, "
            f"got {source.provider_kind!r}"
        )
    try:
        normalized = normalize_web_url(source.normalized_url or "")
    except ValueError as exc:
        raise _fetch_validation_error("url_not_allowed", str(exc)) from exc
    if normalized != source.canonical_key:
        raise _fetch_validation_error(
            "canonical_key_mismatch",
            "web_extract source canonical key does not match its URL",
        )

    try:
        result = extract_web_pages(
            [normalized], extract_depth="basic", include_images=False
        )
    except WebExtractError as exc:
        raise _fetch_validation_error(exc.code, exc.message) from exc

    if not result.results:
        details = "; ".join(
            f"{item.url}: {item.error}"
            for item in result.failed_results
            if item.error
        )
        raise _fetch_validation_error(
            "web_extract_failed",
            details or "web extraction returned no content",
        )

    matching = []
    for page in result.results:
        try:
            page_url = normalize_web_url(page.url)
        except ValueError:
            continue
        if page_url == normalized:
            matching.append(page)
    if not matching:
        raise _fetch_validation_error(
            "url_mismatch",
            "extracted content URL does not match the Source URL",
        )
    body = matching[0].raw_content
    if not body.strip():
        raise _fetch_validation_error(
            "empty_content", "extracted web page has no text body"
        )
    return body.encode("utf-8")


class WebExtractProvider:
    """Typed provider adapter for Notebook Web-Extract sources."""

    provider_kind = WEB_EXTRACT_PROVIDER_KIND

    def fetch_full_text(self, source: SourceCandidate) -> bytes:
        return fetch_web_extract_text(source)
