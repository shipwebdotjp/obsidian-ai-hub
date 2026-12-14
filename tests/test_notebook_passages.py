"""Passage splitting, indexing, and FTS5 fallback (Phase 5 items 2-4).

The migration v100 DDL is owned by a sibling worker; these tests install the
exact agreed table shape into the per-test isolated SQLite database and never
touch production data. Real database APIs are used for notebooks/sources and
representations; the embedding provider is unavailable in tests so indexing
exercises the FTS5 fallback path.
"""

from __future__ import annotations

import sqlite3

import pytest

from obsidian_ai_hub import database
from obsidian_ai_hub.notebooks import content_store, ids, notebook_index, passages
from obsidian_ai_hub.notebooks import representations
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.retrieval import service as retrieval_service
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


def _create_full_text_representation(
    *, key: str, text: str, fetch_status: str = representations.STATUS_READY
) -> dict:
    notebook = notebook_store.create_notebook(f"Notebook {key}")
    source = notebook_store.add_source(
        "manual",
        key,
        normalized_url=f"https://example.test/{key}",
        title=f"資料 {key}",
    )
    stored = content_store.put_bytes(text.encode("utf-8"))
    rep_id = ids.new_representation_id()
    conn = database.get_db_connection()
    try:
        if fetch_status == representations.STATUS_READY:
            representations.create_representation(
                conn,
                representation_id=rep_id,
                source_id=source["source_id"],
                kind="full_text",
                status=representations.STATUS_READY,
                content_hash=stored["content_hash"],
                content_rel_path=stored["content_path"],
            )
        else:
            representations.create_representation(
                conn,
                representation_id=rep_id,
                source_id=source["source_id"],
                kind="full_text",
                status=fetch_status,
            )
        conn.commit()
    finally:
        conn.close()
    membership = notebook_store.add_notebook_source(
        notebook["notebook_id"],
        source["source_id"],
        context_policy="retrievable",
    )
    return {
        "notebook": notebook,
        "source": source,
        "representation_id": rep_id,
        "membership": membership,
        "text": text,
    }


def test_split_passages_is_deterministic_and_paragraph_aware():
    text = "第一段落のテキスト。\n\n第二段落のテキスト。"
    first = passages.split_passages(
        text, max_chars=2000, overlap=200, position_prefix="段落"
    )
    second = passages.split_passages(
        text, max_chars=2000, overlap=200, position_prefix="段落"
    )

    assert first == second
    assert len(first) == 1
    assert first[0]["ordinal"] == 0
    assert first[0]["position_label"].startswith("段落")
    assert "第一段落のテキスト。" in first[0]["text"]
    assert "第二段落のテキスト。" in first[0]["text"]
    assert len(first[0]["content_hash"]) == 64
    assert passages.split_passages("   \n\n  ", position_prefix="x") == []


def test_split_passages_enforces_max_chars_and_overlap():
    text = "あ" * 5000
    chunks = passages.split_passages(
        text, max_chars=2000, overlap=200, position_prefix="p"
    )

    assert len(chunks) >= 3
    assert [c["ordinal"] for c in chunks] == list(range(len(chunks)))
    assert all(len(c["text"]) <= 2000 for c in chunks)
    assert all(c["position_label"].startswith("p") for c in chunks)
    for previous, current in zip(chunks, chunks[1:]):
        assert current["text"][:200] == previous["text"][-200:]


def test_split_passages_validation():
    with pytest.raises(ValueError):
        passages.split_passages("x", max_chars=0, position_prefix="p")
    with pytest.raises(ValueError):
        passages.split_passages("x", max_chars=100, overlap=100, position_prefix="p")


