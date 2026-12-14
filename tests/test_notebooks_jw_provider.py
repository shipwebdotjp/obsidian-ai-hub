"""JW Source Provider adapter (plan Phase 1 item 4).

The provider wraps the Phase 0 normalization contract behind ``search`` /
``resolve`` / ``fetch_full_text``. A socket guard proves the parse path never
opens a connection; the only external invocation is an injected loader that
the tests replace with a fixture payload.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from obsidian_ai_hub.notebooks import jw_source
from obsidian_ai_hub.notebooks.providers import SourceCandidate, SourceProvider
from obsidian_ai_hub.notebooks.providers import jw

FIXTURES = Path(__file__).parent / "fixtures" / "jw_vectorsearch"
SEARCH_JSON = FIXTURES / "search_results.json"
SOURCE_HTML = FIXTURES / "source_excerpt.html"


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
def provider(payload) -> jw.JwSourceProvider:
    return jw.JwSourceProvider(
        search_loader=lambda query, limit: payload
    )


def test_provider_satisfies_the_source_provider_contract(provider):
    assert isinstance(provider, SourceProvider)
    assert provider.provider_kind == "jw"


def test_search_normalizes_fixture_results(provider, no_network):
    candidates = provider.search("祈りについて", limit=10)

    assert [c.canonical_key for c in candidates] == ["2026001", "2026001"]
    first = candidates[0]
    assert first.provider_kind == "jw"
    assert first.normalized_url == (
        "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001"
    )
    assert first.title == "祈りを学ぶ"
    assert first.language == "ja"
    assert first.excerpt == "祈りは神との親しい関係を保つ助けになります。"
    assert first.position_label == "15"
    assert first.raw_metadata["docid"] == "2026001"
    assert first.raw_metadata["collection"] == "wol-ja"
    assert first.raw_metadata["book"] == "ものみの塔 2026年第1号"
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
    provider = jw.JwSourceProvider(
        search_loader=lambda query, limit: {
            "results": [
                {"metadata": {"docid": "../admin"}, "content": "unsafe"},
                {"metadata": {"docid": "2026001"}, "content": "safe"},
            ]
        }
    )

    candidates = provider.search("祈り", limit=10)

    assert [c.canonical_key for c in candidates] == ["2026001"]
    assert candidates[0].normalized_url == (
        "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001"
    )


def test_search_honors_limit(payload, no_network):
    seen = {}

    def loader(query, limit):
        seen["query"] = query
        seen["limit"] = limit
        return payload

    provider = jw.JwSourceProvider(search_loader=loader)
    candidates = provider.search("  祈り  ", limit=1)

    assert len(candidates) == 1
    assert seen == {"query": "祈り", "limit": 1}


def test_search_requires_a_configured_loader(no_network):
    provider = jw.JwSourceProvider()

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

    assert resolved.provider_kind == "jw"
    assert resolved.canonical_key == "2026001"
    assert resolved.normalized_url == (
        "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001"
    )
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


def test_numeric_docids_are_normalized(no_network):
    provider = jw.JwSourceProvider(
        search_loader=lambda query, limit: {
            "collection": "wol-ja",
            "results": [
                {"metadata": {"docid": 2026001, "paragraph": "15"}, "content": "本文"}
            ],
        }
    )

    candidate = provider.search("祈り", limit=5)[0]

    assert candidate.canonical_key == "2026001"
    assert candidate.raw_metadata["docid"] == "2026001"


def test_malformed_payload_is_rejected(no_network):
    provider = jw.JwSourceProvider(search_loader=lambda query, limit: {"results": ""})

    with pytest.raises(ValueError):
        provider.search("祈り", limit=5)


def test_fixture_excerpts_match_the_source_file(provider, no_network):
    html = SOURCE_HTML.read_text(encoding="utf-8")
    paragraphs = jw_source.extract_source_paragraphs(html)

    assert [p["paragraph"] for p in paragraphs] == ["15", "16"]
    for candidate in provider.search("祈り", limit=10):
        assert jw_source.source_paragraph_text(
            html, candidate.position_label
        ) == candidate.excerpt


def test_candidates_are_provider_neutral_values():
    candidate = SourceCandidate(
        provider_kind="jw",
        canonical_key="2026001",
        normalized_url="https://wol.jw.org/ja/wol/d/r7/lp-j/2026001",
    )

    assert candidate.title == ""
    assert candidate.language is None
    assert candidate.excerpt == ""
    assert candidate.position_label == ""
    assert candidate.raw_metadata == {}
    # raw_metadata is excluded from equality/hash, so candidates stay hashable.
    assert isinstance(hash(candidate), int)
