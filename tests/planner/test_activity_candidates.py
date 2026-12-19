from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.activity import segment_store as activity_store
from obsidian_ai_hub.planner import activity_candidates, time_entries

JST = timezone(timedelta(hours=9))


def _log(day: str, time_text: str, category: str, summary: str = "") -> dict:
    return activity_store.add_segment(
        activity_date=day,
        start_at=f"{day}T{time_text}:00",
        category=category,
        summary=summary or f"{category}の作業",
        keywords=["k1"],
    )


def _now(day: str, time_text: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{time_text}:00").replace(tzinfo=JST)


def test_each_segment_is_its_own_candidate():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    _log("2026-11-20", "09:45", "開発")
    _log("2026-11-20", "10:30", "開発")

    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "12:00")
    )
    assert len(candidates) == 4
    assert candidates[0]["start_at"] == "2026-11-20T09:00:00+09:00"
    assert candidates[0]["end_at"] == "2026-11-20T09:15:00+09:00"
    assert candidates[3]["start_at"] == "2026-11-20T10:30:00+09:00"
    assert candidates[3]["end_at"] == "2026-11-20T10:45:00+09:00"
    assert candidates[0]["sample_count"] == 0


def test_candidate_id_stays_stable_when_later_segments_are_added():
    _log("2026-11-20", "09:00", "開発")
    first = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "12:00")
    )[0]

    _log("2026-11-20", "09:15", "開発")
    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "12:00")
    )
    assert len(candidates) == 2
    assert candidates[0]["candidate_id"] == first["candidate_id"]


def test_future_sessions_are_not_shown():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "09:10")
    )
    assert candidates == []


def test_confirmed_record_hides_overlapping_candidate():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    time_entries.create_manual_entry(
        title="開発",
        start_at="2026-11-20T09:00:00+09:00",
        end_at="2026-11-20T10:00:00+09:00",
        now=_now("2026-11-20", "12:00"),
    )
    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "12:00")
    )
    assert candidates == []


def test_partial_overlap_below_half_still_shows():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    time_entries.create_manual_entry(
        title="短い記録",
        start_at="2026-11-20T09:00:00+09:00",
        end_at="2026-11-20T09:10:00+09:00",
        now=_now("2026-11-20", "12:00"),
    )
    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=_now("2026-11-20", "12:00")
    )
    assert len(candidates) == 1


def test_confirm_and_dismiss_persist_without_touching_logs():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    _log("2026-11-20", "14:00", "調査・リサーチ")
    _log("2026-11-20", "14:15", "調査・リサーチ")
    now = _now("2026-11-20", "18:00")
    candidates = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=now
    )
    before = len(activity_store.get_activities_by_date("2026-11-20"))
    confirm_target, dismiss_target = candidates[0], candidates[-1]

    entry, overlaps = time_entries.create_activity_entry(
        candidate_id=confirm_target["candidate_id"],
        candidate_date=confirm_target["date"],
        title="開発（確定）",
        start_at=confirm_target["start_at"],
        end_at=confirm_target["end_at"],
        category_id="c01",
        now=now,
    )
    assert entry["source"] == "activity"
    assert entry["source_ref"] == confirm_target["candidate_id"]
    assert entry["status"] == "recorded"
    assert overlaps == []

    dismissed = time_entries.upsert_skipped_activity(
        candidate_id=dismiss_target["candidate_id"],
        title=dismiss_target["title"],
        start_at=dismiss_target["start_at"],
        end_at=dismiss_target["end_at"],
        category_id=dismiss_target["category_id"],
        now=now,
    )
    assert dismissed["status"] == "skipped"

    remaining = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=now
    )
    assert len(remaining) == 2
    assert {confirm_target["candidate_id"], dismiss_target["candidate_id"]}.isdisjoint(
        item["candidate_id"] for item in remaining
    )
    assert len(activity_store.get_activities_by_date("2026-11-20")) == before


def test_activity_candidate_must_stay_on_source_date():
    _log("2026-11-20", "09:00", "開発")
    _log("2026-11-20", "09:15", "開発")
    now = _now("2026-11-20", "12:00")
    candidate = activity_candidates.list_activity_candidates(
        date(2026, 11, 20), date(2026, 11, 20), now=now
    )[0]
    with pytest.raises(time_entries.PlannerTimeEntryConflict):
        time_entries.create_activity_entry(
            candidate_id=candidate["candidate_id"],
            candidate_date=candidate["date"],
            title="別日",
            start_at="2026-11-21T09:00:00+09:00",
            end_at="2026-11-21T10:00:00+09:00",
            now=_now("2026-11-21", "12:00"),
        )


def test_parse_candidate_date():
    assert activity_candidates.parse_candidate_date("act_2026-11-20_0900_abcd1234") == (
        "2026-11-20"
    )
    assert activity_candidates.parse_candidate_date("nope") is None
