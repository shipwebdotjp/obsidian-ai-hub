"""Phase 5c test scaffolding for the Notebook pinned-context schema.

The Phase 5 migration (v100) is owned by the fetch/passage work and is not
part of this change. Until it lands, the pinned-context tests need the
documented v100 shape:

- ``notebooks.brief TEXT`` (``''`` = disabled),
- ``source_passages(passage_id, representation_id, source_id, ordinal,
  position_label, text)``,
- ``notebook_pinned_passages(notebook_id, passage_id, added_at,
  UNIQUE(notebook_id, passage_id))`` with cascade deletes.

Everything here is additive and idempotent, so applying it on an already
migrated database is a no-op. Delete this helper once v100 is in the chain and
the fixtures run the real migration.
"""

from __future__ import annotations

import sqlite3


def _has_column(
    conn: sqlite3.Connection, table: str, column: str
) -> bool:
    return any(
        row[1] == column for row in conn.execute(f"PRAGMA table_info({table})")
    )


def apply_phase5_schema(conn: sqlite3.Connection) -> None:
    """Add the additive Phase 5 columns/tables when they are missing."""
    if not _has_column(conn, "notebooks", "brief"):
        conn.execute(
            "ALTER TABLE notebooks ADD COLUMN brief TEXT NOT NULL DEFAULT ''"
        )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS source_passages (
            passage_id TEXT PRIMARY KEY,
            representation_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL DEFAULT 0,
            position_label TEXT,
            text TEXT NOT NULL,
            FOREIGN KEY (representation_id)
                REFERENCES source_representations (representation_id),
            FOREIGN KEY (source_id) REFERENCES sources (source_id)
        );

        CREATE INDEX IF NOT EXISTS ix_source_passages_source
            ON source_passages (source_id, ordinal);

        CREATE INDEX IF NOT EXISTS ix_source_passages_representation
            ON source_passages (representation_id, ordinal);

        CREATE TABLE IF NOT EXISTS notebook_pinned_passages (
            notebook_id TEXT NOT NULL,
            passage_id TEXT NOT NULL,
            added_at TEXT NOT NULL,
            UNIQUE (notebook_id, passage_id),
            FOREIGN KEY (notebook_id)
                REFERENCES notebooks (notebook_id) ON DELETE CASCADE,
            FOREIGN KEY (passage_id)
                REFERENCES source_passages (passage_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS ix_notebook_pinned_passages_notebook
            ON notebook_pinned_passages (notebook_id, added_at);
        """
    )
    conn.commit()
