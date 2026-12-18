from __future__ import annotations

import base64
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_validation.camera import (
    CameraDevice,
    CameraError,
    capture_camera_frame,
    normalize_device_name,
    parse_avfoundation_device_list,
    select_camera,
)
from obsidian_ai_hub.activity.camera_validation.capture import (
    capture_once,
    frame_quality_metrics,
    read_frames,
    run_capture_session,
)
from obsidian_ai_hub.activity.camera_validation.cli import resolve_run_dir
from obsidian_ai_hub.activity.camera_validation.phase0 import (
    build_local_state_and_images,
    build_state_and_assets,
    render_gate0_report,
    run_model_check,
    split_model_spec,
)
from obsidian_ai_hub.activity.camera_validation.systemone import (
    SystemOneError,
    build_image_asset,
    call_ollama_systemone,
    call_systemone,
    ollama_systemone_url,
    prepare_image_for_systemone,
    validate_answers,
)

JST = timezone(timedelta(hours=9))


class FakeClock:
    def __init__(self, start: datetime):
        self.value = start

    def now(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value = self.value + timedelta(seconds=seconds)


def write_jpeg(path: Path, size: tuple[int, int] = (320, 240), color=(128, 128, 128)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG")
    return path


# --- camera selection -------------------------------------------------------


def test_parse_avfoundation_devices_handles_bidi_names_and_audio():
    stderr = """
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] HD Pro Webcam C920
[AVFoundation indev @ 0x1] [3] \u200eXYH\u2019siPhoneSEのカメラ
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] USB Audio CODEC
"""
    devices = parse_avfoundation_device_list(stderr)
    assert [d.index for d in devices] == [0, 3]
    normalized = normalize_device_name(devices[1].name)
    assert "\u200e" not in normalized
    assert "iphonese" in normalized
    selected = select_camera(devices, query="iPhone SE")
    assert selected.index == 3


def test_select_camera_rejects_missing_and_ambiguous_patterns():
    devices = [CameraDevice(1, "iPhone SE A"), CameraDevice(2, "iPhone SE B")]
    with pytest.raises(CameraError):
        select_camera(devices, query="iPhone SE")
    with pytest.raises(CameraError):
        select_camera(devices, query="nonexistent")
    assert select_camera(devices, index=2).index == 2
    with pytest.raises(CameraError):
        select_camera(devices, index=99)


def test_capture_camera_frame_converts_hung_process_to_camera_error(
    tmp_path, monkeypatch
):
    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout"))

    monkeypatch.setattr(
        "obsidian_ai_hub.activity.camera_validation.camera.subprocess.run",
        fake_run,
    )
    with pytest.raises(CameraError):
        capture_camera_frame(3, tmp_path / "frame.jpg", ffmpeg_path="/bin/false")


# --- capture_once -----------------------------------------------------------


def test_capture_once_pairs_screen_and_camera_and_cleans_temp_screens(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=JST))
    run_dir = tmp_path / "run"

    def screen_capture(path: Path, display_number: int) -> None:
        assert display_number == 1
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (10, 10), (1, 1, 1)).save(path)
        path.with_suffix(".png").exists()
        clock.advance(0.2)

    def camera_capture(device_index: int, output_path: Path, **kwargs) -> Path:
        assert device_index == 3
        write_jpeg(output_path)
        clock.advance(1.5)
        return output_path

    entry = capture_once(
        frame_id="2026-12-17T10:00",
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lambda: False,
        window_info_provider=lambda: {
            "app_name": "Code",
            "window_title": "plan.md",
        },
        screen_count_provider=lambda: 1,
        screen_capture_fn=screen_capture,
        ocr_fn=lambda path: [["Hello", 0.9], ["x", 0.5], ["Hello", 0.8]],
        camera_capture_fn=camera_capture,
        clipboard_provider=lambda: "clip",
    )

    assert entry["camera_ok"] is True
    assert entry["screen_capture_ok"] is True
    assert entry["camera_image"] == "frames/2026-12-17/2026-12-17T10:00.jpg"
    assert (run_dir / entry["camera_image"]).exists()
    assert entry["app_name"] == "Code"
    assert entry["window_title"] == "plan.md"
    assert entry["ocr_text"] == "Hello"
    assert entry["clipboard_text"] == "clip"
    assert entry["pairing_skew_seconds"] == pytest.approx(1.5, abs=0.01)
    assert entry["camera_width"] == 320 and entry["camera_height"] == 240
    assert not list((run_dir / ".tmp").rglob("*.png"))


