from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

from obsidian_ai_hub.activity import screenshot_retention as retention

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=JST)


_next_seed = 0


def _write_image(path: Path, seed: int, *, fmt: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (24, 24), (255, 255, 255))
    pixels = image.load()
    for y in range(24):
        for x in range(24):
            if (x // 4 + y // 4 + seed) % 2 == 0 or (x + seed) % 5 == 0:
                pixels[x, y] = (20, 40, 80) if (x * y + seed) % 3 else (200, 60, 30)
    if fmt is None:
        fmt = "JPEG" if path.suffix.lower() in {".jpg", ".jpeg"} else "PNG"
    image.save(path, format=fmt)


def _capture(day: str, time: str, suffix: str, ext: str = "png") -> Path:
    return Path(f"2026/{day}") / f"2026-{day}_{time}_{suffix}.{ext}"


def _create(root: Path, rel: Path, seed: int | None = None) -> Path:
    global _next_seed
    if seed is None:
        _next_seed += 1
        seed = _next_seed
    path = root / rel
    _write_image(path, seed)
    return path


def _write_dummy_capture(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"dummy")
    return path


def test_dry_run_reports_plan_without_touching_files(tmp_path):
    root = tmp_path / "screenshots"
    recent = _create(root, _capture("12-20", "10-00-00", "win", "jpg"))
    hourly_keep = _create(root, _capture("12-14", "10-00-00", "win", "png"))
    hourly_drop = _create(root, _capture("12-14", "10-30-00", "win", "png"))
    daily = [
        _write_dummy_capture(
            root / _capture("11-21", f"{hour:02d}-00-00", "win", "jpg")
        )
        for hour in (8, 12, 14, 20, 23)
    ]

    result = retention.run_retention(root, now=NOW)

    assert result["mode"] == "dry-run"
    assert result["delete_files"] == 2
    assert result["convert_files"] == 1
    assert result["keep_files"] == 6
    for path in [recent, hourly_keep, hourly_drop, *daily]:
        assert path.exists()
    assert not hourly_keep.with_suffix(".jpg").exists()


def test_apply_thins_old_captures_converts_png_and_is_idempotent(tmp_path):
    root = tmp_path / "screenshots"

    # Recent (<7 days): all kept, PNG stays PNG, redundant format pair cleaned.
    recent_jpg = _create(root, _capture("12-20", "10-00-00", "win", "jpg"))
    recent_png = _create(root, _capture("12-20", "09-00-00", "1", "png"))
    pair_jpg = _create(root, _capture("12-20", "11-00-00", "win", "jpg"))
    pair_png = _create(root, _capture("12-20", "11-00-00", "win", "png"))

    # 7-29 days: earliest per hour kept; kept PNG converted to JPEG.
    hourly_keep = _create(root, _capture("12-14", "10-00-05", "win", "png"))
    hourly_drop = _create(root, _capture("12-14", "10-40-00", "win", "png"))
    hourly_jpg = _create(root, _capture("11-22", "11-00-00", "win", "jpg"))

    # >=30 days: four slots kept, rest deleted, kept PNGs converted.
    daily_keeps = [
        _create(root, _capture("11-21", "08-55-00", "win", "png")),
        _create(root, _capture("11-21", "13-20-00", "win", "png")),
        _create(root, _capture("11-21", "18-00-00", "win", "jpg")),
        _create(root, _capture("11-21", "21-30-00", "win", "png")),
    ]
    daily_drops = [
        _create(root, _capture("11-21", "11-00-00", "win", "png")),
        _create(root, _capture("11-21", "12-00-00", "win", "png")),
        _create(root, _capture("11-21", "15-00-00", "win", "png")),
    ]

    # Untouched boundaries: camera images, hidden files, unrelated names, symlink.
    camera = _create(root, Path("2026/11/21/camera_2026-11-21_09-00-00.jpg"), seed=3)
    hidden = root / "2026/11/21/.DS_Store"
    hidden.write_text("x", encoding="utf-8")
    unrelated = root / "2026/11/21/notes.png"
    unrelated.write_text("notes", encoding="utf-8")
    outside = tmp_path / "outside.jpg"
    outside.write_text("outside", encoding="utf-8")
    symlink = root / "2026/11/21/2026-11-21_10-00-00_win.jpg"
    symlink.symlink_to(outside)

    result = retention.run_retention(root, now=NOW, apply=True)

    assert result["converted_files"] == 4  # hourly_keep + 3 daily PNG keeps
    assert result["deleted_files"] == 5  # pair_png, hourly_drop, 3 daily drops
    assert result["failed_actions"] == 0

    # Recent files: kept, PNG untouched, duplicate png removed.
    assert recent_jpg.exists() and recent_png.exists() and pair_jpg.exists()
    assert not pair_png.exists()

    # Hourly tier: only earliest kept and converted.
    assert not hourly_keep.exists()
    assert hourly_keep.with_suffix(".jpg").exists()
    assert not hourly_drop.exists()
    assert hourly_jpg.exists()

    # Daily tier: selected slots kept (PNG converted to JPEG), others removed.
    for path in daily_keeps:
        if path.suffix == ".png":
            assert not path.exists()
            assert path.with_suffix(".jpg").exists()
        else:
            assert path.exists()
    for path in daily_drops:
        assert not path.exists()
        assert not path.with_suffix(".jpg").exists()

    # Untouched files and symlink target.
    assert camera.exists()
    assert hidden.exists() and unrelated.exists()
    assert symlink.is_symlink() and outside.exists()

    second = retention.run_retention(root, now=NOW, apply=True)
    assert second["delete_files"] == 0
    assert second["convert_files"] == 0
    assert second["deleted_files"] == 0
    assert second["converted_files"] == 0
    assert second["failed_actions"] == 0


def test_daily_slots_avoid_duplicate_image_hashes_when_alternative_exists(tmp_path):
    root = tmp_path / "screenshots"
    first = _create(root, _capture("11-10", "08-00-00", "win", "png"), seed=1)
    duplicate = _create(root, _capture("11-10", "12-00-00", "win", "png"), seed=2)
    alternative = _create(root, _capture("11-10", "14-00-00", "win", "png"), seed=3)
    late_duplicate = _create(root, _capture("11-10", "20-00-00", "win", "png"), seed=4)
    hashes = {
        first: "same",
        duplicate: "same",
        alternative: "different",
        late_duplicate: "same",
    }
    plan = retention.plan_retention(
        root,
        NOW,
        hash_fn=lambda path: hashes.get(path),
    )
    kept = {path for path in plan.keep} | {source for source, _target in plan.convert}
    assert kept == {first, alternative}
    assert duplicate in plan.delete and late_duplicate in plan.delete


def test_conversion_failure_keeps_original_and_still_reports_failure(tmp_path):
    root = tmp_path / "screenshots"
    broken = root / "2026/12/14/2026-12-14_10-00-00_win.png"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_bytes(b"not an image")
    dropped = _create(root, _capture("12-14", "10-30-00", "win", "png"))

    result = retention.run_retention(root, now=NOW, apply=True)

    assert result["failed_actions"] == 1
    assert result["converted_files"] == 0
    assert result["deleted_files"] == 1
    assert broken.exists()
    assert not broken.with_suffix(".jpg").exists()
    assert not dropped.exists()


def test_daily_retention_runs_once_per_day_after_hour(tmp_path):
    root = tmp_path / "screenshots"
    state = tmp_path / "state" / "screenshot_retention_state.json"
    hourly_keep = _create(root, _capture("12-14", "10-00-00", "win", "png"))
    hourly_drop = _create(root, _capture("12-14", "10-30-00", "win", "png"))

    early = retention.run_daily_retention(
        root,
        state,
        now=datetime(2026, 12, 21, 2, 59, tzinfo=JST),
    )
    assert early["skipped"] is True
    assert hourly_drop.exists()
    assert not state.exists()

    first = retention.run_daily_retention(
        root,
        state,
        now=datetime(2026, 12, 21, 3, 0, tzinfo=JST),
    )
    assert first["skipped"] is False
    assert first["deleted_files"] == 1
    assert first["converted_files"] == 1
    assert not hourly_drop.exists()
    assert hourly_keep.with_suffix(".jpg").exists()
    assert state.exists()

    second = retention.run_daily_retention(
        root,
        state,
        now=datetime(2026, 12, 21, 15, 0, tzinfo=JST),
    )
    assert second == {"skipped": True, "reason": "already_ran"}

    next_day = retention.run_daily_retention(
        root,
        state,
        now=datetime(2026, 12, 22, 3, 0, tzinfo=JST),
    )
    assert next_day["skipped"] is False
    assert next_day["delete_files"] == 0


def test_scheduled_activity_log_hook_runs_daily_retention(tmp_path, monkeypatch):
    from argparse import Namespace

    from obsidian_ai_hub.activity import interpretation, screenshot_retention
    from obsidian_ai_hub.cli.commands import activity as activity_cli
    from obsidian_ai_hub.utils import config

    root = tmp_path / "shots"
    _create(root, _capture("12-14", "10-00-00", "win", "png"))
    state_path = Path(config.ACTIVITY_PILOT_DIR) / "screenshot_retention_state.json"
    monkeypatch.setattr(config, "SCREENSHOT_PATH", root)
    monkeypatch.setattr(
        interpretation,
        "run_interpretation",
        lambda _start, _end: {
            "built": 0,
            "sealed": 0,
            "provisional": 0,
            "interpreted": 0,
            "failed": 0,
        },
    )
    calls: list[tuple[Path, Path]] = []

    def fake_daily(shot_root: Path, marker: Path):
        calls.append((shot_root, marker))
        return {"skipped": True, "reason": "already_ran"}

    monkeypatch.setattr(screenshot_retention, "run_daily_retention", fake_daily)

    activity_cli._activity_log(Namespace(start_date=None, end_date=None, json=True))
    assert calls == [(root, state_path)]

    calls.clear()
    activity_cli._activity_log(
        Namespace(start_date="2026-12-20", end_date="2026-12-20", json=True)
    )
    assert calls == []


def test_retention_boundaries_and_missing_directory(tmp_path):
    root = tmp_path / "screenshots"
    _create(root, _capture("12-14", "10-00-00", "win", "jpg"))  # exactly 7 days
    _create(root, _capture("11-21", "09-00-00", "win", "jpg"))  # exactly 30 days
    plan = retention.plan_retention(root, NOW)
    assert plan.tier_counts == {"recent": 0, "hourly": 1, "daily": 1}

    empty = retention.run_retention(tmp_path / "missing", now=NOW)
    assert empty["captured_files"] == 0
    assert empty["delete_files"] == 0
