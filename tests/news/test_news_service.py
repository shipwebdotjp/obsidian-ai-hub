from datetime import date, datetime, timezone
from typing import Any

import pytest

from obsidian_ai_hub.news import service


class FakeReader:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.calls = 0

    def fetch_articles(self) -> list[dict[str, Any]]:
        self.calls += 1
        return self.rows


def make_row(
    article_id: str,
    *,
    source_id: int | None = 1,
    source_name: str | None = "Source One",
    category: str | None = "ai",
    tags: Any = '["agent"]',
    score: int | None = 10,
    title: str = "Title",
    summary: str | None = "Summary",
    long_summary: str | None = "Long summary",
    published_at: datetime | None = datetime(2026, 11, 9, tzinfo=timezone.utc),
    created_at: datetime | None = datetime(2026, 11, 8, tzinfo=timezone.utc),
    url: str | None = "https://example.com/article",
) -> dict[str, Any]:
    return {
        "id": article_id,
        "rss_source_id": source_id,
        "source_name": source_name,
        "title": title,
        "title_en": None,
        "title_ja": None,
        "summary": summary,
        "summary_en": None,
        "summary_ja": None,
        "long_summary": long_summary,
        "long_summary_en": None,
        "long_summary_ja": None,
        "category": category,
        "tags": tags,
        "importance_score": score,
        "url": url,
        "published_at": published_at,
        "created_at": created_at,
    }


def test_display_fallbacks_prefer_japanese_then_english() -> None:
    row = make_row("a1", title="base", summary="base summary", long_summary="base long")
    row.update(
        {
            "title_ja": "日本語タイトル",
            "title_en": "English title",
            "summary_ja": "日本語要約",
            "summary_en": "English summary",
            "long_summary_ja": "日本語長要約",
            "long_summary_en": "English long summary",
        }
    )

    result = service.list_news(FakeReader([row]))
    article = result["items"][0]
    assert article["title"] == "日本語タイトル"
    assert article["summary"] == "日本語要約"
    assert article["long_summary"] == "日本語長要約"

    row_no_ja = make_row(
        "a2", title="base", summary="base summary", long_summary="base long"
    )
    row_no_ja.update(
        {
            "title_en": "English title",
            "summary_en": "English summary",
            "long_summary_en": "English long summary",
        }
    )
    article = service.list_news(FakeReader([row_no_ja]))["items"][0]
    assert article["title"] == "English title"
    assert article["summary"] == "English summary"
    assert article["long_summary"] == "English long summary"

    row_base = make_row(
        "a3", title="base", summary="base summary", long_summary="base long"
    )
    article = service.list_news(FakeReader([row_base]))["items"][0]
    assert article["title"] == "base"
    assert article["summary"] == "base summary"
    assert article["long_summary"] == "base long"


def test_tags_are_parsed_safely() -> None:
    rows = [
        make_row("valid", tags='["Agent", "LLM"]'),
        make_row("invalid", tags="not-json"),
        make_row("scalar", tags='"agent"'),
        make_row("object", tags='{"agent": true}'),
        make_row("list", tags=["Agent", 1, "", "Agent", "LLM"]),
        make_row("empty", tags=""),
    ]

    tags = service.list_news(FakeReader(rows))["tags"]

    assert tags == ["Agent", "LLM"]
    by_id = {
        item["id"]: item["tags"]
        for item in service.list_news(FakeReader(rows))["items"]
    }
    assert by_id["valid"] == ["Agent", "LLM"]
    assert by_id["invalid"] == []
    assert by_id["scalar"] == []
    assert by_id["object"] == []
    assert by_id["list"] == ["Agent", "LLM"]
    assert by_id["empty"] == []


def test_or_inside_groups_and_between_groups() -> None:
    rows = [
        make_row("a1", source_id=1, category="ai", tags='["agent","llm"]', score=50),
        make_row("a2", source_id=2, category="ai", tags='["agent"]', score=10),
        make_row("a3", source_id=1, category="news", tags='["llm"]', score=80),
        make_row("a4", source_id=2, category="news", tags="[]", score=90),
    ]

    source_or = service.list_news(FakeReader(rows), source_ids=[2, 9])
    assert {item["id"] for item in source_or["items"]} == {"a2", "a4"}

    tag_or = service.list_news(FakeReader(rows), tags=["agent", "llm"])
    assert {item["id"] for item in tag_or["items"]} == {"a1", "a2", "a3"}

    combined = service.list_news(
        FakeReader(rows),
        source_ids=[1, 2],
        categories=["news"],
        tags=["llm"],
    )
    assert [item["id"] for item in combined["items"]] == ["a3"]

    category_and_tag_miss = service.list_news(
        FakeReader(rows), categories=["news"], tags=["agent"]
    )
    assert category_and_tag_miss["items"] == []
    assert category_and_tag_miss["total"] == 0


def test_jst_date_boundaries_are_inclusive_for_dates() -> None:
    rows = [
        make_row(
            "before",
            published_at=datetime(2026, 11, 9, 14, 59, 59, tzinfo=timezone.utc),
        ),
        make_row(
            "start", published_at=datetime(2026, 11, 9, 15, 0, 0, tzinfo=timezone.utc)
        ),
        make_row(
            "end", published_at=datetime(2026, 11, 10, 14, 59, 59, tzinfo=timezone.utc)
        ),
        make_row(
            "after", published_at=datetime(2026, 11, 10, 15, 0, 0, tzinfo=timezone.utc)
        ),
    ]

    result = service.list_news(
        FakeReader(rows), from_date=date(2026, 11, 10), to_date=date(2026, 11, 10)
    )

    assert [item["id"] for item in result["items"]] == ["end", "start"]


