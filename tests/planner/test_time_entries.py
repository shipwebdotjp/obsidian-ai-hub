from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.planner import recurring, time_entries
from obsidian_ai_hub.utils import config as app_config

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=JST)


def _empty_rules(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(app_config, "REGULARLY_DATE_EVENTS", [])


def test_create_manual_entry_and_overlaps(monkeypatch):
    _empty_rules(monkeypatch)
    first, overlaps = time_entries.create_manual_entry(
        title=" 開発 ",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:30:00+09:00",
        category_id="c01",
        now=NOW,
    )
    assert first["entry_id"].startswith("pte_")
    assert first["title"] == "開発"
    assert first["entry_date"] == "2026-11-22"
    assert overlaps == []

    second, overlaps = time_entries.create_manual_entry(
        title="調査",
        start_at="2026-11-22T10:00:00+09:00",
        end_at="2026-11-22T11:00:00+09:00",
        category_id="c02",
        now=NOW,
    )
    assert [entry["entry_id"] for entry in overlaps] == [first["entry_id"]]
    assert second["source"] == "manual"

    entries = time_entries.list_entries(date(2026, 11, 22), date(2026, 11, 22))
    assert [entry["entry_id"] for entry in entries] == [
        first["entry_id"],
        second["entry_id"],
    ]
    assert time_entries.compute_daily_totals(entries) == [
        {"date": "2026-11-22", "recorded_minutes": 120, "overlap_minutes": 30}
    ]


def test_cross_midnight_entry_lists_and_totals_split(monkeypatch):
    _empty_rules(monkeypatch)
    entry, overlaps = time_entries.create_manual_entry(
        title="睡眠・昼寝",
        start_at="2026-11-22T23:00:00+09:00",
        end_at="2026-11-23T07:00:00+09:00",
        category_id="c09",
        now=datetime(2026, 11, 23, 8, 0, tzinfo=JST),
    )
    assert overlaps == []
    assert entry["entry_date"] == "2026-11-22"

    next_day = time_entries.list_entries(date(2026, 11, 23), date(2026, 11, 23))
    assert [row["entry_id"] for row in next_day] == [entry["entry_id"]]

    totals = time_entries.compute_daily_totals(
        next_day, start_date=date(2026, 11, 22), end_date=date(2026, 11, 23)
    )
    assert totals == [
        {"date": "2026-11-22", "recorded_minutes": 60, "overlap_minutes": 0},
        {"date": "2026-11-23", "recorded_minutes": 420, "overlap_minutes": 0},
    ]

    overlapping, overlaps = time_entries.create_manual_entry(
        title="食事",
        start_at="2026-11-23T06:00:00+09:00",
        end_at="2026-11-23T08:00:00+09:00",
        category_id="c10",
        now=datetime(2026, 11, 23, 8, 0, tzinfo=JST),
    )
    assert [row["entry_id"] for row in overlaps] == [entry["entry_id"]]
    totals = time_entries.compute_daily_totals(
        time_entries.list_entries(date(2026, 11, 22), date(2026, 11, 23)),
        start_date=date(2026, 11, 22),
        end_date=date(2026, 11, 23),
    )
    assert totals == [
        {"date": "2026-11-22", "recorded_minutes": 60, "overlap_minutes": 0},
        {"date": "2026-11-23", "recorded_minutes": 480, "overlap_minutes": 60},
    ]
    assert overlapping["source"] == "manual"


def test_cross_midnight_entry_can_move_date(monkeypatch):
    _empty_rules(monkeypatch)
    entry, _ = time_entries.create_manual_entry(
        title="日またぎ",
        start_at="2026-11-22T23:00:00+09:00",
        end_at="2026-11-23T07:00:00+09:00",
        now=datetime(2026, 11, 23, 8, 0, tzinfo=JST),
    )
    updated, _ = time_entries.update_entry(
        entry["entry_id"],
        {
            "start_at": "2026-11-23T00:30:00+09:00",
            "end_at": "2026-11-23T08:30:00+09:00",
        },
        now=datetime(2026, 11, 23, 9, 0, tzinfo=JST),
    )
    assert updated["entry_date"] == "2026-11-23"


def test_apple_entry_delete_and_restore():
    entry, overlaps = time_entries.confirm_apple_entry(
        source_ref="apple:test-event",
        title="Apple確定",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        category_id="c10",
        now=datetime(2026, 11, 22, 12, 0, tzinfo=JST),
    )
    assert overlaps == []
    assert entry["source"] == "apple"
    deleted = time_entries.delete_manual_entry(
        entry["entry_id"], now=datetime(2026, 11, 22, 12, 0, tzinfo=JST)
    )
    assert deleted["status"] == "deleted"
    restored, was_deleted = time_entries.restore_entry(
        entry["entry_id"], now=datetime(2026, 11, 22, 12, 0, tzinfo=JST)
    )
    assert was_deleted is False
    assert restored is not None
    assert restored["status"] == "recorded"


def test_planner_categories_include_life_categories():
    from obsidian_ai_hub.planner import categories as category_store

    names = {
        category["name"]
        for category in category_store.list_categories(include_archived=True)
    }
    assert "睡眠・昼寝" in names
    assert "食事" in names
    assert "入浴" in names
    assert "身支度" in names
    activity_names = {
        category["name"]
        for category in category_store.list_activity_categories()
    }
    assert "開発" in activity_names
    assert "睡眠・昼寝" not in activity_names
    assert "入浴" not in activity_names


def test_manual_entry_validation(monkeypatch):
    _empty_rules(monkeypatch)
    with pytest.raises(ValueError, match="at least 5 minutes"):
        time_entries.create_manual_entry(
            title="短すぎ",
            start_at="2026-11-22T09:00:00+09:00",
            end_at="2026-11-22T09:04:00+09:00",
            now=NOW,
        )
    with pytest.raises(ValueError, match="Future entries"):
        time_entries.create_manual_entry(
            title="未来",
            start_at="2026-11-22T13:00:00+09:00",
            end_at="2026-11-22T14:00:00+09:00",
            now=NOW,
        )
    with pytest.raises(ValueError, match="Unknown category"):
        time_entries.create_manual_entry(
            title="カテゴリ",
            start_at="2026-11-22T09:00:00+09:00",
            end_at="2026-11-22T10:00:00+09:00",
            category_id="c99",
            now=NOW,
        )
    # A category name resolves to its ID, so callers can pass what the user said.
    named, _ = time_entries.create_manual_entry(
        title="朝食",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        category_id="食事",
        now=NOW,
    )
    assert named["category_id"] == "c10"
    assert named["category"] == "食事"
    # Cross-midnight records are allowed within 24 hours.
    entry, _ = time_entries.create_manual_entry(
        title="日またぎ",
        start_at="2026-11-22T23:00:00+09:00",
        end_at="2026-11-23T07:00:00+09:00",
        now=datetime(2026, 11, 23, 8, 0, tzinfo=JST),
    )
    assert entry["entry_date"] == "2026-11-22"
    with pytest.raises(ValueError, match="at most 24 hours"):
        time_entries.create_manual_entry(
            title="長すぎ",
            start_at="2026-11-22T09:00:00+09:00",
            end_at="2026-11-23T10:00:00+09:00",
            now=datetime(2026, 11, 24, 0, 0, tzinfo=JST),
        )


def test_manual_entry_allows_five_minute_future_grace(monkeypatch):
    _empty_rules(monkeypatch)
    entry, _ = time_entries.create_manual_entry(
        title="直後の記録",
        start_at="2026-11-22T11:55:00+09:00",
        end_at="2026-11-22T12:05:00+09:00",
        now=NOW,
    )
    assert entry["end_at"] == "2026-11-22T12:05:00+09:00"

    with pytest.raises(ValueError, match="Future entries"):
        time_entries.create_manual_entry(
            title="5分を超える記録",
            start_at="2026-11-22T12:00:00+09:00",
            end_at="2026-11-22T12:05:01+09:00",
            now=NOW,
        )

    updated, _ = time_entries.update_entry(
        entry["entry_id"],
        {"end_at": "2026-11-22T12:04:00+09:00"},
        now=NOW,
    )
    assert updated["end_at"] == "2026-11-22T12:04:00+09:00"


def test_update_and_delete_manual_entry(monkeypatch):
    _empty_rules(monkeypatch)
    entry, _ = time_entries.create_manual_entry(
        title="開発",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        now=NOW,
    )
    updated, overlaps = time_entries.update_entry(
        entry["entry_id"],
        {
            "title": "開発2",
            "category_id": "c01",
            "start_at": "2026-11-22T08:00:00+09:00",
            "end_at": "2026-11-22T09:30:00+09:00",
        },
        now=NOW,
    )
    assert updated["title"] == "開発2"
    assert updated["category"] == "開発"
    assert updated["start_at"] == "2026-11-22T08:00:00+09:00"
    assert overlaps == []

    deleted = time_entries.delete_manual_entry(entry["entry_id"])
    assert deleted["entry_id"] == entry["entry_id"]
    assert deleted["status"] == "deleted"
    assert time_entries.get_entry(entry["entry_id"]) is not None
    restored, was_deleted = time_entries.restore_entry(entry["entry_id"], now=NOW)
    assert was_deleted is False
    assert restored is not None
    assert restored["status"] == "recorded"

    time_entries.delete_manual_entry(entry["entry_id"], now=NOW)
    with pytest.raises(LookupError):
        time_entries.delete_manual_entry(entry["entry_id"], now=NOW)


def test_skip_and_restore_recurring(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[15], 0, "礼拝", 2, "10:00", "11:00", {"id": "worship"}]],
    )
    past = recurring.expand_recurring(date(2026, 11, 15), date(2026, 11, 15))[0]
    skipped = time_entries.upsert_skipped_recurring(
        source_ref=past["source_ref"],
        title=past["title"],
        start_at=past["start_time"],
        end_at=past["end_time"],
        now=NOW,
    )
    assert skipped["status"] == "skipped"
    restored, deleted = time_entries.restore_entry(
        skipped["entry_id"], now=NOW
    )
    assert deleted is False
    assert restored is not None
    assert restored["status"] == "recorded"

    future = recurring.expand_recurring(date(2026, 12, 15), date(2026, 12, 15))[0]
    skipped_future = time_entries.upsert_skipped_recurring(
        source_ref=future["source_ref"],
        title=future["title"],
        start_at=future["start_time"],
        end_at=future["end_time"],
        now=NOW,
    )
    restored_future, deleted_future = time_entries.restore_entry(
        skipped_future["entry_id"], now=NOW
    )
    assert deleted_future is True
    assert restored_future is None


