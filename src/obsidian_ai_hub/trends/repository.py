"""Thin read-only repository for GitHub Trending and rising-tag data.

Both datasets live in the external news database owned by ai-news-brief-ja.
The repository only reads; the connection is forced into a read-only session.
"""

from collections.abc import Callable
from typing import Any, Protocol

from obsidian_ai_hub.utils import readonly_pg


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

# Mirrors ai-news-brief-ja's list_articles.py --trending-tags window:
# recent = the last %s days including today, baseline = the previous %s days.
TAG_COUNTS_SQL = """
SELECT
    tag,
    COALESCE(SUM(count) FILTER (
        WHERE stat_date >= CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS recent_count,
    COALESCE(SUM(count) FILTER (
        WHERE stat_date >= CURRENT_DATE - make_interval(days => %s)
          AND stat_date <  CURRENT_DATE - make_interval(days => %s)
    ), 0)::int AS baseline_count
FROM tag_daily_stats
GROUP BY tag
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
        self, recent_days: int, baseline_days: int
    ) -> list[dict[str, Any]]:
        """Return per-tag counts for the recent and baseline windows."""
        ...

    def fetch_articles(self) -> list[dict[str, Any]]:
        """Return retained news rows (opensource excluded) with source names."""
        ...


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

    def _fetch(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        dsn = self.dsn
        if not dsn:
            raise TrendDataSourceError("POSTGRES_DB_URL is not configured")

        try:
            with self._connect(dsn) as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
        except readonly_pg.DB_ERRORS as exc:
            raise TrendDataSourceError(
                "trends data source connection or read failed"
            ) from exc

        return [dict(row) for row in rows]

    def fetch_opensource_articles(self) -> list[dict[str, Any]]:
        return self._fetch(OSS_ARTICLES_SQL)

    def fetch_tag_counts(
        self, recent_days: int, baseline_days: int
    ) -> list[dict[str, Any]]:
        recent_offset = max(0, recent_days - 1)
        baseline_offset = recent_offset + max(0, baseline_days)
        return self._fetch(
            TAG_COUNTS_SQL,
            (recent_offset, baseline_offset, recent_offset),
        )

    def fetch_articles(self) -> list[dict[str, Any]]:
        return self._fetch(RELATED_ARTICLES_SQL)
