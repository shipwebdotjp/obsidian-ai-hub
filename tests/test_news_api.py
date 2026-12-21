from datetime import datetime, timezone
from typing import Any, Literal

from fastapi.testclient import TestClient

from obsidian_ai_hub.news.repository import NewsDataSourceError
from obsidian_ai_hub.news.source_marks import SourceMarkResult
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web.routes.news import (
    get_news_repository,
    get_news_source_mark_sync,
)


class FakeRepo:
    def __init__(
        self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None
    ) -> None:
        self.rows = rows or []
        self.error = error

    def fetch_articles(self) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return self.rows


def make_row(article_id: str, **overrides: Any) -> dict[str, Any]:
    row = {
        "id": article_id,
        "rss_source_id": 1,
        "source_name": "Source One",
        "title": "Title",
        "title_en": None,
        "title_ja": None,
        "summary": "Summary",
        "summary_en": None,
        "summary_ja": None,
        "long_summary": "Long summary",
        "long_summary_en": None,
        "long_summary_ja": None,
        "category": "ai",
        "tags": '["agent"]',
        "importance_score": 10,
        "url": "https://example.com/article",
        "published_at": datetime(2026, 11, 9, tzinfo=timezone.utc),
        "created_at": datetime(2026, 11, 8, tzinfo=timezone.utc),
    }
    row.update(overrides)
    return row


class FakeSourceMarks:
    def __init__(
        self, status: Literal["ok", "skipped", "failed"] = "ok"
    ) -> None:
        self.status = status
        self.calls: list[tuple[str, str, str | None] | tuple[str, str]] = []

    def mark(
        self, article_id: str, *, note: str | None = None
    ) -> SourceMarkResult:
        self.calls.append(("mark", article_id, note))
        return SourceMarkResult(self.status)

    def unmark(self, article_id: str) -> SourceMarkResult:
        self.calls.append(("unmark", article_id))
        return SourceMarkResult(self.status)


def make_client(
    repo: FakeRepo,
    *,
    token: str,
    headers: dict[str, str] | None = None,
    source_marks: FakeSourceMarks | None = None,
):
    app = create_app(token=token)
    app.dependency_overrides[get_news_repository] = lambda: repo
    app.dependency_overrides[get_news_source_mark_sync] = lambda: (
        source_marks or FakeSourceMarks()
    )
    return TestClient(app, headers=headers) if headers is not None else TestClient(app)


def test_news_requires_bearer_auth(api_token: str) -> None:
    client = make_client(FakeRepo([make_row("a1")]), token=api_token)

    res = client.get("/api/v1/news")

    assert res.status_code == 401