def test_skip_rejects_manual_and_delete_rejects_recurring(monkeypatch):
    _empty_rules(monkeypatch)
    manual, _ = time_entries.create_manual_entry(
        title="手動",
        start_at="2026-11-22T09:00:00+09:00",
        end_at="2026-11-22T10:00:00+09:00",
        now=NOW,
    )
    with pytest.raises(time_entries.PlannerTimeEntryConflict):
        time_entries.skip_entry(manual["entry_id"], now=NOW)

    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[21], 0, "定期", 2, "09:00", "10:00"]],
    )
    past = recurring.expand_recurring(date(2026, 11, 21), date(2026, 11, 21))[0]
    recurring_entry = time_entries.upsert_skipped_recurring(
        source_ref=past["source_ref"],
        title=past["title"],
        start_at=past["start_time"],
        end_at=past["end_time"],
        now=NOW,
    )
    with pytest.raises(time_entries.PlannerTimeEntryConflict):
        time_entries.delete_manual_entry(recurring_entry["entry_id"])


def test_materialize_recurring_is_idempotent(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[21], 0, "定例", 2, "09:00", "10:00", {"id": "monthly"}]],
    )
    first = time_entries.materialize_recurring(now=NOW)
    assert first["error"] is None
    assert first["created"] == 1

    second = time_entries.materialize_recurring(now=NOW)
    assert second["error"] is None
    assert second["created"] == 0

    entries = time_entries.list_entries(date(2026, 11, 1), date(2026, 11, 30))
    assert len(entries) == 1
    assert entries[0]["source"] == "recurring"
    assert entries[0]["source_ref"] == "monthly:2026-11-21"
    assert entries[0]["status"] == "recorded"


