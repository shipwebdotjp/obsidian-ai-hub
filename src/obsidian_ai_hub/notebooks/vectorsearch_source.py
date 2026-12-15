"""External vectorsearch Source Provider adapter.

The external ``vectorsearch`` project is a generic search connector: it
indexes provider-managed documents and returns results as JSON (``main.py
--json``)::

    {
      "query": "検索例",
      "collection": "example-ja",
      "results": [
        {"metadata": {...}, "content": "paragraph text"},
        ...
      ],
      "summary": null
    }

The metadata comes from the indexed documents, which are built from source
HTML pages with ``data-pid`` paragraphs. Typical keys are ``docid`` (publication
document id), ``paragraph``, ``rel_paragraph``, ``parNum``, ``title``,
``book``, ``filename``, and the absolute ``source`` path of the HTML file.

Normalization rules fixed here:

- the canonical key is ``metadata["docid"]``; a result without it is not
  registrable and is skipped (``strict`` parsing raises instead),
- the canonical URL is built from the docid, never from display text,
- paragraph locator fields are kept for excerpt references,
- the absolute ``source`` path stays inside the provider (only
  ``has_source_file`` is exposed), because clients and the LLM never address
  filesystem paths,
- nothing here performs network or file I/O. The caller passes an
  already-fetched JSON payload and a caller-supplied base URL; full-text fetch
  is a later phase.

Tests use ``tests/fixtures/vectorsearch/`` and a fake payload, never the real
service.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from html.parser import HTMLParser

from .providers import SourceCandidate
from .providers.registry import VECTORSEARCH_PROVIDER_KIND

logger = logging.getLogger(__name__)
VECTORSEARCH_DEFAULT_LANGUAGE = "ja"

#: Metadata keys kept as the passage locator (never the absolute file path).
_LOCATOR_KEYS = ("paragraph", "rel_paragraph", "parNum", "book", "filename")

#: Loader signature: ``(query, limit) -> vectorsearch JSON payload``.
SearchPayloadLoader = Callable[[str, int], dict]

#: Full-text loader signature: ``(source) -> bytes`` (``str`` is accepted and
#: encoded as UTF-8). No network invocation lives in this module.
FetchTextLoader = Callable[[SourceCandidate], bytes | str]

_CANONICAL_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


class MissingCanonicalKeyError(ValueError):
    """A search result has no stable provider identity (``docid``)."""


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


class VectorSearchProvider:
    """Typed adapter for external vectorsearch payloads."""

    provider_kind = VECTORSEARCH_PROVIDER_KIND

    def __init__(
        self,
        *,
        base_url: str,
        search_loader: SearchPayloadLoader | None = None,
        fetch_loader: FetchTextLoader | None = None,
        language: str = VECTORSEARCH_DEFAULT_LANGUAGE,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be a non-empty string")
        normalized_base = base_url.strip().rstrip("/")
        if not normalized_base:
            raise ValueError("base_url must be a non-empty string")
        self.base_url = normalized_base
        self.language = language
        self._search_loader = search_loader
        self._fetch_loader = fetch_loader

    def canonical_url(self, canonical_key: str) -> str:
        """Return the stable URL for a canonical document id."""
        return f"{self.base_url}/{normalize_canonical_key(canonical_key)}"

    def parse_result(
        self, result: dict, *, collection: str | None = None
    ) -> SourceCandidate:
        """Normalize one ``results[]`` entry.

        Raises :class:`MissingCanonicalKeyError` when ``docid`` is absent or
        empty, so the caller cannot register an unidentifiable result. Raises
        ``ValueError`` when the key is not safe.
        """
        if not isinstance(result, dict):
            raise ValueError("search result must be an object")
        metadata = result.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}

        raw_key = metadata.get("docid")
        if raw_key is None or (isinstance(raw_key, str) and not raw_key.strip()):
            raise MissingCanonicalKeyError(
                "vectorsearch result has no canonical docid"
            )
        canonical_key = normalize_canonical_key(raw_key)

        title = str(metadata.get("title") or metadata.get("book") or "").strip()
        excerpt = str(result.get("content") or "").strip()

        locator: dict[str, str] = {}
        for key in _LOCATOR_KEYS:
            value = metadata.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                locator[key] = text

        raw_metadata: dict[str, object] = {"docid": canonical_key}
        for key, value in metadata.items():
            if key in ("source", "docid"):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                raw_metadata[str(key)] = value
        if collection:
            raw_metadata.setdefault("collection", collection)

        return SourceCandidate(
            provider_kind=self.provider_kind,
            canonical_key=canonical_key,
            normalized_url=self.canonical_url(canonical_key),
            title=title,
            language=self.language,
            excerpt=excerpt,
            position_label=_position_label(locator),
            locator=locator,
            raw_metadata=raw_metadata,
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
                candidate = self.parse_result(result, collection=collection_name)
            except MissingCanonicalKeyError:
                if strict:
                    raise
                logger.info("Skipping vectorsearch result without docid")
                continue
            except ValueError:
                if strict:
                    raise
                logger.info("Skipping malformed or unsafe vectorsearch result")
                continue
            candidates.append(candidate)
        return candidates

    def search(self, query: str, *, limit: int = 10) -> list[SourceCandidate]:
        """Parse one vectorsearch payload and return at most *limit* candidates.

        ``search_loader`` performs the real external invocation; when it is not
        configured, this phase refuses to guess and raises ``NotImplementedError``.
        Results without a canonical key are skipped.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if self._search_loader is None:
            raise NotImplementedError(
                "vectorsearch invocation is out of scope in Phase 1; "
                "inject a search_loader to parse an existing payload"
            )

        payload = self._search_loader(query.strip(), limit)
        return self.parse_search_payload(payload)[:limit]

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
            normalized_url=self.canonical_url(key),
            title="",
            language=self.language,
            excerpt="",
            position_label="",
            raw_metadata={"docid": key},
        )

    def fetch_full_text(self, source: SourceCandidate) -> bytes:
        """Return full-text bytes for *source* through the injected loader.

        The source identity is validated before the loader runs: the provider
        kind must match, the canonical key must be normalized, the normalized
        URL must be the provider's canonical URL for that key, and any
        ``docid`` metadata must agree with the key. Without a ``fetch_loader``
        the method refuses with ``NotImplementedError`` (no network calls are
        made here).
        """
        if not isinstance(source, SourceCandidate):
            raise ValueError("source must be a SourceCandidate")
        if source.provider_kind != self.provider_kind:
            raise ValueError(
                f"expected a {self.provider_kind} source, "
                f"got {source.provider_kind!r}"
            )
        try:
            key = normalize_canonical_key(source.canonical_key)
        except ValueError as exc:
            raise ValueError("source canonical_key is not valid") from exc
        if key != source.canonical_key:
            raise ValueError("source canonical_key is not normalized")
        expected_url = self.canonical_url(key)
        if source.normalized_url != expected_url:
            raise ValueError("source normalized_url does not match canonical_key")
        docid = source.raw_metadata.get("docid") if source.raw_metadata else None
        if docid is not None:
            try:
                docid_key = normalize_canonical_key(docid)
            except ValueError as exc:
                raise ValueError("source metadata docid is invalid") from exc
            if docid_key != key:
                raise ValueError("source metadata docid does not match canonical_key")
        if self._fetch_loader is None:
            raise NotImplementedError(
                "vectorsearch full-text fetch requires an injected fetch_loader"
            )

        result = self._fetch_loader(source)
        if isinstance(result, bytearray):
            return bytes(result)
        if isinstance(result, str):
            return result.encode("utf-8")
        if isinstance(result, bytes):
            return result
        raise ValueError("fetch_loader must return bytes or str")