def test_capture_once_skips_entirely_while_locked(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 5, tzinfo=JST))

    def forbidden(*args, **kwargs):
        raise AssertionError("screen/camera/clipboard must not be read while locked")

    entry = capture_once(
        frame_id="2026-12-17T10:05",
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lambda: True,
        window_info_provider=forbidden,
        screen_count_provider=forbidden,
        screen_capture_fn=forbidden,
        ocr_fn=forbidden,
        camera_capture_fn=forbidden,
        clipboard_provider=forbidden,
    )

    assert entry["skipped"] is True
    assert entry["skip_reason"] == "screen_locked"
    assert entry["screen_locked"] is True
    assert entry["camera_ok"] is False
    assert entry["camera_image"] is None
    assert not (tmp_path / "run").exists()


def test_capture_once_skips_when_lock_state_is_unknown(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 6, tzinfo=JST))

    def lock_provider():
        raise RuntimeError("session unavailable")

    def forbidden(*args, **kwargs):
        raise AssertionError("screen/camera/clipboard must not be read when lock is unknown")

    entry = capture_once(
        frame_id="2026-12-17T10:06",
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lock_provider,
        window_info_provider=forbidden,
        screen_count_provider=forbidden,
        screen_capture_fn=forbidden,
        ocr_fn=forbidden,
        camera_capture_fn=forbidden,
        clipboard_provider=forbidden,
    )
    assert entry["skipped"] is True
    assert entry["skip_reason"] == "lock_state_unknown"
    assert entry["camera_ok"] is False
    assert any("lock_state_failed" in error for error in entry["errors"])


def test_capture_once_marks_corrupt_camera_frame_as_failed_without_metadata_path(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 8, tzinfo=JST))

    def corrupt_camera_capture(index: int, path: Path, **kwargs) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a jpeg")
        return path

    entry = capture_once(
        frame_id="2026-12-17T10:08",
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lambda: False,
        window_info_provider=lambda: {"app_name": "Code", "window_title": "x"},
        screen_count_provider=lambda: 0,
        camera_capture_fn=corrupt_camera_capture,
    )
    assert entry["camera_ok"] is False
    assert entry["camera_image"] is None
    assert any("camera_quality_failed" in error for error in entry["errors"])


def test_capture_once_cleans_partial_screenshots_when_screen_capture_fails(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 7, tzinfo=JST))
    run_dir = tmp_path / "run"

    def failing_screen_capture(path: Path, display_number: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (10, 10), (1, 1, 1)).save(path)
        raise RuntimeError("capture aborted")

    entry = capture_once(
        frame_id="2026-12-17T10:07",
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lambda: False,
        window_info_provider=lambda: {"app_name": "Code", "window_title": "x"},
        screen_count_provider=lambda: 1,
        screen_capture_fn=failing_screen_capture,
        ocr_fn=lambda path: [],
        camera_capture_fn=lambda index, path, **kw: write_jpeg(path),
        clipboard_provider=lambda: "",
    )
    assert entry["screen_capture_ok"] is False
    assert not list(run_dir.rglob("*.png"))
    assert any("screen_capture_failed" in error for error in entry["errors"])


def test_capture_once_records_camera_failure_and_still_ocrs_screen(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 10, 10, tzinfo=JST))

    def screen_capture(path: Path, display_number: int) -> None:
        Image.new("RGB", (10, 10), (1, 1, 1)).save(path)

    def camera_capture(index: int, path: Path, **kwargs):
        raise CameraError("camera unavailable")

    entry = capture_once(
        frame_id="2026-12-17T10:10",
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        now_provider=clock.now,
        lock_provider=lambda: False,
        window_info_provider=lambda: {"app_name": "Code", "window_title": "x"},
        screen_count_provider=lambda: 1,
        screen_capture_fn=screen_capture,
        ocr_fn=lambda path: [["OCR line", 0.9]],
        camera_capture_fn=camera_capture,
        clipboard_provider=lambda: "clip",
    )

    assert entry["camera_ok"] is False
    assert entry["camera_image"] is None
    assert entry["screen_capture_ok"] is True
    assert entry["ocr_text"] == "OCR line"
    assert any("camera_capture_failed" in error for error in entry["errors"])
    assert not list((tmp_path / "run" / ".tmp").rglob("*.png"))


# --- capture session --------------------------------------------------------


