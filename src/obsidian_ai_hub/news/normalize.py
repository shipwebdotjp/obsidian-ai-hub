"""Shared normalization for rows read from the external news database.

The NEWS page and the trends page project the same ``articles`` rows, so the
display fallbacks and the defensive ``tags`` parsing live here.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


def clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def first_text(*values: Any) -> str | None:
    for value in values:
        text = clean_text(value)
        if text is not None:
            return text
    return None


def as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_datetime(value: Any) -> datetime | None:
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


def article_display(row: dict[str, Any]) -> dict[str, Any]:
    """Return the display fields shared by NEWS and trend related articles."""
    published_at = as_datetime(row.get("published_at"))
    created_at = as_datetime(row.get("created_at"))
    return {
        "title": first_text(row.get("title_ja"), row.get("title_en"), row.get("title"))
        or "",
        "summary": first_text(
            row.get("summary_ja"), row.get("summary_en"), row.get("summary")
        ),
        "long_summary": first_text(
            row.get("long_summary_ja"),
            row.get("long_summary_en"),
            row.get("long_summary"),
        ),
        "url": clean_text(row.get("url")),
        "published_at": published_at.isoformat() if published_at else None,
        "created_at": created_at.isoformat() if created_at else None,
    }
