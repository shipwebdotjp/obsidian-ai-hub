from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.activity import store as activity_store
from obsidian_ai_hub.planner import (
    activity_candidates,
    categories,
    time_entries,
    time_plans,
    time_templates,
)

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 22, 18, 0, tzinfo=JST)


def test_default_categories_have_short_stable_ids():
    rows = categories.list_categories(include_archived=True)
    assert [row["category_id"] for row in rows] == [
        f"c{index:02d}" for index in range(1, 14)
    ]
    assert all(row["color"].startswith("#") for row in rows)
    fallback = categories.get_fallback()
    assert fallback is not None
    assert fallback["category_id"] == "c13"
    assert fallback["name"] == "その他"


def test_create_category_assigns_next_short_id_and_default_color():
    created = categories.create_category(name=" 勉強会 ", now=NOW)
    assert created["category_id"] == "c14"
    assert created["name"] == "勉強会"
    assert created["stable_key"] == "c14"
    assert created["activity_enabled"] is False
    assert created["archived"] is False
    assert created["color"].startswith("#")
    assert len(created["color"]) == 7


def test_category_validation_and_duplicate_names():
    with pytest.raises(ValueError):
        categories.create_category(name="", now=NOW)
    with pytest.raises(ValueError):
        categories.create_category(name="x" * 31, now=NOW)
    with pytest.raises(ValueError):
        categories.create_category(name="色", color="red", now=NOW)
    with pytest.raises(categories.CategoryConflict):
        categories.create_category(name="開発", now=NOW)
    created = categories.create_category(
        name="HEX", color="#ABCDEF", now=NOW
    )
    assert created["color"] == "#abcdef"


def test_rename_cascades_cached_names_and_keeps_stable_key():
    entry, _ = time_entries.create_manual_entry(
        title="開発",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        category_id="c01",
        now=NOW,
    )
    plan = time_plans.create_plan(
        title="開発予定",
        start_at="2026-11-22T10:00:00+09:00",
        end_at="2026-11-22T11:00:00+09:00",
        category_id="c01",
        now=NOW,
    )
    template = time_templates.create_template(
        title="開発テンプレート", category_id="c01", now=NOW
    )
    activity_store.add_activity(
        activity_date="2026-11-22",
        occurred_at="2026-11-22T09:00:00+09:00",
        summary="開発",
        category_id="c01",
    )

    renamed = categories.update_category("c01", {"name": "Dev"}, now=NOW)
    assert renamed["category_id"] == "c01"
    assert renamed["stable_key"] == "開発"
    assert renamed["name"] == "Dev"
    assert time_entries.get_entry(entry["entry_id"])["category"] == "Dev"
    assert time_plans.get_plan(plan["plan_id"])["category"] == "Dev"
    assert time_templates.get_template(template["template_id"])["category"] == "Dev"
    log = activity_store.get_activities_by_date("2026-11-22")[0]
    assert log["category"] == "Dev"
    assert log["category_id"] == "c01"


def test_archive_and_restore_keep_existing_entries_readable():
    entry, _ = time_entries.create_manual_entry(
        title="開発",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        category_id="c01",
        now=NOW,
    )
    archived = categories.archive_category("c01", now=NOW)
    assert archived["archived"] is True
    assert "c01" not in {
        row["category_id"] for row in categories.list_categories(include_archived=False)
    }
    assert time_entries.get_entry(entry["entry_id"])["category"] == "開発"

    restored = categories.restore_category("c01", now=NOW)
    assert restored["archived"] is False
    assert "c01" in {
        row["category_id"] for row in categories.list_categories(include_archived=False)
    }


def test_fallback_category_cannot_be_archived_or_disabled():
    with pytest.raises(categories.CategoryConflict):
        categories.archive_category("c13", now=NOW)
    with pytest.raises(categories.CategoryConflict):
        categories.update_category("c13", {"activity_enabled": False}, now=NOW)


def test_unknown_category_id_is_rejected():
    with pytest.raises(ValueError, match="Unknown category_id"):
        time_entries.create_manual_entry(
            title="不正",
            start_at="2026-11-22T09:00:00+09:00",
            end_at="2026-11-22T10:00:00+09:00",
            category_id="c99",
            now=NOW,
        )


