"""JW vectorsearch Source Provider contract.

Parses a hand-written fixture modeled on ``vectorsearch/main.py --json`` and a
small WOL source-file excerpt. The provider performs no network or file I/O;
a socket guard proves the parse path never opens a connection.
"""

import json
import socket
from pathlib import Path

import pytest

from obsidian_ai_hub.notebooks import jw_source as jw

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


def test_parse_normalizes_candidates(payload, no_network):
    candidates = jw.parse_search_payload(payload)

    assert [c.canonical_key for c in candidates] == ["2026001", "2026001"]
    first = candidates[0]
    assert first.provider_kind == "jw_vectorsearch"
    assert first.canonical_url == "https://wol.jw.org/ja/wol/d/r7/lp-j/2026001"
    assert first.title == "祈りを学ぶ"
    assert first.language == "ja"
    assert first.excerpt == "祈りは神との親しい関係を保つ助けになります。"
    assert first.locator == {
        "paragraph": "15",
        "parNum": "15",
        "book": "ものみの塔 2026年第1号",
        "filename": "2026001.html",
    }
    assert first.provider_metadata["docid"] == "2026001"
    assert first.provider_metadata["collection"] == "wol-ja"
    # The absolute provider file path is never part of the normalized result.
    assert "source" not in first.provider_metadata
    assert first.has_source_file is True


def test_missing_canonical_key_is_rejected(payload, no_network):
    provider = jw.JwVectorSearchProvider()
    identityless = payload["results"][2]

    with pytest.raises(jw.MissingCanonicalKeyError):
        provider.parse_result(identityless)

    # Default payload parsing skips it; strict validation surfaces it.
    assert len(provider.parse_search_payload(payload)) == 2
    with pytest.raises(jw.MissingCanonicalKeyError):
        provider.parse_search_payload(payload, strict=True)


def test_source_excerpt_matches_paragraph_locators(payload, no_network):
    html = SOURCE_HTML.read_text(encoding="utf-8")
    paragraphs = jw.extract_source_paragraphs(html)

    assert [p["paragraph"] for p in paragraphs] == ["15", "16"]
    for candidate in jw.parse_search_payload(payload):
        paragraph_id = candidate.locator["paragraph"]
        assert jw.source_paragraph_text(html, paragraph_id) == candidate.excerpt
    assert jw.source_paragraph_text(html, "99") is None


def test_malformed_payload_is_rejected(no_network):
    with pytest.raises(ValueError):
        jw.parse_search_payload([])
    with pytest.raises(ValueError):
        jw.parse_search_payload({"results": "not-a-list"})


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

    candidate = jw.parse_search_payload(payload)[0]
    assert candidate.canonical_key == "2026001"
    assert candidate.provider_metadata["docid"] == "2026001"


def test_falsy_malformed_results_are_not_silently_accepted(no_network):
    for results in ("", {}, 0):
        with pytest.raises(ValueError):
            jw.parse_search_payload({"results": results}, strict=True)
