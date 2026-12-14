"""Notebook-scoped source search tool and scope enforcement (Phase 5 items 2-4).

Uses the isolated per-test SQLite DB, content store, and retrieval Chroma
path. Vector tests use a deterministic fake embedder; FTS tests disable the
embedder. No network or production database is touched.
"""

from __future__ import annotations

import json
import sqlite3

import pytest
from pydantic import ValidationError

from obsidian_ai_hub import database
from obsidian_ai_hub.agents import registry
from obsidian_ai_hub.notebooks import content_store, ids, notebook_index, passages
from obsidian_ai_hub.notebooks import representations
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.retrieval import catalog, service as retrieval_service
from obsidian_ai_hub.retrieval.adapters import NOTEBOOK_PASSAGE_SOURCE_TYPE
from obsidian_ai_hub.retrieval.service import reset_embedder_cache

V100_DDL = """
CREATE TABLE IF NOT EXISTS source_passages (
    passage_id TEXT PRIMARY KEY,
    representation_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    position_label TEXT,
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_source_passages_representation_ordinal
    ON source_passages (representation_id, ordinal);
CREATE VIRTUAL TABLE IF NOT EXISTS notebook_passage_fts USING fts5(
    passage_id UNINDEXED,
    text
);
"""


def _install_v100_schema() -> None:
    conn = database.get_db_connection()
    try:
        conn.executescript(V100_DDL)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def v100_schema():
    _install_v100_schema()


class KeywordEmbedder:
    """Deterministic unit-vector embedder over disjoint keyword sets."""

    @staticmethod
    def _vec(text: str) -> list[float]:
        t = (text or "").lower()
        if "alpha-key" in t:
            return [1.0, 0.0, 0.0]
        if "beta-key" in t:
            return [0.0, 1.0, 0.0]
        return [0.0, 0.0, 1.0]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@pytest.fixture
def keyword_embedder(monkeypatch):
    fake = KeywordEmbedder()
    monkeypatch.setattr(
        retrieval_service, "get_embedder_for_model", lambda model: fake
    )
    reset_embedder_cache()
    yield fake
    reset_embedder_cache()


def _create_notebook(name: str = "講演準備") -> dict:
    return notebook_store.create_notebook(name)


def _add_full_text_source(
    notebook_id: str,
    key: str,
    text: str,
    *,
    policy: str = "retrievable",
    title: str | None = None,
    normalized_url: str | None = None,
    index: bool = True,
) -> dict:
    source = notebook_store.add_source(
        "manual",
        key,
        normalized_url=normalized_url
        if normalized_url is not None
        else f"https://example.test/{key}",
        title=title if title is not None else f"資料 {key}",
    )
    stored = content_store.put_bytes(text.encode("utf-8"))
    rep_id = ids.new_representation_id()
    conn = database.get_db_connection()
    try:
        representations.create_representation(
            conn,
            representation_id=rep_id,
            source_id=source["source_id"],
            kind="full_text",
            status=representations.STATUS_READY,
            content_hash=stored["content_hash"],
            content_rel_path=stored["content_path"],
        )
        conn.commit()
    finally:
        conn.close()
    membership = notebook_store.add_notebook_source(
        notebook_id, source["source_id"], context_policy=policy
    )
    rows = passages.index_representation(rep_id) if index else []
    return {
        "source": source,
        "representation_id": rep_id,
        "membership": membership,
        "rows": rows,
    }


def _tool_for(notebook_id: str):
    tools = registry.resolve_tools_with_context(
        ["notebook_search_sources"], {"notebook_id": notebook_id}
    )
    assert [t.name for t in tools] == ["notebook_search_sources"]
    return tools[0]


def _invoke(notebook_id: str, query: str, k: int = 5) -> dict:
    raw = _tool_for(notebook_id).invoke({"query": query, "k": k})
    return json.loads(raw)


def test_fake_embedder_search_result_shape_and_catalog(v100_schema, keyword_embedder):
    notebook = _create_notebook()
    notebook_id = notebook["notebook_id"]
    created = _add_full_text_source(
        notebook_id,
        "doc-alpha",
        "alpha-key 希望を支えるたとえ。",
        title="講演資料",
        normalized_url="https://example.test/doc-alpha",
    )
    _add_full_text_source(
        notebook_id, "doc-beta", "beta-key 別の資料の本文。", title="別資料"
    )

    result = _invoke(notebook_id, "alpha-key", 5)

    assert "note" not in result
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert set(item) == {
        "notebook_source_id",
        "source_id",
        "representation_id",
        "passage_id",
        "text",
        "position_label",
        "normalized_url",
    }
    assert item["notebook_source_id"] == created["membership"]["notebook_source_id"]
    assert item["source_id"] == created["source"]["source_id"]
    assert item["representation_id"] == created["representation_id"]
    assert item["normalized_url"] == "https://example.test/doc-alpha"
    assert "alpha-key" in item["text"]
    assert result["sources"][0]["passage_id"] == item["passage_id"]
    assert result["sources"][0]["title"] == "講演資料"
    assert result["citations"]
    assert "https://example.test/doc-alpha" in result["citations"][0]

    # The shared retrieval catalog carries the notebook_passage source type.
    assert (
        catalog.get_entry(NOTEBOOK_PASSAGE_SOURCE_TYPE, item["passage_id"])
        is not None
    )


