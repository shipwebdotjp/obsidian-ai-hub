from __future__ import annotations

import json
import sqlite3

import pytest

from obsidian_ai_hub.database import get_db_connection, run_migration_v94
from obsidian_ai_hub.notifications.adapters.ntfy import send_ntfy_result
from obsidian_ai_hub.notifications.models import NotificationEvent, sanitize_notification_body
from obsidian_ai_hub.notifications.store import (
    get_notification_settings,
    update_notification_settings,
    upsert_web_push_subscription,
    deactivate_web_push_subscription_by_endpoint,
    delete_web_push_subscription,
    list_active_web_push_subscriptions,
    list_web_push_subscription_metadata,
)
from obsidian_ai_hub.notifications.publisher import (
    publish_notification,
    publish_notification_result,
)
from obsidian_ai_hub.utils import config


def test_migration_v72(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("PRAGMA user_version;")
    version = cursor.fetchone()[0]
    assert version >= 72

    # Check notification_settings table and initial row
    cursor.execute("SELECT * FROM notification_settings WHERE id = 1;")
    settings = cursor.fetchone()
    assert settings is not None
    assert settings["web_push_enabled"] == 0
    assert settings["line_enabled"] == 0
    assert settings["web_push_action_required"] == 0
    assert settings["web_push_failure"] == 0
    assert settings["line_action_required"] == 0
    assert settings["line_failure"] == 0

    conn.close()


def test_migration_v94_ntfy_columns(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA user_version;")
        assert cursor.fetchone()[0] >= 94

        cursor.execute(
            "SELECT ntfy_enabled, ntfy_action_required, ntfy_failure "
            "FROM notification_settings WHERE id = 1;"
        )
        settings = cursor.fetchone()
        assert settings["ntfy_enabled"] == 0
        assert settings["ntfy_action_required"] == 0
        assert settings["ntfy_failure"] == 0

        cursor.execute("PRAGMA table_info(notification_inbox);")
        columns = {row["name"] for row in cursor.fetchall()}
        assert {"ntfy_status", "ntfy_status_at", "ntfy_failure_reason"} <= columns

        conn.execute(
            """
            INSERT INTO notification_inbox (
                notification_id, event_type, target_id, category, title, body,
                relative_link, created_at, read_at, web_push_status, web_push_status_at,
                web_push_target_count, web_push_success_count, web_push_failure_count,
                line_status, line_status_at, ntfy_status, ntfy_status_at
            ) VALUES ('ntf_legacy', 'hitl', 'legacy', 'action_required', 'legacy', '',
                      '/hitl', '2026-01-01T00:00:00+00:00', NULL, 'skipped',
                      '2026-01-01T00:00:00+00:00', 0, 0, 0, 'skipped',
                      '2026-01-01T00:00:00+00:00', 'pending', NULL);
            """
        )
        conn.commit()

        run_migration_v94(conn)

        row = conn.execute(
            "SELECT ntfy_status, ntfy_status_at, ntfy_failure_reason "
            "FROM notification_inbox WHERE notification_id = 'ntf_legacy';"
        ).fetchone()
        assert row["ntfy_status"] == "skipped"
        assert row["ntfy_status_at"] == "2026-01-01T00:00:00+00:00"
        assert row["ntfy_failure_reason"] == "channel_not_available_at_creation"
    finally:
        conn.close()


def test_sanitize_notification_body():
    assert sanitize_notification_body(None) == ""
    assert sanitize_notification_body("  hello\nworld  ") == "hello world"
    long_text = "a" * 100
    sanitized = sanitize_notification_body(long_text, max_length=80)
    assert len(sanitized) == 80
    assert sanitized.endswith("…")


def test_notification_settings_crud(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    # Get default settings
    settings = get_notification_settings()
    assert settings["web_push_enabled"] is False
    assert settings["line_enabled"] is False
    assert settings["ntfy_enabled"] is False
    assert settings["ntfy_action_required"] is False
    assert settings["ntfy_failure"] is False

    # Update settings
    updated = update_notification_settings(
        web_push_enabled=True,
        web_push_action_required=True,
        line_enabled=True,
        line_failure=True,
        ntfy_enabled=True,
        ntfy_failure=True,
    )
    assert updated["web_push_enabled"] is True
    assert updated["web_push_action_required"] is True
    assert updated["web_push_failure"] is False
    assert updated["line_enabled"] is True
    assert updated["line_failure"] is True
    assert updated["line_action_required"] is False
    assert updated["ntfy_enabled"] is True
    assert updated["ntfy_action_required"] is False
    assert updated["ntfy_failure"] is True

    fetched = get_notification_settings()
    assert fetched == updated


def test_web_push_subscriptions_crud(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    sub = upsert_web_push_subscription(
        endpoint="https://fcm.googleapis.com/fcm/send/test_sub_123",
        p256dh="test_p256dh_key",
        auth="test_auth_key",
        user_agent="TestAgent/1.0",
    )
    assert sub["subscription_id"].startswith("wps_")
    assert sub["status"] == "active"

    # List active
    active_subs = list_active_web_push_subscriptions()
    assert len(active_subs) == 1
    assert active_subs[0]["p256dh"] == "test_p256dh_key"
    assert active_subs[0]["auth"] == "test_auth_key"

    # List metadata (masked)
    meta_subs = list_web_push_subscription_metadata()
    assert len(meta_subs) == 1
    assert meta_subs[0]["endpoint_domain"] == "fcm.googleapis.com"
    assert "p256dh" not in meta_subs[0]
    assert "auth" not in meta_subs[0]

    # Deactivate by endpoint
    ok = deactivate_web_push_subscription_by_endpoint(
        "https://fcm.googleapis.com/fcm/send/test_sub_123"
    )
    assert ok is True
    assert len(list_active_web_push_subscriptions()) == 0

    # Delete subscription
    deleted = delete_web_push_subscription(sub["subscription_id"])
    assert deleted is True


def test_publisher_disabled_settings(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    event = NotificationEvent(
        event_type="task",
        target_id="task_123",
        relative_link="/task-agent/task_123",
        category="action_required",
        title="【要対応】タスクの承認が必要です",
        body="テストタスク",
    )

    # All settings off by default
    sent = publish_notification(event)
    assert sent is False

    # Check inbox item persisted even when settings are disabled
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM notification_inbox;")
    rows = cursor.fetchall()
    conn.close()

    assert len(rows) == 1
    item = dict(rows[0])
    assert item["title"] == "【要対応】タスクの承認が必要です"
    assert item["read_at"] is None
    assert item["line_status"] == "skipped"
    assert item["line_failure_reason"] == "channel_disabled"
    assert item["line_status_at"] is not None
    assert item["web_push_status"] == "skipped"
    assert item["web_push_failure_reason"] == "channel_disabled"
    assert item["web_push_status_at"] is not None
    assert item["ntfy_status"] == "skipped"
    assert item["ntfy_failure_reason"] == "channel_disabled"
    assert item["ntfy_status_at"] is not None


def test_publish_result_distinguishes_inbox_from_external_delivery(
    tmp_path, monkeypatch
):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    event = NotificationEvent(
        event_type="line_export",
        target_id="line_export",
        relative_link="/jobs",
        category="failure",
        title="【失敗】LINEエクスポート",
        body="テスト",
    )

    # 既定では外部チャネルが無効だが、受信箱には残る。
    result = publish_notification_result(event)
    assert result.inbox_created is True
    assert result.delivered is False

    # 受信箱の作成自体に失敗した場合は、再試行できるよう両方 False。
    def fail_create(_event):
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.create_inbox_notification",
        fail_create,
    )
    result = publish_notification_result(event)
    assert result.inbox_created is False
    assert result.delivered is False


def test_publisher_ntfy_delivery_without_web_push(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    update_notification_settings(ntfy_enabled=True, ntfy_action_required=True)
    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.send_ntfy_result",
        lambda _event: "sent",
    )

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_ntfy_success",
        relative_link="/hitl",
        category="action_required",
        title="【要確認】ntfy テスト",
        body="ntfy の確認依頼",
    )

    sent = publish_notification(event)
    assert sent is True

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT ntfy_status, ntfy_status_at, ntfy_failure_reason "
            "FROM notification_inbox WHERE target_id = 'hitl_ntfy_success';"
        ).fetchone()
    finally:
        conn.close()

    assert row["ntfy_status"] == "accepted"
    assert row["ntfy_status_at"] is not None
    assert row["ntfy_failure_reason"] is None


def test_publisher_ntfy_not_configured_is_skipped(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    update_notification_settings(ntfy_enabled=True, ntfy_action_required=True)
    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.send_ntfy_result",
        lambda _event: "not_configured",
    )

    sent = publish_notification(
        NotificationEvent(
            event_type="hitl",
            target_id="hitl_ntfy_not_configured",
            relative_link="/hitl",
            category="action_required",
            title="【要確認】ntfy 未設定",
            body="",
        )
    )
    assert sent is False

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT ntfy_status, ntfy_failure_reason FROM notification_inbox "
            "WHERE target_id = 'hitl_ntfy_not_configured';"
        ).fetchone()
    finally:
        conn.close()

    assert row["ntfy_status"] == "skipped"
    assert row["ntfy_failure_reason"] == "configuration_missing"


def test_publisher_ntfy_failure_is_recorded(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    update_notification_settings(ntfy_enabled=True, ntfy_failure=True)
    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.send_ntfy_result",
        lambda _event: "failed",
    )

    sent = publish_notification(
        NotificationEvent(
            event_type="task",
            target_id="task_ntfy_failed",
            relative_link="/task-agent/task_ntfy_failed",
            category="failure",
            title="【失敗】ntfy テスト",
            body="",
        )
    )
    assert sent is False

    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT ntfy_status, ntfy_failure_reason FROM notification_inbox "
            "WHERE target_id = 'task_ntfy_failed';"
        ).fetchone()
    finally:
        conn.close()

    assert row["ntfy_status"] == "failed"
    assert row["ntfy_failure_reason"] == "api_rejected_or_adapter_error"


