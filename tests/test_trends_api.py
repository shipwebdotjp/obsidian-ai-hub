from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient

from obsidian_ai_hub.trends.repository import TrendDataSourceError
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web.routes.trends import get_trend_repository

PUBLISHED_AT = datetime(2026, 11, 19, 4, 0, tzinfo=timezone.utc)


class FakeRepo:
    def __init__(
        self,
        *,
        oss: list[dict[str, Any]] | None = None,
        stats: list[dict[str, Any]] | None = None,
        articles: list[dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.oss = oss or []
        self.stats = stats or []
        self.articles = articles or []
        self.error = error

    def fetch_opensource_articles(self) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return self.oss

    def fetch_tag_counts(
        self, recent_days: int, baseline_days: int
    ) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return self.stats

    def fetch_tag_aliases(self) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return []

    def fetch_articles(self) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return self.articles


def oss_row(row_id: str, **overrides: Any) -> dict[str, Any]:
    row = {
        "id": row_id,
        "title": "owner/repo: Description",
        "summary": None,
        "summary_ja": "⭐ 1,234 | 要約",
        "long_summary": None,
        "long_summary_ja": "長い要約",
        "tags": '["ai-agents"]',
        "importance_score": 100,
        "url": "https://github.com/owner/repo",
        "published_at": PUBLISHED_AT,
        "created_at": PUBLISHED_AT,
    }
    row.update(overrides)
    return row


def article_row(row_id: str) -> dict[str, Any]:
    return {
        "id": row_id,
        "title": "News title",
        "title_en": None,
        "title_ja": None,
        "summary": "Summary",
        "summary_en": None,
        "summary_ja": None,
        "tags": '["ai-agents"]',
        "importance_score": 10,
        "url": "https://example.com/news",
        "published_at": PUBLISHED_AT,
        "created_at": PUBLISHED_AT,
        "source_name": "Feed",
    }


def make_client(repo: FakeRepo, *, token: str, headers: dict[str, str] | None = None):
    app = create_app(token=token)
    app.dependency_overrides[get_trend_repository] = lambda: repo
    return TestClient(app, headers=headers) if headers is not None else TestClient(app)


def test_trends_require_bearer_auth(api_token: str) -> None:
    client = make_client(FakeRepo(), token=api_token)

    assert client.get("/api/v1/trends/opensource").status_code == 401
    assert client.get("/api/v1/trends/keywords").status_code == 401


def test_trending_opensource_returns_normalized_list(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    rows = [oss_row("r1"), oss_row("r2", title="other/repo", tags="not-json")]
    client = make_client(FakeRepo(oss=rows), token=api_token, headers=api_auth_headers)

    res = client.get("/api/v1/trends/opensource")

    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2
    assert body["limit"] == 50
    assert body["fetched_at"] == PUBLISHED_AT.isoformat()
    first = body["items"][0]
    assert first["rank"] == 1
    assert first["full_name"] == "owner/repo"
    assert first["stars"] == 1234
    assert first["summary"] == "要約"
    assert first["is_new"] is True
    assert body["items"][1]["tags"] == []


def test_trending_opensource_validates_limit(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    client = make_client(FakeRepo(), token=api_token, headers=api_auth_headers)

    assert client.get("/api/v1/trends/opensource?limit=0").status_code == 422


def test_trending_keywords_returns_window_and_related_articles(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    repo = FakeRepo(
        stats=[
            {
                "tag": "ai agents",
                "concept_key": "ai agents",
                "display_label": "ai agents",
                "first_seen": date.today() - timedelta(days=2),
                "recent_count": 5,
                "baseline_count": 0,
                "active_days_recent": 3,
                "active_weeks_stability": 1,
            },
            {
                "tag": "noise",
                "concept_key": "noise",
                "display_label": "noise",
                "first_seen": date.today() - timedelta(days=2),
                "recent_count": 1,
                "baseline_count": 0,
                "active_days_recent": 1,
                "active_weeks_stability": 1,
            },
        ],
        articles=[article_row("a1")],
    )
    client = make_client(repo, token=api_token, headers=api_auth_headers)

    res = client.get("/api/v1/trends/keywords?recent_days=5&baseline_days=10")

    assert res.status_code == 200
    body = res.json()
    assert body["window"] == {
        "recent_days": 5,
        "baseline_days": 10,
        "min_recent": 3,
    }
    assert body["total"] == 1
    item = body["items"][0]
    assert item["tag"] == "ai agents"
    assert item["label"] == "NEW"
    assert item["is_new"] is True
    assert item["velocity"] == 20.0
    assert item["article_total"] == 1
    assert item["articles"][0]["source_name"] == "Feed"


def test_trending_keywords_validates_window(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    client = make_client(FakeRepo(), token=api_token, headers=api_auth_headers)

    assert client.get("/api/v1/trends/keywords?recent_days=0").status_code == 422
    assert client.get("/api/v1/trends/keywords?min_recent=0").status_code == 422


def test_trends_return_503_when_data_source_fails(
    api_token: str, api_auth_headers: dict[str, str]
) -> None:
    repo = FakeRepo(error=TrendDataSourceError("down"))
    client = make_client(repo, token=api_token, headers=api_auth_headers)

    assert client.get("/api/v1/trends/opensource").status_code == 503
    assert client.get("/api/v1/trends/keywords").status_code == 503
