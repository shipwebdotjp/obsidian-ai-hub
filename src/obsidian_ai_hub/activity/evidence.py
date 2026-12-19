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
        screen_count_fn: Callable[[], int] | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.screenshot_dir = Path(screenshot_dir)
        self.anchor_seconds = float(anchor_seconds)
        self._capture_fn = capture_fn
        self._ocr_fn = ocr_fn
        self._clipboard_fn = clipboard_fn
        self._screen_count_fn = screen_count_fn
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
    def _capture_screen(self, target_path: Path, display: int) -> None:
        if self._capture_fn is not None:
            self._capture_fn(target_path, display=display)
            return
        from obsidian_ai_hub.take_screenshot import capture_screen

        capture_screen(target_path, display=display)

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

    def _screen_count(self, sample: dict[str, Any]) -> int:
        raw = sample.get("screen_count")
        if isinstance(raw, int) and raw > 0:
            return raw
        if self._screen_count_fn is not None:
            try:
                count = int(self._screen_count_fn())
                return max(1, count)
            except Exception:
                logger.debug("screen count failed", exc_info=True)
        try:
            from AppKit import NSScreen

            return max(1, len(NSScreen.screens()))
        except Exception:
            return 1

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
        for display in range(1, self._screen_count(sample) + 1):
            target = get_unique_path(save_dir, f"{timestamp}_{display}.png")
            try:
                self._capture_screen(target, display=display)
            except Exception:
                logger.exception(
                    "evidence screenshot failed display=%s path=%s", display, target
                )
                continue
            if target.exists():
                screenshot_paths.append(str(target))
                try:
                    ocr_texts.extend(self._ocr(target))
                except Exception:
                    logger.exception("evidence OCR failed path=%s", target)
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