def test_news_returns_normalized_page(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    rows = [
        make_row("a1", title_ja="日本語", tags='["Agent"]', importance_score=None),
        make_row(
            "a2",
            rss_source_id=2,
            source_name="Source Two",
            category="news",
            tags="not-json",
            published_at=datetime(2026, 11, 8, tzinfo=timezone.utc),
        ),
    ]
    client = make_client(FakeRepo(rows), token=api_token, headers=api_auth_headers)

    res = client.get("/api/v1/news")

    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 2
    assert data["limit"] == 20
    assert data["offset"] == 0
    assert data["items"][0]["id"] == "a1"
    assert data["items"][0]["title"] == "日本語"
    assert data["items"][0]["score"] == 0
    assert data["items"][0]["tags"] == ["Agent"]
    assert data["items"][1]["tags"] == []
    assert data["sources"] == [
        {"source_id": 1, "name": "Source One"},
        {"source_id": 2, "name": "Source Two"},
    ]
    assert data["categories"] == ["ai", "news"]
    assert data["tags"] == ["Agent"]


def test_news_forwards_repeated_filters(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    rows = [
        make_row("a1", rss_source_id=1, category="ai", tags='["agent"]'),
        make_row(
            "a2",
            rss_source_id=2,
            source_name="Source Two",
            category="news",
            tags='["other"]',
        ),
    ]
    client = make_client(FakeRepo(rows), token=api_token, headers=api_auth_headers)

    res = client.get(
        "/api/v1/news?source_id=1&source_id=2&category=ai&tag=agent"
        "&min_score=5&q=title&limit=1&offset=0"
    )

    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert [item["id"] for item in data["items"]] == ["a1"]
    assert data["limit"] == 1


def test_news_validates_range_and_source_ids(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    client = make_client(FakeRepo(), token=api_token, headers=api_auth_headers)

    assert (
        client.get("/api/v1/news?from_date=2026-11-11&to_date=2026-11-10").status_code
        == 400
    )
    assert client.get("/api/v1/news?source_id=0").status_code == 400
    assert client.get("/api/v1/news?min_score=101").status_code == 422
    assert client.get("/api/v1/news?limit=0").status_code == 422
    assert client.get("/api/v1/news?limit=201").status_code == 422
    assert client.get("/api/v1/news?offset=-1").status_code == 422


def test_news_returns_503_when_data_source_is_unavailable(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    client = make_client(
        FakeRepo(error=NewsDataSourceError("not configured")),
        token=api_token,
        headers=api_auth_headers,
    )

    res = client.get("/api/v1/news")

    assert res.status_code == 503


def test_news_mark_crud_and_filter(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    sync = FakeSourceMarks()
    client = make_client(
        FakeRepo([make_row("a1"), make_row("a2")]),
        token=api_token,
        headers=api_auth_headers,
        source_marks=sync,
    )

    created = client.put(
        "/api/v1/news/a1/mark",
        json={"status": "candidate", "note": "どう取り上げるか"},
    )
    assert created.status_code == 200
    mark = created.json()
    assert mark["status"] == "candidate"
    assert mark["note"] == "どう取り上げるか"
    assert mark["source_sync"] == "ok"
    assert sync.calls == [("mark", "a1", "どう取り上げるか")]

    listed = client.get("/api/v1/news").json()
    by_id = {item["id"]: item["mark"] for item in listed["items"]}
    assert by_id["a1"]["status"] == "candidate"
    assert by_id["a2"] is None

    selected_only = client.get("/api/v1/news?mark=selected").json()
    assert selected_only["total"] == 0

    updated = client.put(
        "/api/v1/news/a1/mark", json={"status": "selected", "note": ""}
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "selected"
    assert updated.json()["note"] is None
    assert updated.json()["source_sync"] == "ok"

    assert client.get("/api/v1/news?mark=selected").json()["total"] == 1
    assert client.get("/api/v1/news?mark=none").json()["total"] == 1

    deleted = client.delete("/api/v1/news/a1/mark")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "source_sync": "ok"}
    assert sync.calls == [
        ("mark", "a1", "どう取り上げるか"),
        ("mark", "a1", None),
        ("unmark", "a1"),
    ]
    assert client.get("/api/v1/news?mark=any").json()["total"] == 0


def test_news_mark_status_change_does_not_resync_unchanged_note(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    sync = FakeSourceMarks()
    client = make_client(
        FakeRepo([make_row("a1")]),
        token=api_token,
        headers=api_auth_headers,
        source_marks=sync,
    )

    created = client.put(
        "/api/v1/news/a1/mark",
        json={"status": "candidate", "note": "メモ"},
    )
    updated = client.put(
        "/api/v1/news/a1/mark",
        json={"status": "selected", "note": "メモ"},
    )

    assert created.json()["source_sync"] == "ok"
    assert updated.json()["source_sync"] == "skipped"
    assert sync.calls == [("mark", "a1", "メモ")]


def test_news_mark_keeps_local_mark_when_source_sync_fails(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    sync = FakeSourceMarks(status="failed")
    client = make_client(
        FakeRepo([make_row("a1")]),
        token=api_token,
        headers=api_auth_headers,
        source_marks=sync,
    )

    created = client.put(
        "/api/v1/news/a1/mark", json={"status": "candidate", "note": None}
    )

    assert created.status_code == 200
    assert created.json()["source_sync"] == "failed"
    assert sync.calls == [("mark", "a1", None)]
    listed = client.get("/api/v1/news?mark=any").json()
    assert [item["id"] for item in listed["items"]] == ["a1"]


def test_news_unmark_cleans_source_even_without_local_mark(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    sync = FakeSourceMarks()
    client = make_client(
        FakeRepo([make_row("a1")]),
        token=api_token,
        headers=api_auth_headers,
        source_marks=sync,
    )

    deleted = client.delete("/api/v1/news/a1/mark")

    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": False, "source_sync": "ok"}
    assert sync.calls == [("unmark", "a1")]


def test_news_mark_requires_bearer_auth(api_token: str) -> None:
    client = make_client(FakeRepo([make_row("a1")]), token=api_token)

    put = client.put("/api/v1/news/a1/mark", json={"status": "candidate", "note": None})
    delete = client.delete("/api/v1/news/a1/mark")

    assert put.status_code == 401
    assert delete.status_code == 401


def test_news_mark_validates_input(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    client = make_client(
        FakeRepo([make_row("a1")]), token=api_token, headers=api_auth_headers
    )

    assert (
        client.put("/api/v1/news/a1/mark", json={"status": "archived"}).status_code
        == 422
    )
    assert client.get("/api/v1/news?mark=archived").status_code == 422


def test_news_does_not_hide_unexpected_errors(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    app = create_app(token=api_token)
    app.dependency_overrides[get_news_repository] = lambda: FakeRepo(
        error=RuntimeError("boom")
    )
    client = TestClient(
        app,
        headers=api_auth_headers,
        raise_server_exceptions=False,
    )

    res = client.get("/api/v1/news")

    assert res.status_code == 500
