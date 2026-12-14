"""Source Provider contract (plan Phase 1 item 4).

A provider turns external search results into provider-neutral
:class:`SourceCandidate` values. Identity is always the provider's canonical
key plus the URL derived from it; display titles and client-supplied text are
never used to identify a source.

Phase 1 implements search-result registration only. ``fetch_full_text`` is
part of the contract and is implemented by fetch-capable providers in Phase 5
through a caller-injected loader (no network in this repository).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class SourceCandidate:
    """Normalized search result, before it becomes a Source row.

    ``canonical_key`` is the provider's stable identity. ``normalized_url``
    must be derived from that key, never copied from client display text.

    ``locator`` keeps provider-specific position fields for excerpt
    references. It, ``raw_metadata``, and the provider-file flag are excluded
    from equality and hashing so a candidate remains a hashable value object;
    equality covers identity and the normalized content fields.
    """

    provider_kind: str
    canonical_key: str
    normalized_url: str
    title: str = ""
    language: str | None = None
    excerpt: str = ""
    position_label: str = ""
    #: Set when the provider can name an indexed passage for this result
    #: (Phase 5). Pinning uses it; without it the UI offers registration only.
    passage_id: str | None = field(default=None, compare=False)
    locator: dict[str, str] = field(default_factory=dict, compare=False)
    raw_metadata: dict[str, object] = field(default_factory=dict, compare=False)
    has_source_file: bool = field(default=False, compare=False)

    @property
    def canonical_url(self) -> str:
        """Backward-compatible name for :attr:`normalized_url`."""
        return self.normalized_url

    @property
    def provider_metadata(self) -> dict[str, object]:
        """Backward-compatible name for :attr:`raw_metadata`."""
        return self.raw_metadata


@runtime_checkable
class SourceProvider(Protocol):
    """Interface every external Source Provider implements."""

    provider_kind: str

    def search(self, query: str, *, limit: int) -> list[SourceCandidate]:
        """Return normalized candidates for *query* (at most *limit*)."""

    def resolve(self, canonical_key: str) -> SourceCandidate:
        """Re-derive a candidate from its canonical key alone."""

    def fetch_full_text(self, source: SourceCandidate) -> bytes | str:
        """Fetch and return full text for a source.

        Only providers that implement full-text fetch expose a working
        implementation; the default contract is to raise
        ``NotImplementedError`` when no loader is configured.
        """
