"""Notebook schema migrations, dispatched from the single database runner.

``database.get_db_connection`` owns the ordered ``user_version`` chain and
calls the functions here, so Notebook SQL stays in this package while the
runner stays single. Migration numbers are reserved when work starts; when two
branches reserve colliding numbers, the coordinator renumbers the later one
(this step moved from 82 to 98 because 82 already belonged to the main chain).

Version 98 is a reserved, no-op step: Phase 0 only proves the delegation seam
and that leaving the schema untouched keeps existing rows (Agent sessions in
particular) intact. The ``notebooks``/``sources``/... tables arrive in Phase 1
as a later additive migration.
"""

from __future__ import annotations

import sqlite3


def run_migration_v98(conn: sqlite3.Connection) -> None:
    """Reserve version 98 for the Notebook chain (no schema changes yet)."""
    conn.execute("PRAGMA user_version = 98;")
    conn.commit()