def test_activity_candidate_id_is_stable_across_rename():
    activity_store.add_activity(
        activity_date="2026-11-22",
        occurred_at="2026-11-22T09:00:00+09:00",
        summary="実装",
        category="開発",
    )
    activity_store.add_activity(
        activity_date="2026-11-22",
        occurred_at="2026-11-22T09:15:00+09:00",
        summary="実装",
        category="開発",
    )
    before = activity_candidates.list_activity_candidates(
        date(2026, 11, 22), date(2026, 11, 22), now=NOW
    )
    assert len(before) == 1
    expected_digest = hashlib.sha1("開発".encode("utf-8")).hexdigest()[:8]
    assert before[0]["candidate_id"].endswith(expected_digest)
    assert before[0]["category_id"] == "c01"

    categories.update_category("c01", {"name": "Dev"}, now=NOW)
    after = activity_candidates.list_activity_candidates(
        date(2026, 11, 22), date(2026, 11, 22), now=NOW
    )
    assert len(after) == 1
    assert after[0]["candidate_id"] == before[0]["candidate_id"]
    assert after[0]["category_id"] == "c01"
    assert after[0]["category"] == "Dev"


def test_activity_categories_follow_activity_enabled():
    categories.update_category("c09", {"activity_enabled": True}, now=NOW)
    rows = categories.list_activity_categories()
    names = {row["name"] for row in rows}
    assert "睡眠・昼寝" in names
    assert "開発" in names
    assert "食事" not in names


def test_legacy_category_names_are_backfilled_into_archived_rows():
    from obsidian_ai_hub.database import get_db_connection

    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO planner_time_entries (
            entry_id, entry_date, start_at, end_at, title, category, note,
            source, source_ref, status, created_at, updated_at
        ) VALUES (
            'pte_legacy', '2026-11-01', '2026-11-01T09:00:00+09:00',
            '2026-11-01T10:00:00+09:00', '旧', '旧カテゴリ', NULL,
            'manual', NULL, 'recorded', '2026-11-01T10:00:00+09:00',
            '2026-11-01T10:00:00+09:00'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO activity_logs (
            activity_id, activity_date, occurred_at, category, summary
        ) VALUES (
            'act_legacy', '2026-11-01', '2026-11-01T09:00:00+09:00',
            '旧活動カテゴリ', '旧'
        )
        """
    )
    conn.commit()

    categories.backfill_planner_category_ids(conn)
    categories.backfill_activity_category_ids(conn)
    conn.commit()

    entry = conn.execute(
        "SELECT category_id, category FROM planner_time_entries "
        "WHERE entry_id = 'pte_legacy'"
    ).fetchone()
    assert entry["category_id"] is not None
    assert entry["category"] == "旧カテゴリ"
    planner_category = categories.get_category(entry["category_id"], conn=conn)
    assert planner_category is not None
    assert planner_category["archived"] is True

    log = conn.execute(
        "SELECT category_id, category FROM activity_logs "
        "WHERE activity_id = 'act_legacy'"
    ).fetchone()
    assert log["category_id"] is not None
    assert log["category"] == "旧活動カテゴリ"
    activity_category = categories.get_category(log["category_id"], conn=conn)
    assert activity_category is not None
    assert activity_category["archived"] is True
    conn.close()


def test_reorder_categories_is_atomic():
    all_ids = [
        row["category_id"]
        for row in categories.list_categories(include_archived=False)
    ]
    reordered = categories.reorder_categories(
        [all_ids[-1], *all_ids[:-1]], now=NOW
    )
    active = [row["category_id"] for row in reordered if not row["archived"]]
    assert active == [all_ids[-1], *all_ids[:-1]]

    with pytest.raises(LookupError):
        categories.reorder_categories([*all_ids[:-1], "c99"], now=NOW)
    with pytest.raises(ValueError):
        categories.reorder_categories(all_ids[:2], now=NOW)


def test_unknown_activity_category_falls_back_to_default():
    activity_store.add_activity(
        activity_date="2026-11-22",
        occurred_at="2026-11-22T09:00:00+09:00",
        summary="不明",
        category="存在しない活動カテゴリ",
    )
    log = activity_store.get_activities_by_date("2026-11-22")[0]
    assert log["category_id"] == "c13"
    assert log["category"] == "その他"


def test_restore_assigns_a_fresh_tail_sort_order():
    categories.archive_category("c02", now=NOW)
    active_ids = [
        row["category_id"]
        for row in categories.list_categories(include_archived=False)
    ]
    categories.reorder_categories(active_ids, now=NOW)
    before = max(
        row["sort_order"]
        for row in categories.list_categories(include_archived=False)
    )
    restored = categories.restore_category("c02", now=NOW)
    assert restored["sort_order"] > before
    active = categories.list_categories(include_archived=False)
    assert len({row["sort_order"] for row in active}) == len(active)
