from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from obsidian_ai_hub.activity.sampler import (
    build_sample,
    run_sampler,
    sample_path,
    select_frontmost_window,
    should_emit,
)

JST = ZoneInfo("Asia/Tokyo")


def _sample(
    moment: datetime,
    *,
    app_name: str = "Code",
    window_title: str = "sampler.py",
    window_id: int = 1,
    idle_seconds: float = 1.0,
    is_locked: bool = False,
) -> dict:
    return build_sample(
        sampled_at=moment,
        app_name=app_name,
        window_title=window_title,
        window_id=window_id,
        window_bounds={"X": 0, "Y": 0, "Width": 100, "Height": 100},
        owner_pid=123,
        idle_seconds=idle_seconds,
        is_locked=is_locked,
        input_event_count=1000,
        screen_count=1,
    )


def test_build_sample_uses_offset_iso_timestamp():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    sample = _sample(moment)
    assert sample["sampled_at"] == "2026-12-06T10:00:00+09:00"
    assert sample["app_name"] == "Code"
    assert sample["is_locked"] is False


def test_should_emit_on_context_change():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment)
    current = _sample(moment + timedelta(seconds=5), app_name="Safari")
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
    )


def test_should_emit_on_window_title_change():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment)
    current = _sample(moment + timedelta(seconds=5), window_title="other.py")
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
    )


def test_should_emit_on_lock_change():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment, is_locked=False)
    current = _sample(moment + timedelta(seconds=5), is_locked=True)
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
    )


def test_should_emit_on_idle_transition():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment, idle_seconds=59)
    current = _sample(moment + timedelta(seconds=5), idle_seconds=61)
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
        idle_transition_seconds=60,
    )


def test_should_not_emit_same_context_before_heartbeat():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment)
    current = _sample(moment + timedelta(seconds=20))
    assert not should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
        idle_transition_seconds=60,
    )


def test_should_emit_at_heartbeat():
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)
    previous = _sample(moment)
    current = _sample(moment + timedelta(seconds=31))
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
        idle_transition_seconds=60,
    )


def test_should_emit_at_heartbeat_when_last_emit_has_microseconds():
    moment = datetime(2026, 12, 6, 10, 0, 0, 900000, tzinfo=JST)
    previous = _sample(moment.replace(microsecond=0))
    current = _sample(moment.replace(microsecond=0) + timedelta(seconds=30))
    assert should_emit(
        previous,
        current,
        last_emitted_at=moment,
        heartbeat_seconds=30,
        idle_transition_seconds=60,
    )


def test_run_sampler_rejects_non_positive_interval(tmp_path):
    with pytest.raises(ValueError):
        run_sampler(output_dir=tmp_path, interval_seconds=0, once=True)


def _window(
    owner: str,
    pid: int,
    title: str | None,
    *,
    layer: int = 0,
    alpha: float = 1.0,
    width: float = 1200.0,
    height: float = 800.0,
    window_id: int = 1,
) -> dict:
    return {
        "window_id": window_id,
        "owner_name": owner,
        "owner_pid": pid,
        "window_title": title,
        "layer": layer,
        "alpha": alpha,
        "bounds": {"Width": width, "Height": height},
    }


def test_select_frontmost_window_skips_system_and_tiny_helper_windows():
    windows = [
        _window("コントロールセンター", 1, "FocusModes", layer=25),
        _window("LINE", 2, "", width=1.0, height=1.0),
        _window("Orca", 3, "Orca", window_id=10),
    ]

    selected = select_frontmost_window(windows)

    assert selected is not None
    assert selected["window_id"] == 10
    assert selected["owner_name"] == "Orca"


def test_select_frontmost_window_uses_titled_sibling_of_same_process():
    windows = [
        _window("Obsidian", 4, None, window_id=20, width=500, height=400),
        _window("Obsidian", 4, "note.md", window_id=21),
    ]

    selected = select_frontmost_window(windows)

    assert selected is not None
    assert selected["window_id"] == 21
    assert selected["window_title"] == "note.md"


def test_select_frontmost_window_returns_none_without_normal_window():
    windows = [
        _window("コントロールセンター", 1, "Sound", layer=25),
        _window("LINE", 2, "", width=1.0, height=1.0),
    ]

    assert select_frontmost_window(windows) is None


def test_run_sampler_once_writes_one_row(tmp_path):
    moment = datetime(2026, 12, 6, 10, 0, tzinfo=JST)

    def provider(now: datetime) -> dict:
        return _sample(now)

    emitted = run_sampler(
        output_dir=tmp_path,
        once=True,
        sample_provider=provider,
        now_provider=lambda: moment,
    )

    assert emitted == 1
    path = sample_path(tmp_path, "2026-12-06")
    assert path.exists()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
