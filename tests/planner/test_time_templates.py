from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.planner import time_entries, time_templates

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=JST)


def test_template_crud_and_ordering():
    first = time_templates.create_template(
        title=" 開発 ", category_id="c01", default_duration_min=90, color="blue", now=NOW
    )
    assert first["template_id"].startswith("ptm_")
    assert first["title"] == "開発"
    assert first["category_id"] == "c01"
    assert first["category"] == "開発"
    assert first["default_duration_min"] == 90
    assert first["sort_order"] == 0
    assert first["archived"] is False

    second = time_templates.create_template(title="調査", now=NOW)
    assert second["sort_order"] == 1

    updated = time_templates.update_template(
        first["template_id"],
        {"title": "開発2", "default_duration_min": 30, "sort_order": 5},
        now=NOW,
    )
    assert updated["title"] == "開発2"
    assert updated["default_duration_min"] == 30
    assert [t["template_id"] for t in time_templates.list_templates()] == [
        second["template_id"],
        first["template_id"],
    ]

    archived = time_templates.update_template(
        first["template_id"], {"archived": True}, now=NOW
    )
    assert archived["archived"] is True
    assert [t["template_id"] for t in time_templates.list_templates()] == [
        second["template_id"]
    ]
    assert len(time_templates.list_templates(include_archived=True)) == 2

    deleted = time_templates.delete_template(second["template_id"])
    assert deleted["template_id"] == second["template_id"]
    with pytest.raises(LookupError):
        time_templates.delete_template(second["template_id"])


def test_template_validation():
    with pytest.raises(ValueError):
        time_templates.create_template(title="", now=NOW)
    with pytest.raises(ValueError):
        time_templates.create_template(
            title="短い", default_duration_min=4, now=NOW
        )
    with pytest.raises(ValueError):
        time_templates.create_template(
            title="5分単位でない", default_duration_min=7, now=NOW
        )
    with pytest.raises(ValueError):
        time_templates.create_template(
            title="色", color="red", now=NOW
        )
    with pytest.raises(ValueError):
        time_templates.create_template(
            title="カテゴリ", category_id="c99", now=NOW
        )


def test_template_delete_does_not_touch_records():
    template = time_templates.create_template(
        title="開発", category_id="c01", default_duration_min=30, now=NOW
    )
    entry, _ = time_entries.create_manual_entry(
        title=template["title"],
        category_id=template["category_id"],
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T09:30:00+09:00",
        now=NOW,
    )
    time_templates.delete_template(template["template_id"])
    assert time_entries.get_entry(entry["entry_id"]) is not None