def test_run_capture_session_writes_frames_and_summary(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 9, 0, tzinfo=JST))
    run_dir = tmp_path / "run"
    captured_ids: list[str] = []

    def fake_capture_once(**kwargs):
        frame_id = kwargs["frame_id"]
        captured_ids.append(frame_id)
        if frame_id.endswith("09:10"):
            return {
                "frame_id": frame_id,
                "captured_at": clock.now().isoformat(timespec="seconds"),
                "skipped": True,
                "skip_reason": "screen_locked",
                "screen_locked": True,
                "errors": [],
            }
        frame = write_jpeg(
            run_dir / "frames" / frame_id.split("T")[0] / f"{frame_id}.jpg"
        )
        return {
            "frame_id": frame_id,
            "captured_at": kwargs.get("captured_at")
            or clock.now().isoformat(timespec="seconds"),
            "camera_ok": True,
            "camera_image": frame.relative_to(run_dir).as_posix(),
            "screen_locked": False,
            "screen_capture_ok": True,
            "pairing_skew_seconds": 0.5,
            "luminance_mean": 120.0,
            "luminance_stddev": 40.0,
            "sharpness": 1500.0,
            "dim": False,
            "low_contrast": False,
            "low_sharpness": False,
            "errors": [],
            "device_name": "iPhone SE",
            "device_index": 3,
        }

    summary = run_capture_session(
        run_dir=run_dir,
        device=CameraDevice(3, "iPhone SE"),
        run_label="gate0",
        interval_seconds=300,
        duration_seconds=900,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=fake_capture_once,
    )

    assert captured_ids == [
        "2026-12-17T09:00",
        "2026-12-17T09:05",
        "2026-12-17T09:10",
    ]
    assert len(read_frames(run_dir)) == 2
    assert summary["frames_total"] == 2
    assert summary["skipped"]["count"] == 1
    assert summary["skipped"]["locked_count"] == 1
    assert summary["skipped"]["by_reason"] == {"screen_locked": 1}
    assert summary["pairing_skew_seconds"]["median"] == 0.5
    saved = json.loads((run_dir / "metadata" / "capture_summary.json").read_text())
    assert saved["frames_total"] == 2
    assert saved["skipped"]["locked_count"] == 1

    with pytest.raises(FileExistsError):
        run_capture_session(
            run_dir=run_dir,
            device=CameraDevice(3, "iPhone SE"),
            run_label="gate0",
            interval_seconds=300,
            duration_seconds=300,
            now_provider=clock.now,
            sleep_fn=clock.advance,
            capture_once_fn=fake_capture_once,
        )


def test_run_capture_session_records_unexpected_frame_error_and_continues(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 11, 0, tzinfo=JST))
    calls = []

    def flaky_capture_once(**kwargs):
        calls.append(kwargs["frame_id"])
        if len(calls) == 1:
            raise RuntimeError("unexpected failure")
        return {
            "frame_id": kwargs["frame_id"],
            "camera_ok": True,
            "screen_locked": False,
            "screen_capture_ok": True,
            "pairing_skew_seconds": 0.2,
            "errors": [],
        }

    summary = run_capture_session(
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        run_label="flaky",
        interval_seconds=300,
        duration_seconds=600,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=flaky_capture_once,
    )
    assert len(calls) == 2
    assert summary["frames_total"] == 2
    assert summary["failure_count"] == 1
    assert summary["camera_ok_count"] == 1


