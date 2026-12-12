from __future__ import annotations

from datetime import datetime, timedelta, timezone

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.healthcare import import_watchdog as watchdog

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


def _import_finished_days_ago(days: int, import_id: str = "himp_watchdog") -> dict:
    return {
        "import_id": import_id,
        "finished_at": (NOW - timedelta(days=days)).isoformat(),
    }


def test_no_import_within_grace_does_not_notify():
    state = {"first_seen_at": (NOW - timedelta(days=10)).isoformat()}
    decision = watchdog.evaluate(
        NOW, None, state, stale_after_days=30
    )
    assert decision is None


def test_no_import_after_grace_notifies_as_reminder():
    state = {"first_seen_at": (NOW - timedelta(days=31)).isoformat()}
    decision = watchdog.evaluate(NOW, None, state, stale_after_days=30)
    assert decision is not None
    assert decision.category == "reminder"
    assert decision.key == "stale:no-import"


def test_recent_import_does_not_notify():
    last = _import_finished_days_ago(29)
    decision = watchdog.evaluate(NOW, last, {}, stale_after_days=30)
    assert decision is None


def test_stale_import_notifies_with_success_import_key():
    last = _import_finished_days_ago(40, import_id="himp_stale")
    decision = watchdog.evaluate(NOW, last, {}, stale_after_days=30)
    assert decision is not None
    assert decision.category == "reminder"
    assert decision.key == "stale:himp_stale"
    assert "40日経過" in decision.body


def test_naive_timestamp_is_read_as_local_time():
    # health_imports.finished_at is written by datetime.now().isoformat()
    naive = (NOW - timedelta(days=40)).replace(tzinfo=None).isoformat()
    decision = watchdog.evaluate(
        NOW, {"import_id": "himp_naive", "finished_at": naive}, {}, stale_after_days=30
    )
    assert decision is not None
    assert decision.key == "stale:himp_naive"


def test_one_notification_per_staleness_episode():
    last = _import_finished_days_ago(40, import_id="himp_once")
    decision = watchdog.evaluate(NOW, last, {}, stale_after_days=30)
    assert decision is not None

    state: dict = {}
    assert watchdog.should_notify(decision, state) is True
    state["last_stale_for"] = decision.key
    assert watchdog.should_notify(decision, state) is False
    assert watchdog.should_notify(decision, state, force=True) is True


def test_new_successful_import_clears_suppression():
    last = _import_finished_days_ago(40, import_id="himp_old")
    decision = watchdog.evaluate(NOW, last, {}, stale_after_days=30)
    state = {"last_stale_for": decision.key}

    watchdog.update_success_state(
        {"import_id": "himp_new", "finished_at": NOW.isoformat()}, state
    )
    assert state["last_success_import_id"] == "himp_new"
    assert state["last_stale_for"] is None

    assert watchdog.should_notify(decision, state) is True


def test_watchdog_publishes_reminder_once_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_SQLITE_PATH", str(tmp_path / "memory.sqlite3"))
    state_path = tmp_path / "watchdog_state.json"
    finished_at = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    monkeypatch.setattr(
        watchdog,
        "get_last_successful_import",
        lambda **_: {"import_id": "himp_e2e", "finished_at": finished_at},
    )

    assert watchdog.main(["--state-path", str(state_path)]) == 0

    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT category, event_type, target_id FROM notification_inbox"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0]["category"] == "reminder"
    assert rows[0]["event_type"] == "healthcare_import"
    assert rows[0]["target_id"] == "himp_e2e"

    # A second run for the same staleness episode must not duplicate the inbox row.
    assert watchdog.main(["--state-path", str(state_path)]) == 0
    conn = get_db_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM notification_inbox").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
