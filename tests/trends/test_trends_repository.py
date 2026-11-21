from typing import Any

import psycopg
import pytest

from obsidian_ai_hub.trends import repository as trend_repository


class FakeCursor:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        error: Exception | None = None,
        errors: list[Exception | None] | None = None,
    ) -> None:
        self.rows = rows
        self.error = error
        self.errors = list(errors) if errors is not None else None
        self.executed: str | None = None
        self.params: tuple[Any, ...] = ()

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.executed = sql
        self.params = params
        if self.errors is not None and self.errors:
            error = self.errors.pop(0)
            if error is not None:
                raise error
            return
        if self.error is not None:
            raise self.error

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class FakeConnection:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        error: Exception | None = None,
        errors: list[Exception | None] | None = None,
    ) -> None:
        self.cursor_obj = FakeCursor(rows, error, errors)

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return self.cursor_obj


def make_repository(conn: FakeConnection) -> trend_repository.TrendRepository:
    return trend_repository.TrendRepository(
        dsn="postgresql://reader@localhost/ai_news_brief",
        connect=lambda dsn: conn,
    )


def test_opensource_query_selects_only_trending_repositories() -> None:
    rows = [{"id": "r1", "title": "owner/repo: desc"}]
    conn = FakeConnection(rows)

    result = make_repository(conn).fetch_opensource_articles()

    assert result == rows
    assert conn.cursor_obj.executed is not None
    assert "category = 'opensource'" in conn.cursor_obj.executed
    assert "tag_daily_stats" not in conn.cursor_obj.executed


def test_related_articles_exclude_opensource() -> None:
    conn = FakeConnection([])

    make_repository(conn).fetch_articles()

    assert conn.cursor_obj.executed is not None
    assert "category IS DISTINCT FROM 'opensource'" in conn.cursor_obj.executed
    assert "tag_daily_stats" not in conn.cursor_obj.executed


def test_tag_counts_use_recent_and_baseline_offsets() -> None:
    conn = FakeConnection([])

    make_repository(conn).fetch_tag_counts(recent_days=7, baseline_days=14)

    assert conn.cursor_obj.executed is not None
    assert "tag_daily_stats" in conn.cursor_obj.executed
    assert "tag_aliases" in conn.cursor_obj.executed
    # 7 days including today -> offset 6; baseline ends before that, starts 20 days back.
    # Stability window is 28 days -> offset 27.
    assert conn.cursor_obj.params == (6, 20, 6, 6, 27)


def test_tag_counts_handle_zero_baseline_window() -> None:
    conn = FakeConnection([])

    make_repository(conn).fetch_tag_counts(recent_days=3, baseline_days=0)

    assert conn.cursor_obj.params == (2, 2, 2, 2, 27)


def test_tag_counts_fall_back_when_concept_tables_are_missing() -> None:
    conn = FakeConnection(
        [{"tag": "llm", "recent_count": 3, "baseline_count": 1}],
        errors=[psycopg.errors.UndefinedTable("tag_aliases")],
    )

    result = make_repository(conn).fetch_tag_counts(recent_days=7, baseline_days=14)

    assert result[0]["tag"] == "llm"
    assert conn.cursor_obj.executed is not None
    assert "tag_aliases" not in conn.cursor_obj.executed


def test_tag_aliases_query_reads_enabled_mappings() -> None:
    conn = FakeConnection([{"surface_key": "data centre", "concept_key": "data center"}])

    result = make_repository(conn).fetch_tag_aliases()

    assert result == [{"surface_key": "data centre", "concept_key": "data center"}]
    assert conn.cursor_obj.executed is not None
    assert "tag_aliases" in conn.cursor_obj.executed
    assert "enabled" in conn.cursor_obj.executed


def test_tag_aliases_returns_empty_when_table_is_missing() -> None:
    conn = FakeConnection(
        [],
        errors=[psycopg.errors.UndefinedTable("tag_aliases")],
    )

    assert make_repository(conn).fetch_tag_aliases() == []


def test_repository_requires_dsn() -> None:
    repo = trend_repository.TrendRepository(
        dsn="  ",
        connect=lambda dsn: FakeConnection([]),
    )

    with pytest.raises(trend_repository.TrendDataSourceError):
        repo.fetch_opensource_articles()


def test_repository_wraps_database_errors() -> None:
    conn = FakeConnection([], error=psycopg.errors.InsufficientPrivilege("denied"))
    repo = make_repository(conn)

    with pytest.raises(trend_repository.TrendDataSourceError):
        repo.fetch_tag_counts(7, 14)


def test_repository_does_not_hide_unexpected_errors() -> None:
    def broken_connect(dsn: str) -> FakeConnection:
        raise RuntimeError("unexpected programmer error")

    repo = trend_repository.TrendRepository(dsn="dsn", connect=broken_connect)

    with pytest.raises(RuntimeError, match="unexpected programmer error"):
        repo.fetch_articles()