def test_frame_quality_metrics_flags_low_sharpness(tmp_path):
    uniform = tmp_path / "uniform.jpg"
    Image.new("RGB", (320, 240), (120, 120, 120)).save(uniform, "JPEG")
    checker = tmp_path / "checker.png"
    image = Image.new("L", (320, 240))
    pixels = [
        255 if ((x // 4) + (y // 4)) % 2 == 0 else 0
        for y in range(240)
        for x in range(320)
    ]
    image.putdata(pixels)
    image.save(checker, "PNG")

    uniform_metrics = frame_quality_metrics(uniform)
    checker_metrics = frame_quality_metrics(checker)
    assert checker_metrics["sharpness"] > uniform_metrics["sharpness"]
    assert uniform_metrics["low_sharpness"] is True
    assert checker_metrics["low_sharpness"] is False


def test_capture_session_preserves_skip_errors_for_unknown_lock_state(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 11, 15, tzinfo=JST))

    def skipped_capture_once(**kwargs):
        return {
            "frame_id": kwargs["frame_id"],
            "captured_at": clock.now().isoformat(timespec="seconds"),
            "skipped": True,
            "skip_reason": "lock_state_unknown",
            "errors": ["lock_state_failed: session unavailable"],
        }

    summary = run_capture_session(
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        run_label="locked-error",
        interval_seconds=300,
        duration_seconds=300,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=skipped_capture_once,
    )
    assert summary["frames_total"] == 0
    assert summary["skipped"]["by_reason"] == {"lock_state_unknown": 1}
    assert summary["skipped"]["errors"][0]["reason"] == "lock_state_unknown"
    assert "lock_state_failed" in summary["skipped"]["errors"][0]["errors"][0]


def test_capture_summary_counts_nonfatal_frame_warnings(tmp_path):
    clock = FakeClock(datetime(2026, 12, 17, 11, 30, tzinfo=JST))

    def warning_capture_once(**kwargs):
        return {
            "frame_id": kwargs["frame_id"],
            "camera_ok": True,
            "screen_locked": False,
            "screen_capture_ok": True,
            "pairing_skew_seconds": 0.2,
            "errors": ["ocr_failed(1.png): vision error"],
        }

    summary = run_capture_session(
        run_dir=tmp_path / "run",
        device=CameraDevice(3, "iPhone SE"),
        run_label="warn",
        interval_seconds=300,
        duration_seconds=300,
        now_provider=clock.now,
        sleep_fn=clock.advance,
        capture_once_fn=warning_capture_once,
    )
    assert summary["failure_count"] == 1
    assert summary["failures"][0]["frame_id"] == "2026-12-17T11:30"


# --- System One client ------------------------------------------------------


@pytest.mark.parametrize(
    ("source_size", "expect_min_side"),
    [((3000, 1500), 280), ((200, 150), 280)],
)
def test_prepare_image_for_systemone_resizes_and_strips_metadata(
    tmp_path, source_size, expect_min_side
):
    source = tmp_path / "source.jpg"
    Image.new("RGB", source_size, (100, 120, 140)).save(
        source, "JPEG", exif=b"Exif\x00\x00dummy"
    )
    output = tmp_path / "prepared.jpg"
    prepare_image_for_systemone(source, output)
    with Image.open(output) as image:
        width, height = image.size
        assert max(width, height) <= 1568
        assert min(width, height) >= expect_min_side
        assert width * height <= 1568 * 1568
        assert image.format == "JPEG"
        assert len(image.getexif()) == 0


class FakeResponse:
    def __init__(self, status_code: int, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def test_call_systemone_sends_image_assets_and_decision_headers(tmp_path):
    image = write_jpeg(tmp_path / "frame.jpg")
    reference, asset = build_image_asset(image)
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return FakeResponse(
            200,
            {
                "model": "jev-1.14",
                "answers": {"ok": {"type": "noul", "noul": 0.9}},
                "usage": {"input_tokens": 10},
            },
        )

    body = call_systemone(
        model="jev-1.14",
        state={"camera_image": reference},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        assets={reference: asset},
        api_key="secret-key",
        http_post=fake_post,
    )
    assert body["answers"]["ok"]["noul"] == 0.9
    url, headers, payload, timeout = calls[0]
    assert url == "https://opencode.ai/inference/go/systemone/v1/systemone"
    assert headers["Authorization"] == "Bearer secret-key"
    assert headers["User-Agent"] == "obsidian-ai-hub/1.0"
    assert headers["TypeSafe-Danger-Zone-Images"] == "true"
    assert payload["assets"][reference]["data_base64"] == base64.b64encode(
        image.read_bytes()
    ).decode("ascii")


def test_call_systemone_text_only_has_no_image_header_or_assets():
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((headers, json))
        return FakeResponse(
            200,
            {"model": "m", "answers": {"ok": {"type": "noul", "noul": 0.1}}},
        )

    call_systemone(
        model="m",
        state={"screen": {}},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        api_key="key",
        http_post=fake_post,
    )
    headers, payload = calls[0]
    assert "TypeSafe-Danger-Zone-Images" not in headers
    assert "assets" not in payload


def test_call_ollama_systemone_sends_images_to_local_endpoint():
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json))
        return FakeResponse(
            200,
            {
                "model": "d3:4b",
                "answers": {"ok": {"type": "noul", "noul": 0.8}},
                "usage": {"input_tokens": 20, "output_tokens": 0},
            },
        )

    assert (
        ollama_systemone_url("http://localhost:11434/")
        == "http://localhost:11434/v1/systemone"
    )
    assert (
        ollama_systemone_url("http://localhost:11434/v1")
        == "http://localhost:11434/v1/systemone"
    )
    with pytest.raises(SystemOneError):
        ollama_systemone_url("   ")
    with pytest.raises(SystemOneError):
        ollama_systemone_url("http://example.com:11434")

    body = call_ollama_systemone(
        model="d3:4b",
        state={"screen": {}},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        images=["base64-jpeg"],
        base_url="http://localhost:11434",
        http_post=fake_post,
    )
    assert body["answers"]["ok"]["noul"] == 0.8
    url, headers, payload = calls[0]
    assert url == "http://localhost:11434/v1/systemone"
    assert "Authorization" not in headers
    assert headers["User-Agent"] == "obsidian-ai-hub/1.0"
    assert payload["images"] == ["base64-jpeg"]
    assert payload["model"] == "d3:4b"


