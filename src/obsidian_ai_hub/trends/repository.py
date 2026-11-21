"""Thin read-only repository for GitHub Trending and rising-tag data.

Both datasets live in the external news database owned by ai-news-brief-ja.
The repository only reads; the connection is forced into a read-only session.
"""

import logging
from collections.abc import Callable
from typing import Any, Protocol

from obsidian_ai_hub.utils import readonly_pg


logger = logging.getLogger(__name__)


OSS_ARTICLES_SQL = """
SELECT
    a.id,
    a.title,
    a.summary,
    a.summary_ja,
    a.long_summary,
    a.long_summary_ja,
    a.tags,
    a.importance_score,
    a.url,
    a.published_at,
    a.created_at
FROM articles AS a
WHERE a.category = 'opensource'
ORDER BY a.importance_score DESC NULLS LAST, a.id ASC
"""

# Concept-aware tag counts.  tag_daily_stats is keyed by normalized surface
# keys; tag_aliases maps them to concepts and tag_concepts carries the display
# spelling.  This mirrors ai-news-brief-ja's tag_stats.py.
TAG_COUNTS_CONCEPT_SQL = """
SELECT
    COALESCE(a.concept_key, s.tag) AS concept_key,
    COALESCE(c.display_label, a.concept_key, s.tag) AS display_label,
    COALESCE(c.display_label, a.concept_key, s.tag) AS tag,
    MIN(s.stat_date) AS first_seen,
    COALESCE(SUM(s.count) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS recent_count,
    COALESCE(SUM(s.count) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
          AND s.stat_date <  CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS baseline_count,
    COUNT(DISTINCT s.stat_date) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    )::int AS active_days_recent,
    COUNT(DISTINCT date_trunc('week', s.stat_date)) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    )::int AS active_weeks_stability
FROM tag_daily_stats AS s
LEFT JOIN tag_aliases AS a
  ON a.surface_key = s.tag AND a.enabled
LEFT JOIN tag_concepts AS c
  ON c.concept_key = COALESCE(a.concept_key, s.tag)
 AND c.merged_into IS NULL
GROUP BY 1, 2, 3
"""

# Fallback for a database where the concept tables or reader grants have not
# been rolled out yet.  The columns intentionally match the concept query so
# the service layer can use one classifier.
TAG_COUNTS_LEGACY_SQL = """
SELECT
    s.tag AS concept_key,
    s.tag AS display_label,
    s.tag AS tag,
    MIN(s.stat_date) AS first_seen,
    COALESCE(SUM(s.count) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS recent_count,
    COALESCE(SUM(s.count) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
          AND s.stat_date <  CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS baseline_count,
    COUNT(DISTINCT s.stat_date) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    )::int AS active_days_recent,
    COUNT(DISTINCT date_trunc('week', s.stat_date)) FILTER (
        WHERE s.stat_date >= CURRENT_DATE - make_interval(days => %s)
    )::int AS active_weeks_stability
FROM tag_daily_stats AS s
GROUP BY s.tag
"""

TAG_ALIASES_SQL = """
SELECT surface_key, concept_key
FROM tag_aliases
WHERE enabled
"""

RELATED_ARTICLES_SQL = """
SELECT
    a.id,
    a.title,
    a.title_en,
    a.title_ja,
    a.summary,
    a.summary_en,
    a.summary_ja,
    a.tags,
    a.importance_score,
    a.url,
    a.published_at,
    a.created_at,
    s.name AS source_name
FROM articles AS a
LEFT JOIN rss_sources AS s ON s.id = a.rss_source_id
WHERE a.category IS DISTINCT FROM 'opensource'
ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
"""


class TrendDataSourceError(RuntimeError):
    """The trends data source is not configured or cannot be read."""


class TrendReader(Protocol):
    def fetch_opensource_articles(self) -> list[dict[str, Any]]:
        """Return the current GitHub Trending rows, best rank first."""
        ...

    def fetch_tag_counts(
        self,
        recent_days: int,
        baseline_days: int,
        stability_days: int = 28,
    ) -> list[dict[str, Any]]:
        """Return per-concept counts for the recent and baseline windows."""
        ...

    def fetch_tag_aliases(self) -> list[dict[str, Any]]:
        """Return surface_key -> concept_key mappings."""
        ...

    def fetch_articles(self) -> list[dict[str, Any]]:
        """Return retained news rows (opensource excluded) with source names."""
        ...


def _is_missing_schema_error(exc: BaseException) -> bool:
    """True when the concept tables/columns/grants are not deployed yet."""
    psycopg = getattr(readonly_pg, "psycopg", None)
    if psycopg is None:
        return False
    return isinstance(
        exc,
        (
            psycopg.errors.UndefinedTable,
            psycopg.errors.UndefinedColumn,
            psycopg.errors.InsufficientPrivilege,
        ),
    )


class TrendRepository:
    """Fetch trend rows from the external database with a read-only session."""

    def __init__(
        self,
        dsn: str | None = None,
        connect: Callable[[str], Any] | None = None,
    ) -> None:
        self._dsn = dsn
        self._connect = connect or readonly_pg.open_readonly

    @property
    def dsn(self) -> str:
        if self._dsn is not None:
            return self._dsn.strip()
        from obsidian_ai_hub.utils import config as app_config

        return (app_config.POSTGRES_DB_URL or "").strip()

    def _fetch(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        *,
        wrap_errors: bool = True,
    ) -> list[dict[str, Any]]:
        dsn = self.dsn
        if not dsn:
            raise TrendDataSourceError("POSTGRES_DB_URL is not configured")

        try:
            with self._connect(dsn) as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
        except readonly_pg.DB_ERRORS as exc:
            if not wrap_errors:
                raise
            raise TrendDataSourceError(
                "trends data source connection or read failed"
            ) from exc

        return [dict(row) for row in rows]

    def fetch_opensource_articles(self) -> list[dict[str, Any]]:
        return self._fetch(OSS_ARTICLES_SQL)

    def fetch_tag_counts(
        self,
        recent_days: int,
        baseline_days: int,
        stability_days: int = 28,
    ) -> list[dict[str, Any]]:
        recent_offset = max(0, recent_days - 1)
        baseline_offset = recent_offset + max(0, baseline_days)
        stability_offset = max(0, stability_days - 1)
        params = (
            recent_offset,
            baseline_offset,
            recent_offset,
            recent_offset,
            stability_offset,
        )
        try:
            return self._fetch(
                TAG_COUNTS_CONCEPT_SQL,
                params,
                wrap_errors=False,
            )
        except readonly_pg.DB_ERRORS as exc:
            if not _is_missing_schema_error(exc):
                raise TrendDataSourceError(
                    "trends data source connection or read failed"
                ) from exc
            logger.info(
                "tag concept tables are unavailable; using legacy tag counts"
            )
            return self._fetch(TAG_COUNTS_LEGACY_SQL, params)

    def fetch_tag_aliases(self) -> list[dict[str, Any]]:
        try:
            return self._fetch(TAG_ALIASES_SQL, wrap_errors=False)
        except readonly_pg.DB_ERRORS as exc:
            if not _is_missing_schema_error(exc):
                raise TrendDataSourceError(
                    "trends data source connection or read failed"
                ) from exc
            logger.info("tag_aliases is unavailable; article matching uses raw keys")
            return []

    def fetch_articles(self) -> list[dict[str, Any]]:
        return self._fetch(RELATED_ARTICLES_SQL)
