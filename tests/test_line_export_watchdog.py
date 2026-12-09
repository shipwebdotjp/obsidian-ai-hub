from __future__ import annotations

from datetime import datetime, timedelta, timezone

import json

from obsidian_ai_hub.line.export_watchdog import (
    Decision,
    evaluate,
    main,
    should_notify,
    update_success_state,
)

NOW = datetime(2026, 12, 5, 19, 0, tzinfo=timezone.utc)


def iso(delta: timedelta = timedelta()) -> str:
    return (NOW + delta).isoformat()


def make_run(**overrides):
    run = {
        "schema_version": 1,
        "job": "line_export",
        "run_id": "run-1",
        "attempt": 1,
        "started_at": iso(timedelta(minutes=-10)),
        "finished_at": iso(),
        "status": "failed",
        "failure_class": "transient",
        "reason": "TimeoutError: axhelper select_tab timed out",
        "done_rooms": 0,
        "failed_rooms": 1,
        "line_version": "26.6.0",
    }
    run.update(overrides)
    return run


def make_inv(**overrides):
    inv = {
        "run_id": "run-1",
        "attempt": 1,
        "started_at": iso(timedelta(minutes=-10)),
        "finished_at": iso(),
        "exit_code": 0,
    }
    inv.update(overrides)
    return inv


def make_state(**overrides):
    state = {"first_seen_at": iso(timedelta(days=-2))}
    state.update(overrides)
    return state


def test_fresh_transient_failure_waits_for_retry():
    decision = evaluate(NOW, make_run(), make_inv(), make_state())
    assert decision is None


def test_retry_exhausted_notifies():
    decision = evaluate(
        NOW,
        make_run(attempt=2),
        make_inv(attempt=2),
        make_state(),
    )
    assert decision is not None
    assert decision.kind == "retry_exhausted"


def test_partial_after_retry_notifies():
    decision = evaluate(
        NOW,
        make_run(attempt=2, status="partial", done_rooms=3, failed_rooms=1),
        make_inv(attempt=2),
        make_state(),
    )
    assert decision is not None
    assert decision.kind == "retry_exhausted"
    assert "失敗1部屋" in decision.body


def test_action_required_notifies_without_waiting_for_retry():
    decision = evaluate(
        NOW,
        make_run(failure_class="action_required", reason="画面収録の権限がありません"),
        make_inv(),
        make_state(),
    )
    assert decision is not None
    assert decision.kind == "action_required"
    assert decision.category == "action_required"


def test_stale_success_notifies():
    old = iso(timedelta(hours=-49))
    decision = evaluate(
        NOW,
        make_run(status="success", finished_at=old, failed_rooms=0),
        make_inv(finished_at=old),
        make_state(last_success_at=old),
    )
    assert decision is not None
    assert decision.kind == "stale"
    assert "48時間" in decision.title


def test_success_within_48_hours_does_not_notify():
    old = iso(timedelta(hours=-47))
    decision = evaluate(
        NOW,
        make_run(status="success", finished_at=old, failed_rooms=0),
        make_inv(finished_at=old),
        make_state(last_success_at=old),
    )
    assert decision is None


def test_recent_success_does_not_notify():
    decision = evaluate(
        NOW,
        make_run(status="success", finished_at=iso(timedelta(hours=-1)), failed_rooms=0),
        make_inv(finished_at=iso(timedelta(hours=-1))),
        make_state(last_success_at=iso(timedelta(hours=-1))),
    )
    assert decision is None


def test_running_too_long_notifies():
    decision = evaluate(
        NOW,
        make_run(status="running", started_at=iso(timedelta(hours=-4)), finished_at=None),
        None,
        make_state(),
    )
    assert decision is not None
    assert decision.kind == "stuck"


def test_running_recent_does_not_notify():
    decision = evaluate(
        NOW,
        make_run(status="running", started_at=iso(timedelta(hours=-1)), finished_at=None),
        None,
        make_state(),
    )
    assert decision is None


