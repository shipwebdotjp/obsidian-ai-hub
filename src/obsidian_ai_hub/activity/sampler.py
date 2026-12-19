"""Lightweight foreground-activity sampler for the activity timeline.

The poll loop only appends raw observations to a date-partitioned JSONL file
and never touches the application database or an LLM. Change-triggered screen
evidence is handled by ``activity.evidence`` in one coalescing worker thread
inside this process; failures there never stop sampling.

Run it as a long-lived LaunchAgent (see ``docs/activity-pilot/README.md``) or
once for a smoke test::

    uv run python -m obsidian_ai_hub.activity.sampler --once --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from AppKit import NSScreen, NSWorkspace
from ApplicationServices import AXIsProcessTrusted
from Quartz import (
    CGEventSourceCounterForEventType,
    CGEventSourceSecondsSinceLastEventType,
    CGPreflightScreenCaptureAccess,
    CGSessionCopyCurrentDictionary,
    kCGAnyInputEventType,
    kCGEventKeyDown,
    kCGEventLeftMouseDown,
    kCGEventMouseMoved,
    kCGEventRightMouseDown,
    kCGEventScrollWheel,
    kCGEventSourceStateHIDSystemState,
)

from obsidian_ai_hub.utils import accessibility

logger = logging.getLogger(__name__)

SAMPLER_VERSION = 2
DEFAULT_OUTPUT_DIR = Path("logs") / "activity_pilot"
DEFAULT_INTERVAL_SECONDS = 10.0
DEFAULT_HEARTBEAT_SECONDS = 30.0
DEFAULT_IDLE_TRANSITION_SECONDS = 60.0
MIN_WINDOW_WIDTH = 80.0
MIN_WINDOW_HEIGHT = 80.0
MIN_WINDOW_AREA = 10_000.0

LOCKED_SESSION_KEY = "CGSSessionScreenIsLocked"


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def get_idle_seconds() -> float | None:
    """Seconds since the last HID event (keyboard, mouse, trackpad)."""
    try:
        value = CGEventSourceSecondsSinceLastEventType(
            kCGEventSourceStateHIDSystemState, kCGAnyInputEventType
        )
    except Exception:
        logger.warning("failed to read idle seconds", exc_info=True)
        return None
    return _safe_float(value)


def get_input_event_count() -> int | None:
    """Monotonic count of HID events. Only the difference is meaningful."""
    try:
        value = CGEventSourceCounterForEventType(
            kCGEventSourceStateHIDSystemState, kCGAnyInputEventType
        )
    except Exception:
        logger.warning("failed to read input event count", exc_info=True)
        return None
    return _safe_int(value)


_INPUT_COUNT_EVENT_TYPES = (
    ("mouse_moved", kCGEventMouseMoved),
    ("left_click", kCGEventLeftMouseDown),
    ("right_click", kCGEventRightMouseDown),
    ("scroll", kCGEventScrollWheel),
    ("key", kCGEventKeyDown),
)


def get_input_event_counts() -> dict[str, int | None]:
    """Monotonic per-type HID counters (counts only, never key contents)."""
    counts: dict[str, int | None] = {}
    for label, event_type in _INPUT_COUNT_EVENT_TYPES:
        try:
            value = CGEventSourceCounterForEventType(
                kCGEventSourceStateHIDSystemState, event_type
            )
            counts[label] = _safe_int(value)
        except Exception:
            logger.warning("failed to read %s input count", label, exc_info=True)
            counts[label] = None
    return counts


def is_screen_locked() -> bool:
    try:
        session = CGSessionCopyCurrentDictionary()
    except Exception:
        logger.warning("failed to read the login session", exc_info=True)
        return False
    if not session:
        return False
    try:
        return bool(session.get(LOCKED_SESSION_KEY))
    except AttributeError:
        try:
            return bool(session[LOCKED_SESSION_KEY])
        except KeyError:
            return False


def _window_dimensions(window: dict[str, Any]) -> tuple[float, float]:
    bounds = window.get("bounds")
    if not isinstance(bounds, dict):
        return 0.0, 0.0
    width = _safe_float(bounds.get("Width")) or 0.0
    height = _safe_float(bounds.get("Height")) or 0.0
    return max(0.0, width), max(0.0, height)


def is_significant_window(window: dict[str, Any]) -> bool:
    if window.get("layer") != 0:
        return False
    if (_safe_float(window.get("alpha")) or 0.0) <= 0:
        return False
    width, height = _window_dimensions(window)
    return (
        width >= MIN_WINDOW_WIDTH
        and height >= MIN_WINDOW_HEIGHT
        and width * height >= MIN_WINDOW_AREA
    )


def select_frontmost_window(
    windows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Pick the topmost normal window; tiny helper windows are ignored.

    CGWindowListCopyWindowInfo returns windows in z-order. Some apps keep tiny
    helper windows at layer 0, so the first normal-sized layer-0 window is the
    active application window. If that window has no title, prefer another
    titled window belonging to the same process.
    """
    significant = [item for item in windows if is_significant_window(item)]
    if not significant:
        return None
    top = significant[0]
    if top.get("window_title"):
        return top

    owner_pid = top.get("owner_pid")
    if owner_pid is not None:
        titled = next(
            (
                item
                for item in significant
                if item.get("owner_pid") == owner_pid
                and item.get("window_title")
            ),
            None,
        )
        if titled is not None:
            return titled
    return top


