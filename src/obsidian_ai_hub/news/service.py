"""Normalization and filtering for the NEWS page.

The repository is intentionally thin: it only returns retained article rows.
Filtering, display fallbacks, totals and pagination happen here so the
contract is exercised without a live PostgreSQL server.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from obsidian_ai_hub.news.repository import ArticleReader

JST = ZoneInfo("Asia/Tokyo")
_MIN_DATETIME = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class _NormalizedArticle:
    article: dict[str, Any]
    sort_at: datetime
    search_text: str
    source_id: int | None
    source_name: str | None
    category: str | None
    tags: list[str]
    score: int


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _first_text(*values: Any) -> str | None:
    for value in values:
        text = _clean_text(value)
        if text is not None:
            return text
    return None


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_tags(value: Any) -> list[str]:
    """Return a safe string list from the external ``tags`` column.

    The column is TEXT and normally contains a JSON array string. Lists are
    accepted as-is for defensiveness. Anything else (invalid JSON, a scalar,
    a JSON object) becomes an empty tag list.
    """
    if value is None or value == "":
        return []
    parsed: Any = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    if not isinstance(parsed, list):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        tags.append(tag)
    return tags


def _normalize_article(row: dict[str, Any]) -> _NormalizedArticle:
    source_id_raw = row.get("rss_source_id")
    source_id = (
        _as_int(source_id_raw, default=-1) if source_id_raw is not None else None
    )
    if source_id is not None and source_id < 0:
        source_id = None
    source_name = _clean_text(row.get("source_name"))
    category = _clean_text(row.get("category"))
    tags = parse_tags(row.get("tags"))
    score = _as_int(row.get("importance_score"), default=0)
    published_at = _as_datetime(row.get("published_at"))
    created_at = _as_datetime(row.get("created_at"))

    title = (
        _first_text(row.get("title_ja"), row.get("title_en"), row.get("title")) or ""
    )
    summary = _first_text(
        row.get("summary_ja"), row.get("summary_en"), row.get("summary")
    )
    long_summary = _first_text(
        row.get("long_summary_ja"),
        row.get("long_summary_en"),
        row.get("long_summary"),
    )

    article = {
        "id": str(row.get("id") or ""),
        "source_id": source_id,
        "source_name": source_name,
        "title": title,
        "summary": summary,
        "long_summary": long_summary,
        "category": category,
        "tags": tags,
        "score": score,
        "url": _clean_text(row.get("url")),
        "published_at": published_at.isoformat() if published_at else None,
        "created_at": created_at.isoformat() if created_at else None,
    }

    search_text = " ".join(
        part for part in [title, summary or "", source_name or "", *tags] if part
    ).casefold()

    sort_at = published_at or created_at or _MIN_DATETIME
    return _NormalizedArticle(
        article=article,
        sort_at=sort_at,
        search_text=search_text,
        source_id=source_id,
        source_name=source_name,
        category=category,
        tags=tags,
        score=score,
    )


def _jst_day_start(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=JST)


def _date_window(
    from_date: date | None, to_date: date | None
) -> tuple[datetime | None, datetime | None]:
    start = _jst_day_start(from_date) if from_date is not None else None
    end = _jst_day_start(to_date) + timedelta(days=1) if to_date is not None else None
    return start, end


def _choices(
    normalized: list[_NormalizedArticle],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    sources: dict[int, str] = {}
    categories: set[str] = set()
    tags: set[str] = set()
    for item in normalized:
        if item.source_id is not None and item.source_name:
            sources.setdefault(item.source_id, item.source_name)
        if item.category:
            categories.add(item.category)
        tags.update(item.tags)

    source_options = [
        {"source_id": source_id, "name": name}
        for source_id, name in sorted(
            sources.items(), key=lambda pair: (pair[1].casefold(), pair[0])
        )
    ]
    return (
        source_options,
        sorted(categories, key=str.casefold),
        sorted(tags, key=str.casefold),
    )


def list_news(
    reader: ArticleReader,
    *,
    source_ids: Sequence[int] | None = None,
    categories: Sequence[str] | None = None,
    tags: Sequence[str] | None = None,
    min_score: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    query: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Return one filtered, stably ordered page plus filter choices.

    Choices are built from every retained article, not from the filtered
    result, so a user can clear or extend a filter without losing options.
    Multiple values in one filter group are ORed; different groups are ANDed.
    """
    normalized = [_normalize_article(row) for row in reader.fetch_articles()]
    source_options, category_options, tag_options = _choices(normalized)

    selected_sources = {int(value) for value in source_ids or []}
    selected_categories = {value for value in categories or [] if value}
    selected_tags = {value for value in tags or [] if value}
    needle = (query or "").strip().casefold()
    start, end = _date_window(from_date, to_date)

    filtered: list[_NormalizedArticle] = []
    for item in normalized:
        if selected_sources and item.source_id not in selected_sources:
            continue
        if selected_categories and item.category not in selected_categories:
            continue
        if selected_tags and not selected_tags.intersection(item.tags):
            continue
        if min_score is not None and item.score < min_score:
            continue
        if start is not None and item.sort_at < start:
            continue
        if end is not None and item.sort_at >= end:
            continue
        if needle and needle not in item.search_text:
            continue
        filtered.append(item)

    filtered.sort(key=lambda item: (item.sort_at, item.article["id"]), reverse=True)
    total = len(filtered)
    page = filtered[offset : offset + limit]

    return {
        "items": [item.article for item in page],
        "total": total,
        "limit": limit,
        "offset": offset,
        "sources": source_options,
        "categories": category_options,
        "tags": tag_options,
    }
