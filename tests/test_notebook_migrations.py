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
    assert version == 99
    assert {
        "notebooks",
        "sources",
        "source_representations",
        "notebook_sources",
        "notebook_notes",
    } <= tables
    # Phase 5 owns passages and their FTS5 index.
    assert "source_passages" not in tables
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

        assert version == 99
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

