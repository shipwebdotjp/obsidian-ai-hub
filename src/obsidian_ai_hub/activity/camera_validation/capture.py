"""Frame capture session for the desk-camera validation (Phase 0).

Captures a paired screen observation (app, window title, OCR, clipboard) and
camera frame at a fixed cadence. Raw screen screenshots are temporary and are
deleted after OCR; only the camera frame and metadata remain in the run folder.
No production database, Vault, planner, or scheduler is touched.
"""

from __future__ import annotations

import json
import logging
import shutil
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageFilter, ImageStat

from obsidian_ai_hub.activity.clipboard import get_sanitized_clipboard_text
from obsidian_ai_hub.activity.camera_validation.camera import (
    CameraDevice,
    capture_camera_frame,
)
from obsidian_ai_hub.take_screenshot import capture_screen
from obsidian_ai_hub.utils import accessibility, img2text

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT_ROOT = Path("logs") / "activity_camera_validation"
DEFAULT_INTERVAL_SECONDS = 300.0
DEFAULT_DURATION_SECONDS = 3600.0
DEFAULT_CAMERA_QUERY = "HD Pro Webcam"
DIM_LUMINANCE_THRESHOLD = 25.0
LOW_CONTRAST_THRESHOLD = 10.0
LOW_SHARPNESS_THRESHOLD = 800.0
SHARPNESS_MAX_WIDTH = 800
_LAPLACIAN_KERNEL = (-1, -1, -1, -1, 8, -1, -1, -1, -1)
PAIRING_SKEW_TARGET_SECONDS = 2.0

try:
    from AppKit import NSScreen
    from Quartz import CGSessionCopyCurrentDictionary

    _LOCKED_SESSION_KEY = "CGSSessionScreenIsLocked"
except Exception:  # pragma: no cover - tests may run without AppKit
    NSScreen = None  # type: ignore[assignment]
    CGSessionCopyCurrentDictionary = None  # type: ignore[assignment]
    _LOCKED_SESSION_KEY = "CGSSessionScreenIsLocked"


def now_aware() -> datetime:
    return datetime.now().astimezone()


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


def normalize_ocr_results(ocr_results: list[list[Any]] | list[tuple[Any, Any]]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for item in ocr_results or []:
        try:
            text, _confidence = item
        except (TypeError, ValueError):
            continue
        text = str(text).strip()
        if not text or len(text) <= 1 or text in seen:
            continue
        normalized.append(text)
        seen.add(text)
    return normalized


def _sharpness_laplacian_variance(gray: Image.Image) -> float:
    """Laplacian variance on an 800px grayscale image.

    Pillow's 8-bit kernel clips convolution output to 0..255, so this is a
    relative sharpness score rather than an exact signed Laplacian variance.
    LOW_SHARPNESS_THRESHOLD is calibrated for this implementation.
    """
    width, height = gray.size
    longest = max(width, height)
    if longest > SHARPNESS_MAX_WIDTH:
        scale = SHARPNESS_MAX_WIDTH / longest
        gray = gray.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            Image.Resampling.LANCZOS,
        )
    kernel = ImageFilter.Kernel((3, 3), _LAPLACIAN_KERNEL, scale=1, offset=0)
    filtered = gray.filter(kernel)
    variance = ImageStat.Stat(filtered).var[0]
    return round(float(variance), 3)


def frame_quality_metrics(image_path: Path) -> dict[str, Any]:
    """Return basic luminance/contrast/size/sharpness metrics for a frame."""
    with Image.open(image_path) as image:
        width, height = image.size
        gray = image.convert("L")
        stat = ImageStat.Stat(gray)
        mean = float(stat.mean[0])
        stddev = float(stat.stddev[0]) if stat.stddev else 0.0
        sharpness = _sharpness_laplacian_variance(gray)
    return {
        "camera_width": int(width),
        "camera_height": int(height),
        "luminance_mean": round(mean, 3),
        "luminance_stddev": round(stddev, 3),
        "sharpness": sharpness,
        "dim": mean < DIM_LUMINANCE_THRESHOLD,
        "low_contrast": stddev < LOW_CONTRAST_THRESHOLD,
        "low_sharpness": sharpness < LOW_SHARPNESS_THRESHOLD,
    }


def _safe_iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds") if moment is not None else None


def _safe_seconds_between(later: datetime, earlier: datetime) -> float:
    return round(abs((later - earlier).total_seconds()), 3)


def _default_screen_count() -> int:
    if NSScreen is None:
        return 0
    return len(NSScreen.screens() or [])


