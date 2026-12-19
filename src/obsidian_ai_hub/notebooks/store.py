"""Notebook domain store (Phase 1).

The SQLite rows are the source of truth for Notebooks, Sources,
Representations, memberships, and Vault note links. This module is the only
place that writes them; Web routes and services (later phases) call these
functions.

Design rules fixed here:

- **No hard deletes.** Archiving a Notebook changes ``status``; removing a
  membership sets ``removed_at``. Re-adding the same pair inserts a new
  member row (new ``notebook_source_id`` / ``notebook_note_id``) so history
  and conversation references are not silently revived.
- **Opaque ids** come from :mod:`obsidian_ai_hub.notebooks.ids`.
- **Active-only writes.** Adding a source or note to an archived Notebook is
  rejected. Removing a membership from an archived Notebook stays allowed.
- **Representations** are written through the Phase 0 lifecycle helpers in
  :mod:`obsidian_ai_hub.notebooks.representations`. Synchronous stores write
  ready ``reference`` / ``excerpt`` / ingested ``full_text`` snapshots; the
  ``pending`` / ``fetching`` full-text states belong to the Phase 5 fetcher.
- **Connections.** Pass ``conn`` to join a caller's transaction; the caller
  then commits. Without ``conn`` the function opens the application DB,
  commits on success, and closes.
- **Return shapes.** Mutation functions (``add_*``, ``remove_*``,
  ``update_*``) return the flat membership/notebook/source row they wrote.
  Read functions that aggregate (``list_notebook_sources``,
  ``get_notebook_detail``) nest the related ``source`` row and its
  ``representations`` under each membership.
- **No network and no content-store I/O.** Passed paths and hashes are
  recorded as opaque, application-owned relative values.
- **Phase 5 additions are additive.** ``notebooks.brief``,
  ``notebook_pinned_passages``, and the read-only ``source_passages`` join are
  new readers/writers; the Phase 1 notebook column list, membership rows, and
  existing behavior are unchanged. ``brief`` is read by its own query so the
  pre-Phase-5 readers keep working against the Phase 1 shape.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import ids
from obsidian_ai_hub.notebooks import representations

NOTEBOOK_STATUS_ACTIVE = "active"
NOTEBOOK_STATUS_ARCHIVED = "archive"
NOTEBOOK_STATUSES = frozenset({NOTEBOOK_STATUS_ACTIVE, NOTEBOOK_STATUS_ARCHIVED})

CONTEXT_POLICY_MANUAL = "manual"
CONTEXT_POLICY_RETRIEVABLE = "retrievable"
CONTEXT_POLICY_PINNED = "pinned"
ALL_CONTEXT_POLICIES = frozenset(
    {CONTEXT_POLICY_MANUAL, CONTEXT_POLICY_RETRIEVABLE, CONTEXT_POLICY_PINNED}
)
#: Phase 5 enables ``pinned`` for Sources; saving it still requires a
#: non-empty Notebook brief or at least one pinned passage (see
#: :func:`_require_pinned_availability`).
SOURCE_CONTEXT_POLICIES = frozenset(
    {CONTEXT_POLICY_MANUAL, CONTEXT_POLICY_RETRIEVABLE, CONTEXT_POLICY_PINNED}
)
#: Notebook notes stay manual until note search/excerpt picking exists.
NOTEBOOK_NOTE_CONTEXT_POLICIES = frozenset({CONTEXT_POLICY_MANUAL})

#: Character cap for ``notebooks.brief``; ``''`` means "disabled".
MAX_NOTEBOOK_BRIEF_CHARS = 2000
#: Detail-screen preview cap for one pinned passage body.
PINNED_PASSAGE_PREVIEW_CHARS = 280

#: Synchronously created snapshots. ``full_text`` ready rows come from
#: user-content ingest (pasted text); fetched full text uses the pending /
#: fetching lifecycle in :mod:`obsidian_ai_hub.notebooks.fetch`.
STORABLE_REPRESENTATION_KINDS = frozenset({"reference", "excerpt", "full_text"})

_NOTEBOOK_COLUMNS = (
    "notebook_id",
    "name",
    "description",
    "status",
    "default_vault_id",
    "default_note_dir",
    "created_at",
    "updated_at",
)
_NOTEBOOK_SELECT = ", ".join(_NOTEBOOK_COLUMNS)

_SOURCE_COLUMNS = (
    "source_id",
    "provider_kind",
    "canonical_key",
    "normalized_url",
    "title",
    "language",
    "metadata_json",
    "created_at",
    "updated_at",
)
_SOURCE_SELECT = ", ".join(_SOURCE_COLUMNS)
_SOURCE_JOIN_SELECT = ", ".join(
    f"s.{column} AS source_{column}" for column in _SOURCE_COLUMNS
)

_NOTEBOOK_SOURCE_COLUMNS = (
    "notebook_source_id",
    "notebook_id",
    "source_id",
    "display_order",
    "context_policy",
    "added_at",
    "removed_at",
)
_NOTEBOOK_SOURCE_SELECT = ", ".join(_NOTEBOOK_SOURCE_COLUMNS)
_NOTEBOOK_SOURCE_ROW_COLUMNS = _NOTEBOOK_SOURCE_COLUMNS + tuple(
    f"source_{column}" for column in _SOURCE_COLUMNS
)

_NOTEBOOK_NOTE_COLUMNS = (
    "notebook_note_id",
    "notebook_id",
    "vault_id",
    "relative_path",
    "display_name",
    "display_order",
    "context_policy",
    "added_at",
    "removed_at",
)
_NOTEBOOK_NOTE_SELECT = ", ".join(_NOTEBOOK_NOTE_COLUMNS)

_UNSET = object()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def _connection(
    conn: sqlite3.Connection | None,
) -> Iterator[tuple[sqlite3.Connection, bool]]:
    """Yield ``(connection, owned)``; commit and close only when owned."""
    if conn is not None:
        yield conn, False
        return
    owned = get_db_connection()
    try:
        yield owned, True
        owned.commit()
    except BaseException:
        owned.rollback()
        raise
    finally:
        owned.close()


def _row_to_dict(row: Any, columns: tuple[str, ...]) -> dict | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip(columns, row))


def _parse_json(raw: Any) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    return value.strip()


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    return value


def _require_metadata(value: Any, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a dict")
    return value


def _require_relative_path(value: Any, field: str) -> str:
    """Accept a canonical POSIX path inside an application-owned root."""
    text = _require_text(value, field)
    if text.startswith("/") or text.startswith("\\"):
        raise ValueError(f"{field} must be relative")
    if "\\" in text:
        raise ValueError(f"{field} must use POSIX separators")
    if any(part in ("", ".", "..") for part in text.split("/")):
        raise ValueError(f"{field} must be a normalized relative path")
    return text


def _optional_relative_path(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _require_relative_path(value, field)


def _preview_text(value: Any) -> str:
    """Cap a passage body for the detail screen (full text stays in the DB)."""
    text = str(value or "")
    if len(text) <= PINNED_PASSAGE_PREVIEW_CHARS:
        return text
    return text[:PINNED_PASSAGE_PREVIEW_CHARS] + "…"


def _validate_context_policy(policy: str, allowed: frozenset[str]) -> str:
    if policy not in ALL_CONTEXT_POLICIES:
        raise ValueError(f"unknown context_policy: {policy!r}")
    if policy not in allowed:
        raise ValueError(
            f"context_policy {policy!r} is not available for this kind "
            f"(allowed: {', '.join(sorted(allowed))})"
        )
    return policy


def _require_pinned_availability(
    conn: sqlite3.Connection, notebook_id: str
) -> None:
    """Refuse ``pinned`` until the Notebook has a brief or a pinned passage.

    The plan's rule for pinned Sources is "a non-empty brief or at least one
    pinned passage"; neither means every turn would inject nothing under a
    policy that promises per-turn context. A pin only counts while its Source
    is an active membership, the same join the injection uses: pins left
    behind by a removed membership are invisible, so they cannot satisfy the
    gate either.
    """
    if _get_notebook_brief(conn, notebook_id).strip():
        return
    row = conn.execute(
        "SELECT 1 FROM notebook_pinned_passages AS pin "
        "JOIN source_passages AS p ON p.passage_id = pin.passage_id "
        "JOIN notebook_sources AS ns ON ns.notebook_id = pin.notebook_id "
        "AND ns.source_id = p.source_id AND ns.removed_at IS NULL "
        "WHERE pin.notebook_id = ? LIMIT 1",
        (notebook_id,),
    ).fetchone()
    if row is None:
        raise ValueError(
            "context_policy 'pinned' requires a non-empty Notebook brief or "
            "at least one pinned passage"
        )


def _get_notebook(conn: sqlite3.Connection, notebook_id: str) -> dict | None:
    return _row_to_dict(
        conn.execute(
            f"SELECT {_NOTEBOOK_SELECT} FROM notebooks WHERE notebook_id = ?",
            (notebook_id,),
        ).fetchone(),
        _NOTEBOOK_COLUMNS,
    )


def _require_active_notebook(conn: sqlite3.Connection, notebook_id: str) -> dict:
    notebook = _get_notebook(conn, notebook_id)
    if notebook is None:
        raise FileNotFoundError(f"notebook not found: {notebook_id}")
    if notebook["status"] != NOTEBOOK_STATUS_ACTIVE:
        raise ValueError(f"notebook is archived: {notebook_id}")
    return notebook


def _get_notebook_brief(conn: sqlite3.Connection, notebook_id: str) -> str:
    """Read ``notebooks.brief`` normalized to ``''`` for "disabled".

    The column is read separately so the Phase 1 column list stays untouched:
    ``get_notebook`` / ``list_notebooks`` keep their existing shape, and only
    the readers that need the Phase 5 field pay for it.
    """
    row = conn.execute(
        "SELECT COALESCE(brief, '') FROM notebooks WHERE notebook_id = ?",
        (notebook_id,),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"notebook not found: {notebook_id}")
    return str(row[0])


def _source_to_dict(row: Any) -> dict | None:
    data = _row_to_dict(row, _SOURCE_COLUMNS)
    if data is None:
        return None
    data["metadata"] = _parse_json(data.pop("metadata_json"))
    return data


def _get_source(conn: sqlite3.Connection, source_id: str) -> dict | None:
    return _source_to_dict(
        conn.execute(
            f"SELECT {_SOURCE_SELECT} FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
    )


def _require_source(conn: sqlite3.Connection, source_id: str) -> dict:
    source = _get_source(conn, source_id)
    if source is None:
        raise FileNotFoundError(f"source not found: {source_id}")
    return source


def _next_display_order(conn: sqlite3.Connection, table: str, notebook_id: str) -> int:
    row = conn.execute(
        f"SELECT COALESCE(MAX(display_order), -1) + 1 FROM {table} "
        "WHERE notebook_id = ?",
        (notebook_id,),
    ).fetchone()
    return int(row[0])


def _get_notebook_source(
    conn: sqlite3.Connection, notebook_source_id: str
) -> dict | None:
    return _row_to_dict(
        conn.execute(
            f"SELECT {_NOTEBOOK_SOURCE_SELECT} FROM notebook_sources "
            "WHERE notebook_source_id = ?",
            (notebook_source_id,),
        ).fetchone(),
        _NOTEBOOK_SOURCE_COLUMNS,
    )


def _get_notebook_note(
    conn: sqlite3.Connection, notebook_note_id: str
) -> dict | None:
    return _row_to_dict(
        conn.execute(
            f"SELECT {_NOTEBOOK_NOTE_SELECT} FROM notebook_notes "
            "WHERE notebook_note_id = ?",
            (notebook_note_id,),
        ).fetchone(),
        _NOTEBOOK_NOTE_COLUMNS,
    )


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


def create_notebook(
    name: str,
    description: str | None = None,
    default_vault_id: str | None = None,
    default_note_dir: str | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Create an active Notebook and return its row."""
    notebook_id = ids.new_notebook_id()
    timestamp = _now_iso()
    with _connection(conn) as (active, _owned):
        active.execute(
            "INSERT INTO notebooks ("
            "notebook_id, name, description, status, default_vault_id, "
            "default_note_dir, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                notebook_id,
                _require_text(name, "name"),
                _optional_text(description, "description"),
                NOTEBOOK_STATUS_ACTIVE,
                _optional_text(default_vault_id, "default_vault_id"),
                _optional_relative_path(default_note_dir, "default_note_dir"),
                timestamp,
                timestamp,
            ),
        )
        created = _get_notebook(active, notebook_id)
    if created is None:
        raise RuntimeError("created notebook vanished")
    return created


