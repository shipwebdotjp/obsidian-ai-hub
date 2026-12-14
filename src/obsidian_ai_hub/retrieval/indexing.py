"""SourceAdapter-generic index writes.

The memory adapter keeps its own pre-DB-write helpers so its delete/restore
semantics stay untouched. This module offers the same contract for any other
source corpus (notebook passages first): write the Chroma vector before the
source DB transaction, then apply the catalog action inside that transaction.

Chroma and the SQLite catalog are separate stores. The catalog is the source
of truth, so when a vector write succeeds but the DB write rolls back, the
leftover vector is excluded from search until the hash/model match again.
Because edit and delete actions are applied to Chroma before the SQLite
transaction, a caller that rolls back must also call
:func:`restore_index_vector` with the record as it existed before the write;
otherwise the index points at content the rolled-back DB no longer has.
"""

from __future__ import annotations

import logging
import sqlite3

from obsidian_ai_hub.retrieval import catalog as _catalog
from obsidian_ai_hub.retrieval.documents import (
    chroma_doc_id,
    content_hash_for,
    current_model_fingerprint,
)

logger = logging.getLogger(__name__)


def delete_index_vectors(source_type: str, source_id: str) -> None:
    """Delete the Chroma vector for one source record. Raises on failure."""
    from obsidian_ai_hub.retrieval import chroma_store
    from obsidian_ai_hub.retrieval.service import RetrievalSyncError

    if not source_id:
        return
    try:
        chroma_store.delete_vectors([chroma_doc_id(source_type, source_id)])
    except Exception as e:
        raise RetrievalSyncError(
            f"Retrieval vector delete failed for {source_type}:{source_id}: {e}"
        ) from e


def prepare_index_write(adapter, source_id: str, record: dict) -> dict:
    """Execute the Chroma side of a source write *before* the DB write.

    Returns a catalog action for the caller to apply inside its own SQLite
    transaction via :func:`apply_index_catalog_write`:

    - ``{"op": "upsert", "content_hash": ..., "model": ...}``
    - ``{"op": "delete"}`` when the record must not be indexed
    - ``{"op": "skip"}`` when no embedder is available (vector search degrades
      to whatever fallback the source has; the DB write proceeds)

    Raises :class:`RetrievalSyncError` when the vector write fails so the
    caller aborts before touching the source of truth. Keep the previous
    record: if the caller's DB transaction rolls back afterwards, call
    :func:`restore_index_vector` to put Chroma back in step.
    """
    from obsidian_ai_hub.retrieval.service import (
        RetrievalSyncError,
        embed_texts,
        get_embedder_for_model,
    )

    if not adapter.is_indexable(record):
        delete_index_vectors(adapter.source_type, source_id)
        return {"op": "delete"}

    model = current_model_fingerprint()
    embedder = get_embedder_for_model(model)
    if embedder is None:
        logger.warning(
            "Retrieval embedder unavailable; skipping vector write for %s:%s",
            adapter.source_type,
            source_id,
        )
        return {"op": "skip"}

    index_text = adapter.build_index_text(record)
    content_hash = content_hash_for(index_text)
    metadata = {"source_type": adapter.source_type, "source_id": source_id}
    metadata_hook = getattr(adapter, "index_metadata", None)
    if callable(metadata_hook):
        extra_metadata = metadata_hook(record)
        if isinstance(extra_metadata, dict):
            metadata.update(extra_metadata)
    # source_type/source_id are the authoritative catalog scoping keys; an
    # adapter hook may add fields but must not overwrite them.
    metadata["source_type"] = adapter.source_type
    metadata["source_id"] = source_id
    try:
        vectors = embed_texts(embedder, [index_text])
        from obsidian_ai_hub.retrieval import chroma_store

        chroma_store.upsert_vectors(
            ids=[chroma_doc_id(adapter.source_type, source_id)],
            embeddings=vectors,
            documents=[index_text],
            metadatas=[metadata],
        )
    except Exception as e:
        raise RetrievalSyncError(
            f"Retrieval vector upsert failed for {adapter.source_type}:{source_id}: {e}"
        ) from e
    return {"op": "upsert", "content_hash": content_hash, "model": model}


def apply_index_catalog_write(
    conn: sqlite3.Connection, source_type: str, source_id: str, action: dict
) -> None:
    """Apply the catalog side of :func:`prepare_index_write` in the DB txn."""
    op = action.get("op")
    if op == "upsert":
        _catalog.upsert_entry(
            source_type,
            source_id,
            action["content_hash"],
            action["model"],
            conn=conn,
        )
    elif op == "delete":
        _catalog.delete_entry(source_type, source_id, conn=conn)
    # "skip": leave the catalog untouched; hash mismatch excludes fragments.


def restore_index_vector(
    adapter, source_id: str, previous_record: dict | None
) -> None:
    """Best-effort Chroma restore after the caller's DB transaction failed.

    ``previous_record`` is the record as it existed before the write, or None
    when the source row did not exist. Never raises: when re-embedding is
    impossible a missing or stale vector may remain, and search re-validation
    (source validity + catalog hash/model) limits the impact.
    """
    try:
        if previous_record is None:
            delete_index_vectors(adapter.source_type, source_id)
        else:
            prepare_index_write(adapter, source_id, previous_record)
    except Exception as e:
        logger.warning(
            "Failed to restore retrieval vector for %s:%s: %s",
            adapter.source_type,
            source_id,
            e,
        )
