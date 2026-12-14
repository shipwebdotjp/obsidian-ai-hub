"""External vectorsearch Source Provider adapter (plan Phase 0 item 7 / Phase 1 item 4).

The adapter parses a hand-written fixture modeled on
``vectorsearch/main.py --json`` and a small source-file excerpt, then exposes
the provider-neutral ``search`` / ``resolve`` / ``fetch_full_text`` contract.
A socket guard proves the parse path never opens a connection; the only
external invocation is an injected loader that the tests replace with the
fixture payload.
"""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from pathlib import Path

import pytest

from obsidian_ai_hub.notebooks import vectorsearch_source as vs
from obsidian_ai_hub.notebooks.providers import SourceCandidate, SourceProvider

FIXTURES = Path(__file__).parent / "fixtures" / "vectorsearch"
SEARCH_JSON = FIXTURES / "search_results.json"
SOURCE_HTML = FIXTURES / "source_excerpt.html"
BASE_URL = "https://wol.jw.org/ja/wol/d/r7/lp-j"


@pytest.fixture
def payload() -> dict:
    return json.loads(SEARCH_JSON.read_text(encoding="utf-8"))


@pytest.fixture
def no_network(monkeypatch):
    def _blocked(*args, **kwargs):
        raise AssertionError("network access is not allowed in this test")

    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    return _blocked


@pytest.fixture
def provider(payload) -> vs.VectorSearchProvider:
    return vs.VectorSearchProvider(
        base_url=BASE_URL,
        search_loader=lambda query, limit: payload,
    )


def test_parse_normalizes_candidates(payload, no_network):
    candidates = vs.parse_search_payload(payload, base_url=BASE_URL)

    assert [c.canonical_key for c in candidates] == ["2026001", "2026001"]
    first = candidates[0]
    assert first.provider_kind == "vectorsearch"
    assert first.normalized_url == f"{BASE_URL}/2026001"
    assert first.canonical_url == first.normalized_url
    assert first.title == "祈りを学ぶ"
    assert first.language == "ja"
    assert first.excerpt == "祈りは神との親しい関係を保つ助けになります。"
    assert first.position_label == "15"
    assert first.locator == {
        "paragraph": "15",
        "parNum": "15",
        "book": "ものみの塔 2026年第1号",
        "filename": "2026001.html",
    }
    assert first.raw_metadata["docid"] == "2026001"
    assert first.raw_metadata["collection"] == "wol-ja"
    assert first.provider_metadata == first.raw_metadata
    # The absolute provider file path is never part of the normalized result.
    assert "source" not in first.raw_metadata
    assert first.has_source_file is True


def test_missing_canonical_key_is_rejected(payload, no_network):
    provider = vs.VectorSearchProvider(base_url=BASE_URL)
    identityless = payload["results"][2]

    with pytest.raises(vs.MissingCanonicalKeyError):
        provider.parse_result(identityless)

    # Default payload parsing skips it; strict validation surfaces it.
    assert len(provider.parse_search_payload(payload)) == 2
    with pytest.raises(vs.MissingCanonicalKeyError):
        provider.parse_search_payload(payload, strict=True)


def test_source_excerpt_matches_paragraph_locators(payload, no_network):
    html = SOURCE_HTML.read_text(encoding="utf-8")
    paragraphs = vs.extract_source_paragraphs(html)

    assert [p["paragraph"] for p in paragraphs] == ["15", "16"]
    for candidate in vs.parse_search_payload(payload, base_url=BASE_URL):
        assert vs.source_paragraph_text(
            html, candidate.position_label
        ) == candidate.excerpt
    assert vs.source_paragraph_text(html, "99") is None


def test_extract_source_paragraphs_handles_omitted_end_tags(no_network):
    html = '<p data-pid="15">first<p data-pid="16">second<p data-pid="17">third'

    paragraphs = vs.extract_source_paragraphs(html)

    assert paragraphs == [
        {"paragraph": "15", "text": "first"},
        {"paragraph": "16", "text": "second"},
        {"paragraph": "17", "text": "third"},
    ]


def test_malformed_payload_is_rejected(no_network):
    with pytest.raises(ValueError):
        vs.parse_search_payload([], base_url=BASE_URL)
    with pytest.raises(ValueError):
        vs.parse_search_payload({"results": "not-a-list"}, base_url=BASE_URL)


def test_numeric_docid_is_normalized_to_the_canonical_key(no_network):
    payload = {
        "query": "祈り",
        "collection": "wol-ja",
        "results": [
            {
                "metadata": {"docid": 2026001, "paragraph": "15"},
                "content": "本文",
            }
        ],
    }

    candidate = vs.parse_search_payload(payload, base_url=BASE_URL)[0]
    assert candidate.canonical_key == "2026001"
    assert candidate.raw_metadata["docid"] == "2026001"


def test_falsy_malformed_results_are_not_silently_accepted(no_network):
    for results in ("", {}, 0):
        with pytest.raises(ValueError):
            vs.parse_search_payload(
                {"results": results}, base_url=BASE_URL, strict=True
            )


def test_provider_satisfies_the_source_provider_contract(provider):
    assert isinstance(provider, SourceProvider)
    assert provider.provider_kind == "vectorsearch"


def test_requires_a_caller_supplied_base_url(no_network):
    with pytest.raises(ValueError):
        vs.VectorSearchProvider(base_url="")
    with pytest.raises(ValueError):
        vs.VectorSearchProvider(base_url=" / ")
    with pytest.raises(TypeError):
        vs.VectorSearchProvider()  # type: ignore[call-arg]


def test_base_url_is_stripped_before_building_urls(no_network):
    provider = vs.VectorSearchProvider(base_url="  https://example.test/base/  ")

    assert provider.base_url == "https://example.test/base"
    assert provider.canonical_url("2026001") == "https://example.test/base/2026001"


