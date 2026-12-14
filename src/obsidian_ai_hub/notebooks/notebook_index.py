"""Notebook-scoped passage retrieval over the generic retrieval index and FTS5.

Passages live in ``source_passages`` (migration v100) and are searchable in
two complementary ways:

* Vector search reuses the shared ``retrieval`` catalog/Chroma collection with
  ``source_type='notebook_passage'`` through :func:`retrieval.service.search_index`
  and :class:`NotebookPassageAdapter`.
* SQLite FTS5 (``notebook_passage_fts``) is the keyword fallback used when the
  embedder/vector index is unavailable (for example in socket-free tests or
  before the embedding service is up).

Search scope is always derived server-side from the trusted ``notebook_id``:
only active memberships with ``context_policy='retrievable'`` and ready
``full_text`` representations that actually have indexed passages can surface.
Reference-only and excerpt-only sources never appear in results, and a query
can never widen the scope to another Notebook.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from typing import Any

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import ids
from obsidian_ai_hub.retrieval import service as retrieval_service
from obsidian_ai_hub.retrieval.adapters import NOTEBOOK_PASSAGE_SOURCE_TYPE
from obsidian_ai_hub.retrieval.service import RetrievalUnavailableError

logger = logging.getLogger(__name__)

SOURCE_TYPE = NOTEBOOK_PASSAGE_SOURCE_TYPE

NOTE_INDEX_PENDING = "index_pending"
NOTE_PROVIDER_UNAVAILABLE = "provider_unavailable"
NOTE_NO_RETRIEVABLE_SOURCES = "no_retrievable_sources"

#: Similarity floor for vector hits. Keyword fallback is used when vector
#: search is unavailable or returns nothing.
SIMILARITY_THRESHOLD = 0.25

#: Character cap for passage text returned to the Agent/LLM.
MAX_PASSAGE_TEXT_CHARS = 1200

#: Upper bound for the Agent tool result count (``k`` input is also validated).
MAX_RESULTS = 10

_REQUIRED_V100_TABLES = ("source_passages", "notebook_passage_fts")


class NotebookPassageSchemaError(RuntimeError, sqlite3.OperationalError):
    """Migration v100 passage tables are missing (deployment error)."""


def require_v100_schema(conn: sqlite3.Connection) -> None:
    """Fail loudly when the Phase 5 migration v100 tables are absent.

    This module never creates tables itself: migration v100 is owned by the
    migration/fetch worker. Missing schema is a deployment error, not a
    degradation path to hide.
    """
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name IN (?, ?)",
        _REQUIRED_V100_TABLES,
    ).fetchall()
    present = {row["name"] if isinstance(row, sqlite3.Row) else row[0] for row in rows}
    missing = [name for name in _REQUIRED_V100_TABLES if name not in present]
    if missing:
        raise NotebookPassageSchemaError(
            "notebook passages schema is missing required table(s): "
            + ", ".join(missing)
            + " (migration v100 must be applied)"
        )


class NotebookPassageAdapter:
    """SourceAdapter for stored notebook passages.

    Implements the :class:`~obsidian_ai_hub.retrieval.adapters.SourceAdapter`
    contract so the shared retrieval service can re-validate every vector hit
    against the current source rows (ready ``full_text`` representation and
    matching passage text/hash).
    """

    source_type = SOURCE_TYPE

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self._conn = conn

    def build_index_text(self, record: dict) -> str:
        return str(record.get("text") or "")

    def index_metadata(self, record: dict) -> dict:
        """Extra Chroma metadata used to scope vector candidates server-side."""
        metadata: dict[str, Any] = {}
        representation_id = record.get("representation_id")
        if representation_id:
            metadata["representation_id"] = str(representation_id)
        return metadata

    def is_indexable(self, record: dict, now: datetime | None = None) -> bool:
        text = str(record.get("text") or "").strip()
        if not text:
            return False
        fetch_status = record.get("fetch_status")
        if fetch_status is not None and fetch_status != "ready":
            return False
        kind = record.get("representation_kind")
        if kind is not None and kind != "full_text":
            return False
        return True

    def load_record(self, source_id: str) -> dict | None:
        if not source_id:
            return None
        own = self._conn is None
        conn = self._conn if self._conn is not None else get_db_connection()
        try:
            row = conn.execute(
                "SELECT sp.passage_id, sp.representation_id, sp.source_id, "
                "sp.ordinal, sp.position_label, sp.text, sp.content_hash, "
                "r.representation_kind, r.fetch_status, "
                "s.normalized_url, s.title, s.canonical_key "
                "FROM source_passages AS sp "
                "JOIN source_representations AS r "
                "  ON r.representation_id = sp.representation_id "
                "JOIN sources AS s ON s.source_id = sp.source_id "
                "WHERE sp.passage_id = ?",
                (source_id,),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            if own:
                conn.close()

    def is_record_valid(self, record: dict, now: datetime | None = None) -> bool:
        if record.get("fetch_status") != "ready":
            return False
        if record.get("representation_kind") != "full_text":
            return False
        return bool(str(record.get("text") or "").strip())


def _empty_payload(note: str | None = None) -> dict:
    payload: dict[str, Any] = {"items": [], "sources": [], "citations": []}
    if note is not None:
        payload["note"] = note
    return payload


def _scope_state(
    conn: sqlite3.Connection, notebook_id: str
) -> tuple[str | None, dict[str, dict]]:
    """Return ``(degradation_note, scoped_representations)``."""
    notebook = conn.execute(
        "SELECT status FROM notebooks WHERE notebook_id = ?",
        (notebook_id,),
    ).fetchone()
    if notebook is None:
        return NOTE_NO_RETRIEVABLE_SOURCES, {}
    status = notebook["status"] if isinstance(notebook, sqlite3.Row) else notebook[0]
    if status != "active":
        return NOTE_NO_RETRIEVABLE_SOURCES, {}

    rows = conn.execute(
        "SELECT ns.notebook_source_id, ns.source_id, "
        "s.normalized_url, s.title, s.canonical_key, "
        "r.representation_id, r.representation_kind, r.fetch_status, "
        "r.created_at "
        "FROM notebook_sources AS ns "
        "JOIN sources AS s ON s.source_id = ns.source_id "
        "LEFT JOIN source_representations AS r "
        "  ON r.source_id = ns.source_id "
        "WHERE ns.notebook_id = ? AND ns.removed_at IS NULL "
        "AND ns.context_policy = 'retrievable' "
        "ORDER BY ns.display_order, ns.added_at, ns.notebook_source_id, "
        "r.created_at DESC, r.representation_id DESC",
        (notebook_id,),
    ).fetchall()
    if not rows:
        return NOTE_NO_RETRIEVABLE_SOURCES, {}

    ready: dict[str, dict] = {}
    for row in rows:
        data = dict(row)
        if (
            data.get("representation_id")
            and data.get("representation_kind") == "full_text"
            and data.get("fetch_status") == "ready"
        ):
            ready.setdefault(
                data["representation_id"],
                {
                    "notebook_source_id": data["notebook_source_id"],
                    "source_id": data["source_id"],
                    "normalized_url": data.get("normalized_url"),
                    "title": data.get("title"),
                    "canonical_key": data.get("canonical_key"),
                    "representation_id": data["representation_id"],
                },
            )
    if not ready:
        return NOTE_INDEX_PENDING, {}

    placeholders = ",".join("?" for _ in ready)
    indexed_rows = conn.execute(
        "SELECT representation_id, COUNT(*) AS passage_count "
        "FROM source_passages WHERE representation_id IN ("
        + placeholders
        + ") GROUP BY representation_id",
        tuple(ready.keys()),
    ).fetchall()
    indexed = {
        (row["representation_id"] if isinstance(row, sqlite3.Row) else row[0]): int(
            row["passage_count"] if isinstance(row, sqlite3.Row) else row[1]
        )
        for row in indexed_rows
    }
    scoped = {
        rep_id: meta
        for rep_id, meta in ready.items()
        if indexed.get(rep_id, 0) > 0
    }
    if not scoped:
        return NOTE_INDEX_PENDING, {}
    return None, scoped


def _fts_match_expression(query: str) -> str | None:
    from obsidian_ai_hub.retrieval.text_fallback import tokenize

    tokens = tokenize(query)
    if not tokens:
        return None
    parts: list[str] = []
    for token in tokens:
        escaped = token.replace('"', '""')
        parts.append(f'"{escaped}"')
    return " AND ".join(parts)


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_search(
    conn: sqlite3.Connection,
    query: str,
    scoped: dict[str, dict],
    limit: int,
) -> list[dict]:
    """Keyword-search scoped passages using FTS5, with a substring fallback.

    FTS5's default tokenizer treats unsegmented Japanese text as one long
    token, so a query word inside a Japanese sentence can miss. When a valid
    FTS query yields no rows we fall back to a bounded LIKE scan over the same
    scoped representations. SQLite/SQL errors still propagate so the caller can
    distinguish provider failure from "no matches".
    """
    rep_ids = tuple(scoped.keys())
    placeholders = ",".join("?" for _ in rep_ids)
    rows: list[Any] = []
    expression = _fts_match_expression(query)
    if expression:
        rows = conn.execute(
            "SELECT sp.passage_id, sp.representation_id, sp.source_id, "
            "sp.ordinal, sp.position_label, sp.text, sp.content_hash "
            "FROM notebook_passage_fts "
            "JOIN source_passages AS sp "
            "  ON sp.passage_id = notebook_passage_fts.passage_id "
            "WHERE notebook_passage_fts MATCH ? "
            "AND sp.representation_id IN ("
            + placeholders
            + ") "
            "ORDER BY bm25(notebook_passage_fts) ASC, sp.ordinal ASC, "
            "sp.passage_id ASC LIMIT ?",
            (expression, *rep_ids, limit),
        ).fetchall()

    if not rows:
        from obsidian_ai_hub.retrieval.text_fallback import tokenize

        tokens = tokenize(query) or [query.strip()]
        like_clauses = " AND ".join(
            "sp.text LIKE ? ESCAPE '\\'" for _ in tokens
        )
        like_params = [f"%{_like_escape(token)}%" for token in tokens]
        rows = conn.execute(
            "SELECT sp.passage_id, sp.representation_id, sp.source_id, "
            "sp.ordinal, sp.position_label, sp.text, sp.content_hash "
            "FROM source_passages AS sp "
            "WHERE sp.representation_id IN ("
            + placeholders
            + ") AND "
            + like_clauses
            + " ORDER BY sp.ordinal ASC, sp.passage_id ASC LIMIT ?",
            (*rep_ids, *like_params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def _truncate_text(text: str, limit: int = MAX_PASSAGE_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1] + "…"


def _citation_line(index: int, meta: dict, position_label: str) -> str:
    label = (
        str(meta.get("title") or "").strip()
        or str(meta.get("canonical_key") or "").strip()
        or str(meta.get("source_id") or "").strip()
    )
    parts = [f"[{index}] {label}"]
    if position_label:
        parts.append(f"({position_label})")
    url = meta.get("normalized_url")
    if url:
        parts.append(str(url))
    return " ".join(parts)


def _build_payload(
    records: list[dict],
    scoped: dict[str, dict],
) -> dict:
    items: list[dict] = []
    sources: list[dict] = []
    citations: list[str] = []
    seen_passages: set[str] = set()
    for record in records:
        passage_id = str(record.get("passage_id") or "")
        if not passage_id or passage_id in seen_passages:
            continue
        rep_id = str(record.get("representation_id") or "")
        meta = scoped.get(rep_id)
        if meta is None:
            continue
        seen_passages.add(passage_id)
        position_label = str(record.get("position_label") or "")
        item = {
            "notebook_source_id": meta["notebook_source_id"],
            "source_id": meta["source_id"],
            "representation_id": rep_id,
            "passage_id": passage_id,
            "text": _truncate_text(str(record.get("text") or "")),
            "position_label": position_label,
            "normalized_url": meta.get("normalized_url"),
        }
        items.append(item)
        sources.append(
            {
                "notebook_source_id": meta["notebook_source_id"],
                "source_id": meta["source_id"],
                "representation_id": rep_id,
                "passage_id": passage_id,
                "title": meta.get("title") or "",
                "position_label": position_label,
                "normalized_url": meta.get("normalized_url"),
            }
        )
        citations.append(_citation_line(len(items), meta, position_label))
    return {"items": items, "sources": sources, "citations": citations}


def search_notebook_passages(
    notebook_id: str,
    query: str,
    *,
    limit: int = 5,
    threshold: float | None = None,
) -> dict:
    """Search passages within one Notebook and return the tool result shape.

    The Notebook id must be the server-trusted session value. Non-retrievable
    sources, removed memberships, reference/excerpt-only sources, and other
    Notebooks are never consulted. Missing/unindexed/failed state degrades to
    empty ``items`` plus a ``note`` instead of widening scope.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if not isinstance(notebook_id, str) or not notebook_id.strip():
        return _empty_payload(NOTE_NO_RETRIEVABLE_SOURCES)
    try:
        requested = int(limit)
    except (TypeError, ValueError):
        requested = 5
    requested = max(1, min(requested, MAX_RESULTS))
    threshold_value = SIMILARITY_THRESHOLD if threshold is None else float(threshold)

    conn = get_db_connection()
    try:
        require_v100_schema(conn)
        note, scoped = _scope_state(conn, notebook_id.strip())
        if note is not None:
            return _empty_payload(note)
        if not scoped:
            return _empty_payload(NOTE_INDEX_PENDING)

        allowed_reps = set(scoped.keys())
        adapter = NotebookPassageAdapter(conn=conn)

        def record_filter(record: dict) -> bool:
            return str(record.get("representation_id") or "") in allowed_reps

        def rank_key(record: dict) -> tuple:
            try:
                ordinal = int(record.get("ordinal") or 0)
            except (TypeError, ValueError):
                ordinal = 0
            return (-ordinal, str(record.get("passage_id") or ""))

        vector_available = False
        records: list[dict] = []
        try:
            hits = retrieval_service.search_index(
                adapter,
                query,
                threshold=threshold_value,
                limit=requested,
                record_filter=record_filter,
                rank_key=rank_key,
                chroma_where={
                    "representation_id": {"$in": sorted(allowed_reps)}
                },
            )
            vector_available = True
            records = [record for _score, record in hits]
        except RetrievalUnavailableError as exc:
            logger.info("Notebook vector search unavailable, using FTS5: %s", exc)

        if not records:
            try:
                records = _fts_search(conn, query, scoped, requested)
            except sqlite3.Error as exc:
                logger.warning("Notebook FTS5 search failed: %s", exc)
                if not vector_available:
                    return _empty_payload(NOTE_PROVIDER_UNAVAILABLE)
                records = []
        return _build_payload(records, scoped)
    finally:
        conn.close()


# Intuitive alias for callers that prefer the shorter name.
search_passages = search_notebook_passages

# Kept for symmetry with the passage identifier helpers.
new_passage_id = ids.new_passage_id
