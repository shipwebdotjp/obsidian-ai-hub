"""Structured sources extraction for the notebook search tool result."""

from __future__ import annotations

import json

from obsidian_ai_hub.agents.runtime import _extract_notebook_sources


def _payload(**overrides):
    base = {
        "items": [
            {
                "notebook_source_id": "nbs_1",
                "source_id": "src_1",
                "representation_id": "rep_1",
                "passage_id": "psg_1",
                "text": "希望についての本文抜粋",
                "position_label": "p3",
                "normalized_url": "https://example.invalid/a",
            }
        ],
        "sources": [
            {
                "notebook_source_id": "nbs_1",
                "source_id": "src_1",
                "representation_id": "rep_1",
                "passage_id": "psg_1",
                "title": "資料A",
                "position_label": "p3",
                "normalized_url": "https://example.invalid/a",
                "injected": "dropped",
            }
        ],
        "citations": ["資料A p3"],
    }
    base.update(overrides)
    return json.dumps(base, ensure_ascii=False)


def test_extracts_sources_with_excerpt_and_key_allowlist():
    sources = _extract_notebook_sources("notebook_search_sources", _payload())
    assert sources is not None and len(sources) == 1
    entry = sources[0]
    assert entry["passage_id"] == "psg_1"
    assert entry["title"] == "資料A"
    assert entry["excerpt"] == "希望についての本文抜粋"
    assert "injected" not in entry
    assert "citations" not in entry


def test_other_tools_never_produce_sources():
    assert (
        _extract_notebook_sources("vault_search", _payload()) is None
    )


def test_malformed_or_empty_payloads_yield_none():
    assert _extract_notebook_sources("notebook_search_sources", "not json") is None
    assert _extract_notebook_sources("notebook_search_sources", json.dumps({})) is None
    assert (
        _extract_notebook_sources(
            "notebook_search_sources", json.dumps({"sources": []})
        )
        is None
    )
    assert (
        _extract_notebook_sources(
            "notebook_search_sources",
            json.dumps({"sources": [{"title": "no passage"}]}),
        )
        is None
    )


def test_sources_are_capped():
    many = [
        {"passage_id": f"psg_{i}", "title": f"t{i}"} for i in range(30)
    ]
    sources = _extract_notebook_sources(
        "notebook_search_sources", json.dumps({"sources": many})
    )
    assert sources is not None and len(sources) == 10
