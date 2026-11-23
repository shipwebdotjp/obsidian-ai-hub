from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.planner import time_entries, time_plans
from obsidian_ai_hub.planner.time_plans import PlannerPlanConflict

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=JST)


def _past_plan(**overrides):
    values = {
        "title": "開発",
        "start_at": "2026-11-20T09:00:00+09:00",
        "end_at": "2026-11-20T10:00:00+09:00",
        "category_id": "c01",
        "now": NOW,
    }
    values.update(overrides)
    return time_plans.create_plan(**values)


def test_create_update_and_list_plan():
    plan = _past_plan()
    assert plan["plan_id"].startswith("ptp_")
    assert plan["plan_date"] == "2026-11-20"
    assert plan["status"] == "planned"
    assert plan["record_entry_id"] is None

    updated = time_plans.update_plan(
        plan["plan_id"],
        {
            "title": "開発2",
            "start_at": "2026-11-20T09:30:00+09:00",
            "end_at": "2026-11-20T10:30:00+09:00",
            "note": "メモ",
        },
        now=NOW,
    )
    assert updated["title"] == "開発2"
    assert updated["start_at"] == "2026-11-20T09:30:00+09:00"
    assert updated["note"] == "メモ"

    plans = time_plans.list_plans(date(2026, 11, 20), date(2026, 11, 20))
    assert [p["plan_id"] for p in plans] == [plan["plan_id"]]


def test_plan_validation():
    with pytest.raises(ValueError):
        time_plans.create_plan(
            title="",
            start_at="2026-11-20T09:00:00+09:00",
            end_at="2026-11-20T10:00:00+09:00",
            now=NOW,
        )
    with pytest.raises(ValueError):
        time_plans.create_plan(
            title="短すぎ",
            start_at="2026-11-20T09:00:00+09:00",
            end_at="2026-11-20T09:04:00+09:00",
            now=NOW,
        )
    with pytest.raises(ValueError):
        time_plans.create_plan(
            title="日またぎ",
            start_at="2026-11-20T23:00:00+09:00",
            end_at="2026-11-21T01:00:00+09:00",
            now=NOW,
        )


def test_confirm_plan_creates_one_linked_record():
    plan = _past_plan()
    confirmed, entry, overlaps = time_plans.confirm_plan(
        plan["plan_id"],
        {"title": "開発（実績）", "end_at": "2026-11-20T10:15:00+09:00"},
        now=NOW,
    )
    assert confirmed["status"] == "done"
    assert confirmed["record_entry_id"] == entry["entry_id"]
    assert entry["source"] == "plan"
    assert entry["source_ref"] == plan["plan_id"]
    assert entry["status"] == "recorded"
    assert entry["title"] == "開発（実績）"
    assert entry["end_at"] == "2026-11-20T10:15:00+09:00"
    assert overlaps == []

    with pytest.raises(PlannerPlanConflict):
        time_plans.confirm_plan(plan["plan_id"], {}, now=NOW)

    records = time_entries.list_entries(date(2026, 11, 20), date(2026, 11, 20))
    assert len(records) == 1


def test_confirm_future_plan_is_rejected_and_stays_planned():
    plan = time_plans.create_plan(
        title="未来",
        start_at="2026-11-22T13:00:00+09:00",
        end_at="2026-11-22T14:00:00+09:00",
        now=NOW,
    )
    with pytest.raises(ValueError):
        time_plans.confirm_plan(plan["plan_id"], {}, now=NOW)
    assert time_plans.get_plan(plan["plan_id"])["status"] == "planned"
    assert time_entries.list_entries(date(2026, 11, 22), date(2026, 11, 22)) == []


def test_skip_plan_hides_and_blocks_further_changes():
    plan = _past_plan()
    skipped = time_plans.skip_plan(plan["plan_id"], now=NOW)
    assert skipped["status"] == "skipped"
    with pytest.raises(PlannerPlanConflict):
        time_plans.skip_plan(plan["plan_id"], now=NOW)
    with pytest.raises(PlannerPlanConflict):
        time_plans.update_plan(plan["plan_id"], {"title": "変更"}, now=NOW)
    with pytest.raises(PlannerPlanConflict):
        time_plans.confirm_plan(plan["plan_id"], {}, now=NOW)


def test_delete_plan_and_linked_record_reverts_plan():
    plan = _past_plan()
    time_plans.delete_plan(plan["plan_id"])
    with pytest.raises(LookupError):
        time_plans.delete_plan(plan["plan_id"])

    linked = _past_plan(title="リンク")
    confirmed, entry, _ = time_plans.confirm_plan(linked["plan_id"], {}, now=NOW)
    assert confirmed["status"] == "done"
    with pytest.raises(PlannerPlanConflict):
        time_plans.delete_plan(linked["plan_id"])

    deleted = time_plans.delete_plan_record(entry["entry_id"], now=NOW)
    assert deleted["entry_id"] == entry["entry_id"]
    restored_plan = time_plans.get_plan(linked["plan_id"])
    assert restored_plan["status"] == "planned"
    assert restored_plan["record_entry_id"] is None
    assert time_entries.get_entry(entry["entry_id"]) is None


def test_expire_only_old_unresolved_plans():
    old = time_plans.create_plan(
        title="古い",
        start_at="2026-11-10T09:00:00+09:00",
        end_at="2026-11-10T10:00:00+09:00",
        now=NOW,
    )
    recent = _past_plan()
    skipped = _past_plan(title="スキップ")
    time_plans.skip_plan(skipped["plan_id"], now=NOW)

    count = time_plans.expire_plans(now=NOW)
    assert count == 1
    assert time_plans.get_plan(old["plan_id"])["status"] == "expired"
    assert time_plans.get_plan(recent["plan_id"])["status"] == "planned"
    assert time_plans.get_plan(skipped["plan_id"])["status"] == "skipped"


def test_plan_record_edit_stays_on_plan_date():
    plan = _past_plan()
    _, entry, _ = time_plans.confirm_plan(plan["plan_id"], {}, now=NOW)
    updated, _ = time_entries.update_entry(
        entry["entry_id"],
        {
            "start_at": "2026-11-20T09:15:00+09:00",
            "end_at": "2026-11-20T10:15:00+09:00",
        },
        now=NOW,
    )
    assert updated["start_at"] == "2026-11-20T09:15:00+09:00"
    with pytest.raises(time_entries.PlannerTimeEntryConflict):
        time_entries.update_entry(
            entry["entry_id"],
            {
                "start_at": "2026-11-21T09:00:00+09:00",
                "end_at": "2026-11-21T10:00:00+09:00",
            },
            now=NOW,
        )
