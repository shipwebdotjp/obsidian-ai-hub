from __future__ import annotations

import json
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_validation.camera import CameraDevice
from obsidian_ai_hub.activity.camera_validation.capture import read_frames
from obsidian_ai_hub.activity.camera_validation.targeted_capture import (
    OBJECT_USE_STATES,
    TargetedCaptureController,
    build_targeted_scenarios,
    create_server,
    load_targeted_ground_truth,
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


def make_capture_once(clock: FakeClock, *, skip_next: bool = False):
    state = {"skip_next": skip_next}

    def fake_capture_once(
        *, frame_id: str, run_dir: Path, device: CameraDevice, warmup_frames: int
    ):
        assert warmup_frames == 2
        if state["skip_next"]:
            state["skip_next"] = False
            return {
                "frame_id": frame_id,
                "captured_at": clock.now().isoformat(timespec="seconds"),
                "camera_ok": False,
                "skipped": True,
                "skip_reason": "screen_locked",
                "errors": [],
                "device_name": device.name,
                "device_index": device.index,
            }
        image = write_jpeg(
            run_dir / "frames" / "2026-12-18" / f"{frame_id}.jpg"
        )
        entry = {
            "frame_id": frame_id,
            "captured_at": clock.now().isoformat(timespec="seconds"),
            "device_name": device.name,
            "device_index": device.index,
            "camera_ok": True,
            "camera_image": image.relative_to(run_dir).as_posix(),
            "screen_locked": False,
            "screen_capture_ok": True,
            "errors": [],
            "low_sharpness": False,
            "dim": False,
            "low_contrast": False,
        }
        clock.advance(1)
        return entry

    return fake_capture_once, state


def test_build_targeted_scenarios_defines_expected_facts():
    scenarios = build_targeted_scenarios(2)
    assert [s["id"] for s in scenarios] == [
        "pc_desk_idle",
        "away",
        "smartphone_use",
        "tablet_use",
        "meal_use",
        "book_paper_use",
    ]
    assert all(s["frames_required"] == 2 for s in scenarios)
    for scenario in scenarios:
        expected = scenario["expected_facts"]
        assert expected["person_present"] in ("present", "absent", "unknown")
        assert expected["head_direction"] in ("pc", "hand", "other", "unknown")
        assert set(expected["object_use"]) == {
            "smartphone",
            "tablet",
            "tableware",
            "book_paper",
        }
        for value in expected["object_use"].values():
            assert value in OBJECT_USE_STATES
    assert scenarios[0]["expected_facts"]["object_use"]["smartphone"] == "placed_only"
    assert scenarios[2]["expected_facts"]["object_use"]["smartphone"] == "in_use"
    with pytest.raises(ValueError):
        build_targeted_scenarios(0)


def test_controller_captures_in_order_and_persists_metadata(tmp_path):
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    fake_capture_once, _ = make_capture_once(clock)
    device = CameraDevice(3, "iPhone SE")
    run_dir = tmp_path / "phase2_targeted"
    scenarios = build_targeted_scenarios(2)[:1]
    controller = TargetedCaptureController(
        run_dir=run_dir,
        device=device,
        run_label="phase2_targeted",
        scenarios=scenarios,
        now_provider=clock.now,
        capture_once_fn=fake_capture_once,
    )
    initial = controller.state()
    assert initial["total_required"] == 2
    assert initial["total_captured"] == 0
    assert initial["current_scenario"]["id"] == "pc_desk_idle"
    assert initial["completed"] is False

    first = controller.capture()
    assert first["status"] == "captured"
    assert first["state"]["total_captured"] == 1
    assert first["state"]["last_capture"]["preview_url"].startswith("/media/")
    assert first["entry"]["expected_facts"]["person_present"] == "present"

    second = controller.capture()
    assert second["state"]["completed"] is True
    assert second["state"]["last_capture"]["frame_id"] != first["entry"]["frame_id"]

    done = controller.capture()
    assert done["status"] == "completed"

    frames = read_frames(run_dir)
    assert len(frames) == 2
    for entry in frames:
        assert entry["source"] == "targeted"
        assert entry["scenario_id"] == "pc_desk_idle"
        assert entry["expected_facts"]["object_use"]["tableware"] == "placed_only"
        assert entry["capture_index"] in (1, 2)
        assert entry["camera_image"]
    ground_truth = load_targeted_ground_truth(run_dir)
    assert set(ground_truth) == {frame["frame_id"] for frame in frames}
    state_file = json.loads(
        (run_dir / "metadata" / "targeted_capture.json").read_text()
    )
    assert state_file["total_captured"] == 2
    assert state_file["completed"] is True


def test_controller_failure_does_not_advance_and_can_resume(tmp_path):
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    fake_capture_once, control = make_capture_once(clock)
    device = CameraDevice(3, "iPhone SE")
    run_dir = tmp_path / "run"
    scenarios = build_targeted_scenarios(2)[:1]
    controller = TargetedCaptureController(
        run_dir=run_dir,
        device=device,
        run_label="run",
        scenarios=scenarios,
        now_provider=clock.now,
        capture_once_fn=fake_capture_once,
    )
    first = controller.capture()
    assert first["state"]["total_captured"] == 1
    with pytest.raises(FileExistsError):
        TargetedCaptureController(
            run_dir=run_dir,
            device=device,
            run_label="run",
            scenarios=scenarios,
            resume=False,
            now_provider=clock.now,
            capture_once_fn=fake_capture_once,
        )

    resumed = TargetedCaptureController(
        run_dir=run_dir,
        device=device,
        run_label="run",
        scenarios=scenarios,
        resume=True,
        now_provider=clock.now,
        capture_once_fn=fake_capture_once,
    )
    assert resumed.state()["total_captured"] == 1
    control["skip_next"] = True
    failed = resumed.capture()
    assert failed["status"] == "failed"
    assert resumed.state()["total_captured"] == 1
    assert resumed.state()["last_error"]
    skips = (run_dir / "metadata" / "skips.jsonl").read_text().splitlines()
    assert len(skips) == 1
    assert json.loads(skips[0])["reason"] == "screen_locked"

    retried = resumed.capture()
    assert retried["status"] == "captured"
    assert resumed.state()["completed"] is True
    assert len(read_frames(run_dir)) == 2


def test_controller_does_not_count_screen_capture_failure(tmp_path):
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    run_dir = tmp_path / "run"

    def screen_failed_capture_once(
        *, frame_id: str, run_dir: Path, device: CameraDevice, warmup_frames: int
    ):
        image = write_jpeg(run_dir / "frames" / "2026-12-18" / f"{frame_id}.jpg")
        return {
            "frame_id": frame_id,
            "captured_at": clock.now().isoformat(timespec="seconds"),
            "camera_ok": True,
            "camera_image": image.relative_to(run_dir).as_posix(),
            "screen_capture_ok": False,
            "errors": ["screen_capture_failed: no displays"],
        }

    controller = TargetedCaptureController(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="run",
        scenarios=build_targeted_scenarios(1)[:1],
        now_provider=clock.now,
        capture_once_fn=screen_failed_capture_once,
    )
    result = controller.capture()
    assert result["status"] == "failed"
    assert controller.state()["total_captured"] == 0
    assert read_frames(run_dir) == []
    assert not list((run_dir / "frames").rglob("*.jpg"))
    skip = json.loads(
        (run_dir / "metadata" / "skips.jsonl").read_text().splitlines()[0]
    )
    assert skip["reason"] == "screen_capture_failed"


def test_controller_rejects_non_targeted_run(tmp_path):
    run_dir = tmp_path / "run"
    metadata = run_dir / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "frames.jsonl").write_text(
        json.dumps({"frame_id": "2026-12-17T10:00", "source": "natural"}) + "\n"
    )
    with pytest.raises(ValueError):
        TargetedCaptureController(
            run_dir=run_dir,
            device=CameraDevice(3, "iPhone SE"),
            run_label="run",
            resume=True,
        )


