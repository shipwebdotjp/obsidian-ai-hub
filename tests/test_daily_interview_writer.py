"""append_block_once: marker-guarded daily-note block appends."""

from __future__ import annotations

import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

from obsidian_ai_hub.utils import daily_note_writer

HEADER = "## 🗣️ 日次インタビュー"
MARKER = "<!-- daily-interview:2026-12-17 -->"
LINES = ["- 質問: テスト質問", "  - 回答: テスト回答"]


def _write_template(tmp_path: Path, monkeypatch) -> Path:
    template = tmp_path / "daily-template.md"
    template.write_text("# Daily\n## 📝メモ\n\n## 📍今日の移動\n", encoding="utf-8")
    monkeypatch.setattr(daily_note_writer.config, "TEMPLATE_PATH", template)
    return template


def test_append_block_once_creates_from_template_and_writes_once(
    tmp_path, monkeypatch
):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "daily" / "2026" / "12" / "2026-12-17.md"

    written = daily_note_writer.append_block_once(
        daily_file, HEADER, MARKER, LINES
    )

    assert written is True
    content = daily_file.read_text(encoding="utf-8")
    assert "# Daily" in content
    assert HEADER in content
    assert MARKER in content
    assert "- 質問: テスト質問" in content
    assert "  - 回答: テスト回答" in content
    assert stat.S_IMODE(daily_file.stat().st_mode) == 0o644


def test_append_block_once_returns_false_when_marker_exists(tmp_path, monkeypatch):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    original = (
        "# Daily\n"
        "## 📝メモ\n"
        f"{HEADER}\n"
        f"{MARKER}\n"
        "- 質問: 既存\n"
    )
    daily_file.write_text(original, encoding="utf-8")

    written = daily_note_writer.append_block_once(
        daily_file, HEADER, MARKER, LINES
    )

    assert written is False
    assert daily_file.read_text(encoding="utf-8") == original
    assert daily_file.read_text(encoding="utf-8").count(MARKER) == 1


def test_append_block_once_preserves_existing_file_mode(tmp_path, monkeypatch):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")
    daily_file.chmod(0o640)

    assert daily_note_writer.append_block_once(daily_file, HEADER, MARKER, LINES)

    assert stat.S_IMODE(daily_file.stat().st_mode) == 0o640


def test_append_block_once_uses_bounded_lock_and_raises_when_busy(
    tmp_path, monkeypatch
):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    captured: dict[str, float] = {}
    original_lock = daily_note_writer._daily_note_lock

    @contextmanager
    def wrapped_lock(file, *, timeout_seconds=0.0):
        captured["timeout_seconds"] = timeout_seconds
        with original_lock(file, timeout_seconds=timeout_seconds):
            yield

    monkeypatch.setattr(daily_note_writer, "_daily_note_lock", wrapped_lock)

    with original_lock(daily_file, timeout_seconds=0.0):
        ticks = iter([0.0, 100.0])
        monkeypatch.setattr(
            daily_note_writer.time, "monotonic", lambda: next(ticks, 1000.0)
        )
        monkeypatch.setattr(daily_note_writer.time, "sleep", lambda _seconds: None)
        with pytest.raises(daily_note_writer.DailyNoteBusy):
            daily_note_writer.append_block_once(daily_file, HEADER, MARKER, LINES)

    assert captured["timeout_seconds"] == 10.0
    # The failed append left the note untouched.
    assert daily_file.read_text(encoding="utf-8") == "# Daily\n## 📝メモ\n"


def test_append_block_once_leaves_file_and_no_temp_on_replace_failure(
    tmp_path, monkeypatch
):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    original = "# Daily\n## 📝メモ\n"
    daily_file.write_text(original, encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(daily_note_writer.os, "replace", fail_replace)

    with pytest.raises(OSError):
        daily_note_writer.append_block_once(daily_file, HEADER, MARKER, LINES)

    assert daily_file.read_text(encoding="utf-8") == original
    assert list(daily_file.parent.glob("*.tmp")) == []
