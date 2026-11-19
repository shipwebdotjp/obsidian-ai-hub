from typing import Any

import psycopg
import pytest

from obsidian_ai_hub.news import repository as news_repository


class FakeCursor:
    def __init__(
        self, rows: list[dict[str, Any]], error: Exception | None = None
    ) -> None:
        self.rows = rows
        self.error = error
        self.executed: str | None = None

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.executed = sql
        if self.error is not None:
            raise self.error

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class FakeConnection:
    def __init__(
        self, rows: list[dict[str, Any]], error: Exception | None = None
    ) -> None:
        self.cursor_obj = FakeCursor(rows, error)

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return self.cursor_obj


def test_repository_reads_only_articles_and_sources() -> None:
    rows = [{"id": "a1", "source_name": "Feed"}]
    conn = FakeConnection(rows)

    repo = news_repository.NewsRepository(
        dsn="postgresql://reader@localhost/ai_news_brief",
        connect=lambda dsn: conn,
    )
    result = repo.fetch_articles()

    assert result == rows
    assert conn.cursor_obj.executed is not None
    assert "FROM articles" in conn.cursor_obj.executed
    assert "LEFT JOIN rss_sources" in conn.cursor_obj.executed
    # GitHub Trending rows are not news; they are served by the trends feature.
    assert "category IS DISTINCT FROM 'opensource'" in conn.cursor_obj.executed


def test_repository_requires_dsn() -> None:
    repo = news_repository.NewsRepository(
        dsn="  ",
        connect=lambda dsn: FakeConnection([]),
    )

    with pytest.raises(news_repository.NewsDataSourceError):
        repo.fetch_articles()


def test_repository_wraps_database_errors() -> None:
    conn = FakeConnection([], error=psycopg.errors.InsufficientPrivilege("denied"))
    repo = news_repository.NewsRepository(dsn="dsn", connect=lambda dsn: conn)

    with pytest.raises(news_repository.NewsDataSourceError):
        repo.fetch_articles()


def test_repository_does_not_hide_unexpected_errors() -> None:
    def broken_connect(dsn: str) -> FakeConnection:
        raise RuntimeError("unexpected programmer error")

    repo = news_repository.NewsRepository(dsn="dsn", connect=broken_connect)

    with pytest.raises(RuntimeError, match="unexpected programmer error"):
        repo.fetch_articles()
