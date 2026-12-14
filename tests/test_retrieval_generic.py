"""SourceAdapter-generic retrieval: notebook passages over the shared index.

Uses the same deterministic keyword embedder stand-in as
``test_retrieval_memory.py`` with the real SQLite catalog and a real Chroma
collection on the per-test isolated path. No network access.
"""

import pytest

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.retrieval import catalog, documents, indexing, service
from obsidian_ai_hub.retrieval.adapters import NOTEBOOK_PASSAGE_SOURCE_TYPE
from obsidian_ai_hub.retrieval.service import (
    RetrievalUnavailableError,
    reset_embedder_cache,
)


class KeywordEmbedder:
    """Deterministic unit-vector embedder over disjoint keyword sets."""

    @staticmethod
    def _vec(text: str) -> list[float]:
        t = (text or "").lower()
        if "cat-key" in t:
            return [1.0, 0.0, 0.0]
        if "dog-key" in t:
            return [0.0, 1.0, 0.0]
        return [0.0, 0.0, 1.0]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@pytest.fixture
def keyword_embedder(monkeypatch):
    fake = KeywordEmbedder()
    monkeypatch.setattr(service, "get_embedder_for_model", lambda model: fake)
    reset_embedder_cache()
    return fake


class FakePassageAdapter:
    """Minimal in-memory source adapter for notebook passages."""

    def __init__(
        self,
        records: dict,
        *,
        source_type: str = NOTEBOOK_PASSAGE_SOURCE_TYPE,
        is_valid=None,
    ):
        self.source_type = source_type
        self.records = records
        self._is_valid = is_valid

    def build_index_text(self, record: dict) -> str:
        return record["text"]

    def is_indexable(self, record: dict, now=None) -> bool:
        return record.get("ready", True)

    def load_record(self, source_id: str) -> dict | None:
        return self.records.get(source_id)

    def is_record_valid(self, record: dict, now=None) -> bool:
        if self._is_valid is not None:
            return bool(self._is_valid(record))
        return record.get("ready", True)


def _apply_catalog_action(adapter, source_id: str, action: dict) -> None:
    conn = get_db_connection()
    try:
        with conn:
            indexing.apply_index_catalog_write(
                conn, adapter.source_type, source_id, action
            )
    finally:
        conn.close()


def _write(adapter, source_id: str, record: dict) -> dict:
    action = indexing.prepare_index_write(adapter, source_id, record)
    _apply_catalog_action(adapter, source_id, action)
    return action


def _ids(hits) -> list[str]:
    return [record["passage_id"] for _, record in hits]


def test_notebook_passage_write_and_search_round_trip(keyword_embedder):
    adapter = FakePassageAdapter(
        {
            "p_cat": {"passage_id": "p_cat", "text": "猫の餌 cat-key"},
            "p_dog": {"passage_id": "p_dog", "text": "犬の散歩 dog-key"},
        }
    )
    _write(adapter, "p_cat", adapter.records["p_cat"])
    _write(adapter, "p_dog", adapter.records["p_dog"])

    hits = service.search_index(adapter, "cat-key", threshold=0.5)

    assert _ids(hits) == ["p_cat"]
    assert hits[0][0] == pytest.approx(1.0)
    assert catalog.get_entry(NOTEBOOK_PASSAGE_SOURCE_TYPE, "p_cat") is not None


def test_search_never_returns_other_source_types(keyword_embedder):
    other = FakePassageAdapter(
        {"x1": {"passage_id": "x1", "text": "猫の餌 cat-key"}},
        source_type="other_source",
    )
    _write(other, "x1", other.records["x1"])

    adapter = FakePassageAdapter(
        {"p_other": {"passage_id": "p_other", "text": "unrelated-zzz"}}
    )
    _write(adapter, "p_other", adapter.records["p_other"])

    # The foreign corpus matches the query, but only its own search sees it.
    assert _ids(service.search_index(other, "cat-key", threshold=0.5)) == ["x1"]
    assert service.search_index(adapter, "cat-key", threshold=0.5) == []


