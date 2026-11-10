"""Thin read-only repository for the external AI news PostgreSQL database.

The application never writes to this database. The DSN must belong to a role
whose default transaction mode is read-only (see
``scripts/create_ai_news_reader.sql``). Only ``articles`` and ``rss_sources``
are read.
"""

from collections.abc import Callable
from typing import Any, Protocol

try:  # pragma: no cover - exercised only when psycopg is unavailable
    import psycopg
except ImportError:  # pragma: no cover
    psycopg = None


_ARTICLE_SQL = """
SELECT
    a.id,
    a.rss_source_id,
    a.title,
    a.title_en,
    a.title_ja,
    a.summary,
    a.summary_en,
    a.summary_ja,
    a.long_summary,
    a.long_summary_en,
    a.long_summary_ja,
    a.category,
    a.tags,
    a.importance_score,
    a.url,
    a.published_at,
    a.created_at,
    s.name AS source_name,
    s.category AS source_category,
    s.importance_score AS source_importance_score
FROM articles AS a
LEFT JOIN rss_sources AS s ON s.id = a.rss_source_id
ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
"""


_DB_ERRORS: tuple[type[BaseException], ...] = ()
if psycopg is not None:
    _DB_ERRORS = (psycopg.Error,)


class NewsDataSourceError(RuntimeError):
    """The NEWS data source is not configured or cannot be read."""


class ArticleReader(Protocol):
    def fetch_articles(self) -> list[dict[str, Any]]:
        """Return raw article rows including the joined source name."""
        ...


def _default_connect(dsn: str) -> Any:
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(
        dsn,
        connect_timeout=5,
        options=("-c default_transaction_read_only=on -c statement_timeout=10000"),
        row_factory=dict_row,
    )


class NewsRepository:
    """Fetch article rows from the external database with a read-only session."""

    def __init__(
        self,
        dsn: str | None = None,
        connect: Callable[[str], Any] | None = None,
    ) -> None:
        self._dsn = dsn
        self._connect = connect or _default_connect

    @property
    def dsn(self) -> str:
        if self._dsn is not None:
            return self._dsn.strip()
        from obsidian_ai_hub.utils import config as app_config

        return (app_config.POSTGRES_DB_URL or "").strip()

    def fetch_articles(self) -> list[dict[str, Any]]:
        dsn = self.dsn
        if not dsn:
            raise NewsDataSourceError("POSTGRES_DB_URL is not configured")

        try:
            with self._connect(dsn) as conn:
                with conn.cursor() as cur:
                    cur.execute(_ARTICLE_SQL)
                    rows = cur.fetchall()
        except _DB_ERRORS as exc:
            raise NewsDataSourceError(
                "NEWS data source connection or read failed"
            ) from exc

        return [dict(row) for row in rows]
