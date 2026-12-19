import sys
from datetime import date
from unittest.mock import MagicMock

mock_modules = {
    "EventKit": MagicMock(),
    "AppKit": MagicMock(),
    "objc": MagicMock(),
    "Foundation": MagicMock(),
    "ApplicationServices": MagicMock(),
    "atomacos": MagicMock(),
    "Quartz": MagicMock(),
    "Vision": MagicMock(),
    "Cocoa": MagicMock(),
}
for name, m in mock_modules.items():
    sys.modules[name] = m

from obsidian_ai_hub import memory  # noqa: E402
from obsidian_ai_hub.activity import segment_store as store  # noqa: E402


def test_add_and_get_segments_by_date(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        store.add_segment(
            conn=conn,
            activity_date="2026-07-20",
            start_at="2026-07-20T10:00:00+09:00",
            end_at="2026-07-20T10:30:00+09:00",
            app_name="Code",
            window_title="main.py",
            summary="first",
            category="開発",
        )
        store.add_segment(
            conn=conn,
            activity_date="2026-07-20",
            start_at="2026-07-20T11:00:00+09:00",
            end_at="2026-07-20T11:15:00+09:00",
            summary="second",
        )
        store.add_segment(
            conn=conn,
            activity_date="2026-07-21",
            start_at="2026-07-21T09:00:00+09:00",
            summary="other",
        )

        segments = store.get_segments_by_date("2026-07-20", conn=conn)
        assert len(segments) == 2
        assert segments[0]["summary"] == "first"
        assert segments[0]["duration_seconds"] == 1800
        assert segments[0]["category_id"] == "c01"
        assert segments[0]["primary_app_name"] == "Code"
    finally:
        conn.close()


def test_upsert_preserves_interpretation_until_evidence_changes(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        stats = {"duration_seconds": 600}
        created = store.upsert_segment(
            conn,
            segment_id="seg_test_upsert_1",
            activity_date="2026-07-20",
            start_at="2026-07-20T10:00:00+09:00",
            end_at="2026-07-20T10:10:00+09:00",
            primary_label="Code",
            time_stats=stats,
            evidence={"evidence_ids": ["ev-1"]},
        )
        assert created["interpretation_status"] == "pending"

        store.update_interpretation(
            conn,
            created["segment_id"],
            summary="実装作業",
            category_id="c01",
            category="開発",
            keywords=["python"],
            project_id=None,
            status="known",
            confidence="high",
            unknown_reasons=[],
            parallel_activities=[],
            provider="test",
            model="test-model",
            prompt_version=store.PROMPT_VERSION,
        )

        unchanged = store.upsert_segment(
            conn,
            segment_id="seg_test_upsert_1",
            activity_date="2026-07-20",
            start_at="2026-07-20T10:00:00+09:00",
            end_at="2026-07-20T10:10:00+09:00",
            primary_label="Code",
            time_stats=dict(stats),
            evidence={"evidence_ids": ["ev-1"]},
        )
        assert unchanged["summary"] == "実装作業"
        assert unchanged["interpretation_status"] == "done"

        changed = store.upsert_segment(
            conn,
            segment_id="seg_test_upsert_1",
            activity_date="2026-07-20",
            start_at="2026-07-20T10:00:00+09:00",
            end_at="2026-07-20T10:10:00+09:00",
            primary_label="Code",
            time_stats={"duration_seconds": 601},
            evidence={"evidence_ids": ["ev-1"]},
        )
        assert changed["summary"] is None
        assert changed["interpretation_status"] == "pending"
    finally:
        conn.close()


def test_get_recent_activities_filters_empty_summary(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        store.add_segment(
            conn=conn,
            activity_date="2026-07-22",
            start_at="2026-07-22T10:00:00+09:00",
            summary="Active today",
        )
        store.add_segment(
            conn=conn,
            activity_date="2026-07-21",
            start_at="2026-07-21T09:00:00+09:00",
            summary="",
        )
        store.add_segment(
            conn=conn,
            activity_date="2026-07-21",
            start_at="2026-07-21T10:00:00+09:00",
            summary=None,
        )

        recent = store.get_recent_activities(days=1, base_date=date(2026, 7, 22), conn=conn)
        assert len(recent) == 1
        assert recent[0]["summary"] == "Active today"
        assert recent[0]["activity_id"] == recent[0]["segment_id"]
    finally:
        conn.close()


def test_pending_and_failed_attempts(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        segment = store.add_segment(
            conn=conn,
            activity_date="2026-07-20",
            start_at="2026-07-20T10:00:00+09:00",
        )
        pending = store.get_pending_segments("2026-07-20", "2026-07-20", conn=conn)
        assert [item["segment_id"] for item in pending] == [segment["segment_id"]]

        store.mark_interpretation_failed(conn, segment["segment_id"], "boom")
        failed = store.get_segment(segment["segment_id"], conn=conn)
        assert failed["interpretation_status"] == "failed"
        assert failed["interpretation_attempts"] == 1
        # Still retryable below the attempt cap.
        pending = store.get_pending_segments("2026-07-20", "2026-07-20", conn=conn)
        assert len(pending) == 1
    finally:
        conn.close()


def test_segment_project_association_and_cascade_delete(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO projects (
                project_id, normalized_name, display_name, domain, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                42,
                "test-project-n",
                "Test Project N",
                "work",
                "active",
                "2026-07-20T10:00:00",
                "2026-07-20T10:00:00",
            ),
        )
        conn.commit()

        store.add_segment(
            conn=conn,
            activity_date="2026-07-20",
            start_at="2026-07-20T12:00:00+09:00",
            summary="Associated with project",
            project_id=42,
        )

        segments = store.get_segments_by_date("2026-07-20", conn=conn)
        assert len(segments) == 1
        assert segments[0]["project_id"] == 42
        assert segments[0]["project_name"] == "Test Project N"

        cursor.execute("DELETE FROM projects WHERE project_id = 42")
        conn.commit()

        segments = store.get_segments_by_date("2026-07-20", conn=conn)
        assert segments[0]["project_id"] is None
        assert segments[0]["project_name"] is None
    finally:
        conn.close()