def visible_window_summaries(
    windows: list[dict[str, Any]], *, limit: int = 5
) -> list[dict[str, Any]]:
    """Top significant on-screen windows in z-order (parallel-activity cues)."""
    summaries: list[dict[str, Any]] = []
    for window in windows:
        if not is_significant_window(window):
            continue
        summaries.append(
            {
                "app_name": window.get("owner_name"),
                "window_title": window.get("window_title"),
                "window_id": window.get("window_id"),
                "owner_pid": window.get("owner_pid"),
                "bounds": window.get("bounds"),
            }
        )
        if len(summaries) >= limit:
            break
    return summaries


def _frontmost_window_snapshot() -> dict[str, Any]:
    """Read the active app/window from the live window list.

    A long-lived process can observe stale NSWorkspace frontmost application
    objects (dead PIDs, or loginwindow after unlock). The window list is
    queried fresh on every poll, so use the topmost normal window as the
    primary source and fall back to NSWorkspace only when no window is visible.
    """
    windows: list[dict[str, Any]] = []
    try:
        windows = accessibility.list_windows()
    except Exception:
        logger.warning("failed to list on-screen windows", exc_info=True)

    window = select_frontmost_window(windows)
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    fallback_name = app.localizedName() if app is not None else None
    fallback_pid = app.processIdentifier() if app is not None else None

    if window is not None:
        app_name = window.get("owner_name") or fallback_name
        owner_pid = window.get("owner_pid")
        pid = owner_pid if owner_pid is not None else fallback_pid
        window_title = window.get("window_title")
        window_id = window.get("window_id")
        window_bounds = window.get("bounds")
    else:
        app_name = fallback_name
        pid = fallback_pid
        window_title = None
        window_id = None
        window_bounds = None

    return {
        "app_name": app_name,
        "window_title": window_title,
        "window_id": window_id,
        "window_bounds": window_bounds,
        "owner_pid": pid,
        "screen_count": _screen_count(),
        "visible_windows": visible_window_summaries(windows),
    }


def _screen_count() -> int | None:
    try:
        return len(NSScreen.screens())
    except Exception:
        logger.warning("failed to read screen count", exc_info=True)
        return None