def test_call_ollama_systemone_reports_http_error():
    def fake_post(url, headers, json, timeout):
        return FakeResponse(404, {"error": "model 'missing' not found"})

    with pytest.raises(SystemOneError) as excinfo:
        call_ollama_systemone(
            model="missing",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            http_post=fake_post,
        )
    assert "HTTP 404" in str(excinfo.value)


def test_call_ollama_systemone_disables_env_proxies_for_default_transport(monkeypatch):
    calls = []

    def fake_httpx_post(url, headers, json, timeout, trust_env):
        calls.append(trust_env)
        return FakeResponse(
            200,
            {
                "model": "d3:4b",
                "answers": {"ok": {"type": "noul", "noul": 0.5}},
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        )

    monkeypatch.setattr(
        "obsidian_ai_hub.activity.camera_validation.systemone.httpx.post",
        fake_httpx_post,
    )
    call_ollama_systemone(
        model="d3:4b",
        state="x",
        questions={"ok": {"type": "noul", "instructions": "?"}},
        base_url="http://127.0.0.1:11434",
    )
    assert calls == [False]


def test_call_ollama_systemone_rejects_non_loopback_before_posting():
    def forbidden_post(*args, **kwargs):
        raise AssertionError("must not POST to non-loopback host")

    with pytest.raises(SystemOneError):
        call_ollama_systemone(
            model="d3:4b",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            base_url="http://192.168.1.10:11434",
            http_post=forbidden_post,
        )


def test_call_systemone_reports_http_error_without_credentials():
    def fake_post(url, headers, json, timeout):
        return FakeResponse(
            400,
            {"type": "error", "error": {"type": "BadRequest", "message": "bad state"}},
        )

    with pytest.raises(SystemOneError) as excinfo:
        call_systemone(
            model="m",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            api_key="secret-key",
            http_post=fake_post,
        )
    assert "HTTP 400" in str(excinfo.value)
    assert "secret-key" not in str(excinfo.value)


def test_validate_answers_enforces_choice_allowlist_and_noul_range():
    questions = {
        "primary_category": {
            "type": "choice",
            "instructions": "?",
            "criteria": {"c01": "A", "unknown": "U"},
        },
        "at_desk": {"type": "noul", "instructions": "?"},
    }
    valid = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.8,
            "probabilities": {"c01": 0.8, "unknown": 0.2},
        },
        "at_desk": {"type": "noul", "noul": 0.7},
    }
    assert validate_answers(valid, questions) == []

    invalid = {
        "primary_category": {
            "type": "choice",
            "choice": "free_text",
            "confidence": 1.2,
            "probabilities": {"c01": 1.0},
        },
        "at_desk": {"type": "noul", "noul": 1.5},
    }
    errors = validate_answers(invalid, questions)
    assert any("choice" in error for error in errors)
    assert any("probability missing" in error for error in errors)
    assert any("confidence" in error for error in errors)
    assert any("noul" in error for error in errors)


def test_validate_answers_rejects_bad_probability_values_and_sums():
    questions = {
        "primary_category": {
            "type": "choice",
            "instructions": "?",
            "criteria": {"c01": "A", "unknown": "U"},
        },
        "at_desk": {"type": "noul", "instructions": "?"},
    }
    bad_values = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.9,
            "probabilities": {"c01": "oops", "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": 0.5},
    }
    errors = validate_answers(bad_values, questions)
    assert any("invalid probability" in error for error in errors)

    bad_sum = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.9,
            "probabilities": {"c01": 0.2, "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": 0.5},
    }
    errors = validate_answers(bad_sum, questions)
    assert any("do not sum to 1" in error for error in errors)

    bad_bool = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": True,
            "probabilities": {"c01": 0.9, "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": True},
    }
    errors = validate_answers(bad_bool, questions)
    assert any("invalid confidence" in error for error in errors)
    assert any("invalid noul" in error for error in errors)


# --- Phase 0 model check ----------------------------------------------------


CATEGORIES = [
    {"category_id": "c01", "name": "Category A", "description": "first"},
    {"category_id": "c02", "name": "Category B", "description": ""},
]