def test_threshold_excludes_low_similarity(keyword_embedder):
    adapter = FakePassageAdapter(
        {"p_cat": {"passage_id": "p_cat", "text": "猫の餌 cat-key"}}
    )
    _write(adapter, "p_cat", adapter.records["p_cat"])

    assert service.search_index(adapter, "dog-key", threshold=0.5) == []
    hits = service.search_index(adapter, "dog-key", threshold=0.0)
    assert _ids(hits) == ["p_cat"]
    assert hits[0][0] == pytest.approx(0.0)


def test_uncommitted_or_changed_content_is_excluded(keyword_embedder):
    adapter = FakePassageAdapter(
        {"p1": {"passage_id": "p1", "text": "猫の餌 cat-key"}}
    )
    _write(adapter, "p1", adapter.records["p1"])
    assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == ["p1"]

    # The source row changed after the vector/catalog write (rolled back DB).
    adapter.records["p1"]["text"] = "犬の散歩 dog-key"
    assert service.search_index(adapter, "cat-key", threshold=0.5) == []

    # A record that became non-valid is excluded even with a matching hash.
    adapter.records["p1"]["ready"] = False
    action = _write(adapter, "p1", adapter.records["p1"])
    assert action == {"op": "delete"}
    assert catalog.get_entry(NOTEBOOK_PASSAGE_SOURCE_TYPE, "p1") is None
    with pytest.raises(RetrievalUnavailableError):
        service.search_index(adapter, "cat-key", threshold=0.5)


def test_model_fingerprint_mismatch_requires_reindex(
    keyword_embedder, monkeypatch
):
    adapter = FakePassageAdapter(
        {"p1": {"passage_id": "p1", "text": "猫の餌 cat-key"}}
    )
    monkeypatch.setattr(documents, "current_model_fingerprint", lambda: "model-a")
    monkeypatch.setattr(indexing, "current_model_fingerprint", lambda: "model-a")
    _write(adapter, "p1", adapter.records["p1"])
    assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == ["p1"]

    monkeypatch.setattr(documents, "current_model_fingerprint", lambda: "model-b")
    monkeypatch.setattr(indexing, "current_model_fingerprint", lambda: "model-b")
    assert service.search_index(adapter, "cat-key", threshold=0.5) == []

    _write(adapter, "p1", adapter.records["p1"])
    assert catalog.get_entry(NOTEBOOK_PASSAGE_SOURCE_TYPE, "p1")["model"] == "model-b"
    assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == ["p1"]


def test_missing_embedder_skips_write_and_search_is_unavailable(
    monkeypatch,
):
    monkeypatch.setattr(service, "get_embedder_for_model", lambda model: None)
    reset_embedder_cache()
    adapter = FakePassageAdapter(
        {"p1": {"passage_id": "p1", "text": "猫の餌 cat-key"}}
    )

    action = indexing.prepare_index_write(adapter, "p1", adapter.records["p1"])
    assert action == {"op": "skip"}
    assert catalog.get_entry(NOTEBOOK_PASSAGE_SOURCE_TYPE, "p1") is None

    with pytest.raises(RetrievalUnavailableError, match="embedder unavailable"):
        service.search_index(adapter, "cat-key", threshold=0.5)


def test_empty_index_is_unavailable(keyword_embedder):
    adapter = FakePassageAdapter({})
    with pytest.raises(RetrievalUnavailableError, match="no vectors"):
        service.search_index(adapter, "cat-key", threshold=0.5)


def test_rank_key_orders_ties_deterministically(keyword_embedder):
    adapter = FakePassageAdapter(
        {
            "p1": {"passage_id": "p1", "text": "cat-key", "order": 1},
            "p2": {"passage_id": "p2", "text": "cat-key", "order": 2},
        }
    )
    _write(adapter, "p1", adapter.records["p1"])
    _write(adapter, "p2", adapter.records["p2"])

    hits = service.search_index(
        adapter,
        "cat-key",
        threshold=0.5,
        rank_key=lambda record: (record["order"],),
    )

    assert _ids(hits) == ["p2", "p1"]


