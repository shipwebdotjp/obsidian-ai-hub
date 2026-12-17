"""Locked daily-note writer: template creation, appends, contention."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from obsidian_ai_hub.utils import daily_note_writer

JST = timezone(timedelta(hours=9))


def _write_template(tmp_path: Path, monkeypatch) -> Path:
    template = tmp_path / "daily-template.md"
    template.write_text("# Daily\n## 📝メモ\n\n## 📍今日の移動\n", encoding="utf-8")
    monkeypatch.setattr(daily_note_writer.config, "TEMPLATE_PATH", template)
    return template


def test_append_memo_creates_from_template_and_appends(tmp_path, monkeypatch):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "daily" / "2026" / "12" / "2026-12-17.md"

    daily_note_writer.append_memo_to_daily_note(
        daily_file,
        ["- 10:00 [memo] hello", f"  - {daily_note_writer.__name__} marker line"],
    )
    daily_note_writer.append_memo_to_daily_note(daily_file, ["- 11:00 second"])

    content = daily_file.read_text(encoding="utf-8")
    assert "## 📝メモ" in content
    assert "- 10:00 [memo] hello" in content
    assert "- 11:00 second" in content
    # Both appends land inside the memo section, before the next header.
    assert content.index("- 11:00 second") < content.index("## 📍今日の移動")


def test_ensure_raises_busy_when_lock_held(tmp_path, monkeypatch):
    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")

    with daily_note_writer._daily_note_lock(daily_file):
        with pytest.raises(daily_note_writer.DailyNoteBusy):
            daily_note_writer.ensure_daily_note(daily_file)


def test_resolve_daily_note_target_before_nine_goes_to_previous_day():
    captured = datetime(2026, 12, 17, 7, 30, tzinfo=JST)
    daily_file, hour_str, resolved = daily_note_writer.resolve_daily_note_target(
        captured
    )

    assert daily_file.name == "2026-12-16.md"
    assert hour_str == "07:30"
    # The returned capture moment is the unfudged one used for context.
    assert resolved == captured


def test_resolve_daily_note_target_after_nine_same_day():
    captured = datetime(2026, 12, 17, 14, 32, tzinfo=JST)
    daily_file, hour_str, resolved = daily_note_writer.resolve_daily_note_target(
        captured
    )

    assert daily_file.name == "2026-12-17.md"
    assert hour_str == "14:32"
    assert resolved == captured


def test_captured_at_from_file_is_aware_jst(tmp_path):
    target = tmp_path / "memo.md"
    target.write_text("hello", encoding="utf-8")

    captured = daily_note_writer.captured_at_from_file(target)

    assert captured.tzinfo is not None
    assert captured.utcoffset() == timedelta(hours=9)


def test_append_preserves_existing_file_mode(tmp_path, monkeypatch):
    import os
    import stat

    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"
    daily_file.write_text("# Daily\n## 📝メモ\n", encoding="utf-8")
    os.chmod(daily_file, 0o640)

    daily_note_writer.append_memo_to_daily_note(daily_file, ["- 10:00 hello"])

    assert stat.S_IMODE(daily_file.stat().st_mode) == 0o640


def test_created_daily_note_has_readable_mode(tmp_path, monkeypatch):
    import stat

    _write_template(tmp_path, monkeypatch)
    daily_file = tmp_path / "2026-12-17.md"

    daily_note_writer.append_memo_to_daily_note(daily_file, ["- 10:00 hello"])

    assert stat.S_IMODE(daily_file.stat().st_mode) == 0o644