def test_ntfy_adapter_sends_json_payload(monkeypatch):
    monkeypatch.setattr(config, "NTFY_URL", "https://ntfy.example.com")
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")
    monkeypatch.setattr(config, "NTFY_TOKEN", "secret-token")
    monkeypatch.setattr(config, "OBSIDIAN_AI_HUB_WEB_URL", "https://hub.example.com")

    captured = {}

    class FakeResponse:
        status_code = 200

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("obsidian_ai_hub.notifications.adapters.ntfy.httpx.post", fake_post)

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl?run_id=abc",
        category="action_required",
        title="【要確認】確認事項",
        body="確認してください",
    )

    assert send_ntfy_result(event) == "sent"
    assert captured["url"] == "https://ntfy.example.com/"
    assert captured["json"] == {
        "topic": "test_topic",
        "title": "【要確認】確認事項",
        "message": "対象: 確認してください\nhttps://hub.example.com/hitl?run_id=abc",
        "priority": 4,
        "tags": ["warning"],
        "click": "https://hub.example.com/hitl?run_id=abc",
    }
    assert captured["headers"] == {"Authorization": "Bearer secret-token"}
    assert captured["timeout"] == 10


def test_ntfy_adapter_without_topic_is_not_configured(monkeypatch):
    monkeypatch.setattr(config, "NTFY_TOPIC", "")
    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl",
        category="action_required",
        title="title",
        body="",
    )
    assert send_ntfy_result(event) == "not_configured"