def test_text_is_truncated_in_result(v100_schema, keyword_embedder):
    notebook_id = _create_notebook()["notebook_id"]
    long_alpha = "alpha-key " + ("あ" * (notebook_index.MAX_PASSAGE_TEXT_CHARS * 3))
    # Keep each natural paragraph short enough not to split? Long text splits;
    # ensure at least one passage exceeds the result cap by using a slightly
    # smaller split than the cap is impossible, so test via a direct row edit.
    created = _add_full_text_source(notebook_id, "doc-long", long_alpha)
    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE source_passages SET text = ? WHERE representation_id = ?",
            ("alpha-key " + "x" * 5000, created["representation_id"]),
        )
        conn.commit()
    finally:
        conn.close()

    result = _invoke(notebook_id, "alpha-key", 1)
    # Vector hash mismatch hides the manually edited row; keyword fallback is
    # used only when vector returns nothing, so query still finds it via FTS.
    assert result["items"]
    assert len(result["items"][0]["text"]) <= notebook_index.MAX_PASSAGE_TEXT_CHARS


def test_cross_notebook_scope_is_unreachable(v100_schema, keyword_embedder):
    nb_a = _create_notebook("A")["notebook_id"]
    nb_b = _create_notebook("B")["notebook_id"]
    in_a = _add_full_text_source(nb_a, "doc-a", "alpha-key Notebook A の本文")
    in_b = _add_full_text_source(nb_b, "doc-b", "alpha-key Notebook B の秘密")

    res_a = _invoke(nb_a, "alpha-key", 10)
    res_b = _invoke(nb_b, "alpha-key", 10)
    ids_a = {item["passage_id"] for item in res_a["items"]}
    ids_b = {item["passage_id"] for item in res_b["items"]}
    assert ids_a
    assert ids_b
    assert ids_a.isdisjoint(ids_b)
    assert ids_a == {row["passage_id"] for row in in_a["rows"]}
    assert ids_b == {row["passage_id"] for row in in_b["rows"]}

    # LLM cannot widen scope: input schema forbids notebook_id / source filters.
    with pytest.raises(ValidationError):
        registry.NotebookSearchSourcesInput.model_validate(
            {"query": "alpha-key", "notebook_id": nb_b}
        )
    with pytest.raises(ValidationError):
        registry.NotebookSearchSourcesInput.model_validate({"query": "x", "k": 11})


def test_crowded_other_notebook_does_not_crowd_vector_window(
    v100_schema, keyword_embedder
):
    nb_a = _create_notebook("A")["notebook_id"]
    nb_b = _create_notebook("B")["notebook_id"]
    target = _add_full_text_source(nb_a, "doc-target", "alpha-key A の対象段落")
    for i in range(15):
        _add_full_text_source(
            nb_b, f"doc-noise-{i}", f"alpha-key B のノイズ段落 {i}"
        )

    result = _invoke(nb_a, "alpha-key", 5)
    assert [item["passage_id"] for item in result["items"]] == [
        row["passage_id"] for row in target["rows"]
    ]


def test_removed_membership_is_excluded(v100_schema, keyword_embedder):
    notebook_id = _create_notebook()["notebook_id"]
    kept = _add_full_text_source(notebook_id, "doc-keep", "alpha-key 残る本文")
    removed = _add_full_text_source(
        notebook_id, "doc-remove", "alpha-key 消える本文"
    )
    notebook_store.remove_notebook_source(
        removed["membership"]["notebook_source_id"]
    )

    result = _invoke(notebook_id, "alpha-key", 10)
    passage_ids = {item["passage_id"] for item in result["items"]}
    assert passage_ids == {row["passage_id"] for row in kept["rows"]}
    assert not (
        {row["passage_id"] for row in removed["rows"]} & passage_ids
    )


def test_manual_only_source_is_excluded(v100_schema, keyword_embedder):
    notebook_id = _create_notebook()["notebook_id"]
    _add_full_text_source(
        notebook_id, "doc-manual", "alpha-key 手動参照だけの本文", policy="manual"
    )
    result = _invoke(notebook_id, "alpha-key")
    assert result["items"] == []
    assert result["sources"] == []
    assert result["citations"] == []
    assert result["note"] == notebook_index.NOTE_NO_RETRIEVABLE_SOURCES


