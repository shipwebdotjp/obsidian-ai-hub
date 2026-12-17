from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_validation.camera import CameraDevice
from obsidian_ai_hub.activity.camera_validation.capture import (
    read_frames,
    run_capture_session,
)
from obsidian_ai_hub.activity.camera_validation.labels import (
    build_label_template,
    build_review_blocks,
    derive_frame_ground_truth,
    label_progress,
    normalize_and_validate_labels,
    render_label_page_html,
    save_labels,
    validation_categories,
)

JST = timezone(timedelta(hours=9))


class FakeClock:
    def __init__(self, start: datetime):
        self.value = start

    def now(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value = self.value + timedelta(seconds=seconds)


def write_jpeg(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 240), (120, 120, 120)).save(path, "JPEG")
    return path


def make_frames(date: str = "2026-12-17"):
    times = ["12:45", "12:50", "13:05", "13:35", "14:05", "14:35"]
    frames = []
    for clock in times:
        frame_id = f"{date}T{clock}"
        image = f"frames/{date}/{frame_id}.jpg"
        frames.append(
            {
                "frame_id": frame_id,
                "captured_at": f"{date}T{clock}:00+09:00",
                "camera_ok": True,
                "camera_image": image,
                "screen_locked": False,
                "app_name": "Code",
                "window_title": "main.py",
                "ocr_text": "",
                "clipboard_text": "",
                "low_sharpness": clock == "14:35",
            }
        )
    return frames


def test_build_review_blocks_groups_frames_into_clock_aligned_blocks():
    frames = make_frames()
    blocks = build_review_blocks(frames, "2026-12-17", block_minutes=30)
    assert [block["block_id"] for block in blocks] == [
        "2026-12-17T12:30-13:00",
        "2026-12-17T13:00-13:30",
        "2026-12-17T13:30-14:00",
        "2026-12-17T14:00-14:30",
        "2026-12-17T14:30-15:00",
    ]
    assert [f["frame_id"] for f in blocks[0]["frames"]] == [
        "2026-12-17T12:45",
        "2026-12-17T12:50",
    ]
    assert blocks[4]["frames"][0]["low_sharpness"] is True


def _five_block_frames():
    frames = make_frames()[:5]
    # Give every frame its own block so we can exercise all ground-truth kinds.
    for frame, clock in zip(
        frames, ["12:45", "13:05", "13:35", "14:05", "14:35"]
    ):
        frame["frame_id"] = f"2026-12-17T{clock}"
        frame["captured_at"] = f"2026-12-17T{clock}:00+09:00"
        frame["camera_image"] = f"frames/2026-12-17/{frame['frame_id']}.jpg"
    return frames


def test_labels_validation_and_ground_truth_mapping():
    frames = _five_block_frames()
    template = build_label_template(frames, "2026-12-17")
    assert len(template["blocks"]) == 5
    blocks = template["blocks"]
    blocks[0].update(
        {
            "primary_category_id": "c01",
            "concurrent_category_ids": ["c05"],
            "certainty": "clear",
            "exception_frames": [
                {"frame_id": frames[0]["frame_id"], "category_id": "c10", "note": "食事"}
            ],
        }
    )
    blocks[1].update({"primary_category_id": "unknown", "certainty": "clear"})
    blocks[2].update({"primary_category_id": "c05", "certainty": "uncertain"})
    blocks[3].update(
        {"primary_category_id": "c02", "certainty": "clear", "source": "targeted"}
    )
    # blocks[4] intentionally left incomplete.

    normalized = normalize_and_validate_labels(
        template,
        date="2026-12-17",
        frames=frames,
        categories=validation_categories(),
    )
    assert label_progress(normalized) == {
        "blocks_total": 5,
        "blocks_complete": 4,
        "blocks_incomplete": 1,
    }
    truths = derive_frame_ground_truth(frames, normalized)
    kinds = {frame_id: truth["kind"] for frame_id, truth in truths.items()}
    assert kinds == {
        frames[0]["frame_id"]: "exception",
        frames[1]["frame_id"]: "unknown",
        frames[2]["frame_id"]: "uncertain",
        frames[3]["frame_id"]: "primary",
        frames[4]["frame_id"]: "incomplete",
    }
    exception_truth = truths[frames[0]["frame_id"]]
    assert exception_truth["expected_category_id"] == "c10"
    assert exception_truth["block_primary_category_id"] == "c01"
    assert exception_truth["concurrent_category_ids"] == ["c05"]
    assert exception_truth["exception_note"] == "食事"
    assert truths[frames[2]["frame_id"]]["expected_category_id"] is None
    primary_truth = truths[frames[3]["frame_id"]]
    assert primary_truth["expected_category_id"] == "c02"
    assert primary_truth["source"] == "targeted"