def build_sample(
    *,
    sampled_at: datetime,
    app_name: str | None,
    window_title: str | None,
    window_id: int | None,
    window_bounds: dict[str, Any] | None,
    owner_pid: int | None,
    idle_seconds: float | None,
    is_locked: bool,
    input_event_count: int | None,
    screen_count: int | None,
    visible_windows: list[dict[str, Any]] | None = None,
    input_counts: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    return {
        "sampler_version": SAMPLER_VERSION,
        "sampled_at": sampled_at.isoformat(timespec="seconds"),
        "sampled_at_unix": sampled_at.timestamp(),
        "app_name": app_name,
        "window_title": window_title,
        "window_id": window_id,
        "window_bounds": window_bounds,
        "owner_pid": owner_pid,
        "idle_seconds": idle_seconds,
        "is_locked": is_locked,
        "input_event_count": input_event_count,
        "input_counts": input_counts or {},
        "screen_count": screen_count,
        "visible_windows": visible_windows or [],
    }


def collect_sample(now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now().astimezone()
    snapshot = _frontmost_window_snapshot()
    return build_sample(
        sampled_at=moment,
        app_name=snapshot.get("app_name"),
        window_title=snapshot.get("window_title"),
        window_id=_safe_int(snapshot.get("window_id")),
        window_bounds=snapshot.get("window_bounds"),
        owner_pid=_safe_int(snapshot.get("owner_pid")),
        idle_seconds=get_idle_seconds(),
        is_locked=is_screen_locked(),
        input_event_count=get_input_event_count(),
        screen_count=_safe_int(snapshot.get("screen_count")),
        visible_windows=snapshot.get("visible_windows") or [],
        input_counts=get_input_event_counts(),
    )


def _idle_bucket(sample: dict[str, Any], threshold: float) -> int:
    if threshold <= 0:
        return 0
    idle = _safe_float(sample.get("idle_seconds"))
    if idle is None:
        return 0
    return int(idle >= threshold)


def should_emit(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    *,
    last_emitted_at: datetime | None,
    heartbeat_seconds: float,
    idle_transition_seconds: float = DEFAULT_IDLE_TRANSITION_SECONDS,
) -> bool:
    """Emit on context/state change, or at the heartbeat interval."""
    if previous is None or last_emitted_at is None:
        return True

    for key in ("app_name", "window_title", "window_id", "is_locked"):
        if previous.get(key) != current.get(key):
            return True

    if _idle_bucket(previous, idle_transition_seconds) != _idle_bucket(
        current, idle_transition_seconds
    ):
        return True

    current_at = datetime.fromisoformat(str(current["sampled_at"]))
    last_at = (
        last_emitted_at.replace(microsecond=0)
        if last_emitted_at.microsecond
        else last_emitted_at
    )
    return (current_at - last_at).total_seconds() >= heartbeat_seconds


def sample_path(output_dir: Path, day: str) -> Path:
    return Path(output_dir) / f"{day}.jsonl"


def write_sample(path: Path, sample: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(sample, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            logger.debug("fsync failed for %s", path, exc_info=True)


def log_permission_status() -> None:
    try:
        screen_capture = bool(CGPreflightScreenCaptureAccess())
    except Exception:
        screen_capture = None
    try:
        accessibility_trusted = bool(AXIsProcessTrusted())
    except Exception:
        accessibility_trusted = None
    logger.info(
        "permissions: screen_capture=%s accessibility=%s",
        screen_capture,
        accessibility_trusted,
    )
    if screen_capture is False:
        logger.warning(
            "Screen Recording permission is not granted to this process; "
            "window titles will be missing from the pilot data."
        )


def run_sampler(
    *,
    output_dir: Path,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
    idle_transition_seconds: float = DEFAULT_IDLE_TRANSITION_SECONDS,
    once: bool = False,
    duration_seconds: float | None = None,
    sample_provider: Callable[[datetime], dict[str, Any]] = collect_sample,
    evidence_fn: Callable[[dict[str, Any]], Any] | None = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> int:
    """Collect samples until stopped. Returns the number of emitted rows."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    if heartbeat_seconds <= 0:
        raise ValueError("heartbeat_seconds must be positive")
    output_dir = Path(output_dir)
    stop = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop
        stop = True

    previous_handlers: dict[int, Any] = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous_handlers[sig] = signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            # Not in the main thread; the caller owns the lifecycle.
            pass

    emitted = 0
    previous: dict[str, Any] | None = None
    last_emitted_at: datetime | None = None
    started_monotonic = time.monotonic()

    try:
        while not stop:
            now = now_provider()
            try:
                sample = sample_provider(now)
            except Exception:
                logger.exception("failed to collect a sample")
                sample = None

            if sample is not None:
                if evidence_fn is not None:
                    try:
                        evidence_fn(sample)
                    except Exception:
                        logger.warning(
                            "evidence observation failed; sampling continues",
                            exc_info=True,
                        )
                if should_emit(
                    previous,
                    sample,
                    last_emitted_at=last_emitted_at,
                    heartbeat_seconds=heartbeat_seconds,
                    idle_transition_seconds=idle_transition_seconds,
                ):
                    path = sample_path(output_dir, now.strftime("%Y-%m-%d"))
                    write_sample(path, sample)
                    emitted += 1
                    last_emitted_at = datetime.fromisoformat(
                        str(sample["sampled_at"])
                    )
                previous = sample

            if once:
                break

            if duration_seconds is not None:
                elapsed = time.monotonic() - started_monotonic
                if elapsed >= duration_seconds:
                    break
                sleep_for = min(interval_seconds, max(0.0, duration_seconds - elapsed))
            else:
                sleep_for = interval_seconds

            if sleep_for > 0:
                time.sleep(sleep_for)
    finally:
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    return emitted


def configure_logging(log_file: Path | None, *, verbose: bool) -> None:
    handlers: list[logging.Handler] = []
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_file,
                maxBytes=1_000_000,
                backupCount=5,
                encoding="utf-8",
            )
        )
    if verbose or log_file is None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Observe foreground activity without writing to the app DB."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for YYYY-MM-DD.jsonl pilot observations",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SECONDS,
        help="Polling interval in seconds",
    )
    parser.add_argument(
        "--heartbeat",
        type=float,
        default=DEFAULT_HEARTBEAT_SECONDS,
        help="Emit at least once per this many seconds",
    )
    parser.add_argument(
        "--idle-transition",
        type=float,
        default=DEFAULT_IDLE_TRANSITION_SECONDS,
        help="Emit when idle time crosses this threshold",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Collect and write a single sample, then exit",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Stop after this many seconds (for smoke tests)",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Rotating log path (default: <output-dir>/sampler.log)",
    )
    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="Do not write a log file",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Also log to stderr",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    output_dir = Path(args.output_dir).expanduser()
    log_file = None if args.no_log_file else (args.log_file or output_dir / "sampler.log")
    configure_logging(log_file, verbose=args.verbose)
    logger.info(
        "starting activity pilot sampler output_dir=%s interval=%ss heartbeat=%ss",
        output_dir,
        args.interval,
        args.heartbeat,
    )
    log_permission_status()
    evidence_fn = None
    collector = None
    try:
        from obsidian_ai_hub.utils import config as app_config

        if getattr(app_config, "ACTIVITY_EVIDENCE_ENABLED", True):
            try:
                from obsidian_ai_hub.activity.evidence import EvidenceCollector

                collector = EvidenceCollector(
                    Path(app_config.ACTIVITY_EVIDENCE_DIR),
                    Path(app_config.SCREENSHOT_PATH),
                )
                collector.start()
                evidence_fn = collector.observe
            except Exception:
                logger.warning(
                    "evidence collector unavailable; sampling continues",
                    exc_info=True,
                )
                collector = None
                evidence_fn = None
        emitted = run_sampler(
            output_dir=output_dir,
            interval_seconds=args.interval,
            heartbeat_seconds=args.heartbeat,
            idle_transition_seconds=args.idle_transition,
            once=args.once,
            duration_seconds=args.duration,
            evidence_fn=evidence_fn,
        )
    finally:
        if collector is not None:
            collector.stop()
    logger.info("activity pilot sampler stopped; emitted=%d", emitted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