def test_materializer_excludes_all_day_tasks_and_future(monkeypatch):
    monkeypatch.setattr(
        app_config,
        "REGULARLY_WEEKDAY_EVENTS",
        [
            [[1, 2, 3, 4, 5], ["土"], 0, "終日", 2],
            [[1, 2, 3, 4, 5], ["土"], 0, "タスク", 1, "09:00", "10:00"],
            [[1, 2, 3, 4, 5], ["日"], 0, "未来", 2, "13:00", "14:00"],
        ],
    )
    monkeypatch.setattr(app_config, "REGULARLY_DATE_EVENTS", [])
    result = time_entries.materialize_recurring(now=NOW)
    assert result["error"] is None
    assert result["created"] == 0
    assert time_entries.list_entries(date(2026, 11, 1), date(2026, 11, 30)) == []


def test_materializer_catches_up_after_downtime(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [
            [
                list(range(1, 32)),
                0,
                "毎日",
                2,
                "09:00",
                "10:00",
                {"id": "daily"},
            ]
        ],
    )
    first_now = datetime(2026, 11, 10, 12, 0, tzinfo=JST)
    first = time_entries.materialize_recurring(now=first_now)
    assert first["error"] is None
    assert first["created"] == 7

    second = time_entries.materialize_recurring(now=NOW)
    assert second["error"] is None
    entries = time_entries.list_entries(date(2026, 11, 1), date(2026, 11, 30))
    # First run backfilled 11/04-11/10; the second caught up 11/09-11/22.
    assert len(entries) == 19
    assert entries[0]["entry_date"] == "2026-11-04"
    assert entries[-1]["entry_date"] == "2026-11-22"


