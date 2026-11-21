from datetime import date, datetime, timedelta, timezone
from typing import Any

from obsidian_ai_hub.trends import service

NOW = datetime(2026, 11, 19, 4, 0, tzinfo=timezone.utc)
TODAY = date.today()


def oss_row(
    row_id: str = "r1",
    *,
    title: str = "owner/repo: A useful tool",
    score: int = 100,
    tags: Any = '["ai-agents"]',
    summary_ja: str | None = "⭐ 12,345 | 日本語の要約",
    long_summary_ja: str | None = "長い要約",
    created_at: datetime | None = NOW - timedelta(days=2),
    published_at: datetime | None = NOW,
    url: str = "https://github.com/owner/repo",
) -> dict[str, Any]:
    return {
        "id": row_id,
        "title": title,
        "summary": None,
        "summary_ja": summary_ja,
        "long_summary": None,
        "long_summary_ja": long_summary_ja,
        "tags": tags,
        "importance_score": score,
        "url": url,
        "published_at": published_at,
        "created_at": created_at,
    }


def article_row(
    row_id: str,
    *,
    title: str = "News title",
    tags: Any = '["ai-agents"]',
    score: int = 10,
    published_at: datetime | None = NOW,
    source_name: str | None = "Feed",
) -> dict[str, Any]:
    return {
        "id": row_id,
        "title": title,
        "title_en": None,
        "title_ja": None,
        "summary": "Summary",
        "summary_en": None,
        "summary_ja": None,
        "tags": tags,
        "importance_score": score,
        "url": "https://example.com/news",
        "published_at": published_at,
        "created_at": published_at,
        "source_name": source_name,
    }


class FakeReader:
    def __init__(
        self,
        *,
        oss: list[dict[str, Any]] | None = None,
        stats: list[dict[str, Any]] | None = None,
        articles: list[dict[str, Any]] | None = None,
        aliases: list[dict[str, Any]] | None = None,
    ) -> None:
        self.oss = oss or []
        self.stats = stats or []
        self.articles = articles or []
        self.aliases = aliases or []
        self.recent_days: int | None = None
        self.baseline_days: int | None = None

    def fetch_opensource_articles(self) -> list[dict[str, Any]]:
        return self.oss

    def fetch_tag_counts(
        self, recent_days: int, baseline_days: int
    ) -> list[dict[str, Any]]:
        self.recent_days = recent_days
        self.baseline_days = baseline_days
        return self.stats

    def fetch_tag_aliases(self) -> list[dict[str, Any]]:
        return self.aliases

    def fetch_articles(self) -> list[dict[str, Any]]:
        return self.articles


def stat_row(
    tag: str,
    recent_count: int,
    baseline_count: int,
    *,
    concept_key: str | None = None,
    display: str | None = None,
    first_seen: Any = None,
    active_days: int = 5,
    active_weeks: int = 4,
) -> dict[str, Any]:
    return {
        "tag": display or tag,
        "concept_key": concept_key if concept_key is not None else tag,
        "display_label": display or tag,
        "first_seen": first_seen or (TODAY - timedelta(days=60)),
        "recent_count": recent_count,
        "baseline_count": baseline_count,
        "active_days_recent": active_days,
        "active_weeks_stability": active_weeks,
    }


def test_opensource_splits_repo_name_description_and_stars() -> None:
    result = service.list_opensource(
        FakeReader(oss=[oss_row(title="GoogleChrome/modern-web: Keep agents current")])
    )

    item = result["items"][0]
    assert item["full_name"] == "GoogleChrome/modern-web"
    assert item["owner"] == "GoogleChrome"
    assert item["repo"] == "modern-web"
    assert item["description"] == "Keep agents current"
    assert item["stars"] == 12345
    assert item["summary"] == "日本語の要約"
    assert item["rank"] == 1
    assert result["fetched_at"] == NOW.isoformat()


def test_opensource_tolerates_unusual_titles_and_missing_stars() -> None:
    rows = [
        oss_row("r1", title="single-name", summary_ja=None, tags="not-json"),
        oss_row("r2", title="owner/repo", summary_ja="no star prefix"),
    ]

    items = service.list_opensource(FakeReader(oss=rows))["items"]

    assert items[0]["full_name"] == "single-name"
    assert items[0]["owner"] is None
    assert items[0]["description"] is None
    assert items[0]["stars"] is None
    assert items[0]["tags"] == []
    assert items[1]["full_name"] == "owner/repo"
    assert items[1]["stars"] is None


def test_opensource_marks_recent_first_seen_against_last_crawl() -> None:
    rows = [
        oss_row("r1", created_at=NOW),
        oss_row("r2", created_at=NOW - timedelta(hours=12)),
        oss_row("r3", created_at=NOW - timedelta(days=3)),
    ]

    items = service.list_opensource(FakeReader(oss=rows))["items"]

    assert items[0]["is_new"] is True
    assert items[1]["is_new"] is True
    assert items[2]["is_new"] is False


def test_opensource_filters_keep_producer_rank() -> None:
    rows = [
        oss_row("r1", tags='["web"]'),
        oss_row("r2", tags='["agents"]'),
        oss_row("r3", tags='["agents"]'),
    ]
    reader = FakeReader(oss=rows)

    by_tag = service.list_opensource(reader, tags=["agents"])
    assert [item["id"] for item in by_tag["items"]] == ["r2", "r3"]
    assert [item["rank"] for item in by_tag["items"]] == [2, 3]

    by_query = service.list_opensource(reader, query="OWNER/REPO")
    assert by_query["total"] == 3

    by_description = service.list_opensource(reader, query="useful tool")
    assert by_description["total"] == 3