def test_module_parse_requires_exactly_one_source_of_identity(payload, no_network):
    provider = vs.VectorSearchProvider(base_url=BASE_URL)

    candidates = vs.parse_search_payload(payload, provider=provider)
    assert [c.canonical_key for c in candidates] == ["2026001", "2026001"]

    with pytest.raises(ValueError):
        vs.parse_search_payload(payload)
    with pytest.raises(ValueError):
        vs.parse_search_payload(payload, base_url=BASE_URL, provider=provider)


def test_search_normalizes_fixture_results(provider, no_network):
    candidates = provider.search("祈りについて", limit=10)

    assert [c.canonical_key for c in candidates] == ["2026001", "2026001"]
    first = candidates[0]
    assert first.provider_kind == "vectorsearch"
    assert first.normalized_url == f"{BASE_URL}/2026001"
    assert first.title == "祈りを学ぶ"
    assert first.language == "ja"
    assert first.excerpt == "祈りは神との親しい関係を保つ助けになります。"
    assert first.position_label == "15"
    assert first.raw_metadata["docid"] == "2026001"
    assert first.raw_metadata["collection"] == "wol-ja"
    # The provider's absolute source path is never exposed.
    assert "source" not in first.raw_metadata
    assert not any(
        isinstance(value, str) and value.startswith("/srv/")
        for value in first.raw_metadata.values()
    )
    assert candidates[1].position_label == "16"


def test_search_skips_results_without_a_canonical_key(provider, no_network):
    candidates = provider.search("祈り", limit=10)

    assert all(c.canonical_key == "2026001" for c in candidates)
    assert len(candidates) == 2


def test_search_skips_unsafe_canonical_keys(no_network):
    provider = vs.VectorSearchProvider(
        base_url=BASE_URL,
        search_loader=lambda query, limit: {
            "results": [
                {"metadata": {"docid": "../admin"}, "content": "unsafe"},
                {"metadata": {"docid": "2026001"}, "content": "safe"},
            ]
        },
    )

    candidates = provider.search("祈り", limit=10)

    assert [c.canonical_key for c in candidates] == ["2026001"]
    assert candidates[0].normalized_url == f"{BASE_URL}/2026001"


def test_search_honors_limit(payload, no_network):
    seen = {}

    def loader(query, limit):
        seen["query"] = query
        seen["limit"] = limit
        return payload

    provider = vs.VectorSearchProvider(base_url=BASE_URL, search_loader=loader)
    candidates = provider.search("  祈り  ", limit=1)

    assert len(candidates) == 1
    assert seen == {"query": "祈り", "limit": 1}


def test_search_requires_a_configured_loader(no_network):
    provider = vs.VectorSearchProvider(base_url=BASE_URL)

    with pytest.raises(NotImplementedError):
        provider.search("祈り", limit=5)


@pytest.mark.parametrize("query", ["", "   ", None])
def test_search_rejects_blank_queries(provider, query, no_network):
    with pytest.raises(ValueError):
        provider.search(query, limit=5)


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_search_rejects_invalid_limits(provider, limit, no_network):
    with pytest.raises(ValueError):
        provider.search("祈り", limit=limit)


def test_resolve_rederives_identity_from_the_key(provider, no_network):
    resolved = provider.resolve("2026001")

    assert resolved.provider_kind == "vectorsearch"
    assert resolved.canonical_key == "2026001"
    assert resolved.normalized_url == f"{BASE_URL}/2026001"
    assert resolved.raw_metadata == {"docid": "2026001"}
    # Display text is not part of identity and is unknown before search.
    assert resolved.title == ""
    assert resolved.excerpt == ""


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001",
        "2026/001",
        "../1",
        ".",
        "..",
        "%2e%2e",
    ],
)
def test_resolve_rejects_display_text_and_unsafe_keys(provider, value, no_network):
    with pytest.raises(ValueError):
        provider.resolve(value)


def test_resolve_accepts_numeric_docid(provider, no_network):
    assert provider.resolve(2026001).canonical_key == "2026001"


def test_fetch_full_text_is_not_implemented(provider, no_network):
    candidate = provider.resolve("2026001")

    with pytest.raises(NotImplementedError):
        provider.fetch_full_text(candidate)


def test_boolean_docid_is_not_accepted(no_network):
    payload = {
        "results": [
            {"metadata": {"docid": True}, "content": "boolean identity"},
            {"metadata": {"docid": "2026001"}, "content": "safe"},
        ]
    }

    candidates = vs.parse_search_payload(payload, base_url=BASE_URL)
    assert [c.canonical_key for c in candidates] == ["2026001"]
    with pytest.raises(ValueError):
        vs.parse_search_payload(payload, base_url=BASE_URL, strict=True)


def test_malformed_payload_from_loader_is_rejected(no_network):
    provider = vs.VectorSearchProvider(
        base_url=BASE_URL,
        search_loader=lambda query, limit: {"results": ""},
    )

    with pytest.raises(ValueError):
        provider.search("祈り", limit=5)


def test_candidates_are_provider_neutral_values():
    candidate = SourceCandidate(
        provider_kind="vectorsearch",
        canonical_key="2026001",
        normalized_url=f"{BASE_URL}/2026001",
    )

    assert candidate.title == ""
    assert candidate.language is None
    assert candidate.excerpt == ""
    assert candidate.position_label == ""
    assert candidate.raw_metadata == {}
    # Dict payloads are excluded from equality/hash, so candidates stay hashable.
    assert isinstance(hash(candidate), int)
    # A provider-file flag is inventory detail, not candidate identity.
    assert replace(candidate, has_source_file=True) == candidate
