"""Change-triggered screen evidence collection for activity segments.

The 10-second sampler stays lightweight; this collector runs in one coalescing
background worker inside the same sampler process. It captures screenshots
only on context change, idle return, or a long anchor interval, runs OCR (and
sanitized clipboard capture), and appends one JSON line per capture to
``logs/activity_evidence/YYYY-MM-DD.jsonl``. Images are kept under the shared
screenshot root with no automatic deletion.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

EVIDENCE_VERSION = 1
HARD_CHANGE_MIN_INTERVAL_SECONDS = 10.0
DEFAULT_ANCHOR_SECONDS = 900.0
AWAY_APPS = {"loginwindow", "screensaverengine", "screenlocker", "unknown", ""}
CAPTURE_SCOPE_WINDOW = "window"
CAPTURE_SCOPE_DISPLAY_FALLBACK = "display_fallback"


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _window_center(bounds: Any) -> tuple[float, float] | None:
    if not isinstance(bounds, dict):
        return None
    x = _safe_float(bounds.get("X"))
    y = _safe_float(bounds.get("Y"))
    width = _safe_float(bounds.get("Width"))
    height = _safe_float(bounds.get("Height"))
    if x is None or y is None or width is None or height is None:
        return None
    if width <= 0 or height <= 0:
        return None
    return x + width / 2.0, y + height / 2.0


def _display_for_window_bounds(
    window_bounds: Any,
    screen_frames: list[tuple[int, float, float, float, float]],
) -> int:
    """Pick the display containing the window center.

    ``screen_frames`` are ``(display_index, left, top, width, height)`` in
    top-left global coordinates (CoreGraphics window-bound coordinates).
    """
    center = _window_center(window_bounds)
    if center is None:
        return 1
    cx, cy = center
    for display_index, left, top, width, height in screen_frames:
        if left <= cx < left + width and top <= cy < top + height:
            return display_index
    return 1


def focused_display_index(window_bounds: Any) -> int:
    """Return the 1-based display index containing the focused window."""
    try:
        from AppKit import NSScreen

        screens = NSScreen.screens()
        if not screens:
            return 1
        main_height = float(screens[0].frame().size.height)
        frames: list[tuple[int, float, float, float, float]] = []
        for display_index, screen in enumerate(screens, start=1):
            frame = screen.frame()
            left = float(frame.origin.x)
            bottom = float(frame.origin.y)
            width = float(frame.size.width)
            height = float(frame.size.height)
            top = main_height - (bottom + height)
            frames.append((display_index, left, top, width, height))
        return _display_for_window_bounds(window_bounds, frames)
    except Exception:
        logger.debug("focused display detection failed", exc_info=True)
        return 1


def _parse_window_id(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize_ocr_results(ocr_results: Any) -> list[str]:
    """Normalize Vision OCR ``(text, confidence)`` pairs for evidence text."""
    normalized: list[str] = []
    seen: set[str] = set()
    for item in ocr_results or []:
        try:
            text = str(item[0]).strip()
        except (TypeError, IndexError, KeyError):
            continue
        if len(text) <= 1 or text in seen:
            continue
        seen.add(text)
        normalized.append(text)
    return normalized


def average_hash(image_path: Path) -> str | None:
    """8x8 average hash (hex) used only as a content-change signal."""
    try:
        from PIL import Image

        with Image.open(image_path) as image:
            small = image.convert("L").resize((8, 8))
            pixels = list(small.getdata())
        if not pixels:
            return None
        mean = sum(pixels) / len(pixels)
        bits = "".join("1" if value > mean else "0" for value in pixels)
        return f"{int(bits, 2):016x}"
    except Exception:
        logger.debug("average hash failed for %s", image_path, exc_info=True)
        return None


def _parse_sample_time(sample: dict[str, Any]) -> datetime:
    raw = sample.get("sampled_at")
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        parsed = datetime.fromisoformat(raw.strip())
    else:
        parsed = datetime.now().astimezone()
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


class EvidenceCollector:
    """Decide captures cheaply in ``observe``; do I/O in one worker thread."""

    def __init__(
        self,
        output_dir: Path,
        screenshot_dir: Path,
        *,
        anchor_seconds: float = DEFAULT_ANCHOR_SECONDS,
        capture_fn: Callable[..., Any] | None = None,
        ocr_fn: Callable[[str], Any] | None = None,
        clipboard_fn: Callable[[], str] | None = None,
        display_fn: Callable[[dict[str, Any]], int] | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.screenshot_dir = Path(screenshot_dir)
        self.anchor_seconds = float(anchor_seconds)
        self._capture_fn = capture_fn
        self._ocr_fn = ocr_fn
        self._clipboard_fn = clipboard_fn
        self._display_fn = display_fn
        self._queue: queue.Queue = queue.Queue(maxsize=2)
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._pending = False
        self._last_captured_at: datetime | None = None
        # Captured baseline: triggers always compare against the last sample
        # that actually produced evidence, never against the last poll, so
        # changes observed during cooldown remain detectable afterwards.
        self._last_context: tuple[Any, Any, Any] | None = None
        self._captured_idle_bucket: bool | None = None

    # -- trigger decision (cheap, called from the sampler poll loop) --
    def observe(self, sample: dict[str, Any]) -> bool:
        """Return True when this poll should enqueue an evidence capture."""
        if self._stop_event.is_set():
            return False
        app_name = sample.get("app_name")
        if sample.get("is_locked") or str(app_name or "").strip().casefold() in AWAY_APPS:
            return False
        try:
            now = _parse_sample_time(sample)
        except (TypeError, ValueError):
            return False
        context = (sample.get("app_name"), sample.get("window_title"), sample.get("window_id"))
        idle = sample.get("idle_seconds")
        idle_bucket = bool(idle is not None and float(idle) >= 60.0)
        trigger: str | None = None
        with self._lock:
            if self._pending:
                return False
            if self._last_captured_at is None:
                trigger = "initial"
            else:
                delta = (now - self._last_captured_at).total_seconds()
                context_changed = self._last_context is not None and context != self._last_context
                idle_return = bool(
                    self._captured_idle_bucket and not idle_bucket and idle is not None
                )
                if idle_return and delta >= HARD_CHANGE_MIN_INTERVAL_SECONDS:
                    trigger = "idle_return"
                elif context_changed and delta >= HARD_CHANGE_MIN_INTERVAL_SECONDS:
                    trigger = "context_change"
                elif delta >= self.anchor_seconds:
                    trigger = "anchor"
            if trigger is None:
                return False
            self._pending = True
        queued = dict(sample)
        queued["_evidence_trigger"] = trigger
        self._submit(queued)
        return True

    def _submit(self, item: Any) -> None:
        try:
            self._queue.put_nowait(item)
            return
        except queue.Full:
            pass
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            with self._lock:
                self._pending = False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name="activity-evidence", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 30.0) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            try:
                pending_item = self._queue.get_nowait()
            except queue.Empty:
                pending_item = None
            if pending_item is not None:
                try:
                    self.capture(pending_item)
                except Exception:
                    logger.exception("evidence capture failed during stop")
                finally:
                    with self._lock:
                        self._pending = False
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                with self._lock:
                    self._pending = False
                return
            # Queued captures drain even while stopping; only the sentinel
            # ends the loop, so shutdown cannot silently drop an evidence
            # record that was already triggered.
            try:
                self.capture(item)
            except Exception:
                logger.exception("evidence capture failed")
            finally:
                with self._lock:
                    self._pending = False

    # -- capture (worker thread, or directly in tests) --
    def _capture_screen(
        self,
        target_path: Path,
        display: int,
        window_id: int | None = None,
    ) -> None:
        if self._capture_fn is not None:
            self._capture_fn(target_path, display=display, window_id=window_id)
            return
        from obsidian_ai_hub.take_screenshot import capture_screen

        capture_screen(target_path, display=display, window_id=window_id)

    def _focused_display(self, sample: dict[str, Any]) -> int:
        if self._display_fn is not None:
            try:
                return max(1, int(self._display_fn(sample)))
            except Exception:
                logger.debug("display_fn failed", exc_info=True)
        return focused_display_index(sample.get("window_bounds"))

    def _ocr(self, path: Path) -> list[str]:
        if self._ocr_fn is not None:
            return normalize_ocr_results(self._ocr_fn(str(path)))
        from obsidian_ai_hub.utils import img2text

        return normalize_ocr_results(img2text.image_to_text(str(path)))

    def _clipboard(self) -> str | None:
        try:
            if self._clipboard_fn is not None:
                return self._clipboard_fn()
            from obsidian_ai_hub.activity.clipboard import (
                get_sanitized_clipboard_text,
            )

            return get_sanitized_clipboard_text()
        except Exception:
            logger.debug("clipboard evidence capture failed", exc_info=True)
            return None

    def capture(self, sample: dict[str, Any]) -> dict[str, Any] | None:
        app_name = sample.get("app_name")
        if sample.get("is_locked") or str(app_name or "").strip().casefold() in AWAY_APPS:
            return None
        captured_at = _parse_sample_time(sample)
        trigger = str(sample.get("_evidence_trigger") or "manual")
        save_dir = (
            self.screenshot_dir
            / captured_at.strftime("%Y")
            / captured_at.strftime("%m")
            / captured_at.strftime("%d")
        )
        save_dir.mkdir(parents=True, exist_ok=True)
        timestamp = captured_at.strftime("%Y-%m-%d_%H-%M-%S")

        from obsidian_ai_hub.take_screenshot import get_unique_path

        screenshot_paths: list[str] = []
        ocr_texts: list[str] = []
        capture_scope: str | None = None
        window_id = _parse_window_id(sample.get("window_id"))
        if window_id is not None:
            target = get_unique_path(save_dir, f"{timestamp}_win.jpg")
            try:
                self._capture_screen(target, display=1, window_id=window_id)
            except Exception:
                logger.warning(
                    "evidence window screenshot failed window=%s path=%s; "
                    "falling back to display",
                    window_id,
                    target,
                    exc_info=True,
                )
                try:
                    if target.exists():
                        target.unlink()
                except OSError:
                    logger.debug("failed to remove partial screenshot %s", target)
            else:
                if target.exists():
                    screenshot_paths.append(str(target))
                    capture_scope = CAPTURE_SCOPE_WINDOW
        if not screenshot_paths:
            display = self._focused_display(sample)
            target = get_unique_path(save_dir, f"{timestamp}_d{display}.jpg")
            try:
                self._capture_screen(target, display=display)
            except Exception:
                logger.exception(
                    "evidence screenshot failed display=%s path=%s", display, target
                )
                try:
                    if target.exists():
                        target.unlink()
                except OSError:
                    logger.debug("failed to remove partial screenshot %s", target)
            else:
                if target.exists():
                    screenshot_paths.append(str(target))
                    capture_scope = CAPTURE_SCOPE_DISPLAY_FALLBACK
        if screenshot_paths:
            try:
                ocr_texts.extend(self._ocr(Path(screenshot_paths[0])))
            except Exception:
                logger.exception(
                    "evidence OCR failed path=%s", screenshot_paths[0]
                )
        unique_ocr = list(dict.fromkeys(ocr_texts))
        image_hash = (
            average_hash(Path(screenshot_paths[0])) if screenshot_paths else None
        )
        digest = hashlib.sha1(
            "|".join(
                [
                    captured_at.isoformat(timespec="seconds"),
                    str(sample.get("app_name") or ""),
                    str(sample.get("window_title") or ""),
                    str(sample.get("window_id") or ""),
                    image_hash or "",
                ]
            ).encode("utf-8")
        ).hexdigest()[:10]
        record = {
            "evidence_version": EVIDENCE_VERSION,
            "evidence_id": f"ev_{captured_at.strftime('%Y%m%d%H%M%S')}_{digest}",
            "captured_at": captured_at.isoformat(timespec="seconds"),
            "trigger": trigger,
            "app_name": sample.get("app_name"),
            "window_title": sample.get("window_title"),
            "window_id": sample.get("window_id"),
            "owner_pid": sample.get("owner_pid"),
            "screen_count": sample.get("screen_count"),
            "capture_scope": capture_scope,
            "screenshot_paths": screenshot_paths,
            "ocr_text": "\n".join(unique_ocr)[:12000],
            "image_hash": image_hash,
            "clipboard_text": self._clipboard(),
        }
        self._append(record, captured_at)
        with self._lock:
            self._last_captured_at = captured_at
            self._last_context = (
                sample.get("app_name"),
                sample.get("window_title"),
                sample.get("window_id"),
            )
            idle_value = sample.get("idle_seconds")
            self._captured_idle_bucket = bool(
                idle_value is not None and float(idle_value) >= 60.0
            )
        return record

    def _append(self, record: dict[str, Any], captured_at: datetime) -> Path:
        path = self.output_dir / f"{captured_at.strftime('%Y-%m-%d')}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                logger.debug("fsync failed for %s", path, exc_info=True)
        return path


def load_evidence_records(
    evidence_dir: Path,
    start_date: Any = None,
    end_date: Any = None,
) -> list[dict[str, Any]]:
    """Load evidence records for an inclusive date range (dates or None)."""
    directory = Path(evidence_dir)
    if not directory.is_dir():
        return []

    def _day(value: Any) -> Any:
        return value.date() if isinstance(value, datetime) else value

    start_day = _day(start_date)
    end_day = _day(end_date)
    records: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.jsonl")):
        try:
            from datetime import date as date_type

            file_day = date_type.fromisoformat(path.stem)
        except ValueError:
            continue
        if start_day is not None and file_day < start_day:
            continue
        if end_day is not None and file_day > end_day:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            logger.warning("cannot read evidence file %s", path)
            continue
        for line_number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (TypeError, ValueError):
                logger.warning("invalid evidence JSON %s:%d", path, line_number)
                continue
            if isinstance(row, dict):
                records.append(row)
    records.sort(key=lambda item: str(item.get("captured_at") or ""))
    return records
