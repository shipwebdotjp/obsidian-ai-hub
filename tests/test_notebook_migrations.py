"""Notebook migration delegation (docs/notebook/plan.md Phase 0 item 3 / Phase 1).

``database.get_db_connection`` must stay the single ordered migration runner
while Notebook SQL is dispatched into ``notebooks/migrations.py``. These tests
pin the seam, the Phase 1 additive tables, and the guarantee that an existing
DB keeps its Agent sessions.
"""

from __future__ import annotations

import sqlite3

import pytest

from obsidian_ai_hub import database
from obsidian_ai_hub.notebooks import migrations as notebook_migrations


def _write_v97_fixture(path) -> None:
    """Create a version-97 DB with existing Agent sessions.

    Mirrors the ``agent_sessions`` shape produced by migration v97 so the
    runner only executes the delegated v98 step.
    """
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE agent_sessions (
                session_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                pinned_at TEXT,
                title_is_edited INTEGER NOT NULL DEFAULT 0,
                source TEXT CHECK (
                    source IS NULL OR source IN ('chat', 'task', 'workflow', 'notebook')
                ),
                is_ephemeral INTEGER NOT NULL DEFAULT 0,
                notebook_id TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO agent_sessions (
                session_id, agent_id, title, created_at, updated_at, source,
                is_ephemeral, notebook_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ses_existing",
                "agent_main",
                "existing",
                "2026-01-01T00:00:00",
                "2026-01-01T00:00:00",
                "chat",
                0,
                None,
            ),
        )
        conn.execute(
            """
            INSERT INTO agent_sessions (
                session_id, agent_id, title, created_at, updated_at, source,
                is_ephemeral, notebook_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ses_notebook",
                "agent_main",
                "notebook chat",
                "2026-01-02T00:00:00",
                "2026-01-02T00:00:00",
                "notebook",
                0,
                "nb_1",
            ),
        )
        conn.execute("PRAGMA user_version = 97;")
        conn.commit()
    finally:
        conn.close()


def test_migration_delegates_and_preserves_agent_sessions(
    test_memory_db_path, monkeypatch
):
    _write_v97_fixture(test_memory_db_path)

    calls = []
    original = notebook_migrations.run_migration_v98

    def recording(conn):
        calls.append(True)
        original(conn)

    monkeypatch.setattr(notebook_migrations, "run_migration_v98", recording)

    conn = database.get_db_connection()
    try:
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        rows = {
            row["session_id"]: dict(row)
            for row in conn.execute(
                "SELECT session_id, source, title, notebook_id FROM agent_sessions;"
            ).fetchall()
        }
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            ).fetchall()
        }
    finally:
        conn.close()

    assert calls == [True]
    assert version == 106
    assert {
        "notebooks",
        "sources",
        "source_representations",
        "notebook_sources",
        "notebook_notes",
        "source_passages",
        "notebook_passage_fts",
        "notebook_pinned_passages",
        "notebook_fetch_jobs",
    } <= tables
    assert (rows["ses_existing"]["source"], rows["ses_existing"]["title"]) == (
        "chat",
        "existing",
    )
    assert rows["ses_existing"]["notebook_id"] is None
    assert (
        rows["ses_notebook"]["source"],
        rows["ses_notebook"]["notebook_id"],
    ) == ("notebook", "nb_1")


def test_migration_v99_is_idempotent_on_reopen(test_memory_db_path):
    _write_v97_fixture(test_memory_db_path)

    for _ in range(2):
        conn = database.get_db_connection()
        try:
            version = conn.execute("PRAGMA user_version;").fetchone()[0]
            notebook_tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
                "AND name IN ('notebooks', 'sources', 'source_representations', "
                "'notebook_sources', 'notebook_notes');"
            ).fetchone()[0]
        finally:
            conn.close()

        assert version == 106
        assert notebook_tables == 5


def test_migration_v99_failure_rolls_back_the_whole_step(monkeypatch):
    conn = sqlite3.connect(":memory:")
    try:
        monkeypatch.setattr(
            notebook_migrations,
            "SCHEMA_SQL_V99",
            "BEGIN;\n"
            "CREATE TABLE half_applied (id TEXT);\n"
            "CREATE TABLE broken (;\n"
            "COMMIT;",
        )
        with pytest.raises(sqlite3.OperationalError):
            notebook_migrations.run_migration_v99(conn)

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            ).fetchall()
        }
        assert "half_applied" not in tables
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 0
        assert not conn.in_transaction
    finally:
        conn.close()



def test_migration_v100_adds_phase5_schema_and_fts(test_memory_db_path):
    conn = database.get_db_connection()
    try:
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        brief_columns = {
            row["name"]: dict(row)
            for row in conn.execute("PRAGMA table_info(notebooks);").fetchall()
        }
        passage_columns = {
            row["name"]: dict(row)
            for row in conn.execute("PRAGMA table_info(source_passages);").fetchall()
        }
        pinned_columns = {
            row["name"]: dict(row)
            for row in conn.execute(
                "PRAGMA table_info(notebook_pinned_passages);"
            ).fetchall()
        }
        job_columns = {
            row["name"]: dict(row)
            for row in conn.execute(
                "PRAGMA table_info(notebook_fetch_jobs);"
            ).fetchall()
        }
        guard_indexes = {
            row["name"]: dict(row)
            for row in conn.execute(
                "PRAGMA index_list(source_representations);"
            ).fetchall()
        }

        assert version == 106
        assert brief_columns["brief"]["notnull"] == 1
        assert brief_columns["brief"]["dflt_value"] == "''"
        assert {
            "passage_id",
            "representation_id",
            "source_id",
            "ordinal",
            "position_label",
            "text",
            "content_hash",
            "created_at",
        } <= set(passage_columns)
        assert {
            "notebook_id",
            "passage_id",
            "added_at",
        } <= set(pinned_columns)
        assert {
            "job_id",
            "source_id",
            "status",
            "error",
            "created_at",
            "updated_at",
        } <= set(job_columns)
        assert "ux_source_representations_active_fetch" in guard_indexes

        # The brief column defaults to an empty string for existing/writable rows.
        conn.execute(
            "INSERT INTO notebooks (notebook_id, name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?)",
            ("nb_1", "test", "now", "now"),
        )
        brief = conn.execute(
            "SELECT brief FROM notebooks WHERE notebook_id = ?", ("nb_1",)
        ).fetchone()[0]
        assert brief == ""

        conn.execute(
            "INSERT INTO sources (source_id, provider_kind, canonical_key, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("src_1", "vectorsearch", "2026001", "now", "now"),
        )
        conn.execute(
            "INSERT INTO source_representations (representation_id, source_id, "
            "representation_kind, fetch_status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("rep_1", "src_1", "full_text", "ready", "now", "now"),
        )
        conn.execute(
            "INSERT INTO source_passages (passage_id, representation_id, "
            "source_id, ordinal, position_label, text, content_hash, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("psg_1", "rep_1", "src_1", 0, "15", "本文", "hash", "now"),
        )
        conn.execute(
            "INSERT INTO notebook_passage_fts (passage_id, text) VALUES (?, ?)",
            ("psg_1", "本文"),
        )
        conn.execute(
            "INSERT INTO notebook_pinned_passages (notebook_id, passage_id, added_at) "
            "VALUES (?, ?, ?)",
            ("nb_1", "psg_1", "now"),
        )
        conn.commit()

        hits = conn.execute(
            "SELECT passage_id FROM notebook_passage_fts WHERE text MATCH ?",
            ("本文",),
        ).fetchall()
        assert [row[0] for row in hits] == ["psg_1"]

        conn.execute("DELETE FROM source_passages WHERE passage_id = ?", ("psg_1",))
        conn.commit()
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM notebook_pinned_passages"
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()


def test_migration_v100_tolerates_preexisting_brief_column():
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(
            """
            CREATE TABLE notebooks (
                notebook_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                default_vault_id TEXT,
                default_note_dir TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                brief TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE sources (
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
            CREATE TABLE source_representations (
                representation_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                representation_kind TEXT NOT NULL,
                fetch_status TEXT NOT NULL DEFAULT 'pending',
                content_hash TEXT,
                content_rel_path TEXT,
                provider_metadata TEXT NOT NULL DEFAULT '{}',
                fetched_at TEXT,
                error_code TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            PRAGMA user_version = 99;
            """
        )
        notebook_migrations.run_migration_v100(conn)
        notebook_migrations.run_migration_v100(conn)
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 100
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(notebooks);").fetchall()
        }
        assert "brief" in columns
    finally:
        conn.close()