def test_ntfy_adapter_rejects_invalid_topic(monkeypatch):
    monkeypatch.setattr(config, "NTFY_TOPIC", "invalid topic!")
    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl",
        category="action_required",
        title="title",
        body="",
    )
    assert send_ntfy_result(event) == "not_configured"


def test_ntfy_adapter_http_failure(monkeypatch):
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")
    monkeypatch.setattr(config, "NTFY_URL", "https://ntfy.example.com")

    class FakeResponse:
        status_code = 500

    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.adapters.ntfy.httpx.post",
        lambda *args, **kwargs: FakeResponse(),
    )

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl",
        category="action_required",
        title="title",
        body="",
    )
    assert send_ntfy_result(event) == "failed"


def test_ntfy_adapter_exception_is_failed(monkeypatch):
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")
    monkeypatch.setattr(config, "NTFY_URL", "https://ntfy.example.com")

    def fail_post(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr("obsidian_ai_hub.notifications.adapters.ntfy.httpx.post", fail_post)

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl",
        category="action_required",
        title="title",
        body="",
    )
    assert send_ntfy_result(event) == "failed"


def test_inbox_persistence_and_publisher_results(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    # Enable line and web push settings for action_required
    update_notification_settings(
        web_push_enabled=True,
        web_push_action_required=True,
        line_enabled=True,
        line_action_required=True,
    )

    # Configure VAPID keys so Web Push isn't skipped due to VAPID missing
    monkeypatch.setattr("obsidian_ai_hub.utils.config.WEB_PUSH_VAPID_PUBLIC_KEY", "test_pub_key")
    monkeypatch.setattr("obsidian_ai_hub.utils.config.WEB_PUSH_VAPID_PRIVATE_KEY", "test_priv_key")

    # Add 2 subscriptions for Web Push testing
    upsert_web_push_subscription(
        endpoint="https://push.example.com/sub1",
        p256dh="p256dh_1",
        auth="auth_1",
    )
    upsert_web_push_subscription(
        endpoint="https://push.example.com/sub2",
        p256dh="p256dh_2",
        auth="auth_2",
    )

    # Mock line_messaging.send_line_push to return True
    monkeypatch.setattr("obsidian_ai_hub.utils.line_messaging.send_line_push", lambda token, target, text: True)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.LINE_MESSAGING_TOKEN", "fake_token")
    monkeypatch.setattr("obsidian_ai_hub.utils.config.LINE_TARGET_ID", "fake_target")
    monkeypatch.setattr("obsidian_ai_hub.utils.config.OBSIDIAN_AI_HUB_WEB_URL", "http://localhost:3000")

    # Mock webpush in send_web_push_result: sub1 succeeds, sub2 fails
    def mock_webpush(subscription_info, **kwargs):
        if subscription_info["endpoint"] == "https://push.example.com/sub2":
            from pywebpush import WebPushException
            raise WebPushException("Push failed")

    monkeypatch.setattr("obsidian_ai_hub.notifications.adapters.web_push.webpush", mock_webpush)

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_run_999",
        relative_link="/hitl",
        category="action_required",
        title="【要確認】確認事項があります",
        body="HITLの確認依頼",
    )

    sent = publish_notification(event)
    assert sent is True  # LINE succeeded and Web Push partially succeeded

    # Verify inbox contents
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM notification_inbox WHERE target_id = 'hitl_run_999';")
    row = cursor.fetchone()
    conn.close()

    assert row is not None
    item = dict(row)
    assert item["line_status"] == "accepted"
    assert item["line_status_at"] is not None
    assert item["line_failure_reason"] is None
    assert item["web_push_status"] == "partial_accepted"
    assert item["web_push_status_at"] is not None
    assert item["web_push_failure_reason"] == "some_targets_failed"
    assert item["web_push_target_count"] == 2
    assert item["web_push_success_count"] == 1
    assert item["web_push_failure_count"] == 1
    assert item["ntfy_status"] == "skipped"
    assert item["ntfy_failure_reason"] == "channel_disabled"