def _default_window_info() -> dict[str, Any]:
    try:
        return accessibility.get_active_window_info() or {}
    except Exception as exc:
        logger.warning("Failed to get active window info: %s", exc)
        return {"_error": str(exc)}


def _default_capture_screen(path: Path, display_number: int) -> None:
    capture_screen(path, display=display_number)


def _default_ocr(path: Path) -> list[list[Any]]:
    return img2text.image_to_text(str(path))


def unique_frame_id(now: datetime, existing_ids: set[str]) -> str:
    base = now.strftime("%Y-%m-%dT%H:%M")
    if base not in existing_ids:
        return base
    candidate = f"{base}:{now.strftime('%S')}"
    suffix = 2
    while candidate in existing_ids:
        candidate = f"{base}:{now.strftime('%S')}-{suffix}"
        suffix += 1
    return candidate


def _cleanup_temp_screen_dir(run_dir: Path, frame_id: str, errors: list[str]) -> None:
    temp_screen_dir = run_dir / ".tmp" / "screens" / frame_id
    shutil.rmtree(temp_screen_dir, ignore_errors=True)
    if temp_screen_dir.exists():
        errors.append("screenshot_cleanup_failed")
    for parent in (temp_screen_dir.parent, temp_screen_dir.parent.parent):
        try:
            parent.rmdir()
        except OSError:
            pass


def capture_once(
    *,
    frame_id: str,
    run_dir: Path,
    device: CameraDevice,
    warmup_frames: int = 0,
    now_provider: Callable[[], datetime] = now_aware,
    lock_provider: Callable[[], bool] = is_screen_locked,
    window_info_provider: Callable[[], dict[str, Any]] = _default_window_info,
    screen_count_provider: Callable[[], int] = _default_screen_count,
    screen_capture_fn: Callable[[Path, int], None] = _default_capture_screen,
    ocr_fn: Callable[[Path], list[list[Any]]] = _default_ocr,
    camera_capture_fn: Callable[..., Path] = capture_camera_frame,
    clipboard_provider: Callable[[], str] = get_sanitized_clipboard_text,
) -> dict[str, Any]:
    """Capture one screen+camera pair and return its metadata row."""
    run_dir = Path(run_dir)
    entry: dict[str, Any] = {
        "frame_id": frame_id,
        "captured_at": None,
        "device_name": device.name,
        "device_index": device.index,
        "camera_image": None,
        "camera_ok": False,
        "screen_locked": False,
        "screen_capture_ok": False,
        "screen_captured_at": None,
        "camera_captured_at": None,
        "pairing_skew_seconds": None,
        "app_name": None,
        "window_title": None,
        "ocr_text": "",
        "clipboard_text": None,
        "errors": [],
    }

    try:
        started_at = now_provider()
        entry["captured_at"] = _safe_iso(started_at)
        try:
            locked = bool(lock_provider())
        except Exception as exc:
            logger.warning("Failed to read screen lock state: %s", exc)
            entry["errors"].append(f"lock_state_failed: {exc}")
            entry["skipped"] = True
            entry["skip_reason"] = "lock_state_unknown"
            return entry
        if locked:
            # Locked periods are skipped entirely; screen and camera are not read.
            entry["screen_locked"] = True
            entry["skipped"] = True
            entry["skip_reason"] = "screen_locked"
            return entry

        return _capture_once_inner(
            entry=entry,
            frame_id=frame_id,
            run_dir=run_dir,
            device=device,
            warmup_frames=warmup_frames,
            now_provider=now_provider,
            window_info_provider=window_info_provider,
            screen_count_provider=screen_count_provider,
            screen_capture_fn=screen_capture_fn,
            ocr_fn=ocr_fn,
            camera_capture_fn=camera_capture_fn,
            clipboard_provider=clipboard_provider,
        )
    finally:
        _cleanup_temp_screen_dir(run_dir, frame_id, entry["errors"])