def test_refetch_keeps_old_ready_passage_searchable(keyword_embedder):
    import sqlite3

    from obsidian_ai_hub.notebooks import representations as rep

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(rep.SCHEMA_SQL)

    def representation_is_ready(record) -> bool:
        row = rep.get_representation(conn, record["representation_id"])
        return row is not None and row["fetch_status"] == rep.STATUS_READY

    try:
        rep.create_representation(
            conn,
            representation_id="rep_old",
            source_id="src_1",
            kind="full_text",
            status=rep.STATUS_READY,
            content_hash="hash-old",
            content_rel_path="sha256/old.txt",
            created_at="2026-01-01T00:00:00+00:00",
        )
        adapter = FakePassageAdapter(
            {
                "p_old": {
                    "passage_id": "p_old",
                    "text": "猫の餌 cat-key",
                    "representation_id": "rep_old",
                }
            },
            is_valid=representation_is_ready,
        )
        _write(adapter, "p_old", adapter.records["p_old"])
        assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == [
            "p_old"
        ]

        # A pending re-fetch of the same source must not un-publish old text.
        rep.create_representation(
            conn,
            representation_id="rep_new",
            source_id="src_1",
            kind="full_text",
            created_at="2026-01-02T00:00:00+00:00",
        )
        assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == [
            "p_old"
        ]

        # A failed re-fetch keeps it too.
        rep.claim_for_fetch(conn, "rep_new")
        rep.mark_failed(conn, "rep_new", error_code="fetch_failed")
        assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == [
            "p_old"
        ]

        # Only when the replacement is ready is the old version superseded.
        rep.create_representation(
            conn,
            representation_id="rep_retry",
            source_id="src_1",
            kind="full_text",
            created_at="2026-01-03T00:00:00+00:00",
        )
        rep.claim_for_fetch(conn, "rep_retry")
        rep.mark_ready(
            conn,
            "rep_retry",
            content_hash="hash-new",
            content_rel_path="sha256/new.txt",
        )
        assert service.search_index(adapter, "cat-key", threshold=0.5) == []

        adapter.records["p_new"] = {
            "passage_id": "p_new",
            "text": "猫の餌 cat-key 改訂",
            "representation_id": "rep_retry",
        }
        _write(adapter, "p_new", adapter.records["p_new"])
        assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == [
            "p_new"
        ]
    finally:
        conn.close()


def test_restore_after_upsert_rollback(keyword_embedder):
    record = {"passage_id": "p1", "text": "猫の餌 cat-key"}
    adapter = FakePassageAdapter({"p1": record})
    _write(adapter, "p1", record)
    previous = dict(record)

    # New content reached Chroma, then the source DB transaction rolled back.
    record["text"] = "犬の散歩 dog-key"
    indexing.prepare_index_write(adapter, "p1", record)
    record.update(previous)
    assert service.search_index(adapter, "cat-key", threshold=0.5) == []

    indexing.restore_index_vector(adapter, "p1", previous)
    hits = service.search_index(adapter, "cat-key", threshold=0.5)
    assert _ids(hits) == ["p1"]
    assert hits[0][0] == pytest.approx(1.0)


def test_restore_after_delete_rollback(keyword_embedder):
    record = {"passage_id": "p1", "text": "猫の餌 cat-key"}
    adapter = FakePassageAdapter({"p1": record})
    _write(adapter, "p1", record)
    previous = dict(record)

    # The delete reached Chroma, then the source DB transaction rolled back.
    record["ready"] = False
    assert indexing.prepare_index_write(adapter, "p1", record) == {"op": "delete"}
    record["ready"] = True
    with pytest.raises(RetrievalUnavailableError):
        service.search_index(adapter, "cat-key", threshold=0.5)

    indexing.restore_index_vector(adapter, "p1", previous)
    assert _ids(service.search_index(adapter, "cat-key", threshold=0.5)) == ["p1"]


def test_each_source_type_gets_its_own_top_k(keyword_embedder):
    other_records = {
        f"o{i}": {"passage_id": f"o{i}", "text": "cat-key"} for i in range(12)
    }
    other = FakePassageAdapter(other_records, source_type="other_source")
    for source_id, record in other_records.items():
        _write(other, source_id, record)

    adapter = FakePassageAdapter(
        {"p1": {"passage_id": "p1", "text": "cat-key"}}
    )
    _write(adapter, "p1", adapter.records["p1"])

    # A crowded foreign corpus must not consume this corpus's top-K window.
    hits = service.search_index(adapter, "cat-key", threshold=0.5, limit=10)
    assert _ids(hits) == ["p1"]
    assert len(
        service.search_index(other, "cat-key", threshold=0.5, limit=10)
    ) == 10