def test_derive_frame_ground_truth_treats_away_as_special_kind():
    frames = [make_frames()[0]]
    template = build_label_template(frames, "2026-12-17")
    template["blocks"][0].update(
        {"primary_category_id": "away", "certainty": "clear"}
    )
    normalized = normalize_and_validate_labels(
        template, date="2026-12-17", frames=frames
    )
    truths = derive_frame_ground_truth(frames, normalized)
    truth = truths[frames[0]["frame_id"]]
    assert truth["kind"] == "away"
    assert truth["expected_category_id"] is None


def test_labels_validation_rejects_invalid_values():
    frames = _five_block_frames()
    template = build_label_template(frames, "2026-12-17")

    invalid_primary = json.loads(json.dumps(template))
    invalid_primary["blocks"][0]["primary_category_id"] = "not-a-category"
    with pytest.raises(ValueError):
        normalize_and_validate_labels(
            invalid_primary, date="2026-12-17", frames=frames
        )

    invalid_concurrent = json.loads(json.dumps(template))
    invalid_concurrent["blocks"][0]["concurrent_category_ids"] = ["away"]
    with pytest.raises(ValueError):
        normalize_and_validate_labels(
            invalid_concurrent, date="2026-12-17", frames=frames
        )

    invalid_exception = json.loads(json.dumps(template))
    invalid_exception["blocks"][0]["exception_frames"] = [
        {"frame_id": "2026-12-17T23:59", "category_id": "c10"}
    ]
    with pytest.raises(ValueError):
        normalize_and_validate_labels(
            invalid_exception, date="2026-12-17", frames=frames
        )

    missing_block = json.loads(json.dumps(template))
    missing_block["blocks"].pop()
    with pytest.raises(ValueError):
        normalize_and_validate_labels(
            missing_block, date="2026-12-17", frames=frames
        )

    with pytest.raises(ValueError):
        normalize_and_validate_labels(
            template, date="2026-12-18", frames=frames
        )


def _run_with_frames(tmp_path: Path, frames):
    run_dir = tmp_path / "run"
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    (metadata_dir / "frames.jsonl").write_text(
        "\n".join(json.dumps(frame) for frame in frames) + "\n"
    )
    return run_dir


def test_save_labels_allows_update_until_predictions_exist(tmp_path):
    frames = _five_block_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    template = build_label_template(frames, "2026-12-17")
    template["blocks"][0]["primary_category_id"] = "c01"
    template["blocks"][0]["certainty"] = "clear"

    labels_path, normalized, progress = save_labels(
        run_dir, "2026-12-17", template, frames=frames
    )
    assert labels_path == run_dir / "labels" / "2026-12-17.json"
    assert progress["blocks_complete"] == 1
    saved = json.loads(labels_path.read_text())
    assert saved["blocks"][0]["primary_category_id"] == "c01"

    template["blocks"][0]["primary_category_id"] = "c02"
    labels_path, normalized, _ = save_labels(
        run_dir, "2026-12-17", template, frames=frames
    )
    assert json.loads(labels_path.read_text())["blocks"][0]["primary_category_id"] == "c02"

    # Unchanged content is idempotent even after predictions appear.
    predictions_dir = run_dir / "predictions" / "jev-1.14"
    predictions_dir.mkdir(parents=True)
    (predictions_dir / "both.jsonl").write_text("{}\n")
    save_labels(run_dir, "2026-12-17", template, frames=frames)

    template["blocks"][0]["primary_category_id"] = "c03"
    with pytest.raises(FileExistsError):
        save_labels(run_dir, "2026-12-17", template, frames=frames)

    # A missing labels file cannot be created after predictions either.
    labels_path.unlink()
    with pytest.raises(FileExistsError):
        save_labels(run_dir, "2026-12-17", template, frames=frames)


