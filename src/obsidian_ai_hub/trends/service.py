"""Normalization and filtering for the trends page.

The repository returns raw rows; this module projects them into the two
candidate lists the page renders: current GitHub Trending repositories and
rising keywords derived from the producer's daily tag counts.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Sequence

from obsidian_ai_hub.news.normalize import (
    article_display,
    as_datetime,
    as_int,
    clean_text,
    parse_tags,
)
from obsidian_ai_hub.trends.repository import TrendReader

_NEW_WINDOW = timedelta(hours=24)

# ai-news-brief-ja normalizes tags with NFKC + casefold before writing
# tag_daily_stats (tag_utils.normalize_tag). Keep the two in sync.
_TAG_SEPARATORS = re.compile(r"[_\-‐-―−–—]+")
_WHITESPACE = re.compile(r"\s+")

_STAR_PREFIX = re.compile(r"^\s*⭐\s*([\d,]+)\s*[|｜]\s*")

_LABEL_ORDER = {"NEW": 0, "RISING": 1, "RESURGENT": 2, "RECURRING": 3}


def normalize_tag(tag: str) -> str:
    """Canonicalize a tag for comparison with ``tag_daily_stats.tag``."""
    normalized = unicodedata.normalize("NFKC", str(tag)).casefold()
    normalized = normalized.lstrip("#").strip()
    separated = _TAG_SEPARATORS.sub(" ", normalized)
    return _WHITESPACE.sub(" ", separated).strip()


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip()[:10]).date()
        except ValueError:
            return None
    return None


def _classify_tag(
    row: dict[str, Any],
    *,
    recent_days: int,
    baseline_days: int,
    stability_days: int = 28,
    novelty_days: int = 14,
    min_recent: int = 3,
    growth_threshold: float = 2.0,
    smoothing: float = 0.05,
) -> tuple[str | None, float, date | None]:
    """Mirror ai-news-brief-ja's NEW/RISING/RESURGENT/RECURRING logic."""
    first_seen = _as_date(row.get("first_seen"))
    tenure_days = (date.today() - first_seen).days if first_seen else 0

    recent = as_int(row.get("recent_count"))
    baseline = as_int(row.get("baseline_count"))
    active_days_recent = as_int(row.get("active_days_recent"))
    active_weeks = as_int(row.get("active_weeks_stability"))

    recent_rate = recent / max(recent_days, 1)
    baseline_rate = baseline / max(baseline_days, 1)
    growth = recent_rate / (baseline_rate + smoothing)

    if (
        tenure_days < novelty_days
        and active_days_recent >= 2
        and recent >= min_recent
    ):
        label: str | None = "NEW"
    elif tenure_days >= stability_days and baseline == 0 and recent >= min_recent:
        label = "RESURGENT"
    elif tenure_days >= novelty_days and active_weeks >= 3:
        if growth >= growth_threshold and recent >= min_recent:
            label = "RISING"
        else:
            label = "RECURRING"
    else:
        label = None

    return label, round(growth, 2), first_seen


def _parse_stars(*values: Any) -> int | None:
    for value in values:
        match = _STAR_PREFIX.match(value) if isinstance(value, str) else None
        if match is None:
            continue
        try:
            return int(match.group(1).replace(",", ""))
        except ValueError:
            continue
    return None


def _strip_star_prefix(value: str | None) -> str | None:
    if not value:
        return value
    return _STAR_PREFIX.sub("", value, count=1) or None