def test_transient_failure_waits_six_hours_for_sleep_or_busy_runner():
    decision = evaluate(
        NOW,
        make_run(finished_at=iso(timedelta(hours=-3))),
        make_inv(finished_at=iso(timedelta(hours=-3))),
        make_state(last_success_at=iso(timedelta(hours=-4))),
    )
    assert decision is None


def test_retry_missing_notifies_after_grace():
    decision = evaluate(
        NOW,
        make_run(finished_at=iso(timedelta(hours=-7))),
        make_inv(finished_at=iso(timedelta(hours=-7))),
        make_state(last_success_at=iso(timedelta(hours=-8))),
    )
    assert decision is not None
    assert decision.kind == "retry_missing"


def test_crash_first_attempt_waits_for_retry():
    decision = evaluate(
        NOW,
        None,
        make_inv(exit_code=1),
        make_state(last_success_at=iso(timedelta(hours=-1))),
    )
    assert decision is None


def test_crash_after_retry_notifies():
    decision = evaluate(
        NOW,
        None,
        make_inv(exit_code=1, attempt=2),
        make_state(last_success_at=iso(timedelta(hours=-1))),
    )
    assert decision is not None
    assert decision.kind == "retry_exhausted"
    assert "異常終了" in decision.body


def test_same_run_uses_run_failure_class_over_crash():
    decision = evaluate(
        NOW,
        make_run(failure_class="action_required", attempt=1),
        make_inv(exit_code=1),
        make_state(),
    )
    assert decision is not None
    assert decision.kind == "action_required"


def test_no_history_becomes_stale_after_first_seen():
    decision = evaluate(
        NOW,
        None,
        None,
        make_state(first_seen_at=iso(timedelta(hours=-49))),
    )
    assert decision is not None
    assert decision.kind == "stale"


def test_new_success_resets_notification_dedupe():
    state = make_state(
        last_notified_key="retry_exhausted:timeout",
        last_notified_at=iso(timedelta(hours=-1)),
    )
    update_success_state(
        make_run(status="success", finished_at=iso(timedelta(minutes=-10))),
        state,
    )
    assert state["last_notified_key"] is None
    assert state["last_notified_at"] is None
    assert state["last_success_at"] == iso(timedelta(minutes=-10))


def test_old_success_does_not_reset_notification_dedupe():
    old_finished = iso(timedelta(hours=-27))
    state = make_state(
        last_notified_key="stale:no-success",
        last_notified_at=iso(timedelta(hours=-1)),
    )
    update_success_state(make_run(status="success", finished_at=old_finished), state)
    assert state["last_notified_key"] == "stale:no-success"
    assert state["last_notified_at"] is not None


def test_main_publishes_once_and_dedupes(tmp_path, monkeypatch):
    import obsidian_ai_hub.notifications as notifications

    calls = []
    monkeypatch.setattr(
        notifications,
        "publish_notification_result",
        lambda event: calls.append(event)
        or notifications.NotificationPublishResult(inbox_created=True, delivered=True),
    )

    data = tmp_path / "data"
    data.mkdir()
    state_path = tmp_path / "state.json"
    (data / "last_run.json").write_text(
        json.dumps(
            make_run(
                attempt=2,
                reason="TimeoutError: axhelper select_tab timed out",
            )
        ),
        encoding="utf-8",
    )
    (data / "last_invocation.json").write_text(
        json.dumps(make_inv(attempt=2, exit_code=1)),
        encoding="utf-8",
    )

    args = ["--data-dir", str(data), "--state-path", str(state_path)]
    assert main(args) == 0
    assert len(calls) == 1
    assert calls[0].event_type == "line_export"
    assert "再実行でも失敗" in calls[0].title

    # 同じ原因は24時間以内なら再通知しない。
    assert main(args) == 0
    assert len(calls) == 1

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["last_notified_key"].startswith("retry_exhausted:")