def get_notebook(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> dict | None:
    """Return a Notebook row, or None when it does not exist."""
    with _connection(conn) as (active, _owned):
        return _get_notebook(active, notebook_id)


def list_notebooks(
    status: str | None = None, *, conn: sqlite3.Connection | None = None
) -> list[dict]:
    """List Notebooks, newest first, optionally filtered by status."""
    if status is not None and status not in NOTEBOOK_STATUSES:
        raise ValueError(f"unknown notebook status: {status!r}")
    with _connection(conn) as (active, _owned):
        if status is None:
            rows = active.execute(
                f"SELECT {_NOTEBOOK_SELECT} FROM notebooks "
                "ORDER BY created_at DESC, notebook_id DESC"
            ).fetchall()
        else:
            rows = active.execute(
                f"SELECT {_NOTEBOOK_SELECT} FROM notebooks WHERE status = ? "
                "ORDER BY created_at DESC, notebook_id DESC",
                (status,),
            ).fetchall()
    return [_row_to_dict(row, _NOTEBOOK_COLUMNS) for row in rows]


def update_notebook(
    notebook_id: str,
    name: str | None = None,
    description: str | None | object = _UNSET,
    *,
    default_vault_id: str | None | object = _UNSET,
    default_note_dir: str | None | object = _UNSET,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Update editable Notebook fields.

    Omitted fields stay unchanged; ``None`` explicitly clears description or
    the default Vault values. ``status`` is only changed by
    :func:`archive_notebook`.
    """
    with _connection(conn) as (active, _owned):
        existing = _get_notebook(active, notebook_id)
        if existing is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")

        updates: dict[str, Any] = {}
        if name is not None:
            updates["name"] = _require_text(name, "name")
        if description is not _UNSET:
            updates["description"] = _optional_text(description, "description")
        if default_vault_id is not _UNSET:
            updates["default_vault_id"] = _optional_text(
                default_vault_id, "default_vault_id"
            )
        if default_note_dir is not _UNSET:
            updates["default_note_dir"] = _optional_relative_path(
                default_note_dir, "default_note_dir"
            )

        if updates:
            assignments = ", ".join(f"{column} = ?" for column in updates)
            active.execute(
                f"UPDATE notebooks SET {assignments}, updated_at = ? "
                "WHERE notebook_id = ?",
                (*updates.values(), _now_iso(), notebook_id),
            )
        updated = _get_notebook(active, notebook_id)
    if updated is None:
        raise RuntimeError("updated notebook vanished")
    return updated


def archive_notebook(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> dict:
    """Archive a Notebook (reversible; rows and memberships are kept)."""
    with _connection(conn) as (active, _owned):
        existing = _get_notebook(active, notebook_id)
        if existing is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        if existing["status"] != NOTEBOOK_STATUS_ARCHIVED:
            active.execute(
                "UPDATE notebooks SET status = ?, updated_at = ? "
                "WHERE notebook_id = ?",
                (NOTEBOOK_STATUS_ARCHIVED, _now_iso(), notebook_id),
            )
        archived = _get_notebook(active, notebook_id)
    if archived is None:
        raise RuntimeError("archived notebook vanished")
    return archived


def unarchive_notebook(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> dict:
    """Return an archived Notebook to active (the reverse of archive)."""
    with _connection(conn) as (active, _owned):
        existing = _get_notebook(active, notebook_id)
        if existing is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        if existing["status"] != NOTEBOOK_STATUS_ACTIVE:
            active.execute(
                "UPDATE notebooks SET status = ?, updated_at = ? "
                "WHERE notebook_id = ?",
                (NOTEBOOK_STATUS_ACTIVE, _now_iso(), notebook_id),
            )
        restored = _get_notebook(active, notebook_id)
    if restored is None:
        raise RuntimeError("unarchived notebook vanished")
    return restored


# ---------------------------------------------------------------------------
# Notebook brief and pinned passages (Phase 5)
# ---------------------------------------------------------------------------


def get_notebook_brief(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> str:
    """Return the Notebook brief, ``''`` when it is disabled or empty."""
    with _connection(conn) as (active, _owned):
        return _get_notebook_brief(active, notebook_id)


def list_notebook_briefs(
    *, conn: sqlite3.Connection | None = None
) -> dict[str, str]:
    """Return every Notebook brief keyed by ``notebook_id`` (one query)."""
    with _connection(conn) as (active, _owned):
        rows = active.execute(
            "SELECT notebook_id, COALESCE(brief, '') FROM notebooks"
        ).fetchall()
    return {row[0]: str(row[1]) for row in rows}


def set_notebook_brief(
    notebook_id: str,
    brief: str | None,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Store the per-turn Notebook brief and return the Notebook row.

    The brief is a short human-written statement of what every turn needs to
    know. It is trimmed and capped at :data:`MAX_NOTEBOOK_BRIEF_CHARS`; an
    empty string (or ``None``) clears it. Only an active Notebook accepts a
    write, like every other content change.
    """
    if brief is None:
        text = ""
    elif not isinstance(brief, str):
        raise ValueError("brief must be a string")
    else:
        text = brief.strip()
    if len(text) > MAX_NOTEBOOK_BRIEF_CHARS:
        raise ValueError(
            f"brief must be at most {MAX_NOTEBOOK_BRIEF_CHARS} characters"
        )
    with _connection(conn) as (active, _owned):
        _require_active_notebook(active, notebook_id)
        active.execute(
            "UPDATE notebooks SET brief = ?, updated_at = ? WHERE notebook_id = ?",
            (text, _now_iso(), notebook_id),
        )
        notebook = _get_notebook(active, notebook_id)
    if notebook is None:
        raise RuntimeError("updated notebook vanished")
    notebook["brief"] = text
    return notebook


_PASSAGE_COLUMNS = (
    "passage_id",
    "representation_id",
    "source_id",
    "ordinal",
    "position_label",
    "text",
)


def _get_passage(conn: sqlite3.Connection, passage_id: str) -> dict | None:
    return _row_to_dict(
        conn.execute(
            f"SELECT {', '.join(_PASSAGE_COLUMNS)} FROM source_passages "
            "WHERE passage_id = ?",
            (passage_id,),
        ).fetchone(),
        _PASSAGE_COLUMNS,
    )


def _list_pinned_passages(
    conn: sqlite3.Connection, notebook_id: str, limit: int | None = None
) -> list[dict]:
    """List pinned passages whose Source is still an active membership.

    A pin is not a copy: the row points at ``source_passages`` and joins the
    active ``notebook_sources`` row, so removing the membership makes its pins
    disappear without deleting history. Newest pin first, which is the order
    the per-turn injection and the UI use.
    """
    sql = (
        "SELECT p.passage_id, p.representation_id, p.source_id, p.ordinal, "
        "p.position_label, p.text, pin.added_at, s.title AS source_title "
        "FROM notebook_pinned_passages AS pin "
        "JOIN source_passages AS p ON p.passage_id = pin.passage_id "
        "JOIN notebook_sources AS ns "
        "ON ns.notebook_id = pin.notebook_id "
        "AND ns.source_id = p.source_id AND ns.removed_at IS NULL "
        "JOIN sources AS s ON s.source_id = p.source_id "
        "WHERE pin.notebook_id = ? "
        "ORDER BY pin.added_at DESC, pin.passage_id DESC"
    )
    params: list[Any] = [notebook_id]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    columns = _PASSAGE_COLUMNS + ("added_at", "source_title")
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_dict(row, columns) for row in rows]


def list_representation_passages(
    representation_id: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """List one representation's indexed passages in reading order."""
    if not isinstance(representation_id, str) or not representation_id.strip():
        raise ValueError("representation_id must be a non-empty string")
    with _connection(conn) as (active, _owned):
        rows = active.execute(
            f"SELECT {', '.join(_PASSAGE_COLUMNS)} FROM source_passages "
            "WHERE representation_id = ? "
            "ORDER BY ordinal ASC, passage_id ASC",
            (representation_id.strip(),),
        ).fetchall()
        return [_row_to_dict(row, _PASSAGE_COLUMNS) for row in rows]


def list_pinned_passages(
    notebook_id: str,
    *,
    limit: int | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """List the Notebook's pinned passages, newest pin first."""
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook_id) is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        return _list_pinned_passages(active, notebook_id, limit)


def pin_passage(
    notebook_id: str,
    passage_id: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Pin one passage to an active Notebook and return the pin.

    The passage's Source must be an active membership of *this* Notebook, so a
    passage cannot be pulled across Notebooks by its id. Pinning twice is
    idempotent (the first ``added_at`` is kept).
    """
    notebook = _require_text(notebook_id, "notebook_id")
    passage = _require_text(passage_id, "passage_id")
    with _connection(conn) as (active, _owned):
        _require_active_notebook(active, notebook)
        row = _get_passage(active, passage)
        if row is None:
            raise FileNotFoundError(f"passage not found: {passage}")
        membership = active.execute(
            "SELECT 1 FROM notebook_sources WHERE notebook_id = ? "
            "AND source_id = ? AND removed_at IS NULL",
            (notebook, row["source_id"]),
        ).fetchone()
        if membership is None:
            raise ValueError(
                "passage source is not an active source of this notebook"
            )
        active.execute(
            "INSERT INTO notebook_pinned_passages (notebook_id, passage_id, "
            "added_at) VALUES (?, ?, ?) "
            "ON CONFLICT (notebook_id, passage_id) DO NOTHING",
            (notebook, passage, _now_iso()),
        )
        pinned = _list_pinned_passages(active, notebook)
    for item in pinned:
        if item["passage_id"] == passage:
            return item
    raise RuntimeError("pinned passage vanished")


def unpin_passage(
    notebook_id: str,
    passage_id: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Unpin a passage; ``removed`` is False when it was not pinned.

    Unpinning stays allowed on an archived Notebook for the same reason
    removing a membership does: it only drops a relation.
    """
    notebook = _require_text(notebook_id, "notebook_id")
    passage = _require_text(passage_id, "passage_id")
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook) is None:
            raise FileNotFoundError(f"notebook not found: {notebook}")
        cursor = active.execute(
            "DELETE FROM notebook_pinned_passages "
            "WHERE notebook_id = ? AND passage_id = ?",
            (notebook, passage),
        )
        removed = cursor.rowcount > 0
    return {
        "notebook_id": notebook,
        "passage_id": passage,
        "removed": removed,
    }


# ---------------------------------------------------------------------------
# Sources and representations
# ---------------------------------------------------------------------------


def add_source(
    provider_kind: str,
    canonical_key: str,
    normalized_url: str | None = None,
    title: str | None = None,
    language: str | None = None,
    metadata: dict | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Register a Source, idempotent on ``(provider_kind, canonical_key)``.

    An existing Source is returned unchanged: its identity is the provider
    key, not the display title or URL.
    """
    provider = _require_text(provider_kind, "provider_kind")
    canonical = _require_text(canonical_key, "canonical_key")
    timestamp = _now_iso()
    with _connection(conn) as (active, _owned):
        active.execute(
            "INSERT INTO sources ("
            "source_id, provider_kind, canonical_key, normalized_url, title, "
            "language, metadata_json, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (provider_kind, canonical_key) DO NOTHING",
            (
                ids.new_source_id(),
                provider,
                canonical,
                _optional_text(normalized_url, "normalized_url"),
                _optional_text(title, "title"),
                _optional_text(language, "language"),
                json.dumps(
                    _require_metadata(metadata, "metadata"),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                timestamp,
                timestamp,
            ),
        )
        row = active.execute(
            f"SELECT {_SOURCE_SELECT} FROM sources "
            "WHERE provider_kind = ? AND canonical_key = ?",
            (provider, canonical),
        ).fetchone()
    source = _source_to_dict(row)
    if source is None:
        raise RuntimeError("registered source vanished")
    return source


def get_source(
    source_id: str, *, conn: sqlite3.Connection | None = None
) -> dict | None:
    """Return a Source row, or None when it does not exist."""
    with _connection(conn) as (active, _owned):
        return _get_source(active, source_id)


def add_representation(
    source_id: str,
    kind: str,
    content_hash: str | None = None,
    content_path: str | None = None,
    provider_metadata: dict | None = None,
    status: str = representations.STATUS_READY,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Add a synchronously ready representation version and return its row.

    ``kind`` may be ``reference``, ``excerpt``, or a ready ``full_text``
    snapshot (user-content ingest). ``status`` must be ``ready``: pending and
    fetching full-text states belong to :mod:`obsidian_ai_hub.notebooks.fetch`.
    The returned dict uses the Phase 0 lifecycle column names
    (``representation_kind`` / ``fetch_status`` / ``content_rel_path``).
    """
    if kind not in STORABLE_REPRESENTATION_KINDS:
        raise ValueError(
            "unsupported storable representation kind: "
            f"{kind!r} is not allowed"
        )
    if status != representations.STATUS_READY:
        raise ValueError(
            "stored representations must be ready: "
            f"{status!r} is not allowed"
        )
    if content_hash is not None:
        content_hash = _require_text(content_hash, "content_hash")
    if content_path is not None:
        content_path = _require_relative_path(content_path, "content_path")
    if kind == "full_text" and (content_hash is None or content_path is None):
        raise ValueError(
            "full_text representations require both content_hash and content_path"
        )
    metadata = _require_metadata(provider_metadata, "provider_metadata")

    representation_id = ids.new_representation_id()
    timestamp = _now_iso()
    with _connection(conn) as (active, _owned):
        _require_source(active, source_id)
        representations.create_representation(
            active,
            representation_id=representation_id,
            source_id=source_id,
            kind=kind,
            status=status,
            content_hash=content_hash,
            content_rel_path=content_path,
            provider_metadata=metadata,
            fetched_at=timestamp,
            created_at=timestamp,
        )
        created = representations.get_representation(active, representation_id)
    if created is None:
        raise RuntimeError("created representation vanished")
    return created


def get_ready_representation(
    source_id: str,
    *,
    kind: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict | None:
    """Return the newest ready representation for a Source, if any."""
    with _connection(conn) as (active, _owned):
        _require_source(active, source_id)
        return representations.ready_representation(active, source_id, kind=kind)


def find_or_add_ready_representation(
    source_id: str,
    kind: str,
    *,
    content_hash: str,
    content_path: str,
    provider_metadata: dict | None = None,
    conn: sqlite3.Connection | None = None,
) -> tuple[dict, bool]:
    """Return ``(representation, created)`` idempotent on content hash.

    The lookup and insert run in one ``BEGIN IMMEDIATE`` transaction when this
    function owns the connection, so concurrent ingest requests for the same
    Source content cannot create duplicate ready representations. The lookup
    matches the exact ``(kind, content_hash)`` rather than only the newest
    representation. The caller still serializes indexing and membership
    creation around this call.
    """
    if kind not in STORABLE_REPRESENTATION_KINDS:
        raise ValueError(
            f"unsupported storable representation kind: {kind!r} is not allowed"
        )
    digest = _require_text(content_hash, "content_hash")
    relative_path = _require_relative_path(content_path, "content_path")
    metadata = _require_metadata(provider_metadata, "provider_metadata")
    with _connection(conn) as (active, owned):
        if owned:
            active.execute("BEGIN IMMEDIATE")
        _require_source(active, source_id)
        existing = representations.find_ready_representation_by_hash(
            active, source_id, kind=kind, content_hash=digest
        )
        if existing is not None:
            return existing, False
        representation_id = ids.new_representation_id()
        timestamp = _now_iso()
        representations.create_representation(
            active,
            representation_id=representation_id,
            source_id=source_id,
            kind=kind,
            status=representations.STATUS_READY,
            content_hash=digest,
            content_rel_path=relative_path,
            provider_metadata=metadata,
            fetched_at=timestamp,
            created_at=timestamp,
        )
        created = representations.get_representation(active, representation_id)
    if created is None:
        raise RuntimeError("created representation vanished")
    return created, True


# ---------------------------------------------------------------------------
# Notebook sources
# ---------------------------------------------------------------------------


def _list_notebook_source_rows(
    conn: sqlite3.Connection, notebook_id: str
) -> list[dict]:
    rows = conn.execute(
        "SELECT ns.notebook_source_id, ns.notebook_id, ns.source_id, "
        "ns.display_order, ns.context_policy, ns.added_at, ns.removed_at, "
        f"{_SOURCE_JOIN_SELECT} "
        "FROM notebook_sources AS ns "
        "JOIN sources AS s ON s.source_id = ns.source_id "
        "WHERE ns.notebook_id = ? AND ns.removed_at IS NULL "
        "ORDER BY ns.display_order, ns.added_at, ns.notebook_source_id",
        (notebook_id,),
    ).fetchall()
    sources: list[dict] = []
    for row in rows:
        data = _row_to_dict(row, _NOTEBOOK_SOURCE_ROW_COLUMNS)
        if data is None:
            continue
        membership = {
            key: data.pop(key)
            for key in (
                "notebook_source_id",
                "notebook_id",
                "source_id",
                "display_order",
                "context_policy",
                "added_at",
                "removed_at",
            )
        }
        source = {
            column: data.pop(f"source_{column}") for column in _SOURCE_COLUMNS
        }
        source["metadata"] = _parse_json(source.pop("metadata_json"))
        membership["source"] = source
        # One read per source is deliberate: representations.list_representations
        # is the Phase 0 contract reader, so this module does not repeat its
        # column list and JSON shape. A notebook holds a small number of
        # sources; batch this query here if that stops being true.
        membership["representations"] = representations.list_representations(
            conn, membership["source_id"]
        )
        sources.append(membership)
    return sources


def list_notebook_sources(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> list[dict]:
    """List active Source memberships of a Notebook, in display order."""
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook_id) is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        return _list_notebook_source_rows(active, notebook_id)


def add_notebook_source(
    notebook_id: str,
    source_id: str,
    context_policy: str = CONTEXT_POLICY_MANUAL,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Register a Source in an active Notebook and return the membership.

    Adding a pair that is already active is idempotent and returns the
    existing membership; only its ``context_policy`` may change. After
    :func:`remove_notebook_source`, re-adding inserts a new
    ``notebook_source_id``. The returned row is flat like the other mutation
    results; use :func:`list_notebook_sources` for the nested ``source`` and
    ``representations`` shape.
    """
    policy = _validate_context_policy(context_policy, SOURCE_CONTEXT_POLICIES)
    with _connection(conn) as (active, _owned):
        _require_active_notebook(active, notebook_id)
        _require_source(active, source_id)
        if policy == CONTEXT_POLICY_PINNED:
            _require_pinned_availability(active, notebook_id)
        existing = _row_to_dict(
            active.execute(
                f"SELECT {_NOTEBOOK_SOURCE_SELECT} FROM notebook_sources "
                "WHERE notebook_id = ? AND source_id = ? AND removed_at IS NULL",
                (notebook_id, source_id),
            ).fetchone(),
            _NOTEBOOK_SOURCE_COLUMNS,
        )
        if existing is not None:
            if existing["context_policy"] != policy:
                active.execute(
                    "UPDATE notebook_sources SET context_policy = ? "
                    "WHERE notebook_source_id = ?",
                    (policy, existing["notebook_source_id"]),
                )
                existing = _get_notebook_source(
                    active, existing["notebook_source_id"]
                )
            if existing is None:
                raise RuntimeError("notebook source membership vanished")
            return existing

        notebook_source_id = ids.new_notebook_source_id()
        active.execute(
            "INSERT INTO notebook_sources ("
            "notebook_source_id, notebook_id, source_id, display_order, "
            "context_policy, added_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (
                notebook_source_id,
                notebook_id,
                source_id,
                _next_display_order(active, "notebook_sources", notebook_id),
                policy,
                _now_iso(),
            ),
        )
        created = _get_notebook_source(active, notebook_source_id)
    if created is None:
        raise RuntimeError("created notebook source vanished")
    return created


def remove_notebook_source(
    notebook_source_id: str, *, conn: sqlite3.Connection | None = None
) -> dict:
    """Remove a Source membership by setting ``removed_at`` (reversible)."""
    with _connection(conn) as (active, _owned):
        existing = _get_notebook_source(active, notebook_source_id)
        if existing is None:
            raise FileNotFoundError(
                f"notebook source not found: {notebook_source_id}"
            )
        if existing["removed_at"] is None:
            active.execute(
                "UPDATE notebook_sources SET removed_at = ? "
                "WHERE notebook_source_id = ?",
                (_now_iso(), notebook_source_id),
            )
        removed = _get_notebook_source(active, notebook_source_id)
    if removed is None:
        raise RuntimeError("removed notebook source vanished")
    return removed


def update_notebook_source_policy(
    notebook_source_id: str,
    context_policy: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Change the context policy of an active Source membership."""
    policy = _validate_context_policy(context_policy, SOURCE_CONTEXT_POLICIES)
    with _connection(conn) as (active, _owned):
        existing = _get_notebook_source(active, notebook_source_id)
        if existing is None:
            raise FileNotFoundError(
                f"notebook source not found: {notebook_source_id}"
            )
        if existing["removed_at"] is not None:
            raise ValueError(
                f"notebook source membership was removed: {notebook_source_id}"
            )
        if policy == CONTEXT_POLICY_PINNED:
            _require_pinned_availability(active, existing["notebook_id"])
        if existing["context_policy"] != policy:
            active.execute(
                "UPDATE notebook_sources SET context_policy = ? "
                "WHERE notebook_source_id = ?",
                (policy, notebook_source_id),
            )
        updated = _get_notebook_source(active, notebook_source_id)
    if updated is None:
        raise RuntimeError("updated notebook source vanished")
    return updated


# ---------------------------------------------------------------------------
# Notebook notes
# ---------------------------------------------------------------------------


def _list_notebook_note_rows(
    conn: sqlite3.Connection, notebook_id: str
) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_NOTEBOOK_NOTE_SELECT} FROM notebook_notes "
        "WHERE notebook_id = ? AND removed_at IS NULL "
        "ORDER BY display_order, added_at, notebook_note_id",
        (notebook_id,),
    ).fetchall()
    return [_row_to_dict(row, _NOTEBOOK_NOTE_COLUMNS) for row in rows]


def list_notebook_notes(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> list[dict]:
    """List active Vault note links of a Notebook, in display order."""
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook_id) is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        return _list_notebook_note_rows(active, notebook_id)


def add_notebook_note(
    notebook_id: str,
    vault_id: str,
    relative_path: str,
    display_name: str | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Link a Vault Markdown note to an active Notebook.

    The note body stays in the Vault. An already-active link is returned
    unchanged; after removal, re-adding inserts a new ``notebook_note_id``.
    """
    vault = _require_text(vault_id, "vault_id")
    path = _require_relative_path(relative_path, "relative_path")
    policy = _validate_context_policy(
        CONTEXT_POLICY_MANUAL, NOTEBOOK_NOTE_CONTEXT_POLICIES
    )
    with _connection(conn) as (active, _owned):
        _require_active_notebook(active, notebook_id)
        existing = _row_to_dict(
            active.execute(
                f"SELECT {_NOTEBOOK_NOTE_SELECT} FROM notebook_notes "
                "WHERE notebook_id = ? AND vault_id = ? AND relative_path = ? "
                "AND removed_at IS NULL",
                (notebook_id, vault, path),
            ).fetchone(),
            _NOTEBOOK_NOTE_COLUMNS,
        )
        if existing is not None:
            return existing

        notebook_note_id = ids.new_notebook_note_id()
        active.execute(
            "INSERT INTO notebook_notes ("
            "notebook_note_id, notebook_id, vault_id, relative_path, "
            "display_name, display_order, context_policy, added_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                notebook_note_id,
                notebook_id,
                vault,
                path,
                _optional_text(display_name, "display_name"),
                _next_display_order(active, "notebook_notes", notebook_id),
                policy,
                _now_iso(),
            ),
        )
        created = _get_notebook_note(active, notebook_note_id)
    if created is None:
        raise RuntimeError("created notebook note vanished")
    return created


def remove_notebook_note(
    notebook_note_id: str, *, conn: sqlite3.Connection | None = None
) -> dict:
    """Remove a Vault note link by setting ``removed_at`` (reversible)."""
    with _connection(conn) as (active, _owned):
        existing = _get_notebook_note(active, notebook_note_id)
        if existing is None:
            raise FileNotFoundError(f"notebook note not found: {notebook_note_id}")
        if existing["removed_at"] is None:
            active.execute(
                "UPDATE notebook_notes SET removed_at = ? "
                "WHERE notebook_note_id = ?",
                (_now_iso(), notebook_note_id),
            )
        removed = _get_notebook_note(active, notebook_note_id)
    if removed is None:
        raise RuntimeError("removed notebook note vanished")
    return removed


# ---------------------------------------------------------------------------
# Notebook chats (Agent sessions bound to a Notebook)
# ---------------------------------------------------------------------------

_SESSION_COLUMNS = ("session_id", "agent_id", "title", "updated_at")


def list_notebook_sessions(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> list[dict]:
    """List Agent sessions bound to a Notebook, newest first.

    Only sessions created from the Notebook (``source='notebook'``) match, so
    regular chat, Task, and Workflow sessions never appear here even if they
    carry a ``notebook_id``. The query lives in this module on purpose: the
    Agent session listing behavior in :mod:`obsidian_ai_hub.agents.store` is
    unchanged.
    """
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook_id) is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        rows = active.execute(
            "SELECT session_id, agent_id, title, updated_at FROM agent_sessions "
            "WHERE notebook_id = ? AND source = 'notebook' "
            "ORDER BY updated_at DESC, session_id DESC",
            (notebook_id,),
        ).fetchall()
    return [_row_to_dict(row, _SESSION_COLUMNS) for row in rows]


def bind_session_to_notebook(
    session_id: str,
    notebook_id: str,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Attach an existing Agent session to a Notebook and return its row.

    The session must exist and must not already belong to another Notebook:
    rebinding is refused rather than silently moving a conversation. The
    session's ``source`` is the Agent store's concern and is not changed here.
    """
    session = _require_text(session_id, "session_id")
    notebook = _require_text(notebook_id, "notebook_id")
    with _connection(conn) as (active, _owned):
        if _get_notebook(active, notebook) is None:
            raise FileNotFoundError(f"notebook not found: {notebook}")
        current = active.execute(
            "SELECT notebook_id, source FROM agent_sessions WHERE session_id = ?",
            (session,),
        ).fetchone()
        if current is None:
            raise FileNotFoundError(f"agent session not found: {session}")
        bound_to, source = current[0], current[1]
        if source != "notebook":
            raise ValueError(
                f"agent session {session} is not a notebook session "
                f"(source={source!r})"
            )
        if bound_to is not None and bound_to != notebook:
            raise ValueError(
                f"agent session {session} is already bound to notebook {bound_to}"
            )
        if bound_to is None:
            active.execute(
                "UPDATE agent_sessions SET notebook_id = ? WHERE session_id = ?",
                (notebook, session),
            )
        row = active.execute(
            "SELECT session_id, agent_id, title, updated_at FROM agent_sessions "
            "WHERE session_id = ?",
            (session,),
        ).fetchone()
    result = _row_to_dict(row, _SESSION_COLUMNS)
    if result is None:
        raise RuntimeError("bound agent session vanished")
    return result


# ---------------------------------------------------------------------------
# Aggregated read for the detail screen
# ---------------------------------------------------------------------------


def list_notebook_member_counts(
    *, conn: sqlite3.Connection | None = None
) -> dict[str, dict[str, int]]:
    """Return active source/note/chat counts keyed by ``notebook_id``.

    One grouped query per membership kind keeps the Notebook list from issuing
    a query per row. Chat counts follow :func:`list_notebook_sessions`: only
    ``source='notebook'`` sessions bound to the Notebook count.
    """
    with _connection(conn) as (active, _owned):
        counts: dict[str, dict[str, int]] = {
            row[0]: {"source_count": 0, "note_count": 0, "chat_count": 0}
            for row in active.execute("SELECT notebook_id FROM notebooks")
        }
        for table, field in (
            ("notebook_sources", "source_count"),
            ("notebook_notes", "note_count"),
        ):
            rows = active.execute(
                f"SELECT notebook_id, COUNT(*) FROM {table} "
                "WHERE removed_at IS NULL GROUP BY notebook_id"
            ).fetchall()
            for notebook_id, count in rows:
                if notebook_id in counts:
                    counts[notebook_id][field] = int(count)
        rows = active.execute(
            "SELECT notebook_id, COUNT(*) FROM agent_sessions "
            "WHERE source = 'notebook' AND notebook_id IS NOT NULL "
            "GROUP BY notebook_id"
        ).fetchall()
        for notebook_id, count in rows:
            if notebook_id in counts:
                counts[notebook_id]["chat_count"] = int(count)
    return counts


def get_notebook_detail(
    notebook_id: str, *, conn: sqlite3.Connection | None = None
) -> dict:
    """Return a Notebook with its active sources and Vault note links.

    Shape::

        {
          "notebook": {...},
          "brief": "...",
          "sources": [
            {"notebook_source_id": ..., "source_id": ..., "display_order": ...,
             "context_policy": ..., "added_at": ..., "removed_at": None,
             "source": {...}, "representations": [{...}, ...]},
            ...
          ],
          "notes": [{"notebook_note_id": ..., ...}, ...],
          "pinned_passages": [
            {"passage_id": ..., "source_id": ..., "source_title": ...,
             "position_label": ..., "text": "<preview>", "added_at": ...},
            ...
          ],
        }

    ``text`` is a display preview capped at
    :data:`PINNED_PASSAGE_PREVIEW_CHARS`; the per-turn injection reads the full
    body through :func:`list_pinned_passages`.
    """
    with _connection(conn) as (active, _owned):
        notebook = _get_notebook(active, notebook_id)
        if notebook is None:
            raise FileNotFoundError(f"notebook not found: {notebook_id}")
        brief = _get_notebook_brief(active, notebook_id)
        pinned = [
            {
                "passage_id": row["passage_id"],
                "source_id": row["source_id"],
                "source_title": row["source_title"],
                "position_label": row["position_label"],
                "text": _preview_text(row["text"]),
                "added_at": row["added_at"],
            }
            for row in _list_pinned_passages(active, notebook_id)
        ]
        return {
            "notebook": notebook,
            "brief": brief,
            "sources": _list_notebook_source_rows(active, notebook_id),
            "notes": _list_notebook_note_rows(active, notebook_id),
            "pinned_passages": pinned,
        }