def parse_search_payload(
    payload: dict,
    *,
    base_url: str | None = None,
    provider: VectorSearchProvider | None = None,
    strict: bool = False,
) -> list[SourceCandidate]:
    """Module-level convenience wrapper around ``parse_search_payload``.

    Pass exactly one of ``provider`` or ``base_url``.
    """
    if provider is not None:
        if base_url is not None:
            raise ValueError("pass either base_url or provider, not both")
    else:
        if base_url is None:
            raise ValueError("base_url or provider is required")
        provider = VectorSearchProvider(base_url=base_url)
    return provider.parse_search_payload(payload, strict=strict)


class _ParagraphParser(HTMLParser):
    """Collect ``<p data-pid="...">`` text from a source HTML file."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[dict] = []
        self._pid: str | None = None
        self._buffer: list[str] = []

    def _flush_paragraph(self) -> None:
        if self._pid is None:
            return
        text = " ".join("".join(self._buffer).split())
        if text:
            self.paragraphs.append({"paragraph": self._pid, "text": text})
        self._pid = None
        self._buffer = []

    def handle_starttag(self, tag, attrs):
        if tag != "p":
            return
        # Any new paragraph implicitly closes an unclosed data-pid paragraph.
        self._flush_paragraph()
        attributes = dict(attrs)
        pid = (attributes.get("data-pid") or "").strip()
        if pid:
            self._pid = pid
            self._buffer = []

    def handle_data(self, data):
        if self._pid is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "p":
            self._flush_paragraph()

    def close(self) -> None:
        super().close()
        self._flush_paragraph()


def extract_source_paragraphs(html: str) -> list[dict]:
    """Return ``[{"paragraph": pid, "text": ...}]`` in document order."""
    parser = _ParagraphParser()
    parser.feed(html or "")
    parser.close()
    return parser.paragraphs


def source_paragraph_text(html: str, paragraph_id: str) -> str | None:
    """Return one paragraph body from a source HTML file, or None."""
    for paragraph in extract_source_paragraphs(html):
        if paragraph["paragraph"] == str(paragraph_id):
            return paragraph["text"]
    return None
