"""HITL answer, completion, and cancellation resolve linked inbox notifications."""

from __future__ import annotations

from obsidian_ai_hub import hitl
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notifications.models import NotificationEvent
from obsidian_ai_hub.notifications.publisher import publish_notification
from obsidian_ai_hub.notifications.store import (
    create_inbox_notification,
    get_inbox_notification,
    get_unread_notification_count,
    mark_notification_as_read,
)


def _register_run(run_id: str, *, completion_mode: str = "required") -> None:
    hitl.register_run_and_questions(
        run_id=run_id,
        handler="dummy_handler",
        checkpoint="chk",
        question_set_id="qs",
        questions_data=[
            {
                "question_key": "q1",
                "question_type": "text",
                "display_text": "確認してください",
                "is_required": 0 if completion_mode == "explicit" else 1,
            }
        ],
        title="確認事項",
        display_type="確認",
        completion_mode=completion_mode,
    )


def _linked_notification_id(run_id: str) -> str:
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT notification_id FROM notification_inbox "
            "WHERE target_id = ? AND event_type = 'hitl' ORDER BY created_at DESC LIMIT 1;",
            (run_id,),
        ).fetchone()
        assert row is not None
        return row["notification_id"]
    finally:
        conn.close()


def _other_unread_notification_id() -> str:
    publish_notification(
        NotificationEvent(
            event_type="hitl",
            target_id="other_run",
            relative_link="/hitl?run_id=other_run",
            category="action_required",
            title="【要対応】別の確認",
            body="別の確認事項",
        )
    )
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT notification_id FROM notification_inbox WHERE target_id = 'other_run';"
        ).fetchone()
        assert row is not None
        return row["notification_id"]
    finally:
        conn.close()


def test_submit_answer_marks_linked_notifications_read():
    run_id = "run_notify_answer"
    _register_run(run_id)
    hitl_notification_id = _linked_notification_id(run_id)

    # A research proposal notification also points at the run_id.
    suggestion_id = create_inbox_notification(
        NotificationEvent(
            event_type="research_suggestion",
            target_id=run_id,
            relative_link=f"/hitl?run_id={run_id}",
            category="action_required",
            title="【要対応】調査テーマの提案があります",
            body="提案",
        )
    )
    other_id = _other_unread_notification_id()

    assert get_inbox_notification(hitl_notification_id)["read_at"] is None
    assert get_inbox_notification(suggestion_id)["read_at"] is None
    assert get_unread_notification_count() == 3

    hitl.submit_answer(run_id, "qs", "q1", "approve")

    assert get_inbox_notification(hitl_notification_id)["read_at"] is not None
    assert get_inbox_notification(suggestion_id)["read_at"] is not None
    assert get_inbox_notification(other_id)["read_at"] is None
    assert get_unread_notification_count() == 1


def test_complete_run_marks_linked_notification_read():
    run_id = "run_notify_complete"
    _register_run(run_id, completion_mode="explicit")
    notification_id = _linked_notification_id(run_id)

    hitl.complete_run(run_id, [{"question_key": "q1", "answer": "done"}])

    assert get_inbox_notification(notification_id)["read_at"] is not None


def test_cancel_run_marks_linked_notification_read():
    run_id = "run_notify_cancel"
    _register_run(run_id)
    notification_id = _linked_notification_id(run_id)

    hitl.cancel_run(run_id)

    assert get_inbox_notification(notification_id)["read_at"] is not None


def test_already_read_notification_keeps_original_timestamp():
    run_id = "run_notify_already_read"
    _register_run(run_id)
    notification_id = _linked_notification_id(run_id)

    marked = mark_notification_as_read(notification_id)
    assert marked is not None
    original_read_at = marked["read_at"]

    hitl.submit_answer(run_id, "qs", "q1", "approve")

    assert get_inbox_notification(notification_id)["read_at"] == original_read_at