def test_opensource_returns_unique_sorted_tags_and_limit() -> None:
    rows = [
        oss_row("r1", tags='["web", "agents"]'),
        oss_row("r2", tags='["agents", "llm"]'),
    ]

    result = service.list_opensource(FakeReader(oss=rows), limit=1)

    assert result["tags"] == ["agents", "llm", "web"]
    assert result["total"] == 2
    assert len(result["items"]) == 1


def test_keywords_rank_by_label_and_gate_min_recent() -> None:
    stats = [
        stat_row("llm", 10, 4),
        stat_row(
            "agents",
            6,
            0,
            first_seen=TODAY - timedelta(days=3),
            active_days=3,
            active_weeks=1,
        ),
        stat_row("noise", 1, 0),
    ]

    result = service.list_keywords(FakeReader(stats=stats), min_recent=3)

    assert [item["tag"] for item in result["items"]] == ["agents", "llm"]
    assert result["items"][0]["label"] == "NEW"
    assert result["items"][0]["is_new"] is True
    assert result["items"][1]["label"] == "RISING"
    assert result["items"][1]["is_new"] is False
    assert result["items"][1]["velocity"] == 4.26
    assert result["total"] == 2


def test_keywords_apply_query_limit_and_window() -> None:
    stats = [
        stat_row(
            "ai agents",
            8,
            1,
            first_seen=TODAY - timedelta(days=3),
            active_days=3,
            active_weeks=1,
        ),
        stat_row(
            "ai video",
            5,
            1,
            first_seen=TODAY - timedelta(days=3),
            active_days=3,
            active_weeks=1,
        ),
        stat_row(
            "databases",
            4,
            1,
            first_seen=TODAY - timedelta(days=3),
            active_days=3,
            active_weeks=1,
        ),
    ]
    reader = FakeReader(stats=stats)

    result = service.list_keywords(
        reader, query="AI", recent_days=3, baseline_days=9, min_recent=1, limit=1
    )

    assert result["total"] == 2
    assert [item["tag"] for item in result["items"]] == ["ai agents"]
    assert result["window"] == {
        "recent_days": 3,
        "baseline_days": 9,
        "min_recent": 1,
    }
    assert reader.recent_days == 3
    assert reader.baseline_days == 9


def test_keywords_attach_related_articles_using_normalized_tags() -> None:
    stats = [
        stat_row(
            "ai agents",
            5,
            0,
            first_seen=TODAY - timedelta(days=3),
            active_days=3,
            active_weeks=1,
        )
    ]
    articles = [
        article_row("a1", tags='["ai-agents"]', score=5),
        article_row("a2", tags='["AI_Agents"]', score=30),
        article_row("a3", tags='["ai agents"]', score=20),
        article_row("a4", tags='["other"]', score=90),
    ]

    item = service.list_keywords(FakeReader(stats=stats, articles=articles))["items"][0]

    assert item["article_total"] == 3
    assert [article["id"] for article in item["articles"]] == ["a2", "a3", "a1"]
    assert item["articles"][0]["source_name"] == "Feed"
    assert item["articles"][0]["summary"] == "Summary"


def test_keywords_match_related_articles_when_stat_tag_is_not_normalized() -> None:
    stats = [
        {
            "tag": "AI_Agents",
            "first_seen": TODAY - timedelta(days=3),
            "recent_count": 5,
            "baseline_count": 0,
            "active_days_recent": 3,
            "active_weeks_stability": 1,
        }
    ]
    articles = [article_row("a1", tags='["ai-agents"]')]

    item = service.list_keywords(FakeReader(stats=stats, articles=articles))["items"][0]

    assert item["concept_key"] == "ai agents"
    assert item["article_total"] == 1
    assert [article["id"] for article in item["articles"]] == ["a1"]


def test_keywords_use_alias_concept_and_display() -> None:
    stats = [
        stat_row(
            "data center",
            8,
            2,
            concept_key="data center",
            display="データセンター",
        )
    ]
    articles = [
        article_row("a1", tags='["data center"]'),
        article_row("a2", tags='["データセンター"]'),
    ]
    aliases = [{"surface_key": "データセンター", "concept_key": "data center"}]

    item = service.list_keywords(
        FakeReader(stats=stats, articles=articles, aliases=aliases)
    )["items"][0]

    assert item["tag"] == "データセンター"
    assert item["display"] == "データセンター"
    assert item["concept_key"] == "data center"
    assert item["article_total"] == 2
    assert {article["id"] for article in item["articles"]} == {"a1", "a2"}


def test_normalize_tag_matches_producer_rules() -> None:
    assert service.normalize_tag("Machine_Learning") == "machine learning"
    assert service.normalize_tag("machine-learning") == "machine learning"
    assert service.normalize_tag("  machine   learning ") == "machine learning"
    assert service.normalize_tag("machine‐learning") == "machine learning"
    assert service.normalize_tag("ＡＩ") == "ai"
    assert service.normalize_tag("ﾃﾞｰﾀｾﾝﾀｰ") == "データセンター"
    assert service.normalize_tag("#AI") == "ai"
    assert service.normalize_tag("C#") == "c#"
