"""Local-Vision desk presence detection for the activity timeline.

A single resident ffmpeg stream supplies low-resolution frames. Every
``activity_camera.presence.interval_seconds`` the latest frame is checked with
Vision's human-rectangle request entirely on-device; no image is saved for
presence checks. A small hysteresis tracker turns noisy per-frame detections
into a stable present/absent/unknown sample. Failures (locked screen, stalled
stream, no frame) are recorded as such and never interpreted as absence.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from obsidian_ai_hub.activity.camera import find_ffmpeg, is_screen_locked

logger = logging.getLogger(__name__)

PRESENCE_SOURCE = "local_vision"
DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 360


class ResidentCameraStream:
    """One ffmpeg subprocess streaming raw RGB frames at 1 fps.

    The reader thread keeps only the newest frame. ``pause``/``resume`` let
    the 5-minute facts capture use its existing ffmpeg path without two
    processes holding the same AVFoundation device.
    """

    def __init__(
        self,
        device_index: int,
        *,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        ffmpeg_path: str | None = None,
        process_factory: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self.device_index = int(device_index)
        self.width = int(width)
        self.height = int(height)
        self.ffmpeg_path = ffmpeg_path or find_ffmpeg()
        self._process_factory = process_factory
        self._process: Any | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest: bytes | None = None
        self._latest_at: datetime | None = None
        self._latest_monotonic: float | None = None
        self._frame_event = threading.Event()
        self._stop_event = threading.Event()

    @property
    def frame_size(self) -> int:
        return self.width * self.height * 3

    def _command(self) -> list[str]:
        return [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "avfoundation",
            "-framerate",
            "30",
            "-i",
            f"{self.device_index}:none",
            "-vf",
            f"fps=1,scale={self.width}:{self.height}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]

    def _reader_loop(self, process: Any) -> None:
        stdout = process.stdout
        if stdout is None:
            return
        while not self._stop_event.is_set():
            try:
                data = stdout.read(self.frame_size)
            except (OSError, ValueError):
                break
            if not data or len(data) < self.frame_size:
                break
            with self._lock:
                self._latest = bytes(data[: self.frame_size])
                self._latest_at = datetime.now().astimezone()
                self._latest_monotonic = time.monotonic()
            self._frame_event.set()

    def start(self, *, first_frame_timeout: float = 15.0) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        self._stop_event.clear()
        self._frame_event.clear()
        with self._lock:
            self._latest = None
            self._latest_at = None
            self._latest_monotonic = None
        self._process = self._process_factory(
            self._command(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        self._thread = threading.Thread(
            target=self._reader_loop,
            args=(self._process,),
            name="activity-camera-stream",
            daemon=True,
        )
        self._thread.start()
        if not self._frame_event.wait(timeout=first_frame_timeout):
            self.pause()
            raise RuntimeError("camera stream produced no frame in time")

    def pause(self) -> None:
        self._stop_event.set()
        process = self._process
        self._process = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
            except Exception:
                logger.debug("failed to terminate camera stream", exc_info=True)
            try:
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    logger.debug("failed to kill camera stream", exc_info=True)
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        with self._lock:
            self._latest = None
            self._latest_at = None
            self._latest_monotonic = None
        self._frame_event.clear()

    def resume(self) -> None:
        self.start()

    def stop(self) -> None:
        self.pause()

    def latest_frame(self) -> tuple[bytes, datetime, float] | None:
        with self._lock:
            if self._latest is None or self._latest_at is None or self._latest_monotonic is None:
                return None
            return self._latest, self._latest_at, self._latest_monotonic

    def frame_age_seconds(self) -> float | None:
        with self._lock:
            if self._latest_monotonic is None:
                return None
            return max(0.0, time.monotonic() - self._latest_monotonic)

    def __enter__(self) -> "ResidentCameraStream":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()


def detect_person_in_frame(frame_bytes: bytes, width: int, height: int) -> tuple[bool, float]:
    """Run Vision human-rectangle detection on one raw RGB frame.

    Returns ``(any_detection, max_confidence)``. The caller applies its
    configured confidence threshold through :class:`PresenceTracker`.
    """
    from PIL import Image
    import Vision
    from Foundation import NSURL

    image = Image.frombytes("RGB", (int(width), int(height)), bytes(frame_bytes))
    with tempfile.TemporaryDirectory(prefix="activity_presence_") as tmp_dir:
        path = Path(tmp_dir) / "frame.jpg"
        image.save(path, "JPEG", quality=85)
        url = NSURL.fileURLWithPath_(str(path))
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        request = Vision.VNDetectHumanRectanglesRequest.alloc().init()
        request.setUpperBodyOnly_(True)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"Vision presence request failed: {error}")
        results = request.results() or []
        confidence = max((float(obs.confidence()) for obs in results), default=0.0)
        return bool(results), confidence


class PresenceTracker:
    """Hysteresis over per-frame detections (present-hold + absent-confirm)."""

    def __init__(
        self,
        *,
        present_hold_seconds: float = 60.0,
        absent_confirm_seconds: float = 60.0,
        min_confidence: float = 0.5,
    ) -> None:
        self.present_hold_seconds = float(present_hold_seconds)
        self.absent_confirm_seconds = float(absent_confirm_seconds)
        self.min_confidence = float(min_confidence)
        self.presence = "unknown"
        self._last_detected_at: datetime | None = None
        self._first_absent_at: datetime | None = None

    def update(
        self,
        sampled_at: datetime,
        *,
        detected: bool | None,
        confidence: float | None = None,
    ) -> str:
        if detected is None:
            return self.presence
        confident = bool(detected) and (
            confidence is None or float(confidence) >= self.min_confidence
        )
        if confident:
            self._last_detected_at = sampled_at
            self._first_absent_at = None
            self.presence = "present"
            return self.presence
        if self._first_absent_at is None:
            self._first_absent_at = sampled_at
        if (
            self._last_detected_at is not None
            and (sampled_at - self._last_detected_at).total_seconds()
            <= self.present_hold_seconds
        ):
            self.presence = "present"
            return self.presence
        if (
            sampled_at - self._first_absent_at
        ).total_seconds() >= self.absent_confirm_seconds:
            self.presence = "absent"
            return self.presence
        self.presence = "unknown"
        return self.presence


def _presence_record(
    *,
    sampled_at: datetime,
    status: str,
    presence: str,
    detected: bool | None,
    confidence: float | None,
    error: str | None,
    frame_age_seconds: float | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    return {
        "sampled_at": sampled_at.isoformat(timespec="seconds"),
        "status": status,
        "presence": presence,
        "detected": detected,
        "confidence": round(float(confidence), 4) if confidence is not None else None,
        "source": PRESENCE_SOURCE,
        "error": error,
        "frame_age_seconds": (
            round(float(frame_age_seconds), 3) if frame_age_seconds is not None else None
        ),
        "width": width,
        "height": height,
    }


def run_presence_cycle(
    *,
    stream: ResidentCameraStream | None,
    tracker: PresenceTracker,
    now: datetime | None = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    is_locked_fn: Callable[[], bool] = is_screen_locked,
    detector_fn: Callable[[bytes, int, int], Any] = detect_person_in_frame,
    max_frame_age_seconds: float = 15.0,
) -> dict[str, Any]:
    """Sample one presence observation from the resident stream's latest frame."""
    captured_at = now or now_provider()
    if captured_at.tzinfo is None:
        captured_at = captured_at.astimezone()
    if is_locked_fn():
        return _presence_record(
            sampled_at=captured_at,
            status="capture_skipped",
            presence="unknown",
            detected=None,
            confidence=None,
            error="screen_locked",
            width=getattr(stream, "width", None),
            height=getattr(stream, "height", None),
        )
    latest = stream.latest_frame() if stream is not None else None
    if latest is None:
        age = stream.frame_age_seconds() if stream is not None else None
        return _presence_record(
            sampled_at=captured_at,
            status="failed",
            presence="unknown",  # failures never count as presence/absence
            detected=None,
            confidence=None,
            error="stream_unavailable",
            frame_age_seconds=age,
            width=getattr(stream, "width", None),
            height=getattr(stream, "height", None),
        )
    frame_bytes, _frame_at, frame_monotonic = latest
    age = max(0.0, time.monotonic() - frame_monotonic)
    if age > max_frame_age_seconds:
        return _presence_record(
            sampled_at=captured_at,
            status="failed",
            presence="unknown",  # failures never count as presence/absence
            detected=None,
            confidence=None,
            error="stream_stale",
            frame_age_seconds=age,
            width=stream.width,
            height=stream.height,
        )
    try:
        result = detector_fn(frame_bytes, stream.width, stream.height)
    except Exception as exc:
        logger.warning("presence detection failed: %s", exc)
        return _presence_record(
            sampled_at=captured_at,
            status="failed",
            presence="unknown",  # failures never count as presence/absence
            detected=None,
            confidence=None,
            error=f"{type(exc).__name__}: {exc}",
            frame_age_seconds=age,
            width=stream.width,
            height=stream.height,
        )
    if isinstance(result, tuple):
        detected, confidence = bool(result[0]), float(result[1])
    else:
        confidence = float(result)
        detected = confidence > 0
    presence = tracker.update(captured_at, detected=detected, confidence=confidence)
    return _presence_record(
        sampled_at=captured_at,
        status="done",
        presence=presence,
        detected=detected,
        confidence=confidence,
        error=None,
        frame_age_seconds=age,
        width=stream.width,
        height=stream.height,
    )


