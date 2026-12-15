"""Passage splitting and indexing for Notebook full-text representations.

Passages are derived, replaceable index rows for one immutable ready
``full_text`` representation (migration v100 owns the tables):

* ``source_passages`` stores each passage with its ordinal, position label,
  body text, and SHA-256 content hash.
* ``notebook_passage_fts`` is an explicit FTS5 table (``passage_id UNINDEXED,
  text``) managed here with delete+insert per representation; there are no
  triggers.

The vector side reuses the shared retrieval catalog/Chroma collection through
:mod:`obsidian_ai_hub.notebooks.notebook_index` and
:mod:`obsidian_ai_hub.retrieval.indexing`. When no embedder is configured the
catalog write is skipped and keyword search still works through FTS5.

This module never creates schema objects: a database without migration v100
fails loudly.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import content_store, ids, notebook_index, representations
from obsidian_ai_hub.retrieval import indexing
from obsidian_ai_hub.utils.contained_path import resolve_contained_path

logger = logging.getLogger(__name__)

DEFAULT_MAX_CHARS = 2000
DEFAULT_OVERLAP = 200


def _split_long_paragraph(
    paragraph: str, *, max_chars: int, overlap: int
) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    step = max_chars - overlap
    chunks: list[str] = []
    position = 0
    length = len(paragraph)
    while position < length:
        end = min(length, position + max_chars)
        chunk = paragraph[position:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        position += step
    return chunks


def split_passages(
    text: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
    position_prefix: str = "passage",
) -> list[dict[str, Any]]:
    """Split *text* into deterministic, paragraph-aware passages.

    Paragraphs are separated by blank lines and packed greedily up to
    ``max_chars`` characters. A paragraph longer than ``max_chars`` is split
    into overlapping windows of ``max_chars`` with ``overlap`` shared
    characters between consecutive windows. When a paragraph boundary forces
    a new chunk and ``overlap`` > 0, the tail of the previous chunk is carried
    into the new chunk when it still fits within ``max_chars``.

    Returns dictionaries with ``ordinal`` (0-based), ``position_label``,
    ``text``, and ``content_hash`` (SHA-256 of the passage text).
    """
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer")
    if not isinstance(overlap, int) or overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap must satisfy 0 <= overlap < max_chars")
    if not isinstance(position_prefix, str) or not position_prefix.strip():
        raise ValueError("position_prefix must be a non-empty string")
    prefix = position_prefix.strip()

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_paragraphs = re.split(r"\n[ \t]*\n", normalized)
    paragraphs = [p.strip() for p in raw_paragraphs if p and p.strip()]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(
                _split_long_paragraph(
                    paragraph, max_chars=max_chars, overlap=overlap
                )
            )
            continue
        if not current:
            current = paragraph
            continue
        candidate = f"{current}\n\n{paragraph}"
        if len(candidate) <= max_chars:
            current = candidate
            continue
        flushed = current
        chunks.append(flushed)
        current = paragraph
        if overlap:
            carry = flushed[-overlap:].strip()
            prefixed = f"{carry}\n\n{paragraph}" if carry else paragraph
            if carry and len(prefixed) <= max_chars:
                current = prefixed

    if current:
        chunks.append(current)

    return [
        {
            "ordinal": ordinal,
            "position_label": f"{prefix} {ordinal + 1}",
            "text": chunk,
            "content_hash": hashlib.sha256(chunk.encode("utf-8")).hexdigest(),
        }
        for ordinal, chunk in enumerate(chunks)
    ]


def _read_representation_text(row: dict) -> str:
    relative_path = row.get("content_rel_path")
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("representation has no content_rel_path")
    target = resolve_contained_path(content_store.content_root(), relative_path)
    data = target.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("representation content is not valid UTF-8") from exc


def _delete_vectors_best_effort(passage_ids: list[str]) -> None:
    for passage_id in passage_ids:
        try:
            indexing.delete_index_vectors(notebook_index.SOURCE_TYPE, passage_id)
        except Exception as exc:  # cleanup of derived data after DB commit
            logger.warning(
                "Failed to delete notebook passage vector %s: %s", passage_id, exc
            )


def count_passages(representation_id: str) -> int:
    """Return how many passage rows are indexed for a representation."""
    if not isinstance(representation_id, str) or not representation_id.strip():
        raise ValueError("representation_id must be a non-empty string")
    conn = get_db_connection()
    try:
        notebook_index.require_v100_schema(conn)
        row = conn.execute(
            "SELECT COUNT(*) FROM source_passages WHERE representation_id = ?",
            (representation_id.strip(),),
        ).fetchone()
        return int(row[0]) if row is not None else 0
    finally:
        conn.close()


def clear_representation_index(representation_id: str) -> int:
    """Remove all passage rows, FTS rows, and catalog entries for a representation.

    Returns the number of removed passages. Fails loudly when migration v100
    tables are absent.
    """
    conn = get_db_connection()
    try:
        notebook_index.require_v100_schema(conn)
        rows = conn.execute(
            "SELECT passage_id FROM source_passages WHERE representation_id = ?",
            (representation_id,),
        ).fetchall()
        passage_ids = [
            row["passage_id"] if hasattr(row, "keys") else row[0] for row in rows
        ]
        with conn:
            for passage_id in passage_ids:
                conn.execute(
                    "DELETE FROM notebook_passage_fts WHERE passage_id = ?",
                    (passage_id,),
                )
                indexing.apply_index_catalog_write(
                    conn,
                    notebook_index.SOURCE_TYPE,
                    passage_id,
                    {"op": "delete"},
                )
            conn.execute(
                "DELETE FROM source_passages WHERE representation_id = ?",
                (representation_id,),
            )
        _delete_vectors_best_effort(passage_ids)
        return len(passage_ids)
    finally:
        conn.close()


def index_representation(representation_id: str) -> list[dict[str, Any]]:
    """Split and index one ready full-text representation.

    Replaces any previous passages/FTS rows for the same
    ``representation_id`` in one SQLite transaction. Vector writes happen
    before the database transaction (per the shared indexing contract); a DB
    failure rolls back and best-effort removes the new vectors. When the
    embedder is unavailable, vectors are skipped and FTS search remains
    usable.

    Returns the inserted passage rows (including generated ``passage_id``).
    """
    conn = get_db_connection()
    inserted_ids: list[str] = []
    old_ids: list[str] = []
    adapter = notebook_index.NotebookPassageAdapter(conn=conn)
    try:
        notebook_index.require_v100_schema(conn)
        row = representations.get_representation(conn, representation_id)
        if row is None:
            raise KeyError(representation_id)
        if row.get("fetch_status") != representations.STATUS_READY:
            raise ValueError(
                "only ready representations can be indexed: "
                f"{representation_id} is {row.get('fetch_status')!r}"
            )
        if row.get("representation_kind") != "full_text":
            raise ValueError(
                "only full_text representations can be indexed: "
                f"{representation_id} is {row.get('representation_kind')!r}"
            )
        source_id = row["source_id"]
        text = _read_representation_text(row)
        metadata = row.get("provider_metadata") or {}
        position_prefix = str(
            metadata.get("position_label")
            or metadata.get("position_prefix")
            or "passage"
        )
        passages = split_passages(text, position_prefix=position_prefix)

        old_rows = conn.execute(
            "SELECT passage_id FROM source_passages WHERE representation_id = ?",
            (representation_id,),
        ).fetchall()
        old_ids = [
            r["passage_id"] if hasattr(r, "keys") else r[0] for r in old_rows
        ]

        new_rows: list[dict[str, Any]] = []
        actions: dict[str, dict] = {}
        try:
            for passage in passages:
                passage_id = ids.new_passage_id()
                record = {
                    "passage_id": passage_id,
                    "representation_id": representation_id,
                    "source_id": source_id,
                    "ordinal": passage["ordinal"],
                    "position_label": passage["position_label"],
                    "text": passage["text"],
                    "content_hash": passage["content_hash"],
                    "fetch_status": representations.STATUS_READY,
                    "representation_kind": "full_text",
                }
                actions[passage_id] = indexing.prepare_index_write(
                    adapter, passage_id, record
                )
                inserted_ids.append(passage_id)
                new_rows.append(record)
        except Exception:
            for passage_id in inserted_ids:
                indexing.restore_index_vector(adapter, passage_id, None)
            raise

        try:
            with conn:
                for old_id in old_ids:
                    conn.execute(
                        "DELETE FROM notebook_passage_fts WHERE passage_id = ?",
                        (old_id,),
                    )
                    indexing.apply_index_catalog_write(
                        conn,
                        notebook_index.SOURCE_TYPE,
                        old_id,
                        {"op": "delete"},
                    )
                conn.execute(
                    "DELETE FROM source_passages WHERE representation_id = ?",
                    (representation_id,),
                )
                for record in new_rows:
                    conn.execute(
                        "INSERT INTO source_passages ("
                        "passage_id, representation_id, source_id, ordinal, "
                        "position_label, text, content_hash, created_at"
                        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            record["passage_id"],
                            record["representation_id"],
                            record["source_id"],
                            record["ordinal"],
                            record["position_label"],
                            record["text"],
                            record["content_hash"],
                            datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        ),
                    )
                    conn.execute(
                        "INSERT INTO notebook_passage_fts (passage_id, text) "
                        "VALUES (?, ?)",
                        (record["passage_id"], record["text"]),
                    )
                    indexing.apply_index_catalog_write(
                        conn,
                        notebook_index.SOURCE_TYPE,
                        record["passage_id"],
                        actions[record["passage_id"]],
                    )
        except Exception:
            for passage_id in inserted_ids:
                indexing.restore_index_vector(adapter, passage_id, None)
            raise

        _delete_vectors_best_effort(old_ids)
        return new_rows
    finally:
        conn.close()