def test_render_label_page_embeds_frames_and_never_predictions(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    for frame in frames:
        write_jpeg(run_dir / frame["camera_image"])
    blocks = build_review_blocks(frames, "2026-12-17")
    template = build_label_template(frames, "2026-12-17")
    labels_dir = run_dir / "labels"
    labels_dir.mkdir(parents=True)
    html = render_label_page_html(
        run_label="phase1",
        date="2026-12-17",
        blocks=blocks,
        categories=validation_categories(),
        initial_labels=template,
        page_dir=labels_dir,
        run_dir=run_dir,
    )
    match = re.search(
        r'<script id="bootstrap" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None
    embedded = json.loads(match.group(1).replace("<\\/", "</"))
    assert embedded["date"] == "2026-12-17"
    assert embedded["blocks"][0]["frames"][0]["image"] == (
        "../frames/2026-12-17/2026-12-17T12:45.jpg"
    )
    assert "predictions" not in html


def test_capture_session_resume_accumulates_frames_and_skips(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 9, 0, tzinfo=JST))
    run_dir = tmp_path / "run"

    def fake_capture_once(**kwargs):
        frame_id = kwargs["frame_id"]
        if frame_id.endswith("09:05") and frame_id.startswith("2026-12-18"):
            skip = {
                "frame_id": frame_id,
                "captured_at": clock.now().isoformat(timespec="seconds"),
                "skipped": True,
                "skip_reason": "screen_locked",
                "errors": [],
            }
            clock.advance(0.1)
            return skip
        image = write_jpeg(
            run_dir / "frames" / frame_id.split("T")[0] / f"{frame_id}.jpg"
        )
        entry = {
            "frame_id": frame_id,
            "captured_at": clock.now().isoformat(timespec="seconds"),
            "camera_ok": True,
            "camera_image": image.relative_to(run_dir).as_posix(),
            "screen_locked": False,
            "screen_capture_ok": True,
            "pairing_skew_seconds": 0.4,
            "errors": [],
        }
        clock.advance(0.1)
        return entry

    first = run_capture_session(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="phase1",
        interval_seconds=300,
        duration_seconds=600,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=fake_capture_once,
    )
    assert first["frames_total"] == 2

    clock.value = datetime(2026, 12, 18, 9, 0, tzinfo=JST)
    second = run_capture_session(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="phase1",
        interval_seconds=300,
        duration_seconds=600,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=fake_capture_once,
        resume=True,
    )
    frames = read_frames(run_dir)
    assert len(frames) == 3
    assert [frame["frame_id"] for frame in frames] == [
        "2026-12-17T09:00",
        "2026-12-17T09:05",
        "2026-12-18T09:00",
    ]
    assert second["frames_total"] == 3
    assert second["skipped"]["count"] == 1
    assert second["skipped"]["locked_count"] == 1
    assert second["started_at"] == "2026-12-17T09:00:00+09:00"


def test_capture_resume_repairs_truncated_jsonl_and_counts_new_frames(tmp_path):
    run_dir = tmp_path / "run"
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    existing_frame = {
        "frame_id": "2026-12-17T09:00",
        "captured_at": "2026-12-17T09:00:00+09:00",
        "camera_ok": True,
        "camera_image": "frames/2026-12-17/2026-12-17T09:00.jpg",
        "screen_capture_ok": True,
        "pairing_skew_seconds": 0.3,
        "errors": [],
    }
    existing_skip = {
        "frame_id": "2026-12-17T09:05",
        "captured_at": "2026-12-17T09:05:00+09:00",
        "reason": "screen_locked",
        "errors": [],
    }
    # Deliberately omit final newlines to simulate an interrupted append.
    (metadata_dir / "frames.jsonl").write_text(json.dumps(existing_frame))
    (metadata_dir / "skips.jsonl").write_text(json.dumps(existing_skip))
    clock = FakeClock(datetime(2026, 12, 17, 9, 5, 30, tzinfo=JST))
    called_ids = []

    def fake_capture_once(**kwargs):
        called_ids.append(kwargs["frame_id"])
        image = write_jpeg(
            run_dir
            / "frames"
            / "2026-12-17"
            / f"{kwargs['frame_id']}.jpg"
        )
        return {
            "frame_id": kwargs["frame_id"],
            "captured_at": clock.now().isoformat(timespec="seconds"),
            "camera_ok": True,
            "camera_image": image.relative_to(run_dir).as_posix(),
            "screen_capture_ok": True,
            "pairing_skew_seconds": 0.3,
            "errors": [],
        }

    summary = run_capture_session(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="phase1",
        interval_seconds=300,
        duration_seconds=300,
        max_frames=1,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=fake_capture_once,
        resume=True,
    )
    assert called_ids and called_ids[0] != "2026-12-17T09:05"
    frames = read_frames(run_dir)
    assert len(frames) == 2
    assert summary["frames_total"] == 2
    assert summary["skipped"]["count"] == 1
    assert summary["sessions_count"] == 1
    assert (metadata_dir / "sessions.jsonl").exists()


def test_cli_label_page_and_import_labels_roundtrip(tmp_path):
    import obsidian_ai_hub.activity.camera_validation.cli as cli

    frames = _five_block_frames()
    run_dir = tmp_path / "phase1"
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    for frame in frames:
        write_jpeg(run_dir / frame["camera_image"])
    (metadata_dir / "frames.jsonl").write_text(
        "\n".join(json.dumps(frame) for frame in frames) + "\n"
    )

    rc = cli.main(
        [
            "label-page",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
        ]
    )
    assert rc == 0
    page_path = run_dir / "labels" / "2026-12-17.review.html"
    assert page_path.exists()

    labels = build_label_template(frames, "2026-12-17")
    labels["blocks"][0].update(
        {"primary_category_id": "c01", "certainty": "clear"}
    )
    import_path = tmp_path / "labels-2026-12-17.json"
    import_path.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    rc = cli.main(
        [
            "import-labels",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
            "--file",
            str(import_path),
        ]
    )
    assert rc == 0
    assert (run_dir / "labels" / "2026-12-17.json").exists()