def parse_presence_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize stored presence rows with parsed timestamps, sorted by time."""
    parsed: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        raw = record.get("sampled_at")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            sampled_at = datetime.fromisoformat(raw.strip())
        except ValueError:
            continue
        parsed.append({**record, "_sampled_at": sampled_at})
    parsed.sort(key=lambda item: item["_sampled_at"])
    return parsed


def presence_intervals(
    records: list[dict[str, Any]],
    *,
    max_gap_seconds: float = 120.0,
) -> list[tuple[datetime, datetime, str]]:
    """Expand point presence samples into ``(start, end, presence)`` intervals."""
    parsed = parse_presence_records(records)
    intervals: list[tuple[datetime, datetime, str]] = []
    for index, record in enumerate(parsed):
        start = record["_sampled_at"]
        if index + 1 < len(parsed):
            gap = (parsed[index + 1]["_sampled_at"] - start).total_seconds()
            end = start + timedelta(seconds=min(max(gap, 0.0), max_gap_seconds))
        else:
            end = start + timedelta(seconds=max_gap_seconds)
        if end <= start:
            continue
        presence = str(record.get("presence") or "unknown")
        if record.get("status") != "done":
            # Failed/skipped samples carry no presence evidence.
            presence = "unknown"
        elif presence not in ("present", "absent", "unknown"):
            presence = "unknown"
        intervals.append((start, end, presence))
    return intervals
