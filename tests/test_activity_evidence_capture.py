from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from obsidian_ai_hub.activity import evidence

JST = timezone(timedelta(hours=9))
BASE = datetime(2026, 11, 20, 9, 0, tzinfo=JST)


def _sample(**overrides):
    sample = {
        "sampled_at": BASE.isoformat(timespec="seconds"),
        "app_name": "Code",
        "window_title": "main.py",
        "window_id": 7,
        "window_bounds": {"X": 100, "Y": 100, "Width": 1200, "Height": 800},
        "owner_pid": 10,
        "screen_count": 2,
        "_evidence_trigger": "context_change",
    }
    sample.update(overrides)
    return sample


def test_capture_uses_focused_window_only(tmp_path):
    calls: list[tuple[Path, int, int | None]] = []

    def fake_capture(path: Path, display: int = 1, window_id=None):
        calls.append((path, display, window_id))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake image")
        return str(path)

    ocr_paths: list[str] = []
    collector = evidence.EvidenceCollector(
        tmp_path / "evidence",
        tmp_path / "shots",
        capture_fn=fake_capture,
        ocr_fn=lambda path: (ocr_paths.append(path), [("hello", 0.9)])[1],
        clipboard_fn=lambda: None,
        display_fn=lambda _sample: 2,
    )
    record = collector.capture(_sample())

    assert record is not None
    assert len(calls) == 1
    path, display, window_id = calls[0]
    assert window_id == 7
    assert path.name == "2026-11-20_09-00-00_win.jpg"
    assert record["capture_scope"] == "window"
    assert record["screenshot_paths"] == [str(path)]
    assert ocr_paths == [str(path)]
    assert record["ocr_text"] == "hello"


def test_capture_falls_back_to_focused_display_on_window_failure(tmp_path):
    calls: list[tuple[Path, int, int | None]] = []

    def fake_capture(path: Path, display: int = 1, window_id=None):
        calls.append((path, display, window_id))
        if window_id is not None:
            path.write_bytes(b"partial")
            raise RuntimeError("window capture failed")
        path.write_bytes(b"display image")
        return str(path)

    collector = evidence.EvidenceCollector(
        tmp_path / "evidence",
        tmp_path / "shots",
        capture_fn=fake_capture,
        ocr_fn=lambda _path: [],
        clipboard_fn=lambda: None,
        display_fn=lambda _sample: 2,
    )
    record = collector.capture(_sample())

    assert record is not None
    assert [(display, window_id) for _path, display, window_id in calls] == [
        (1, 7),
        (2, None),
    ]
    window_path, _display, _window_id = calls[0]
    display_path, _display, _window_id = calls[1]
    assert not window_path.exists()  # partial window capture removed
    assert display_path.name == "2026-11-20_09-00-00_d2.jpg"
    assert record["capture_scope"] == "display_fallback"
    assert record["screenshot_paths"] == [str(display_path)]


def test_capture_removes_partial_display_capture_on_failure(tmp_path):
    def failing_capture(path: Path, display: int = 1, window_id=None):
        path.write_bytes(b"partial")
        raise RuntimeError("capture failed")

    collector = evidence.EvidenceCollector(
        tmp_path / "evidence",
        tmp_path / "shots",
        capture_fn=failing_capture,
        ocr_fn=lambda _path: [],
        clipboard_fn=lambda: None,
        display_fn=lambda _sample: 2,
    )
    record = collector.capture(_sample(window_id=None))

    assert record is not None
    assert record["screenshot_paths"] == []
    assert record["capture_scope"] is None
    assert not list((tmp_path / "shots").rglob("*.jpg"))


def test_capture_without_window_id_uses_display_directly(tmp_path):
    calls: list[tuple[Path, int, int | None]] = []

    def fake_capture(path: Path, display: int = 1, window_id=None):
        calls.append((path, display, window_id))
        path.write_bytes(b"display image")
        return str(path)

    collector = evidence.EvidenceCollector(
        tmp_path / "evidence",
        tmp_path / "shots",
        capture_fn=fake_capture,
        ocr_fn=lambda _path: [],
        clipboard_fn=lambda: None,
        display_fn=lambda _sample: 3,
    )
    record = collector.capture(_sample(window_id=None, window_bounds=None))

    assert record is not None
    assert len(calls) == 1
    assert calls[0][1] == 3 and calls[0][2] is None
    assert record["screenshot_paths"][0].endswith("_d3.jpg")
    assert record["capture_scope"] == "display_fallback"


def test_display_for_window_bounds_selects_containing_display():
    frames = [
        (1, 0.0, 0.0, 1512.0, 982.0),
        (2, -3440.0, 166.0, 3440.0, 1440.0),
    ]
    assert (
        evidence._display_for_window_bounds(
            {"X": 100, "Y": 100, "Width": 800, "Height": 600}, frames
        )
        == 1
    )
    assert (
        evidence._display_for_window_bounds(
            {"X": -3000, "Y": 500, "Width": 800, "Height": 600}, frames
        )
        == 2
    )
    assert evidence._display_for_window_bounds(None, frames) == 1
    assert (
        evidence._display_for_window_bounds(
            {"X": 9999, "Y": 9999, "Width": 100, "Height": 100}, frames
        )
        == 1
    )
