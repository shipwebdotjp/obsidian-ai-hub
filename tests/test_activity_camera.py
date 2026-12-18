from __future__ import annotations

import subprocess

import pytest

from obsidian_ai_hub.activity import camera
from obsidian_ai_hub.activity.camera import (
    CameraDevice,
    CameraError,
    capture_camera_frame,
    normalize_device_name,
    parse_avfoundation_device_list,
    select_camera,
)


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

    monkeypatch.setattr("obsidian_ai_hub.activity.camera.subprocess.run", fake_run)
    with pytest.raises(CameraError):
        capture_camera_frame(3, tmp_path / "frame.jpg", ffmpeg_path="/bin/false")


def test_is_screen_locked_fails_closed_without_session_binding(monkeypatch):
    monkeypatch.setattr(camera, "CGSessionCopyCurrentDictionary", None)
    assert camera.is_screen_locked() is True


def test_is_screen_locked_reads_session_flag(monkeypatch):
    monkeypatch.setattr(
        camera,
        "CGSessionCopyCurrentDictionary",
        lambda: {"CGSSessionScreenIsLocked": True},
    )
    assert camera.is_screen_locked() is True
    monkeypatch.setattr(
        camera,
        "CGSessionCopyCurrentDictionary",
        lambda: {"CGSSessionScreenIsLocked": False},
    )
    assert camera.is_screen_locked() is False
