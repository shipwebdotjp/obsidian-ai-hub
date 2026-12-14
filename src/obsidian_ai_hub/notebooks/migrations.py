"""Notebook schema migrations, dispatched from the single database runner.

``database.get_db_connection`` owns the ordered ``user_version`` chain and
calls the functions here, so Notebook SQL stays in this package while the
runner stays single. Migration numbers are reserved when work starts; when two
branches reserve colliding numbers, the coordinator renumbers the later one
(this step moved from 82 to 98 because 82 already belonged to the main chain).

Version 98 is a reserved, no-op step: Phase 0 only proves the delegation seam
and that leaving the schema untouched keeps existing rows (Agent sessions in
particular) intact.

Version 99 adds the Phase 1 Notebook domain: ``notebooks``, ``sources``,
``source_representations``, ``notebook_sources``, and ``notebook_notes``.
Every statement is additive (``CREATE ... IF NOT EXISTS``) and touches no
existing table. ``source_passages`` and its FTS5 index are deliberately not
created here; Phase 5 owns that additive migration, and Phase 1 only stores
``reference`` / ``excerpt`` representations.

The ``source_representations`` columns and checks match the Phase 0 contract in
:mod:`obsidian_ai_hub.notebooks.representations`, which this migration makes
real: ``representation_kind``, ``fetch_status``, ``content_rel_path``, and
``provider_metadata`` (not ``kind`` / ``status`` / ``content_path`` /
``provider_metadata_json``). The store maps the shorter argument names onto
these columns so the lifecycle helpers keep working against the migrated DB.
"""

from __future__ import annotations

import sqlite3


def run_migration_v98(conn: sqlite3.Connection) -> None:
    """Reserve version 98 for the Notebook chain (no schema changes yet)."""
    conn.execute("PRAGMA user_version = 98;")
    conn.commit()


#: Phase 1 schema. Kept as one transactional script because the tables are
#: mutually dependent through foreign keys; order below is the dependency
#: order. A failure rolls the whole step back instead of leaving a half
#: migrated schema.
SCHEMA_SQL_V99 = """
BEGIN;

CREATE TABLE IF NOT EXISTS notebooks (
    notebook_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'archive')),
    default_vault_id TEXT,
    default_note_dir TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_notebooks_status
    ON notebooks (status, created_at);

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    provider_kind TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    normalized_url TEXT,
    title TEXT,
    language TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (provider_kind, canonical_key)
);

CREATE TABLE IF NOT EXISTS source_representations (
    representation_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    representation_kind TEXT NOT NULL
        CHECK (representation_kind IN ('reference', 'excerpt', 'full_text')),
    fetch_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (fetch_status IN (
            'pending', 'fetching', 'ready', 'failed', 'superseded'
        )),
    content_hash TEXT,
    content_rel_path TEXT,
    provider_metadata TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (source_id) REFERENCES sources (source_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_source_representations_active_fetch
    ON source_representations (source_id)
    WHERE fetch_status IN ('pending', 'fetching');

CREATE INDEX IF NOT EXISTS ix_source_representations_source
    ON source_representations (source_id, created_at);

CREATE TABLE IF NOT EXISTS notebook_sources (
    notebook_source_id TEXT PRIMARY KEY,
    notebook_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    -- 'pinned' is reserved for Phase 5; the store rejects it until then.
    context_policy TEXT NOT NULL DEFAULT 'manual'
        CHECK (context_policy IN ('manual', 'retrievable', 'pinned')),
    added_at TEXT NOT NULL,
    removed_at TEXT,
    FOREIGN KEY (notebook_id) REFERENCES notebooks (notebook_id),
    FOREIGN KEY (source_id) REFERENCES sources (source_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_notebook_sources_active
    ON notebook_sources (notebook_id, source_id)
    WHERE removed_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_notebook_sources_notebook
    ON notebook_sources (notebook_id, display_order);

CREATE INDEX IF NOT EXISTS ix_notebook_sources_source
    ON notebook_sources (source_id);

CREATE TABLE IF NOT EXISTS notebook_notes (
    notebook_note_id TEXT PRIMARY KEY,
    notebook_id TEXT NOT NULL,
    vault_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    display_name TEXT,
    display_order INTEGER NOT NULL DEFAULT 0,
    -- Phase 1 stores only 'manual'; the other values arrive with note search.
    context_policy TEXT NOT NULL DEFAULT 'manual'
        CHECK (context_policy IN ('manual', 'retrievable', 'pinned')),
    added_at TEXT NOT NULL,
    removed_at TEXT,
    FOREIGN KEY (notebook_id) REFERENCES notebooks (notebook_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_notebook_notes_active
    ON notebook_notes (notebook_id, vault_id, relative_path)
    WHERE removed_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_notebook_notes_notebook
    ON notebook_notes (notebook_id, display_order);

PRAGMA user_version = 99;
COMMIT;
"""


def run_migration_v99(conn: sqlite3.Connection) -> None:
    """Add the Phase 1 Notebook tables (additive only)."""
    try:
        conn.executescript(SCHEMA_SQL_V99)
    except Exception:
        # The script's BEGIN stays open when a statement fails; roll back so
        # the caller never inherits a half-applied schema.
        conn.rollback()
        raise