def test_index_representation_replaces_rows_and_fts_in_one_transaction(v100_schema):
    long_text = "alpha-key 最初の段落。" + "あ" * 1200 + "\n\nbeta-key 次の段落。"
    created = _create_full_text_representation(key="replace", text=long_text)
    rep_id = created["representation_id"]

    first_rows = passages.index_representation(rep_id)
    assert first_rows
    assert all(row["passage_id"].startswith("psg_") for row in first_rows)
    first_ids = {row["passage_id"] for row in first_rows}

    conn = database.get_db_connection()
    try:
        row_count = conn.execute(
            "SELECT COUNT(*) FROM source_passages WHERE representation_id = ?",
            (rep_id,),
        ).fetchone()[0]
        fts_count = conn.execute(
            "SELECT COUNT(*) FROM notebook_passage_fts WHERE passage_id IN ("
            + ",".join("?" for _ in first_ids)
            + ")",
            tuple(first_ids),
        ).fetchone()[0]
    finally:
        conn.close()
    assert row_count == len(first_rows)
    assert fts_count == len(first_rows)

    second_rows = passages.index_representation(rep_id)
    second_ids = {row["passage_id"] for row in second_rows}
    assert second_ids.isdisjoint(first_ids)

    conn = database.get_db_connection()
    try:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM source_passages WHERE representation_id = ?",
                (rep_id,),
            ).fetchone()[0]
            == len(second_rows)
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM notebook_passage_fts WHERE passage_id IN ("
                + ",".join("?" for _ in first_ids)
                + ")",
                tuple(first_ids),
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()


def test_fts_fallback_search_and_clear(v100_schema, monkeypatch):
    monkeypatch.setattr(retrieval_service, "get_embedder_for_model", lambda model: None)
    reset_embedder_cache()
    created = _create_full_text_representation(
        key="fts",
        text="alpha-key 希望を支えるたとえの段落。" + "あ" * 2000 + "\n\nbeta-key 別の段落。",
    )
    rep_id = created["representation_id"]
    notebook_id = created["notebook"]["notebook_id"]
    rows = passages.index_representation(rep_id)
    assert len(rows) >= 2

    # ASCII keyword via FTS5.
    result = notebook_index.search_notebook_passages(
        notebook_id, "alpha-key", limit=5
    )
    assert "note" not in result
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["notebook_source_id"] == created["membership"]["notebook_source_id"]
    assert item["source_id"] == created["source"]["source_id"]
    assert item["representation_id"] == rep_id
    assert item["passage_id"].startswith("psg_")
    assert "alpha-key" in item["text"]
    assert item["normalized_url"] == "https://example.test/fts"
    assert result["sources"] and result["citations"]

    # Japanese substring inside an unsegmented sentence still works via fallback.
    jp = notebook_index.search_notebook_passages(notebook_id, "希望を支える")
    assert len(jp["items"]) == 1
    assert "希望を支える" in jp["items"][0]["text"]

    removed = passages.clear_representation_index(rep_id)
    assert removed == len(rows)
    conn = database.get_db_connection()
    try:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM source_passages WHERE representation_id = ?",
                (rep_id,),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM notebook_passage_fts").fetchone()[0] == 0
    finally:
        conn.close()

    pending = notebook_index.search_notebook_passages(notebook_id, "alpha-key")
    assert pending["items"] == []
    assert pending["note"] == notebook_index.NOTE_INDEX_PENDING


def test_index_representation_rejects_non_ready_or_non_full_text(v100_schema):
    pending = _create_full_text_representation(
        key="pending", text="body", fetch_status=representations.STATUS_PENDING
    )
    with pytest.raises(ValueError):
        passages.index_representation(pending["representation_id"])

    source = notebook_store.add_source("manual", "excerpt-only", title="excerpt")
    stored = content_store.put_bytes(b"excerpt body")
    excerpt = notebook_store.add_representation(
        source["source_id"],
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
    )
    with pytest.raises(ValueError):
        passages.index_representation(excerpt["representation_id"])


def test_index_representation_fails_loudly_without_v100_tables():
    created = _create_full_text_representation(key="missing-schema", text="body")
    # Simulate a pre-v100 database: the real migration now provides these
    # tables, so drop them in this isolated test DB to exercise the loud
    # failure path.
    conn = database.get_db_connection()
    try:
        with conn:
            conn.execute("DROP TABLE IF EXISTS notebook_passage_fts")
            conn.execute("DROP TABLE IF EXISTS source_passages")
    finally:
        conn.close()
    with pytest.raises(RuntimeError, match="source_passages"):
        passages.index_representation(created["representation_id"])
    with pytest.raises(RuntimeError, match="notebook_passage_fts"):
        passages.clear_representation_index(created["representation_id"])
    conn = database.get_db_connection()
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "source_passages" not in tables
    assert "notebook_passage_fts" not in tables