def test_build_state_and_assets_separates_screen_and_camera_inputs(tmp_path):
    entry = {
        "captured_at": "2026-12-17T10:00:00+09:00",
        "screen_locked": False,
        "app_name": "Code",
        "window_title": "main.py",
        "ocr_text": "print(1)",
        "clipboard_text": "clip",
    }
    prepared = write_jpeg(tmp_path / "prepared.jpg")

    state, assets = build_state_and_assets(
        entry, condition="screen_text_only", prepared_image_path=prepared
    )
    assert set(state) == {"captured_at", "screen"}
    assert assets == {}

    camera_state, camera_assets = build_state_and_assets(
        entry, condition="camera_only", prepared_image_path=prepared
    )
    assert isinstance(camera_state, list) and len(camera_state) == 2
    assert set(camera_state[0]) == {"captured_at", "camera_note"}
    assert len(camera_assets) == 1
    reference = camera_state[1]
    assert isinstance(reference, str)
    assert reference in camera_assets
    assert camera_assets[reference]["type"] == "image"

    both_state, both_assets = build_state_and_assets(
        entry, condition="both", prepared_image_path=prepared
    )
    assert isinstance(both_state, list) and len(both_state) == 2
    assert "screen" in both_state[0]
    assert both_state[1] in both_assets
    assert len(both_assets) == 1

    with pytest.raises(ValueError):
        build_state_and_assets(entry, condition="camera_only", prepared_image_path=None)
    with pytest.raises(ValueError):
        build_state_and_assets(entry, condition="unknown", prepared_image_path=prepared)


def test_build_local_state_and_images_uses_top_level_images(tmp_path):
    entry = {
        "captured_at": "2026-12-17T10:00:00+09:00",
        "screen_locked": False,
        "app_name": "Code",
        "window_title": "main.py",
        "ocr_text": "print(1)",
        "clipboard_text": "clip",
    }
    prepared = write_jpeg(tmp_path / "prepared.jpg")
    state, images = build_local_state_and_images(
        entry, condition="screen_text_only", prepared_image_path=prepared
    )
    assert "screen" in state and images == []

    state, images = build_local_state_and_images(
        entry, condition="both", prepared_image_path=prepared
    )
    assert isinstance(state, dict)
    assert "screen" in state and "camera_note" in state
    assert len(images) == 1
    assert base64.b64decode(images[0]) == prepared.read_bytes()

    with pytest.raises(ValueError):
        build_local_state_and_images(
            entry, condition="camera_only", prepared_image_path=None
        )


def test_split_model_spec_distinguishes_local_ollama_models():
    assert split_model_spec("ollama:d3:4b") == ("ollama", "d3:4b")
    assert split_model_spec("OLLAMA:d3:4b") == ("ollama", "d3:4b")
    assert split_model_spec("jev-1.14") == ("opencode_go", "jev-1.14")
    with pytest.raises(ValueError):
        split_model_spec("ollama:")


def test_run_model_check_persists_results_and_continues_after_model_error(tmp_path):
    run_dir = tmp_path / "run"
    frames_dir = run_dir / "frames" / "2026-12-17"
    write_jpeg(frames_dir / "2026-12-17T10:00.jpg")
    write_jpeg(frames_dir / "2026-12-17T10:05.jpg")
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    frames = [
        {
            "frame_id": "2026-12-17T10:00",
            "captured_at": "2026-12-17T10:00:00+09:00",
            "camera_ok": True,
            "camera_image": "frames/2026-12-17/2026-12-17T10:00.jpg",
            "screen_locked": False,
            "app_name": "Code",
            "window_title": "main.py",
            "ocr_text": "",
            "clipboard_text": "",
        },
        {
            "frame_id": "2026-12-17T10:05",
            "captured_at": "2026-12-17T10:05:00+09:00",
            "camera_ok": True,
            "camera_image": "frames/2026-12-17/2026-12-17T10:05.jpg",
            "screen_locked": False,
            "app_name": "Code",
            "window_title": "main.py",
            "ocr_text": "",
            "clipboard_text": "",
        },
        {
            "frame_id": "2026-12-17T10:10",
            "captured_at": "2026-12-17T10:10:00+09:00",
            "camera_ok": False,
            "camera_image": None,
            "screen_locked": False,
        },
    ]
    (metadata_dir / "frames.jsonl").write_text(
        "\n".join(json.dumps(row) for row in frames) + "\n"
    )
    clock = FakeClock(datetime(2026, 12, 17, 12, 0, tzinfo=JST))
    calls = []

    def fake_caller(**kwargs):
        calls.append(kwargs)
        if kwargs["model"] == "bad-model":
            raise RuntimeError("provider failure")
        assert kwargs["assets"] is not None
        return {
            "model": kwargs["model"],
            "answers": {
                "primary_category": {
                    "type": "choice",
                    "choice": "c01",
                    "confidence": 0.9,
                    "probabilities": {"c01": 0.9, "c02": 0.0, "unknown": 0.1},
                },
                "at_desk": {"type": "noul", "noul": 0.95},
            },
            "usage": {
                "input_tokens": 500,
                "opencode": {"list_cost": 0.0001},
            },
        }

    results = run_model_check(
        run_dir,
        models=("good-model", "bad-model"),
        max_frames=1,
        categories=CATEGORIES,
        opencode_caller=fake_caller,
        now_provider=clock.now,
    )

    assert len(results) == 2
    assert len(calls) == 2
    assert results[0]["ok"] is True and results[0]["valid"] is True
    assert results[0]["list_cost_usd"] == 0.0001
    assert results[1]["ok"] is False
    assert "provider failure" in results[1]["error"]

    lines = (run_dir / "model_check.jsonl").read_text().strip().splitlines()
    assert len(lines) == 2
    summary = json.loads((run_dir / "model_check_summary.json").read_text())
    assert summary["attempts"] == 2
    assert summary["per_model"]["good-model"]["valid_count"] == 1
    assert summary["per_model"]["bad-model"]["error_count"] == 1
    assert summary["frame_ids"] == ["2026-12-17T10:00"]