def test_http_ui_state_capture_and_media(tmp_path):
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    fake_capture_once, _ = make_capture_once(clock)
    run_dir = tmp_path / "run"
    controller = TargetedCaptureController(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="phase2_targeted",
        scenarios=build_targeted_scenarios(1)[:1],
        now_provider=clock.now,
        capture_once_fn=fake_capture_once,
    )
    server = create_server(controller, port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(f"{base}/") as response:
            html = response.read().decode("utf-8")
        assert "captureBtn" in html

        with urllib.request.urlopen(f"{base}/api/state") as response:
            state = json.loads(response.read())
        assert state["total_captured"] == 0

        request = urllib.request.Request(
            f"{base}/api/capture",
            method="POST",
            data=b"",
            headers={"X-Targeted-Capture": "1"},
        )
        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read())
        assert result["status"] == "captured"
        assert result["state"]["total_captured"] == 1
        preview_url = result["state"]["last_capture"]["preview_url"]
        with urllib.request.urlopen(f"{base}{preview_url}") as response:
            image_bytes = response.read()
        assert image_bytes[:2] == b"\xff\xd8"
        assert response.headers.get_content_type() == "image/jpeg"

        # Capture requires the custom header (blocks simple cross-site POST).
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(
                urllib.request.Request(f"{base}/api/capture", method="POST", data=b"")
            )
        assert excinfo.value.code == 403

        # Metadata files are not served through the media route.
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(f"{base}/media/metadata/frames.jsonl")
        assert excinfo.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(f"{base}/media/not-there.jpg")
        assert excinfo.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
