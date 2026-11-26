from __future__ import annotations

import json
import unicodedata

from obsidian_ai_hub.research.vault_context import (
    parse_vault_results,
    render_vault_notes,
    rewrite_vault_links,
)


def _nfd(text: str) -> str:
    return unicodedata.normalize("NFD", text)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _result(
    relative_path: str, content: str, chunk_index: int | None = 0
) -> dict:
    metadata = {"relative_path": relative_path}
    if chunk_index is not None:
        metadata["chunk_index"] = chunk_index
    return {
        "content": content,
        "metadata": metadata,
    }


def test_parse_vault_results_dedupes_chunks_per_file():
    stem = _nfd("暗黙知を暗黙知でなくすためには？AIにもっと自分のことを@20260302_151642")
    path = f"copilot/copilot-conversations/{stem}.md"
    raw = json.dumps(
        [
            _result(path, "first chunk", chunk_index=1),
            _result(path, "second chunk", chunk_index=2),
            _result("copilot/other.md", "other note"),
        ]
    )

    notes = parse_vault_results(raw)

    assert len(notes) == 2
    assert notes[0].stem == stem
    assert notes[0].relative_path == path
    assert "first chunk" in notes[0].excerpt
    assert "second chunk" in notes[0].excerpt
    assert notes[0].link_target == stem


def test_parse_vault_results_keeps_unindexed_chunks():
    path = "copilot/copilot-conversations/note.md"
    raw = json.dumps(
        [
            _result(path, "first unindexed", chunk_index=None),
            _result(path, "second unindexed", chunk_index=None),
        ]
    )

    notes = parse_vault_results(raw)

    assert len(notes) == 1
    assert "first unindexed" in notes[0].excerpt
    assert "second unindexed" in notes[0].excerpt


def test_render_vault_notes_uses_exact_on_disk_name():
    stem = _nfd("AI時代の学びの実感@20260401_104534")
    notes = parse_vault_results(
        json.dumps([_result(f"copilot/copilot-conversations/{stem}.md", "excerpt")])
    )

    rendered = render_vault_notes(notes)

    assert f"[[{stem}]]" in rendered
    assert f"copilot/copilot-conversations/{stem}.md" in rendered
    assert "excerpt" in rendered


def test_rewrite_vault_links_normalizes_composed_wikilinks():
    stem = _nfd("暗黙知を暗黙知でなくすためには？AIにもっと自分のことを@20260302_151642")
    notes = parse_vault_results(
        json.dumps([_result(f"copilot/copilot-conversations/{stem}.md", "excerpt")])
    )
    composed = _nfc(stem)

    rewritten = rewrite_vault_links(f"参照: [[{composed}]]", notes)

    assert rewritten == f"参照: [[{stem}]]"


def test_rewrite_vault_links_converts_markdown_links_to_wikilinks():
    stem = _nfd("暗黙知を暗黙知でなくすためには？AIにもっと自分のことを@20260302_151642")
    notes = parse_vault_results(
        json.dumps([_result(f"copilot/copilot-conversations/{stem}.md", "excerpt")])
    )
    composed = _nfc(stem)

    rewritten = rewrite_vault_links(
        f"（[個人Vault, 2026a](<copilot/copilot-conversations/{composed}.md>)）",
        notes,
    )

    assert f"[[{stem}|個人Vault, 2026a]]" in rewritten


def test_rewrite_vault_links_keeps_external_links():
    stem = _nfd("AI時代の学びの実感@20260401_104534")
    notes = parse_vault_results(
        json.dumps([_result(f"copilot/{stem}.md", "excerpt")])
    )

    rewritten = rewrite_vault_links(
        "[site](https://example.com) [vault](<copilot/unknown.md>)", notes
    )

    assert "[site](https://example.com)" in rewritten
    assert "[vault](<copilot/unknown.md>)" in rewritten