def test_run_model_check_screen_only_condition_sends_no_image(tmp_path):
    run_dir = tmp_path / "run"
    write_jpeg(run_dir / "frames" / "2026-12-17" / "2026-12-17T10:00.jpg")
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    frame = {
        "frame_id": "2026-12-17T10:00",
        "captured_at": "2026-12-17T10:00:00+09:00",
        "camera_ok": True,
        "camera_image": "frames/2026-12-17/2026-12-17T10:00.jpg",
        "screen_locked": False,
        "app_name": "Code",
        "window_title": "main.py",
        "ocr_text": "",
        "clipboard_text": "",
    }
    (metadata_dir / "frames.jsonl").write_text(json.dumps(frame) + "\n")
    calls = []

    def fake_caller(**kwargs):
        calls.append(kwargs)
        return {
            "model": kwargs["model"],
            "answers": {
                "primary_category": {
                    "type": "choice",
                    "choice": "c01",
                    "confidence": 0.5,
                    "probabilities": {"c01": 0.5, "c02": 0.0, "unknown": 0.5},
                },
                "at_desk": {"type": "noul", "noul": 0.5},
            },
            "usage": {"input_tokens": 100},
        }

    results = run_model_check(
        run_dir,
        models=("m",),
        max_frames=1,
        condition="screen_text_only",
        categories=CATEGORIES,
        opencode_caller=fake_caller,
    )
    assert results[0]["valid"] is True
    assert results[0]["provider"] == "opencode_go"
    assert calls[0]["assets"] is None
    assert isinstance(calls[0]["state"], dict)
    assert "screen" in calls[0]["state"]
    assert "camera_note" not in calls[0]["state"]


def test_run_model_check_dispatches_local_ollama_without_remote_call(tmp_path):
    run_dir = tmp_path / "run"
    write_jpeg(run_dir / "frames" / "2026-12-17" / "2026-12-17T10:00.jpg")
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    frame = {
        "frame_id": "2026-12-17T10:00",
        "captured_at": "2026-12-17T10:00:00+09:00",
        "camera_ok": True,
        "camera_image": "frames/2026-12-17/2026-12-17T10:00.jpg",
        "screen_locked": False,
        "app_name": "Code",
        "window_title": "main.py",
        "ocr_text": "",
        "clipboard_text": "",
    }
    (metadata_dir / "frames.jsonl").write_text(json.dumps(frame) + "\n")
    local_calls = []

    def forbidden_remote(**kwargs):
        raise AssertionError("remote caller must not be used for ollama model")

    def fake_local(**kwargs):
        local_calls.append(kwargs)
        return {
            "model": "d3:4b",
            "answers": {
                "primary_category": {
                    "type": "choice",
                    "choice": "c01",
                    "confidence": 0.7,
                    "probabilities": {"c01": 0.7, "c02": 0.0, "unknown": 0.3},
                },
                "at_desk": {"type": "noul", "noul": 0.9},
            },
            "usage": {"input_tokens": 800, "output_tokens": 0},
        }

    results = run_model_check(
        run_dir,
        models=("ollama:d3:4b",),
        max_frames=1,
        categories=CATEGORIES,
        opencode_caller=forbidden_remote,
        ollama_caller=fake_local,
    )
    assert results[0]["ok"] is True and results[0]["valid"] is True
    assert results[0]["provider"] == "ollama"
    assert results[0]["model"] == "ollama:d3:4b"
    assert results[0]["list_cost_usd"] is None
    assert local_calls[0]["model"] == "d3:4b"
    assert isinstance(local_calls[0]["state"], dict)
    assert len(local_calls[0]["images"]) == 1
    assert base64.b64decode(local_calls[0]["images"][0]).startswith(b"\xff\xd8")