def test_publisher_interruption_is_recorded_as_unknown(tmp_path, monkeypatch):
    """An exception after LINE starts cannot make any channel look skipped."""
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))
    update_notification_settings(line_enabled=True, line_action_required=True)
    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.send_line_push_result",
        lambda _event: (_ for _ in ()).throw(RuntimeError("transport stopped")),
    )

    sent = publish_notification(
        NotificationEvent(
            event_type="hitl",
            target_id="hitl_interrupted",
            relative_link="/hitl",
            category="action_required",
            title="interrupted",
            body="",
        )
    )

    assert sent is False
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT line_status, line_status_at, line_failure_reason, "
            "web_push_status, web_push_status_at, web_push_failure_reason, "
            "ntfy_status, ntfy_status_at, ntfy_failure_reason "
            "FROM notification_inbox WHERE target_id = 'hitl_interrupted'"
        ).fetchone()
    finally:
        conn.close()
    assert row["line_status"] == "unknown"
    assert row["line_failure_reason"] == "publisher_interrupted"
    assert row["line_status_at"] is not None
    assert row["web_push_status"] == "unknown"
    assert row["web_push_failure_reason"] == "publisher_interrupted"
    assert row["web_push_status_at"] is not None
    assert row["ntfy_status"] == "unknown"
    assert row["ntfy_failure_reason"] == "publisher_interrupted"
    assert row["ntfy_status_at"] is not None


