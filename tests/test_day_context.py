"""Day-context timeline, snapshot formatting, and context-line exclusion."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from obsidian_ai_hub import memory
from obsidian_ai_hub.activity import segment_store as activity_store
from obsidian_ai_hub.day_context import service as day_context_service
from obsidian_ai_hub.memory.extraction import _extract_memory_source_content
from obsidian_ai_hub.planner import notes as planner_notes
from obsidian_ai_hub.planner import time_entries, time_plans
from obsidian_ai_hub.utils import reader
from obsidian_ai_hub.utils.daily_note_context import CONTEXT_MARKER, strip_context_lines

JST = timezone(timedelta(hours=9))
DAY = "2026-12-17"


def _add_activity(conn, occurred_at: str, summary: str, category: str = "設計") -> None:
    activity_store.add_segment(
        conn=conn,
        activity_date=occurred_at[:10],
        start_at=occurred_at,
        app_name="Code",
        summary=summary,
        category=category,
    )


def test_day_timeline_prefers_recorded_entries_over_activity(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        _add_activity(conn, f"{DAY}T10:00:00", "設計資料を読む")
        _add_activity(conn, f"{DAY}T10:15:00", "設計資料を読む")
        conn.commit()
        time_entries.insert_recorded_entry(
            title="設計作業",
            start_at=f"{DAY}T10:00:00+09:00",
            end_at=f"{DAY}T11:00:00+09:00",
            source="manual",
            now=datetime(2026, 12, 17, 12, 0, tzinfo=JST),
            conn=conn,
        )
    finally:
        conn.close()

    payload = day_context_service.build_day_timeline(DAY)

    assert payload["date"] == DAY
    titles = [event["title"] for event in payload["events"]]
    assert titles == ["設計作業"]
    assert payload["events"][0]["kind"] == "actual"
    assert payload["events"][0]["source"] == "time_entry"


def test_activity_observations_group_into_blocks(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        _add_activity(conn, f"{DAY}T10:00:00", "最初の観測")
        _add_activity(conn, f"{DAY}T10:15:00", "最後の観測")
        _add_activity(conn, f"{DAY}T11:15:00", "別の作業", category="調査")
        conn.commit()
    finally:
        conn.close()

    payload = day_context_service.build_day_timeline(DAY)

    blocks = [e for e in payload["events"] if e["source"] == "activity"]
    assert len(blocks) == 2
    first = blocks[0]
    assert first["start_at"].startswith(f"{DAY}T10:00:00")
    # Block end is the last segment's end.
    assert first["end_at"].startswith(f"{DAY}T10:30:00")
    assert first["detail"] == "最後の観測"


def test_context_around_and_format_line(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        _add_activity(conn, f"{DAY}T14:15:00", "設計資料を読む")
        conn.commit()
        time_plans.create_plan(
            title="打ち合わせ",
            start_at=f"{DAY}T15:00:00+09:00",
            end_at=f"{DAY}T16:00:00+09:00",
            conn=conn,
        )
    finally:
        conn.close()

    target = datetime(2026, 12, 17, 14, 32, tzinfo=JST)
    snapshot = day_context_service.build_context_snapshot(target)
    payload = snapshot.to_dict()

    assert payload["target_at"].startswith(f"{DAY}T14:32:00")
    kinds = {(e["source"], e["kind"]) for e in payload["events"]}
    assert ("activity", "actual") in kinds
    assert ("plan", "planned") in kinds

    line = day_context_service.format_context_line(snapshot)
    assert line is not None
    assert CONTEXT_MARKER in line
    assert "14:15" in line
    assert "設計資料を読む" in line
    assert "予定 15:00〜16:00 打ち合わせ" in line
    assert len(line) <= 200


def test_daily_schedule_lines_only_timed_are_planned(test_memory_db_path):
    note_path = reader.get_daily_note_path(datetime(2026, 12, 17).date())
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text(
        "# 2026-12-17\n"
        "## 📅 今日の予定\n"
        "- レッスン参加 10:00~11:00\n"
        "- 終日行事\n"
        "- 歯科検診 14:00\n",
        encoding="utf-8",
    )

    payload = day_context_service.build_day_timeline(DAY)

    planned = [e for e in payload["events"] if e["source"] == "daily_schedule"]
    assert [e["title"] for e in planned] == ["レッスン参加", "歯科検診"]
    assert planned[0]["end_at"].startswith(f"{DAY}T11:00:00")
    assert planned[1]["end_at"] is None


def test_format_context_line_none_without_events():
    assert (
        day_context_service.format_context_line(
            {"target_at": f"{DAY}T14:32:00+09:00", "events": []}
        )
        is None
    )


def test_context_validation_rejects_out_of_range():
    with pytest.raises(ValueError):
        day_context_service.build_context_around(
            f"{DAY}T14:32:00+09:00", before_minutes=0
        )
    with pytest.raises(ValueError):
        day_context_service.build_context_around(
            f"{DAY}T14:32:00+09:00", max_items=31
        )
    with pytest.raises(ValueError):
        day_context_service.build_day_timeline("not-a-date")


def test_context_line_excluded_from_planner_and_memory_inputs():
    note = (
        "# 2026-12-17\n"
        "## 📝メモ\n"
        "- 14:32 落ち着いて書いたメモ\n"
        f"  - {CONTEXT_MARKER} 背景(AI): 14:15〜14:30 設計作業\n"
    )

    assert planner_notes.extract_citable_lines(note) == ["14:32 落ち着いて書いたメモ"]
    extracted = _extract_memory_source_content(note)
    assert "落ち着いて書いたメモ" in extracted
    assert CONTEXT_MARKER not in extracted
    assert "背景(AI)" not in strip_context_lines(note)


def test_morning_focus_block_excluded_from_planner_summary_and_memory_inputs():
    from obsidian_ai_hub.utils.daily_note_context import (
        MORNING_FOCUS_END_MARKER,
        MORNING_FOCUS_START_MARKER,
    )
    from obsidian_ai_hub.daily_interview.context import extract_daily_note_excerpt

    note = (
        "# 2026-12-21\n"
        "## 🚩今日の目標\n"
        f"{MORNING_FOCUS_START_MARKER}\n"
        "- おすすめ焦点: 午前中は設計の曖昧点を1つに絞る\n"
        "  - 理由: 昨夜の回答から\n"
        "  - 問い: 今日決めなくてもいい部分はどこ？\n"
        f"{MORNING_FOCUS_END_MARKER}\n"
        "## ✅今日のタスク\n"
        "- [ ] 設計メモを書く\n"
        "## 📝メモ\n"
        "- 落ち着いて書いたメモ\n"
    )

    assert planner_notes.extract_citable_lines_with_sections(note) == [
        ("設計メモを書く", planner_notes.SECTION_TASK),
        ("落ち着いて書いたメモ", planner_notes.SECTION_MEMO),
    ]
    extracted = _extract_memory_source_content(note)
    assert "落ち着いて書いたメモ" in extracted
    assert "おすすめ焦点" not in extracted
    assert "午前中は設計の曖昧点" not in strip_context_lines(note)
    excerpt = extract_daily_note_excerpt(note)
    assert "落ち着いて書いたメモ" in excerpt
    assert "おすすめ焦点" not in excerpt


def test_agent_sessions_in_window_and_limit(test_memory_db_path):
    from obsidian_ai_hub.agents import store as agent_store

    agent = agent_store.create_agent(name="Ctx Agent", system_prompt="x")
    session = agent_store.create_session(agent["agent_id"], title="ctx session")
    now_jst = datetime.now(JST)
    start = now_jst - timedelta(minutes=5)
    end = now_jst + timedelta(minutes=5)

    rows = agent_store.list_sessions_in_window(start, end)
    assert [row["session_id"] for row in rows] == [session["session_id"]]

    assert agent_store.list_sessions_in_window(start, end, limit=0) == []
    assert agent_store.list_sessions_in_window(start, end, limit=-1) == []


def test_context_timeline_registered_as_read_only_auto_capability():
    from obsidian_ai_hub.tasks.capabilities import (
        AUTO_POLICY_TOOL_IDS,
        READ_ONLY_TOOL_IDS,
    )
    from obsidian_ai_hub.tasks.observation import detail_limit

    assert "context_timeline" in AUTO_POLICY_TOOL_IDS
    assert "context_timeline" in READ_ONLY_TOOL_IDS
    assert detail_limit("context_timeline") == detail_limit("activity_search")


def test_coding_sessions_in_window_and_limit(test_memory_db_path, tmp_path):
    from obsidian_ai_hub.coding import store as coding_store
    from obsidian_ai_hub.database import get_db_connection

    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            INSERT INTO projects (
                normalized_name, display_name, domain, status, project_path,
                created_at, updated_at
            ) VALUES ('ctx-proj', 'Ctx Proj', 'personal', 'active', ?,
                      datetime('now'), datetime('now'))
            """,
            (str(tmp_path),),
        )
        project_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()

    session = coding_store.create_session(
        project_id, "opencode", str(tmp_path), title="ctx coding"
    )
    now_jst = datetime.now(JST)
    start = now_jst - timedelta(minutes=5)
    end = now_jst + timedelta(minutes=5)

    rows = coding_store.list_sessions_in_window(start, end)
    assert [row["session_id"] for row in rows] == [session["session_id"]]
    assert coding_store.list_sessions_in_window(start, end, limit=0) == []
    assert coding_store.list_sessions_in_window(start, end, limit=-1) == []
    assert (
        coding_store.list_sessions_in_window(
            now_jst + timedelta(days=1), now_jst + timedelta(days=1, minutes=5)
        )
        == []
    )


def test_context_truncation_keeps_latest_actual_and_upcoming_plan(
    test_memory_db_path,
):
    conn = memory.get_db_connection()
    try:
        _add_activity(conn, f"{DAY}T13:00:00", "早い作業")
        _add_activity(conn, f"{DAY}T14:15:00", "直近の作業")
        conn.commit()
        time_plans.create_plan(
            title="打ち合わせ",
            start_at=f"{DAY}T15:00:00+09:00",
            end_at=f"{DAY}T16:00:00+09:00",
            conn=conn,
        )
    finally:
        conn.close()

    target = datetime(2026, 12, 17, 14, 32, tzinfo=JST)
    snapshot = day_context_service.build_context_snapshot(
        target, before_minutes=120, max_items=2
    )

    assert snapshot.truncated is True
    assert [event.title for event in snapshot.events if event.kind == "planned"] == [
        "打ち合わせ"
    ]
    details = [event.detail for event in snapshot.events]
    assert "直近の作業" in details
    assert "早い作業" not in details

    line = day_context_service.format_context_line(snapshot)
    assert line is not None
    assert "直近の作業" in line
    assert "予定 15:00" in line