def test_render_gate0_report_writes_report_from_run_artifacts(tmp_path):
    run_dir = tmp_path / "run"
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    (metadata_dir / "capture_summary.json").write_text(
        json.dumps(
            {
                "device": {"index": 3, "name": "iPhone SE"},
                "frames_total": 2,
                "frames_unlocked": 2,
                "frames_locked": 0,
                "camera_ok_count": 2,
                "screen_ok_count": 2,
                "failure_count": 0,
                "pairing_skew_seconds": {
                    "median": 0.5,
                    "max": 0.7,
                    "count": 2,
                    "over_target_count": 0,
                    "target_seconds": 2.0,
                },
                "camera_quality": {
                    "luminance": {"median": 100.0},
                    "dim_count": 0,
                    "low_contrast_count": 0,
                },
                "locked_capture": {
                    "attempted": False,
                    "camera_captured_frames": 0,
                    "verified": False,
                },
            }
        )
    )
    (run_dir / "model_check.jsonl").write_text(
        json.dumps(
            {
                "model": "good-model",
                "frame_id": "2026-12-17T10:00",
                "ok": True,
                "valid": True,
                "answers": {
                    "primary_category": {"type": "choice", "choice": "c01"}
                },
                "usage": {"input_tokens": 500},
                "list_cost_usd": 0.0001,
                "latency_seconds": 1.2,
            }
        )
        + "\n"
    )
    (run_dir / "model_check_summary.json").write_text(
        json.dumps(
            {
                "checked_at": "2026-12-17T12:00:00+09:00",
                "condition": "both",
                "frame_ids": ["2026-12-17T10:00"],
                "attempts": 1,
                "ok_count": 1,
                "valid_count": 1,
                "error_count": 0,
                "per_model": {
                    "good-model": {
                        "attempts": 1,
                        "ok_count": 1,
                        "valid_count": 1,
                        "error_count": 0,
                        "latency_seconds_mean": 1.2,
                        "input_tokens_total": 500.0,
                        "list_cost_usd_total": 0.0001,
                    }
                },
            }
        )
    )
    report_path = render_gate0_report(run_dir)
    assert report_path == run_dir / "gate0.md"
    assert report_path.exists()
    content = report_path.read_text(encoding="utf-8")
    assert "iPhone SE" in content
    assert "good-model" in content
    assert "2026-12-17T10:00" in content


def test_cli_capture_consumes_current_summary_shape(monkeypatch, tmp_path):
    import obsidian_ai_hub.activity.camera_validation.cli as cli
    from obsidian_ai_hub.activity.camera_validation.capture import summarize_capture

    clock = FakeClock(datetime(2026, 12, 17, 12, 0, tzinfo=JST))
    summary = summarize_capture(
        [],
        run_label="r",
        started_at=clock.now(),
        ended_at=clock.now(),
        device=CameraDevice(3, "iPhone SE"),
        interval_seconds=300,
        duration_seconds=300,
        warmup_frames=0,
    )
    monkeypatch.setattr(cli, "list_cameras", lambda: [CameraDevice(3, "iPhone SE")])
    monkeypatch.setattr(cli, "run_capture_session", lambda **kwargs: summary)
    monkeypatch.setattr(
        cli, "render_gate0_report", lambda run_dir: run_dir / "gate0.md"
    )
    rc = cli.main(
        [
            "capture",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "r",
            "--camera",
            "iPhone SE",
            "--duration-seconds",
            "60",
        ]
    )
    assert rc == 0


def test_resolve_run_dir_rejects_path_traversal(tmp_path):
    assert resolve_run_dir(tmp_path, "gate0_2026-12-17") == tmp_path / "gate0_2026-12-17"
    for bad in ("../escape", "a/b", "", ".", "..", "with space", "run\n"):
        with pytest.raises(ValueError):
            resolve_run_dir(tmp_path, bad)


def test_read_frames_and_report_skip_malformed_jsonl_lines(tmp_path):
    run_dir = tmp_path / "run"
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    (metadata_dir / "frames.jsonl").write_text(
        json.dumps({"frame_id": "ok"}) + "\n" + '{"frame_id": "broken"\n'
    )
    assert [row["frame_id"] for row in read_frames(run_dir)] == ["ok"]

    (run_dir / "model_check.jsonl").write_text(
        json.dumps({"model": "m", "frame_id": "ok"}) + "\n" + '{"model": "broken"\n'
    )
    report_path = render_gate0_report(run_dir)
    assert report_path.exists()