def test_isolated_backend_scenario_contract(tmp_path, monkeypatch):
    """Contract: Event saved -> delivery attempted -> result recorded -> verified via Web API."""
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="127.0.0.1", port=0, token="test_token")
    client = TestClient(app, headers={"Authorization": "Bearer test_token"})

    # 1. Initially no notifications
    res = client.get("/api/v1/notifications")
    assert res.status_code == 200
    assert res.json()["total"] == 0

    res = client.get("/api/v1/notifications/unread-count")
    assert res.status_code == 200
    assert res.json()["unread_count"] == 0

    # 2. Publish an action_required event
    event1 = NotificationEvent(
        event_type="workflow",
        target_id="wf_run_001",
        relative_link="/workflows/runs/wf_run_001",
        category="action_required",
        title="【要対応】ワークフロー実行入力待ち",
        body="ワークフロー入力待ちです",
    )
    publish_notification(event1)

    # 3. Publish a failure event
    event2 = NotificationEvent(
        event_type="task",
        target_id="task_002",
        relative_link="/task-agent/task_002",
        category="failure",
        title="【失敗】タスク実行エラー",
        body="タスクが失敗しました",
    )
    publish_notification(event2)

    # 4. Check unread count
    res = client.get("/api/v1/notifications/unread-count")
    assert res.json()["unread_count"] == 2

    # 5. Check list with filtering and pagination
    res = client.get("/api/v1/notifications?status=unread")
    assert res.json()["total"] == 2
    items = res.json()["items"]
    assert items[0]["title"] == "【失敗】タスク実行エラー"
    assert items[1]["title"] == "【要対応】ワークフロー実行入力待ち"

    # Category filter
    res = client.get("/api/v1/notifications?category=failure")
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["target_id"] == "task_002"

    # 6. Detail retrieval and mark read
    ntf_id = items[0]["notification_id"]
    res = client.get(f"/api/v1/notifications/{ntf_id}")
    assert res.status_code == 200
    assert res.json()["read_at"] is None

    res = client.post(f"/api/v1/notifications/{ntf_id}/read")
    assert res.status_code == 200
    assert res.json()["read_at"] is not None

    # Unread count decreased
    res = client.get("/api/v1/notifications/unread-count")
    assert res.json()["unread_count"] == 1

    # Filter status=unread now returns 1 item
    res = client.get("/api/v1/notifications?status=unread")
    assert res.json()["total"] == 1