def test_main_dry_run_does_not_publish_or_save(tmp_path, monkeypatch):
    import obsidian_ai_hub.notifications as notifications

    calls = []
    monkeypatch.setattr(
        notifications,
        "publish_notification_result",
        lambda event: calls.append(event)
        or notifications.NotificationPublishResult(inbox_created=True, delivered=True),
    )

    data = tmp_path / "data"
    data.mkdir()
    state_path = tmp_path / "state.json"
    (data / "last_run.json").write_text(
        json.dumps(make_run(attempt=2)), encoding="utf-8"
    )
    (data / "last_invocation.json").write_text(
        json.dumps(make_inv(attempt=2, exit_code=1)), encoding="utf-8"
    )

    args = ["--data-dir", str(data), "--state-path", str(state_path), "--dry-run"]
    assert main(args) == 0
    assert calls == []
    assert not state_path.exists()


def _write_failed_run(data, state_path):
    data.mkdir()
    (data / "last_run.json").write_text(
        json.dumps(make_run(attempt=2)), encoding="utf-8"
    )
    (data / "last_invocation.json").write_text(
        json.dumps(make_inv(attempt=2, exit_code=1)), encoding="utf-8"
    )
    return ["--data-dir", str(data), "--state-path", str(state_path)]


def test_main_retries_when_inbox_creation_failed(tmp_path, monkeypatch):
    import obsidian_ai_hub.notifications as notifications

    calls = []
    monkeypatch.setattr(
        notifications,
        "publish_notification_result",
        lambda event: calls.append(event)
        or notifications.NotificationPublishResult(inbox_created=False, delivered=False),
    )

    data = tmp_path / "data"
    state_path = tmp_path / "state.json"
    args = _write_failed_run(data, state_path)

    assert main(args) == 1
    assert len(calls) == 1
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved.get("last_notified_key") is None

    # 受信箱にすら残っていないので、次の実行で再試行する。
    assert main(args) == 1
    assert len(calls) == 2


def test_main_dedupes_when_inbox_created_but_delivery_failed(tmp_path, monkeypatch):
    import obsidian_ai_hub.notifications as notifications

    calls = []
    monkeypatch.setattr(
        notifications,
        "publish_notification_result",
        lambda event: calls.append(event)
        or notifications.NotificationPublishResult(inbox_created=True, delivered=False),
    )

    data = tmp_path / "data"
    state_path = tmp_path / "state.json"
    args = _write_failed_run(data, state_path)

    assert main(args) == 0
    assert len(calls) == 1
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["last_notified_key"].startswith("retry_exhausted:")

    # 受信箱には残っているので、外部配信失敗で受信箱を重複させない。
    assert main(args) == 0
    assert len(calls) == 1


def test_dedupe_window():
    decision = Decision(
        kind="retry_exhausted",
        title="t",
        body="b",
        category="failure",
        key="retry_exhausted:timeout",
    )
    recent = make_state(
        last_notified_key=decision.key,
        last_notified_at=iso(timedelta(hours=-1)),
    )
    assert should_notify(decision, recent, NOW) is False
    old = make_state(
        last_notified_key=decision.key,
        last_notified_at=iso(timedelta(hours=-25)),
    )
    assert should_notify(decision, old, NOW) is True
    assert should_notify(decision, recent, NOW, force=True) is True


def test_stale_notifies_once_per_episode():
    decision = Decision(
        kind="stale",
        title="t",
        body="b",
        category="failure",
        key="stale:no-success",
    )
    success = iso(timedelta(hours=-50))
    state = make_state(last_success_at=success, last_stale_for=success)
    # 同じ停滞のあいだは、どれだけ経っても一度しか鳴らさない。
    assert should_notify(decision, state, NOW) is False
    # 他の通知が割り込んでも（last_notified_key が上書きされても）鳴らさない。
    state["last_notified_key"] = "retry_exhausted:timeout"
    state["last_notified_at"] = iso(timedelta(minutes=-5))
    assert should_notify(decision, state, NOW) is False
    # 成功して停滞が変われば、次の停滞は鳴らす。
    state["last_success_at"] = iso(timedelta(hours=-1))
    assert should_notify(decision, state, NOW) is True
