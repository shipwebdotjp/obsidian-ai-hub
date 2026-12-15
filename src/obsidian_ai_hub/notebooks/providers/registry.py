"""Source Provider capability registry.

A Source Provider kind is not only a label stored on ``sources``: it tells the
rest of the application which operations are valid for a Source. Keeping the
capabilities in one registry means web routes, fetch jobs, and the UI ask the
same question instead of branching on provider names in several places.

The kinds currently registered are:

``vectorsearch``
    External search connector result (reference/excerpt registration) with an
    optional full-text fetch adapter.
``manual``
    Human-entered URL/reference source. Registration only; never fetched.
``pasted_text``
    User-supplied text ingested directly into the application-owned content
    store as an immutable ready ``full_text`` representation.
``uploaded_file``
    User-uploaded TXT/MD/PDF/DOCX file. Extraction uses the shared
    :mod:`obsidian_ai_hub.documents.extraction` module; the original file and
    extracted full text are stored in the application-owned content store.
``web_extract``
    User-registered http(s) URL fetched through the shared Tavily Extract
    service. Registration and the first full-text fetch job are created
    together; the extracted content reuses the ``full_text``/Passage index.
"""

from __future__ import annotations

from dataclasses import dataclass

VECTORSEARCH_PROVIDER_KIND = "vectorsearch"
MANUAL_PROVIDER_KIND = "manual"
PASTED_TEXT_PROVIDER_KIND = "pasted_text"
UPLOADED_FILE_PROVIDER_KIND = "uploaded_file"
WEB_EXTRACT_PROVIDER_KIND = "web_extract"


@dataclass(frozen=True)
class ProviderCapabilities:
    """Operations a provider kind supports."""

    provider_kind: str
    supports_search: bool = False
    supports_fetch: bool = False
    supports_registration: bool = False
    supports_ingest: bool = False

    def as_payload(self) -> dict[str, bool]:
        return {
            "search": self.supports_search,
            "fetch": self.supports_fetch,
            "ingest": self.supports_ingest,
        }


_PROVIDERS: dict[str, ProviderCapabilities] = {
    VECTORSEARCH_PROVIDER_KIND: ProviderCapabilities(
        provider_kind=VECTORSEARCH_PROVIDER_KIND,
        supports_search=True,
        supports_fetch=True,
        supports_registration=True,
    ),
    MANUAL_PROVIDER_KIND: ProviderCapabilities(
        provider_kind=MANUAL_PROVIDER_KIND,
        supports_registration=True,
    ),
    PASTED_TEXT_PROVIDER_KIND: ProviderCapabilities(
        provider_kind=PASTED_TEXT_PROVIDER_KIND,
        supports_ingest=True,
    ),
    UPLOADED_FILE_PROVIDER_KIND: ProviderCapabilities(
        provider_kind=UPLOADED_FILE_PROVIDER_KIND,
        supports_ingest=True,
    ),
    WEB_EXTRACT_PROVIDER_KIND: ProviderCapabilities(
        provider_kind=WEB_EXTRACT_PROVIDER_KIND,
        supports_fetch=True,
    ),
}


def capabilities_for(provider_kind: str) -> ProviderCapabilities | None:
    """Return capabilities for *provider_kind*, or None when unknown."""
    if not isinstance(provider_kind, str):
        return None
    return _PROVIDERS.get(provider_kind)


def provider_capabilities() -> tuple[ProviderCapabilities, ...]:
    """Return all registered provider capabilities in stable order."""
    return tuple(_PROVIDERS.values())


def registrable_provider_kinds() -> frozenset[str]:
    """Provider kinds accepted by the candidate registration endpoint."""
    return frozenset(
        kind for kind, caps in _PROVIDERS.items() if caps.supports_registration
    )


def ingestible_provider_kinds() -> frozenset[str]:
    """Provider kinds accepted by user-content ingest endpoints."""
    return frozenset(
        kind for kind, caps in _PROVIDERS.items() if caps.supports_ingest
    )


def provider_supports_fetch(provider_kind: str) -> bool:
    """Return True when the provider implements full-text fetch."""
    caps = capabilities_for(provider_kind)
    return bool(caps and caps.supports_fetch)


def capabilities_payload(provider_kind: str) -> dict[str, bool]:
    """Return the UI-facing capability flags for a stored Source."""
    caps = capabilities_for(provider_kind)
    if caps is None:
        return {"search": False, "fetch": False, "ingest": False}
    return caps.as_payload()