def test_mark_all_notifications_read_contract(tmp_path, monkeypatch):
    """Contract: read-all marks only unread rows, preserves read timestamps, is idempotent."""
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app
    from obsidian_ai_hub.notifications.store import (
        create_inbox_notification,
        get_inbox_notification,
    )

    app = create_app(host="127.0.0.1", port=0, token="test_token")
    client = TestClient(app, headers={"Authorization": "Bearer test_token"})

    def make_notification(title: str, target_id: str) -> str:
        return create_inbox_notification(
            NotificationEvent(
                event_type="workflow",
                target_id=target_id,
                relative_link=f"/workflows/runs/{target_id}",
                category="action_required",
                title=title,
                body="body",
            )
        )

    first_id = make_notification("first", "run_1")
    second_id = make_notification("second", "run_2")

    # Mark the first as read individually so its timestamp must survive read-all.
    res = client.post(f"/api/v1/notifications/{first_id}/read")
    assert res.status_code == 200
    original_read_at = res.json()["read_at"]
    assert original_read_at is not None

    # read-all updates only the remaining unread notification.
    res = client.post("/api/v1/notifications/read-all")
    assert res.status_code == 200
    assert res.json()["updated_count"] == 1

    assert get_inbox_notification(first_id)["read_at"] == original_read_at
    assert get_inbox_notification(second_id)["read_at"] is not None

    res = client.get("/api/v1/notifications/unread-count")
    assert res.json()["unread_count"] == 0

    # Re-running is a successful no-op.
    res = client.post("/api/v1/notifications/read-all")
    assert res.status_code == 200
    assert res.json()["updated_count"] == 0


