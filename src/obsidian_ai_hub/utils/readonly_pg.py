"""Read-only PostgreSQL access shared by the external NEWS/trends readers.

The application never writes to the news database. Callers pass the DSN of a
role whose default transaction mode is read-only (see
``scripts/create_ai_news_reader.sql``); this helper additionally forces a
read-only session with bounded connect/statement timeouts.
"""

from typing import Any

try:  # pragma: no cover - exercised only when psycopg is unavailable
    import psycopg
except ImportError:  # pragma: no cover
    psycopg = None


DB_ERRORS: tuple[type[BaseException], ...] = ()
if psycopg is not None:
    DB_ERRORS = (psycopg.Error,)


def open_readonly(dsn: str) -> Any:
    """Open a dict-row connection that cannot write."""
    if psycopg is None:  # pragma: no cover
        raise RuntimeError("psycopg is required to read the external database")
    from psycopg.rows import dict_row

    return psycopg.connect(
        dsn,
        connect_timeout=5,
        options=("-c default_transaction_read_only=on -c statement_timeout=10000"),
        row_factory=dict_row,
    )
