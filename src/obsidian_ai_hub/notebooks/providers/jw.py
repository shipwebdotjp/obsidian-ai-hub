"""JW Source Provider adapter (plan Phase 1 item 4).

Phase 0 fixed the external ``vectorsearch`` JSON/HTML contract in
:mod:`obsidian_ai_hub.notebooks.jw_source` and its fixtures. This module puts
that contract behind the provider-neutral :class:`SourceProvider` interface
without duplicating the normalization rules:

- ``canonical_key`` comes from the external ``docid``; results without one are
  skipped and can never be registered,
- ``normalized_url`` is built from the canonical key, never from display text,
- the absolute provider file path stays inside the provider; only metadata
  safe for storage is exposed,
- ``fetch_full_text`` is not implemented in Phase 1.

No network access happens here. ``search`` parses an already-fetched payload;
the callable that actually invokes the external vectorsearch service is
injected by the caller and is out of scope for this phase.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

from ..jw_source import (
    JW_LANGUAGE,
    JW_WOL_BASE_URL,
    JwVectorSearchProvider,
)
from ..jw_source import SourceCandidate as Phase0Candidate
from . import SourceCandidate

#: Provider kind registered on Sources created from JW search results.
JW_PROVIDER_KIND = "jw"

#: Loader signature: ``(query, limit) -> vectorsearch JSON payload``.
SearchPayloadLoader = Callable[[str, int], dict]

logger = logging.getLogger(__name__)

_CANONICAL_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


def normalize_canonical_key(value: str | int) -> str:
    """Return a safe canonical key derived only from provider identity.

    Display titles and URLs are never accepted as identity. The allowlist
    prevents a client from turning the key into another URL path (dot
    segments, percent-encoding, slashes, query markers, or whitespace).
    """
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("canonical_key must be a string or integer docid")
    key = str(value).strip()
    if not _CANONICAL_KEY_PATTERN.fullmatch(key):
        raise ValueError("canonical_key contains characters not allowed in a docid")
    return key


def _position_label(locator: dict) -> str:
    """Return the paragraph locator used in excerpt references."""
    for field_name in ("paragraph", "parNum"):
        value = locator.get(field_name)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


class JwSourceProvider:
    """Search-result adapter for the external JW vectorsearch service."""

    provider_kind = JW_PROVIDER_KIND

    def __init__(
        self,
        *,
        search_loader: SearchPayloadLoader | None = None,
        language: str = JW_LANGUAGE,
        base_url: str = JW_WOL_BASE_URL,
    ) -> None:
        self._parser = JwVectorSearchProvider(language=language, base_url=base_url)
        self._search_loader = search_loader
        self.language = language

    def search(self, query: str, *, limit: int = 10) -> list[SourceCandidate]:
        """Parse one vectorsearch payload and return at most *limit* candidates.

        ``search_loader`` performs the real external invocation; when it is not
        configured, this phase refuses to guess and raises ``NotImplementedError``.
        Results without a canonical key are skipped by the Phase 0 parser.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if self._search_loader is None:
            raise NotImplementedError(
                "JW vectorsearch invocation is out of scope in Phase 1; "
                "inject a search_loader to parse an existing payload"
            )

        payload = self._search_loader(query.strip(), limit)
        parsed = self._parser.parse_search_payload(payload)
        candidates: list[SourceCandidate] = []
        for candidate in parsed:
            try:
                candidates.append(self._from_phase0(candidate))
            except ValueError:
                logger.info("Skipping vectorsearch result with an unsafe docid")
                continue
            if len(candidates) >= limit:
                break
        return candidates

    def resolve(self, canonical_key: str) -> SourceCandidate:
        """Re-derive identity from the canonical key alone.

        A client may pass a display title or URL alongside the key, but this
        method never receives them: the returned title and excerpt are empty
        until the provider reports them for that key.
        """
        key = normalize_canonical_key(canonical_key)
        return SourceCandidate(
            provider_kind=self.provider_kind,
            canonical_key=key,
            normalized_url=self._parser.canonical_url(key),
            title="",
            language=self.language,
            excerpt="",
            position_label="",
            raw_metadata={"docid": key},
        )

    def fetch_full_text(self, source: SourceCandidate) -> str:
        """Full-text fetch belongs to Phase 5 and is not available here."""
        raise NotImplementedError(
            "JW full-text fetch is not implemented in Phase 1"
        )

    def _from_phase0(self, candidate: Phase0Candidate) -> SourceCandidate:
        key = normalize_canonical_key(candidate.canonical_key)
        return SourceCandidate(
            provider_kind=self.provider_kind,
            canonical_key=key,
            normalized_url=self._parser.canonical_url(key),
            title=candidate.title,
            language=candidate.language,
            excerpt=candidate.excerpt,
            position_label=_position_label(candidate.locator),
            raw_metadata=dict(candidate.provider_metadata),
        )


__all__ = [
    "JW_PROVIDER_KIND",
    "JwSourceProvider",
    "SearchPayloadLoader",
    "normalize_canonical_key",
]