def test_notification_api_endpoints(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="127.0.0.1", port=0, token="test_token")
    client = TestClient(app, headers={"Authorization": "Bearer test_token"})

    # 1. GET /api/v1/notifications/settings
    res = client.get("/api/v1/notifications/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["web_push_enabled"] is False
    assert data["ntfy_enabled"] is False
    assert data["ntfy_action_required"] is False
    assert data["ntfy_failure"] is False
    assert data["ntfy_configured"] is False

    # 2. PUT /api/v1/notifications/settings
    res = client.put(
        "/api/v1/notifications/settings",
        json={
            "web_push_enabled": True,
            "web_push_action_required": True,
            "ntfy_enabled": True,
            "ntfy_action_required": True,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["web_push_enabled"] is True
    assert data["web_push_action_required"] is True
    assert data["ntfy_enabled"] is True
    assert data["ntfy_action_required"] is True
    assert data["ntfy_failure"] is False

    # ntfy is configured only when NTFY_TOPIC is set.
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")
    res = client.get("/api/v1/notifications/settings")
    assert res.status_code == 200
    assert res.json()["ntfy_configured"] is True

    monkeypatch.setattr(config, "NTFY_TOPIC", "invalid topic!")
    res = client.get("/api/v1/notifications/settings")
    assert res.status_code == 200
    assert res.json()["ntfy_configured"] is False
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")

    # 3. POST /api/v1/notifications/ntfy-test
    monkeypatch.setattr(
        "obsidian_ai_hub.web.routes.notifications.send_ntfy_result",
        lambda _event: "sent",
    )
    res = client.post("/api/v1/notifications/ntfy-test")
    assert res.status_code == 200
    assert res.json()["status"] == "sent"

    # 4. GET /api/v1/notifications/vapid-public-key
    res = client.get("/api/v1/notifications/vapid-public-key")
    assert res.status_code == 200
    assert "vapid_public_key" in res.json()

    # 5. POST /api/v1/notifications/subscriptions
    res = client.post(
        "/api/v1/notifications/subscriptions",
        json={
            "endpoint": "https://push.example.com/send/sub1",
            "p256dh": "key_p256dh",
            "auth": "key_auth",
            "user_agent": "Mozilla/5.0",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["endpoint_domain"] == "push.example.com"
    assert "p256dh" not in data
    assert "auth" not in data

    # 6. GET /api/v1/notifications/subscriptions
    res = client.get("/api/v1/notifications/subscriptions")
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    assert data[0]["endpoint_domain"] == "push.example.com"

    # 7. DELETE /api/v1/notifications/subscriptions
    sub_id = data[0]["subscription_id"]
    res = client.delete(f"/api/v1/notifications/subscriptions?subscription_id={sub_id}")
    assert res.status_code == 204

    res = client.get("/api/v1/notifications/subscriptions")
    assert res.status_code == 200
    assert len(res.json()) == 0


def test_notification_api_requires_bearer_token(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    from fastapi.testclient import TestClient
    from obsidian_ai_hub.web.app import create_app

    app = create_app(host="0.0.0.0", port=0, token="secret-token")
    client = TestClient(app)

    res = client.get("/api/v1/notifications/settings")
    assert res.status_code == 401

    res = client.get(
        "/api/v1/notifications/settings",
        headers={"Authorization": "Bearer secret-token"},
    )
    assert res.status_code == 200


def test_migration_v96_reminder_category(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA user_version;")
        assert cursor.fetchone()[0] >= 96

        cursor.execute(
            "SELECT web_push_reminder, line_reminder, ntfy_reminder "
            "FROM notification_settings WHERE id = 1;"
        )
        settings = cursor.fetchone()
        assert settings["web_push_reminder"] == 0
        assert settings["line_reminder"] == 0
        assert settings["ntfy_reminder"] == 0

        # The rebuilt inbox accepts the new category and keeps rejecting others.
        conn.execute(
            """
            INSERT INTO notification_inbox (
                notification_id, event_type, target_id, category, title, body,
                relative_link, created_at, read_at, web_push_status, web_push_status_at,
                web_push_target_count, web_push_success_count, web_push_failure_count,
                line_status, line_status_at, ntfy_status, ntfy_status_at
            ) VALUES ('ntf_reminder', 'healthcare_import', 'himp_1', 'reminder', 't', '',
                      '/healthcare', '2026-12-01T00:00:00+00:00', NULL, 'skipped',
                      '2026-12-01T00:00:00+00:00', 0, 0, 0, 'skipped',
                      '2026-12-01T00:00:00+00:00', 'pending', NULL);
            """
        )
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO notification_inbox (
                    notification_id, event_type, target_id, category, title, body,
                    relative_link, created_at, web_push_status, web_push_status_at,
                    line_status, line_status_at
                ) VALUES ('ntf_bogus', 'x', 'x', 'bogus', 't', '', '/x',
                          '2026-12-01T00:00:00+00:00', 'skipped', NULL, 'skipped', NULL);
                """
            )
    finally:
        conn.close()


def test_publisher_reminder_category_is_persisted(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    event = NotificationEvent(
        event_type="healthcare_import",
        target_id="himp_1",
        relative_link="/healthcare",
        category="reminder",
        title="【ヘルスケア】30日以上取り込んでいません",
        body="最終取込 11/01 / 41日経過",
    )

    result = publish_notification_result(event)
    assert result.inbox_created is True
    # No channel is enabled by default, so nothing is delivered externally.
    assert result.delivered is False

    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT category, line_status FROM notification_inbox").fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0]["category"] == "reminder"
    assert rows[0]["line_status"] == "skipped"


def test_reminder_setting_round_trip(tmp_path, monkeypatch):
    test_db = tmp_path / "test_memory.sqlite3"
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(test_db))

    updated = update_notification_settings(
        web_push_enabled=True,
        web_push_reminder=True,
        ntfy_reminder=True,
    )
    assert updated["web_push_reminder"] is True
    assert updated["ntfy_reminder"] is True
    assert updated["line_reminder"] is False

    stored = get_notification_settings()
    assert stored["web_push_reminder"] is True
    assert stored["web_push_action_required"] is False


def test_notification_event_click_link_includes_notification_id_and_keeps_stored_link():
    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl?run_id=abc#top",
        category="action_required",
        title="title",
        body="",
        notification_id="ntf_click01",
    )

    assert (
        event.click_relative_link()
        == "/hitl?run_id=abc&notification_id=ntf_click01#top"
    )
    assert event.relative_link == "/hitl?run_id=abc#top"
    assert (
        "https://hub.example.com/hitl?run_id=abc&notification_id=ntf_click01#top"
        in event.format_line_text("https://hub.example.com")
    )


def test_publisher_delivery_link_uses_created_notification_id(monkeypatch):
    update_notification_settings(ntfy_enabled=True, ntfy_action_required=True)
    captured = {}

    def fake_send(event):
        captured["event"] = event
        return "sent"

    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.publisher.send_ntfy_result",
        fake_send,
    )
    result = publish_notification_result(
        NotificationEvent(
            event_type="hitl",
            target_id="hitl_publish_link",
            relative_link="/hitl?run_id=abc",
            category="action_required",
            title="title",
            body="",
        )
    )

    assert result.delivered is True
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT notification_id, relative_link FROM notification_inbox "
            "WHERE target_id = 'hitl_publish_link';"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["relative_link"] == "/hitl?run_id=abc"
    assert captured["event"].notification_id == row["notification_id"]
    assert captured["event"].click_relative_link() == (
        f"/hitl?run_id=abc&notification_id={row['notification_id']}"
    )


def test_ntfy_adapter_uses_click_link_with_notification_id(monkeypatch):
    monkeypatch.setattr(config, "NTFY_TOPIC", "test_topic")
    monkeypatch.setattr(config, "NTFY_URL", "https://ntfy.example.com")
    monkeypatch.setattr(config, "NTFY_TOKEN", "")
    monkeypatch.setattr(config, "OBSIDIAN_AI_HUB_WEB_URL", "https://hub.example.com")

    captured = {}

    class FakeResponse:
        status_code = 200

    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.adapters.ntfy.httpx.post",
        fake_post,
    )

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl?run_id=abc",
        category="action_required",
        title="title",
        body="",
        notification_id="ntf_click02",
    )

    assert send_ntfy_result(event) == "sent"
    expected = "https://hub.example.com/hitl?run_id=abc&notification_id=ntf_click02"
    assert captured["json"]["click"] == expected
    assert expected in captured["json"]["message"]


def test_web_push_payload_uses_click_link_with_notification_id(monkeypatch):
    monkeypatch.setattr(config, "WEB_PUSH_VAPID_PUBLIC_KEY", "pub")
    monkeypatch.setattr(config, "WEB_PUSH_VAPID_PRIVATE_KEY", "priv")
    monkeypatch.setattr(config, "WEB_PUSH_VAPID_SUBJECT", "mailto:test@example.com")
    captured = {}

    def fake_webpush(subscription_info, **kwargs):
        captured["payload"] = json.loads(kwargs["data"])

    monkeypatch.setattr(
        "obsidian_ai_hub.notifications.adapters.web_push.webpush",
        fake_webpush,
    )

    from obsidian_ai_hub.notifications.adapters.web_push import send_web_push_result

    event = NotificationEvent(
        event_type="hitl",
        target_id="hitl_1",
        relative_link="/hitl?run_id=abc",
        category="action_required",
        title="title",
        body="",
        notification_id="ntf_click03",
    )
    result = send_web_push_result(
        event,
        [
            {
                "endpoint": "https://push.example.com/sub1",
                "p256dh": "key",
                "auth": "auth",
            }
        ],
    )

    assert result["success_count"] == 1
    assert captured["payload"]["relative_link"] == (
        "/hitl?run_id=abc&notification_id=ntf_click03"
    )