def _capture_once_inner(
    *,
    entry: dict[str, Any],
    frame_id: str,
    run_dir: Path,
    device: CameraDevice,
    warmup_frames: int,
    now_provider: Callable[[], datetime],
    window_info_provider: Callable[[], dict[str, Any]],
    screen_count_provider: Callable[[], int],
    screen_capture_fn: Callable[[Path, int], None],
    ocr_fn: Callable[[Path], list[list[Any]]],
    camera_capture_fn: Callable[..., Path],
    clipboard_provider: Callable[[], str],
) -> dict[str, Any]:
    frame_date = frame_id.split("T", 1)[0]
    frame_dir = run_dir / "frames" / frame_date
    camera_path = frame_dir / f"{frame_id}.jpg"
    temp_screen_dir = run_dir / ".tmp" / "screens" / frame_id

    screenshot_paths: list[Path] = []
    screen_completed_at: datetime | None = None

    try:
        window_info = window_info_provider() or {}
        if isinstance(window_info, dict) and window_info.get("_error"):
            entry["errors"].append(f"window_info_failed: {window_info['_error']}")
        entry["app_name"] = window_info.get("app_name") or "Unknown"
        entry["window_title"] = window_info.get("window_title") or "Unknown"
    except Exception as exc:
        entry["errors"].append(f"window_info_failed: {exc}")
        entry["app_name"] = "Unknown"
        entry["window_title"] = "Unknown"

    try:
        display_count = int(screen_count_provider())
    except Exception as exc:
        display_count = 0
        entry["errors"].append(f"screen_count_failed: {exc}")
    if display_count <= 0:
        entry["errors"].append("screen_capture_failed: no displays")
    else:
        temp_screen_dir.mkdir(parents=True, exist_ok=True)
        for display_number in range(1, display_count + 1):
            target = temp_screen_dir / f"{display_number}.png"
            try:
                screen_capture_fn(target, display_number)
                if target.exists():
                    screenshot_paths.append(target)
                else:
                    entry["errors"].append(
                        f"screen_capture_missing: display {display_number}"
                    )
            except Exception as exc:
                entry["errors"].append(
                    f"screen_capture_failed(display {display_number}): {exc}"
                )
        screen_completed_at = now_provider()
        entry["screen_captured_at"] = _safe_iso(screen_completed_at)
        entry["screen_capture_ok"] = bool(screenshot_paths)
        if not screenshot_paths:
            entry["errors"].append("screen_capture_failed: no screenshot files")

    try:
        camera_capture_fn(
            device.index,
            camera_path,
            warmup_frames=warmup_frames,
        )
        camera_completed_at = now_provider()
        entry["camera_ok"] = True
        entry["camera_image"] = camera_path.relative_to(run_dir).as_posix()
        entry["camera_captured_at"] = _safe_iso(camera_completed_at)
    except Exception as exc:
        camera_completed_at = now_provider()
        entry["camera_ok"] = False
        entry["camera_captured_at"] = _safe_iso(camera_completed_at)
        entry["errors"].append(f"camera_capture_failed: {exc}")

    if entry["camera_ok"]:
        try:
            entry.update(frame_quality_metrics(camera_path))
        except Exception as exc:
            entry["camera_ok"] = False
            entry["camera_image"] = None
            entry["errors"].append(f"camera_quality_failed: {exc}")
            try:
                camera_path.unlink(missing_ok=True)
            except OSError:
                pass

    if screenshot_paths:
        ocr_fragments: list[str] = []
        for path in screenshot_paths:
            try:
                ocr_fragments.extend(normalize_ocr_results(ocr_fn(path)))
            except Exception as exc:
                entry["errors"].append(f"ocr_failed({path.name}): {exc}")
        entry["ocr_text"] = "\n".join(dict.fromkeys(ocr_fragments))
        try:
            entry["clipboard_text"] = clipboard_provider()
        except Exception as exc:
            entry["errors"].append(f"clipboard_failed: {exc}")
        if screen_completed_at is not None and entry["camera_ok"]:
            entry["pairing_skew_seconds"] = _safe_seconds_between(
                camera_completed_at, screen_completed_at
            )

    return entry


def _numeric_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "max": None, "mean": None, "median": None}
    return {
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
    }