def _split_repo_title(
    title: str,
) -> tuple[str, str | None, str | None, str | None]:
    """Split the trend row title ``owner/repo: description``."""
    head, sep, rest = title.partition(":")
    full_name = head.strip()
    owner: str | None = None
    repo: str | None = None
    if "/" in full_name:
        owner_text, _, repo_text = full_name.partition("/")
        owner = owner_text.strip() or None
        repo = repo_text.strip() or None
    description = rest.strip() if sep else ""
    return full_name, owner, repo, description or None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def list_opensource(
    reader: TrendReader,
    *,
    query: str | None = None,
    tags: Sequence[str] | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Return the current GitHub Trending repositories, best rank first.

    ``rank`` reflects the producer's trending order and does not change when
    the list is filtered.
    """
    rows = reader.fetch_opensource_articles()
    needle = (query or "").strip().casefold()
    selected_tags = {tag for tag in tags or [] if tag}

    fetched_at = max(
        (
            value
            for value in (as_datetime(row.get("published_at")) for row in rows)
            if value is not None
        ),
        default=None,
    )

    items: list[dict[str, Any]] = []
    all_tags: set[str] = set()
    for index, row in enumerate(rows):
        display = article_display(row)
        title = display["title"]
        full_name, owner, repo, description = _split_repo_title(title)
        row_tags = parse_tags(row.get("tags"))
        all_tags.update(row_tags)
        summary = _strip_star_prefix(display["summary"])
        created_at = as_datetime(row.get("created_at"))
        is_new = (
            fetched_at is not None
            and created_at is not None
            and fetched_at - created_at <= _NEW_WINDOW
        )

        if selected_tags and not selected_tags.intersection(row_tags):
            continue
        if needle:
            haystack = " ".join(
                [full_name, description or "", summary or "", *row_tags]
            ).casefold()
            if needle not in haystack:
                continue

        items.append(
            {
                "id": str(row.get("id") or ""),
                "rank": index + 1,
                "full_name": full_name,
                "owner": owner,
                "repo": repo,
                "description": description,
                "stars": _parse_stars(row.get("summary_ja"), row.get("summary")),
                "summary": summary,
                "long_summary": display["long_summary"],
                "tags": row_tags,
                "url": display["url"],
                "first_seen": _iso(created_at),
                "published_at": display["published_at"],
                "is_new": is_new,
            }
        )

    return {
        "items": items[:limit],
        "total": len(items),
        "limit": limit,
        "fetched_at": _iso(fetched_at),
        "tags": sorted(all_tags, key=str.casefold),
    }


def _normalize_related(row: dict[str, Any]) -> dict[str, Any]:
    display = article_display(row)
    return {
        "id": str(row.get("id") or ""),
        "title": display["title"],
        "summary": display["summary"],
        "source_name": clean_text(row.get("source_name")),
        "score": as_int(row.get("importance_score")),
        "url": display["url"],
        "published_at": display["published_at"],
        "created_at": display["created_at"],
    }


def _sort_related(article: dict[str, Any]) -> tuple[int, str]:
    return (
        article["score"],
        article["published_at"] or article["created_at"] or "",
    )


def list_keywords(
    reader: TrendReader,
    *,
    query: str | None = None,
    recent_days: int = 7,
    baseline_days: int = 14,
    min_recent: int = 3,
    limit: int = 30,
    articles_per_keyword: int = 3,
) -> dict[str, Any]:
    """Return concept-level tag trends with NEW/RISING/RECURRING labels.

    The producer resolves spelling variants at query time through
    ``tag_aliases``.  We do the same for the keyword list and for the article
    drill-down, so ``data center`` and ``データセンター`` share one row and
    articles using either spelling are attached to it.
    """
    stats = reader.fetch_tag_counts(recent_days, baseline_days)
    related_rows = reader.fetch_articles()
    needle = (query or "").strip().casefold()

    alias_reader = getattr(reader, "fetch_tag_aliases", None)
    alias_rows = alias_reader() if alias_reader is not None else []
    alias_map: dict[str, str] = {}
    for row in alias_rows:
        surface_key = clean_text(row.get("surface_key"))
        concept_key = clean_text(row.get("concept_key"))
        if surface_key and concept_key:
            alias_map[surface_key] = concept_key

    by_concept: dict[str, list[dict[str, Any]]] = {}
    for row in related_rows:
        article = _normalize_related(row)
        for tag in parse_tags(row.get("tags")):
            normalized = normalize_tag(tag)
            if normalized:
                concept_key = alias_map.get(normalized, normalized)
                by_concept.setdefault(concept_key, []).append(article)
    for articles in by_concept.values():
        articles.sort(key=_sort_related, reverse=True)

    items: list[dict[str, Any]] = []
    for row in stats:
        raw_tag = clean_text(row.get("tag"))
        concept_key = clean_text(row.get("concept_key"))
        if concept_key is None and raw_tag is not None:
            concept_key = normalize_tag(raw_tag)
        display = clean_text(row.get("display_label")) or raw_tag or concept_key
        if not concept_key or not display:
            continue

        recent_count = as_int(row.get("recent_count"))
        baseline_count = as_int(row.get("baseline_count"))
        if recent_count < min_recent:
            continue
        if (
            needle
            and needle not in display.casefold()
            and needle not in concept_key.casefold()
        ):
            continue

        label, velocity, first_seen = _classify_tag(
            row,
            recent_days=recent_days,
            baseline_days=baseline_days,
            min_recent=min_recent,
        )
        if label is None:
            continue

        related = by_concept.get(concept_key, [])
        items.append(
            {
                "tag": display,
                "display": display,
                "concept_key": concept_key,
                "label": label,
                "velocity": velocity,
                "recent_count": recent_count,
                "baseline_count": baseline_count,
                "is_new": label == "NEW",
                "first_seen": first_seen.isoformat() if first_seen else None,
                "article_total": len(related),
                "articles": related[:articles_per_keyword],
            }
        )

    items.sort(
        key=lambda item: (
            _LABEL_ORDER.get(item["label"], 99),
            -item["recent_count"],
            -item["velocity"],
            item["tag"],
        )
    )
    return {
        "items": items[:limit],
        "total": len(items),
        "limit": limit,
        "window": {
            "recent_days": recent_days,
            "baseline_days": baseline_days,
            "min_recent": min_recent,
        },
    }
