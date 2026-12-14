"""JW vectorsearch Source Provider adapter (Phase 0 contract).

The external ``vectorsearch`` project is one Source Provider among others. It
prints query results as JSON (``main.py --json``)::

    {
      "query": "祈りについて",
      "collection": "wol-ja",
      "results": [
        {"metadata": {...}, "content": "paragraph text"},
        ...
      ],
      "summary": null
    }

The metadata comes from the Chroma documents built out of WOL HTML pages
(``data-pid`` paragraphs): ``docid`` (publication document id), ``paragraph``,
``rel_paragraph``, ``parNum``, ``title``, ``book``, ``filename``, and the
absolute ``source`` path of the HTML file.

Normalization rules fixed here:

- the canonical key is ``metadata["docid"]``; a result without it is not
  registrable and is skipped (``strict`` parsing raises instead),
- the canonical URL is built from the docid, never from display text,
- paragraph locator fields are kept for excerpt references,
- the absolute ``source`` path stays inside the provider (only
  ``has_source_file`` is exposed), because clients and the LLM never address
  filesystem paths,
- nothing here performs network or file I/O. The caller passes an
  already-fetched JSON payload; full-text fetch is a later phase.

Tests use ``tests/fixtures/jw_vectorsearch/`` and a fake payload, never the
real service.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

JW_PROVIDER_KIND = "jw_vectorsearch"
JW_LANGUAGE = "ja"
JW_WOL_BASE_URL = "https://wol.jw.org/ja/wol/d/r7/lp-j"

#: Metadata keys kept as the passage locator (never the absolute file path).
_LOCATOR_KEYS = ("paragraph", "rel_paragraph", "parNum", "book", "filename")


class MissingCanonicalKeyError(ValueError):
    """A search result has no stable provider identity (``docid``)."""


@dataclass(frozen=True)
class SourceCandidate:
    """Provider-neutral search result, before it becomes a Source row."""

    provider_kind: str
    canonical_key: str
    canonical_url: str
    title: str
    language: str | None
    excerpt: str
    locator: dict = field(default_factory=dict)
    provider_metadata: dict = field(default_factory=dict)
    has_source_file: bool = False


class JwVectorSearchProvider:
    """Parse vectorsearch output into :class:`SourceCandidate` values."""

    provider_kind = JW_PROVIDER_KIND

    def __init__(
        self,
        *,
        language: str = JW_LANGUAGE,
        base_url: str = JW_WOL_BASE_URL,
    ) -> None:
        self.language = language
        self.base_url = base_url.rstrip("/")

    def canonical_url(self, canonical_key: str) -> str:
        """Return the stable WOL URL for a docid."""
        return f"{self.base_url}/{canonical_key}"

    def parse_result(
        self, result: dict, *, collection: str | None = None
    ) -> SourceCandidate:
        """Normalize one ``results[]`` entry.

        Raises :class:`MissingCanonicalKeyError` when ``docid`` is absent or
        empty, so the caller cannot register an unidentifiable result.
        """
        if not isinstance(result, dict):
            raise ValueError("search result must be an object")
        metadata = result.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}

        raw_key = metadata.get("docid")
        canonical_key = str(raw_key).strip() if raw_key is not None else ""
        if not canonical_key:
            raise MissingCanonicalKeyError(
                "vectorsearch result has no canonical docid"
            )

        title = str(
            metadata.get("title") or metadata.get("book") or ""
        ).strip()
        excerpt = str(result.get("content") or "").strip()

        locator: dict[str, str] = {}
        for key in _LOCATOR_KEYS:
            value = metadata.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                locator[key] = text

        provider_metadata: dict[str, object] = {"docid": canonical_key}
        for key, value in metadata.items():
            if key in ("source", "docid"):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                provider_metadata[str(key)] = value
        if collection:
            provider_metadata.setdefault("collection", collection)

        return SourceCandidate(
            provider_kind=self.provider_kind,
            canonical_key=canonical_key,
            canonical_url=self.canonical_url(canonical_key),
            title=title,
            language=self.language,
            excerpt=excerpt,
            locator=locator,
            provider_metadata=provider_metadata,
            has_source_file=bool(metadata.get("source")),
        )

    def parse_search_payload(
        self, payload: dict, *, strict: bool = False
    ) -> list[SourceCandidate]:
        """Normalize a full search JSON payload.

        Invalid or identity-less results are skipped (the plan forbids
        registering them). ``strict=True`` raises instead, for validation
        tooling.
        """
        if not isinstance(payload, dict):
            raise ValueError("search payload must be an object")
        results = payload.get("results")
        if results is None:
            results = []
        if not isinstance(results, list):
            raise ValueError("search payload 'results' must be a list")

        collection = payload.get("collection")
        collection_name = str(collection) if collection is not None else None

        candidates: list[SourceCandidate] = []
        for result in results:
            try:
                candidate = self.parse_result(
                    result, collection=collection_name
                )
            except MissingCanonicalKeyError:
                if strict:
                    raise
                logger.info("Skipping vectorsearch result without docid")
                continue
            except ValueError:
                if strict:
                    raise
                logger.info("Skipping malformed vectorsearch result")
                continue
            candidates.append(candidate)
        return candidates


def parse_search_payload(
    payload: dict,
    *,
    provider: JwVectorSearchProvider | None = None,
    strict: bool = False,
) -> list[SourceCandidate]:
    """Module-level convenience wrapper around ``parse_search_payload``."""
    return (provider or JwVectorSearchProvider()).parse_search_payload(
        payload, strict=strict
    )


class _ParagraphParser(HTMLParser):
    """Collect ``<p data-pid="...">`` text from a WOL HTML source file."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[dict] = []
        self._pid: str | None = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "p" or self._pid is not None:
            return
        attributes = dict(attrs)
        pid = (attributes.get("data-pid") or "").strip()
        if pid:
            self._pid = pid
            self._buffer = []

    def handle_data(self, data):
        if self._pid is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if tag != "p" or self._pid is None:
            return
        text = " ".join("".join(self._buffer).split())
        if text:
            self.paragraphs.append({"paragraph": self._pid, "text": text})
        self._pid = None
        self._buffer = []


def extract_source_paragraphs(html: str) -> list[dict]:
    """Return ``[{"paragraph": pid, "text": ...}]`` in document order."""
    parser = _ParagraphParser()
    parser.feed(html or "")
    parser.close()
    return parser.paragraphs


def source_paragraph_text(html: str, paragraph_id: str) -> str | None:
    """Return one paragraph body from a WOL HTML source file, or None."""
    for paragraph in extract_source_paragraphs(html):
        if paragraph["paragraph"] == str(paragraph_id):
            return paragraph["text"]
    return None