def test_future_skip_is_not_materialized(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[25], 0, "未来の定例", 2, "09:00", "10:00", {"id": "future"}]],
    )
    occurrence = recurring.expand_recurring(
        date(2026, 11, 25), date(2026, 11, 25)
    )[0]
    time_entries.upsert_skipped_recurring(
        source_ref=occurrence["source_ref"],
        title=occurrence["title"],
        start_at=occurrence["start_time"],
        end_at=occurrence["end_time"],
        now=NOW,
    )

    later = datetime(2026, 11, 26, 12, 0, tzinfo=JST)
    result = time_entries.materialize_recurring(now=later)
    assert result["error"] is None
    rows = time_entries.list_entries(
        date(2026, 11, 25),
        date(2026, 11, 25),
        statuses=("recorded", "skipped"),
    )
    assert len(rows) == 1
    assert rows[0]["status"] == "skipped"


def test_recurring_record_cannot_move_to_another_date(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[21], 0, "定例", 2, "09:00", "10:00", {"id": "fixed_date"}]],
    )
    occurrence = recurring.expand_recurring(
        date(2026, 11, 21), date(2026, 11, 21)
    )[0]
    skipped = time_entries.upsert_skipped_recurring(
        source_ref=occurrence["source_ref"],
        title=occurrence["title"],
        start_at=occurrence["start_time"],
        end_at=occurrence["end_time"],
        now=NOW,
    )
    restored, _ = time_entries.restore_entry(skipped["entry_id"], now=NOW)
    assert restored is not None

    updated, _ = time_entries.update_entry(
        restored["entry_id"],
        {
            "start_at": "2026-11-21T09:30:00+09:00",
            "end_at": "2026-11-21T10:30:00+09:00",
        },
        now=NOW,
    )
    assert updated["start_at"] == "2026-11-21T09:30:00+09:00"

    with pytest.raises(time_entries.PlannerTimeEntryConflict):
        time_entries.update_entry(
            restored["entry_id"],
            {
                "start_at": "2026-11-22T09:00:00+09:00",
                "end_at": "2026-11-22T10:00:00+09:00",
            },
            now=NOW,
        )


def test_reskip_refreshes_hidden_snapshot(monkeypatch):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [])
    monkeypatch.setattr(
        app_config,
        "REGULARLY_DATE_EVENTS",
        [[[21], 0, "旧タイトル", 2, "09:00", "10:00", {"id": "rename"}]],
    )
    occurrence = recurring.expand_recurring(
        date(2026, 11, 21), date(2026, 11, 21)
    )[0]
    time_entries.upsert_skipped_recurring(
        source_ref=occurrence["source_ref"],
        title=occurrence["title"],
        start_at=occurrence["start_time"],
        end_at=occurrence["end_time"],
        now=NOW,
    )
    updated = time_entries.upsert_skipped_recurring(
        source_ref=occurrence["source_ref"],
        title="新タイトル",
        start_at="2026-11-21T10:00:00+09:00",
        end_at="2026-11-21T11:00:00+09:00",
        now=NOW,
    )
    assert updated["title"] == "新タイトル"
    assert updated["start_at"] == "2026-11-21T10:00:00+09:00"
    assert updated["end_at"] == "2026-11-21T11:00:00+09:00"
    assert updated["status"] == "skipped"
