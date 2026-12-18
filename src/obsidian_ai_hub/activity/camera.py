"""Camera device discovery, screen-lock check, and still-frame capture.

Continuity Camera is exposed to ffmpeg as an AVFoundation video device, so the
production camera sampler can capture a frame from a Python process without
adding an AVFoundation binding dependency. Camera names from macOS may contain
bidi or other format characters, so matching normalizes those and whitespace.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    from Quartz import CGSessionCopyCurrentDictionary

    _LOCKED_SESSION_KEY = "CGSSessionScreenIsLocked"
except Exception:  # pragma: no cover - tests may run without AppKit
    CGSessionCopyCurrentDictionary = None  # type: ignore[assignment]
    _LOCKED_SESSION_KEY = "CGSSessionScreenIsLocked"

VIDEO_DEVICES_HEADER = "AVFoundation video devices:"
AUDIO_DEVICES_HEADER = "AVFoundation audio devices:"
_DEVICE_LINE_RE = re.compile(r"\[(\d+)\]\s+(.*?)\s*$")


def is_screen_locked() -> bool:
    """Return the lock state; fail closed (treat unknown as locked)."""
    if CGSessionCopyCurrentDictionary is None:
        return True
    try:
        session = CGSessionCopyCurrentDictionary()
    except Exception:
        logger.warning("failed to read the login session", exc_info=True)
        return True
    if not session:
        return True
    try:
        return bool(session.get(_LOCKED_SESSION_KEY))
    except AttributeError:
        try:
            return bool(session[_LOCKED_SESSION_KEY])
        except KeyError:
            return False


class CameraError(RuntimeError):
    """Raised when camera discovery or frame capture fails."""


@dataclass(frozen=True)
class CameraDevice:
    index: int
    name: str


def normalize_device_name(name: str) -> str:
    """Normalize a device name for forgiving substring matching."""
    without_format = "".join(
        ch for ch in (name or "") if unicodedata.category(ch) != "Cf"
    )
    return re.sub(r"\s+", "", without_format).casefold()


def parse_avfoundation_device_list(stderr: str) -> list[CameraDevice]:
    """Parse video devices from ``ffmpeg -f avfoundation -list_devices``."""
    devices: list[CameraDevice] = []
    in_video = False
    for line in (stderr or "").splitlines():
        if VIDEO_DEVICES_HEADER in line:
            in_video = True
            continue
        if AUDIO_DEVICES_HEADER in line:
            break
        if not in_video:
            continue
        match = _DEVICE_LINE_RE.search(line)
        if not match:
            continue
        name = match.group(2).strip()
        if not name:
            continue
        devices.append(CameraDevice(index=int(match.group(1)), name=name))
    return devices


def find_ffmpeg() -> str:
    """Return an executable ffmpeg path or raise CameraError."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    fallback = Path("/opt/homebrew/bin/ffmpeg")
    if fallback.exists():
        return str(fallback)
    raise CameraError("ffmpeg is not installed or not on PATH")


def list_cameras(
    *, ffmpeg_path: str | None = None, timeout_seconds: float = 30.0
) -> list[CameraDevice]:
    """List AVFoundation video devices."""
    ffmpeg = ffmpeg_path or find_ffmpeg()
    command = [
        ffmpeg,
        "-hide_banner",
        "-f",
        "avfoundation",
        "-list_devices",
        "true",
        "-i",
        "",
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CameraError(f"Failed to list cameras: {exc}") from exc

    if VIDEO_DEVICES_HEADER not in (completed.stderr or ""):
        detail = (completed.stderr or "").strip().splitlines()
        suffix = f": {detail[-1]}" if detail else ""
        raise CameraError(f"Camera list did not contain AVFoundation devices{suffix}")
    return parse_avfoundation_device_list(completed.stderr or "")


def select_camera(
    devices: list[CameraDevice],
    *,
    index: int | None = None,
    query: str | None = None,
) -> CameraDevice:
    """Select one camera by explicit index or normalized name substring."""
    if index is not None:
        for device in devices:
            if device.index == index:
                return device
        raise CameraError(f"Camera index {index} was not found")

    normalized_query = normalize_device_name(query or "")
    if not normalized_query:
        raise CameraError("Specify a camera name pattern or camera index")

    matches = [
        device
        for device in devices
        if normalized_query in normalize_device_name(device.name)
    ]
    if not matches:
        available = ", ".join(f"[{d.index}] {d.name}" for d in devices) or "(none)"
        raise CameraError(
            f"No camera matched {query!r}. Available video devices: {available}"
        )
    if len(matches) > 1:
        available = ", ".join(f"[{d.index}] {d.name}" for d in matches)
        raise CameraError(
            f"Camera pattern {query!r} matched multiple devices: {available}. "
            "Specify --camera-index."
        )
    return matches[0]


def capture_camera_frame(
    device_index: int,
    output_path: Path,
    *,
    warmup_frames: int = 0,
    ffmpeg_path: str | None = None,
    timeout_seconds: float = 30.0,
) -> Path:
    """Capture one JPEG frame from an AVFoundation device.

    When ``warmup_frames`` > 0, ffmpeg captures that many additional frames in
    the same invocation and only the last frame is kept. This works around a
    dark or uninitialized first frame from freshly opened cameras.
    """
    ffmpeg = ffmpeg_path or find_ffmpeg()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    frames_to_capture = max(1, int(warmup_frames) + 1)

    with tempfile.TemporaryDirectory(
        dir=output_path.parent, prefix=".camera_capture_"
    ) as tmp_dir:
        pattern = Path(tmp_dir) / "frame_%03d.jpg"
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "avfoundation",
            "-framerate",
            "30",
            "-i",
            f"{device_index}:none",
            "-frames:v",
            str(frames_to_capture),
            "-q:v",
            "2",
            str(pattern),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise CameraError(
                "Camera capture timed out. Check macOS Camera permission for the "
                "terminal/ffmpeg process and that no other app is using the camera."
            ) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise CameraError(f"Camera capture failed to start: {exc}") from exc

        frames = sorted(Path(tmp_dir).glob("frame_*.jpg"))
        if completed.returncode != 0 or not frames:
            detail_lines = (completed.stderr or "").strip().splitlines()
            detail = detail_lines[-1] if detail_lines else "no frame was written"
            raise CameraError(
                f"Camera capture failed (exit={completed.returncode}): {detail}"
            )

        selected = frames[-1]
        if selected.stat().st_size <= 0:
            raise CameraError("Camera capture produced an empty frame")
        output_path.write_bytes(selected.read_bytes())
    return output_path