def summarize_capture(
    entries: list[dict[str, Any]],
    *,
    run_label: str,
    started_at: datetime,
    ended_at: datetime,
    device: CameraDevice,
    interval_seconds: float,
    duration_seconds: float,
    warmup_frames: int,
    skipped_by_reason: dict[str, int] | None = None,
    skipped_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    skews = [
        float(entry["pairing_skew_seconds"])
        for entry in entries
        if entry.get("pairing_skew_seconds") is not None
    ]
    luminance = [
        float(entry["luminance_mean"])
        for entry in entries
        if entry.get("luminance_mean") is not None
    ]
    contrast = [
        float(entry["luminance_stddev"])
        for entry in entries
        if entry.get("luminance_stddev") is not None
    ]
    sharpness_values = [
        float(entry["sharpness"])
        for entry in entries
        if entry.get("sharpness") is not None
    ]
    low_sharpness_frames = [
        entry.get("frame_id")
        for entry in entries
        if entry.get("low_sharpness")
    ]
    failures = [
        {
            "frame_id": entry.get("frame_id"),
            "errors": entry.get("errors", []),
        }
        for entry in entries
        if entry.get("errors")
        or not entry.get("camera_ok")
        or not entry.get("screen_capture_ok")
    ]
    skipped = dict(sorted((skipped_by_reason or {}).items()))

    return {
        "run_label": run_label,
        "started_at": _safe_iso(started_at),
        "ended_at": _safe_iso(ended_at),
        "device": {"index": device.index, "name": device.name},
        "interval_seconds": interval_seconds,
        "duration_seconds": duration_seconds,
        "warmup_frames": warmup_frames,
        "frames_total": len(entries),
        "camera_ok_count": sum(1 for entry in entries if entry.get("camera_ok")),
        "screen_ok_count": sum(
            1 for entry in entries if entry.get("screen_capture_ok")
        ),
        "skipped": {
            "count": sum(skipped.values()),
            "by_reason": skipped,
            "locked_count": skipped.get("screen_locked", 0),
            "errors": list(skipped_errors or []),
        },
        "failure_count": len(failures),
        "failures": failures,
        "pairing_skew_seconds": {
            **_numeric_stats(skews),
            "count": len(skews),
            "target_seconds": PAIRING_SKEW_TARGET_SECONDS,
            "over_target_count": sum(
                1 for value in skews if value > PAIRING_SKEW_TARGET_SECONDS
            ),
        },
        "camera_quality": {
            "luminance": _numeric_stats(luminance),
            "luminance_stddev": _numeric_stats(contrast),
            "dim_count": sum(1 for entry in entries if entry.get("dim")),
            "low_contrast_count": sum(
                1 for entry in entries if entry.get("low_contrast")
            ),
            "sharpness": _numeric_stats(sharpness_values),
            "low_sharpness_count": len(low_sharpness_frames),
            "low_sharpness_frames": low_sharpness_frames,
            "dim_threshold": DIM_LUMINANCE_THRESHOLD,
            "low_contrast_threshold": LOW_CONTRAST_THRESHOLD,
            "low_sharpness_threshold": LOW_SHARPNESS_THRESHOLD,
        },
    }


def run_capture_session(
    *,
    run_dir: Path,
    device: CameraDevice,
    run_label: str,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    duration_seconds: float = DEFAULT_DURATION_SECONDS,
    max_frames: int | None = None,
    warmup_frames: int = 0,
    now_provider: Callable[[], datetime] = now_aware,
    sleep_fn: Callable[[float], None] = time.sleep,
    capture_once_fn: Callable[..., dict[str, Any]] = capture_once,
    capture_kwargs: dict[str, Any] | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Run a fixed-interval capture session and return its summary.

    With ``resume=True``, existing frames/skip records in the run directory are
    kept and new frames are appended, so multiple days can share one run label.
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    if max_frames is not None and max_frames <= 0:
        raise ValueError("max_frames must be positive")

    run_dir = Path(run_dir)
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True, exist_ok=True)
    frames_path = metadata_dir / "frames.jsonl"
    skips_path = metadata_dir / "skips.jsonl"
    sessions_path = metadata_dir / "sessions.jsonl"
    if (
        frames_path.exists() or skips_path.exists() or sessions_path.exists()
    ) and not resume:
        raise FileExistsError(
            f"{metadata_dir} already contains capture records; "
            "choose a new run label or pass --resume"
        )

    existing_entries = read_frames(run_dir) if frames_path.exists() else []
    existing_skips = _read_skip_records(skips_path) if skips_path.exists() else []
    existing_sessions = (
        _read_jsonl_records(sessions_path, "session")
        if sessions_path.exists()
        else []
    )

    extra_capture_kwargs = dict(capture_kwargs or {})
    session_started_at = now_provider()
    started_at = session_started_at
    session_end_at = started_at + timedelta(seconds=duration_seconds)
    end_at = session_end_at
    next_at = started_at
    entries: list[dict[str, Any]] = list(existing_entries)
    new_skips: list[dict[str, Any]] = []
    used_ids: set[str] = {
        str(record.get("frame_id"))
        for record in (*existing_entries, *existing_skips)
        if record.get("frame_id")
    }
    session_captured_count = 0

    while next_at < end_at:
        if max_frames is not None and session_captured_count >= max_frames:
            break
        current = now_provider()
        wait_seconds = (next_at - current).total_seconds()
        if wait_seconds > 0:
            sleep_fn(wait_seconds)
        actual_now = now_provider()
        frame_id = unique_frame_id(actual_now, used_ids)
        used_ids.add(frame_id)
        try:
            entry = capture_once_fn(
                frame_id=frame_id,
                run_dir=run_dir,
                device=device,
                warmup_frames=warmup_frames,
                **extra_capture_kwargs,
            )
        except Exception as exc:
            logger.exception("Unexpected capture failure for frame %s", frame_id)
            entry = {
                "frame_id": frame_id,
                "captured_at": actual_now.isoformat(timespec="seconds"),
                "device_name": device.name,
                "device_index": device.index,
                "camera_image": None,
                "camera_ok": False,
                "screen_locked": False,
                "screen_capture_ok": False,
                "pairing_skew_seconds": None,
                "errors": [f"capture_once_failed: {type(exc).__name__}: {exc}"],
            }
        if entry.get("skipped"):
            reason = str(entry.get("skip_reason") or "unknown")
            entry_errors = [str(error) for error in (entry.get("errors") or [])]
            skip_record = {
                "frame_id": frame_id,
                "captured_at": entry.get("captured_at")
                or actual_now.isoformat(timespec="seconds"),
                "reason": reason,
                "errors": entry_errors,
            }
            new_skips.append(skip_record)
            _append_jsonl(skips_path, skip_record)
            logger.info("skipped frame %s reason=%s", frame_id, reason)
            next_at = next_at + timedelta(seconds=interval_seconds)
            continue
        entries.append(entry)
        session_captured_count += 1
        _append_jsonl(frames_path, entry)
        logger.info(
            "captured frame %s camera_ok=%s screen_locked=%s",
            frame_id,
            entry.get("camera_ok"),
            entry.get("screen_locked"),
        )
        next_at = next_at + timedelta(seconds=interval_seconds)

    ended_at = now_provider()
    session_record = {
        "started_at": _safe_iso(session_started_at),
        "ended_at": _safe_iso(ended_at),
        "interval_seconds": interval_seconds,
        "duration_seconds": duration_seconds,
        "warmup_frames": warmup_frames,
        "captured_count": session_captured_count,
        "skipped_count": len(new_skips),
    }
    _append_jsonl(sessions_path, session_record)
    sessions_count = len(existing_sessions) + 1

    all_skips = existing_skips + new_skips
    skipped_by_reason: dict[str, int] = {}
    skipped_errors: list[dict[str, Any]] = []
    for skip_record in all_skips:
        reason = str(skip_record.get("reason") or "unknown")
        skipped_by_reason[reason] = skipped_by_reason.get(reason, 0) + 1
        errors = [str(error) for error in (skip_record.get("errors") or [])]
        if errors:
            skipped_errors.append(
                {
                    "frame_id": skip_record.get("frame_id"),
                    "reason": reason,
                    "errors": errors,
                }
            )

    summary_started_at = _earliest_record_time(
        entries, all_skips, fallback=started_at
    )
    summary_ended_at = ended_at
    summary = summarize_capture(
        entries,
        run_label=run_label,
        started_at=summary_started_at,
        ended_at=summary_ended_at,
        device=device,
        interval_seconds=interval_seconds,
        duration_seconds=duration_seconds,
        warmup_frames=warmup_frames,
        skipped_by_reason=skipped_by_reason,
        skipped_errors=skipped_errors,
    )
    summary["sessions_count"] = sessions_count
    summary["latest_session"] = session_record
    summary_path = metadata_dir / "capture_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def _read_jsonl_records(path: Path, label: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed %s record: %r", label, line[:200])
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _read_skip_records(path: Path) -> list[dict[str, Any]]:
    return _read_jsonl_records(path, "skip")


def read_frames(run_dir: Path) -> list[dict[str, Any]]:
    return _read_jsonl_records(Path(run_dir) / "metadata" / "frames.jsonl", "frame")


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """Append one JSONL record, repairing a missing trailing newline first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as handle:
            handle.seek(-1, 2)
            if handle.read(1) != b"\n":
                prefix = "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(prefix + json.dumps(record, ensure_ascii=False) + "\n")


def _earliest_record_time(
    entries: list[dict[str, Any]],
    skips: list[dict[str, Any]],
    *,
    fallback: datetime,
) -> datetime:
    times: list[datetime] = []
    for entry in (*entries, *skips):
        value = entry.get("captured_at")
        if not isinstance(value, str):
            continue
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            continue
        if fallback.tzinfo is None:
            parsed = parsed.replace(tzinfo=None)
        elif parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=fallback.tzinfo)
        else:
            parsed = parsed.astimezone(fallback.tzinfo)
        times.append(parsed)
    if not times:
        return fallback
    times.append(fallback)
    return min(times)
