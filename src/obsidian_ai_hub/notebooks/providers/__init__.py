"""Source Provider contract (plan Phase 1 item 4).

A provider turns external search results into provider-neutral
:class:`SourceCandidate` values. Identity is always the provider's canonical
key plus the URL derived from it; display titles and client-supplied text are
never used to identify a source.

Phase 1 implements search-result registration only. ``fetch_full_text`` is
part of the contract but its implementation is Phase 5 work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class SourceCandidate:
    """Normalized search result, before it becomes a Source row.

    ``canonical_key`` is the provider's stable identity (for JW, the external
    ``docid``). ``normalized_url`` must be derived from that key, never copied
    from client display text.
    """

    provider_kind: str
    canonical_key: str
    normalized_url: str
    title: str = ""
    language: str | None = None
    excerpt: str = ""
    position_label: str = ""
    raw_metadata: dict[str, object] = field(default_factory=dict, compare=False)


@runtime_checkable
class SourceProvider(Protocol):
    """Interface every external Source Provider implements."""

    provider_kind: str

    def search(self, query: str, *, limit: int) -> list[SourceCandidate]:
        """Return normalized candidates for *query* (at most *limit*)."""

    def resolve(self, canonical_key: str) -> SourceCandidate:
        """Re-derive a candidate from its canonical key alone."""

    def fetch_full_text(self, source: SourceCandidate) -> str:
        """Fetch and return full text for a source (not in Phase 1)."""