def test_search_is_case_insensitive_literal_substring() -> None:
    rows = [
        make_row("tag", title="Other", tags='["Agent"]', source_name="Feed"),
        make_row("source", title="Other", tags="[]", source_name="OpenAI Blog"),
        make_row("summary", title="Other", summary="C++ tooling", tags="[]"),
        make_row("literal", title="Literal .* marker", tags="[]"),
    ]

    assert [
        i["id"] for i in service.list_news(FakeReader(rows), query="AGENT")["items"]
    ] == ["tag"]
    assert [
        i["id"] for i in service.list_news(FakeReader(rows), query="openai")["items"]
    ] == ["source"]
    assert [
        i["id"] for i in service.list_news(FakeReader(rows), query="c++")["items"]
    ] == ["summary"]
    assert [
        i["id"] for i in service.list_news(FakeReader(rows), query=".*")["items"]
    ] == ["literal"]
    # A regex metacharacter query must not behave as a regular expression.
    assert service.list_news(FakeReader(rows), query="^Literal")["total"] == 0


def test_order_uses_published_then_created_and_id_desc() -> None:
    rows = [
        make_row("b", published_at=datetime(2026, 11, 10, tzinfo=timezone.utc)),
        make_row("a", published_at=datetime(2026, 11, 10, tzinfo=timezone.utc)),
        make_row(
            "created",
            published_at=None,
            created_at=datetime(2026, 11, 9, tzinfo=timezone.utc),
        ),
        make_row("old", published_at=datetime(2026, 11, 1, tzinfo=timezone.utc)),
    ]

    result = service.list_news(FakeReader(rows))

    assert [item["id"] for item in result["items"]] == ["b", "a", "created", "old"]


def test_null_score_is_zero_and_min_score_filters() -> None:
    rows = [make_row("null", score=None), make_row("ten", score=10)]

    result = service.list_news(FakeReader(rows))
    assert {item["id"]: item["score"] for item in result["items"]} == {
        "null": 0,
        "ten": 10,
    }

    filtered = service.list_news(FakeReader(rows), min_score=1)
    assert [item["id"] for item in filtered["items"]] == ["ten"]


def test_pagination_reports_total_before_slicing() -> None:
    rows = [
        make_row(
            f"a{index}",
            published_at=datetime(2026, 11, 10, index, tzinfo=timezone.utc),
        )
        for index in range(5)
    ]

    result = service.list_news(FakeReader(rows), limit=2, offset=2)

    assert result["total"] == 5
    assert result["limit"] == 2
    assert result["offset"] == 2
    assert [item["id"] for item in result["items"]] == ["a2", "a1"]


def test_filter_choices_come_from_all_retained_articles() -> None:
    rows = [
        make_row("a1", source_id=1, source_name="One", category="ai", tags='["agent"]'),
        make_row("a2", source_id=2, source_name="Two", category="news", tags='["llm"]'),
    ]

    result = service.list_news(FakeReader(rows), source_ids=[1])

    assert [item["id"] for item in result["items"]] == ["a1"]
    assert result["sources"] == [
        {"source_id": 1, "name": "One"},
        {"source_id": 2, "name": "Two"},
    ]
    assert result["categories"] == ["ai", "news"]
    assert result["tags"] == ["agent", "llm"]


def _mark(status: str, note: str | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "note": note,
        "marked_at": "2026-11-10T00:00:00+00:00",
        "updated_at": "2026-11-10T00:00:00+00:00",
    }


def test_marks_are_attached_to_each_article() -> None:
    rows = [make_row("a1"), make_row("a2")]

    result = service.list_news(
        FakeReader(rows), marks={"a1": _mark("selected", "メモ")}
    )

    by_id = {item["id"]: item["mark"] for item in result["items"]}
    assert by_id["a1"]["status"] == "selected"
    assert by_id["a1"]["note"] == "メモ"
    assert by_id["a2"] is None


def test_mark_filter_applies_before_pagination() -> None:
    rows = [
        make_row("a1", published_at=datetime(2026, 11, 10, 3, tzinfo=timezone.utc)),
        make_row("a2", published_at=datetime(2026, 11, 10, 2, tzinfo=timezone.utc)),
        make_row("a3", published_at=datetime(2026, 11, 10, 1, tzinfo=timezone.utc)),
    ]
    marks = {"a1": _mark("candidate"), "a2": _mark("selected")}

    any_marked = service.list_news(FakeReader(rows), marks=marks, mark_status="any")
    assert [item["id"] for item in any_marked["items"]] == ["a1", "a2"]
    assert any_marked["total"] == 2

    selected = service.list_news(FakeReader(rows), marks=marks, mark_status="selected")
    assert [item["id"] for item in selected["items"]] == ["a2"]

    unmarked = service.list_news(FakeReader(rows), marks=marks, mark_status="none")
    assert [item["id"] for item in unmarked["items"]] == ["a3"]

    page = service.list_news(
        FakeReader(rows), marks=marks, mark_status="any", limit=1, offset=1
    )
    assert [item["id"] for item in page["items"]] == ["a2"]
    assert page["total"] == 2


def test_mark_filter_combines_with_date_filter() -> None:
    rows = [
        make_row("old", published_at=datetime(2026, 11, 1, tzinfo=timezone.utc)),
        make_row("new", published_at=datetime(2026, 11, 10, tzinfo=timezone.utc)),
    ]
    marks = {"old": _mark("candidate"), "new": _mark("candidate")}

    result = service.list_news(
        FakeReader(rows),
        marks=marks,
        mark_status="any",
        from_date=date(2026, 11, 9),
    )

    assert [item["id"] for item in result["items"]] == ["new"]


def test_invalid_mark_filter_is_rejected() -> None:
    with pytest.raises(ValueError):
        service.list_news(FakeReader([]), mark_status="archived")