def test_reference_and_excerpt_only_sources_never_surface(v100_schema):
    notebook_id = _create_notebook()["notebook_id"]
    ascii_key = "alphakey"

    reference_source = notebook_store.add_source("manual", "ref-only", title="参照")
    notebook_store.add_representation(
        reference_source["source_id"], "reference"
    )
    notebook_store.add_notebook_source(
        notebook_id, reference_source["source_id"], context_policy="retrievable"
    )

    excerpt_source = notebook_store.add_source("manual", "excerpt-only", title="抜粋")
    stored = content_store.put_bytes(f"{ascii_key} excerpt body".encode("utf-8"))
    notebook_store.add_representation(
        excerpt_source["source_id"],
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
    )
    notebook_store.add_notebook_source(
        notebook_id, excerpt_source["source_id"], context_policy="retrievable"
    )

    result = _invoke(notebook_id, ascii_key)
    assert result["items"] == []
    assert result["sources"] == []
    assert result["citations"] == []
    assert result["note"] == notebook_index.NOTE_INDEX_PENDING


def test_unindexed_pending_and_failed_representations_degrade(v100_schema):
    notebook_id = _create_notebook()["notebook_id"]
    unindexed = _add_full_text_source(
        notebook_id, "doc-unindexed", "alpha-key 索引前", index=False
    )
    result = _invoke(notebook_id, "alpha-key")
    assert result["items"] == []
    assert result["note"] == notebook_index.NOTE_INDEX_PENDING

    # Mark a ready representation's fetch state as failed in the source of truth.
    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE source_representations SET fetch_status = 'failed' "
            "WHERE representation_id = ?",
            (unindexed["representation_id"],),
        )
        conn.commit()
    finally:
        conn.close()
    failed = _invoke(notebook_id, "alpha-key")
    assert failed["items"] == []
    assert failed["note"] == notebook_index.NOTE_INDEX_PENDING


def test_fts_fallback_without_embedder(v100_schema, monkeypatch):
    monkeypatch.setattr(
        retrieval_service, "get_embedder_for_model", lambda model: None
    )
    reset_embedder_cache()
    notebook_id = _create_notebook()["notebook_id"]
    created = _add_full_text_source(
        notebook_id, "doc-fts-only", "alpha-key キーワード検索の本文"
    )
    result = _invoke(notebook_id, "alpha-key")
    assert len(result["items"]) == 1
    assert result["items"][0]["passage_id"] == created["rows"][0]["passage_id"]
    assert "note" not in result


def test_provider_unavailable_grades_to_empty_with_note(v100_schema, monkeypatch):
    monkeypatch.setattr(
        retrieval_service, "get_embedder_for_model", lambda model: None
    )
    reset_embedder_cache()
    notebook_id = _create_notebook()["notebook_id"]
    _add_full_text_source(notebook_id, "doc-down", "alpha-key 本文")

    def broken_fts(*args, **kwargs):
        raise sqlite3.OperationalError("fts unavailable")

    monkeypatch.setattr(notebook_index, "_fts_search", broken_fts)
    result = _invoke(notebook_id, "alpha-key")
    assert result["items"] == []
    assert result["sources"] == []
    assert result["citations"] == []
    assert result["note"] == notebook_index.NOTE_PROVIDER_UNAVAILABLE


def test_archived_notebook_has_no_retrievable_sources(v100_schema, keyword_embedder):
    notebook_id = _create_notebook()["notebook_id"]
    _add_full_text_source(notebook_id, "doc-arch", "alpha-key アーカイブ本文")
    notebook_store.archive_notebook(notebook_id)
    result = _invoke(notebook_id, "alpha-key")
    assert result["items"] == []
    assert result["note"] == notebook_index.NOTE_NO_RETRIEVABLE_SOURCES


def test_non_notebook_session_has_no_notebook_tool():
    chat_ctx = {"agent_id": "a1", "session_id": "s1", "notebook_id": None}
    resolved = registry.resolve_tools_with_context(
        ["notebook_search_sources", "web_search"], chat_ctx
    )
    names = [tool.name for tool in resolved]
    assert "notebook_search_sources" not in names
    assert "web_search" in names

    # Even if explicitly requested without context, resolver drops it.
    assert registry.resolve_tools(["notebook_search_sources"]) == []

    # Notebook sessions auto-receive the tool even when not configured.
    notebook_tools = registry.resolve_tools_with_context(
        [], {"agent_id": "a1", "session_id": "s1", "notebook_id": "nb_test"}
    )
    assert [tool.name for tool in notebook_tools] == ["notebook_search_sources"]
    assert "notebook_search_sources" not in [
        item["tool_id"] for item in registry.list_available_tools()
    ]
