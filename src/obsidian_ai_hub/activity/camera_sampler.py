"""Resident desk-camera fact observer (Stage 5B).

Each cycle captures one local JPEG into the same date-partitioned folder as
existing screen screenshots, optionally extracts adopted facts (``facts-v2``)
through local Ollama or an explicitly allowed external provider, and appends a
single JSON line to the local camera fact log.

The module never writes ``activity_logs``, the planner database, or planner
entries. Disabled camera capture opens no device and creates no image or fact.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import tempfile
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from obsidian_ai_hub.activity.camera import (
    CameraDevice,
    capture_camera_frame,
    is_screen_locked,
    list_cameras,
    select_camera,
)
from obsidian_ai_hub.activity.camera_facts import (
    FACT_PROMPT_VERSION,
    MODEL_HAND_OBJECTS,
    OBJECT_USE_VALUES,
    PRESENCE_VALUES,
    build_fact_call_inputs,
    build_fact_questions,
    normalize_fact_answers,
)
from obsidian_ai_hub.activity.camera_systemone import (
    call_ollama_systemone,
    call_systemone,
    ollama_systemone_url,
    prepare_image_for_systemone,
    validate_answers,
)
from obsidian_ai_hub.activity.camera_store import (
    append_camera_fact_record,
    append_presence_record,
)
from obsidian_ai_hub.activity.presence import (
    PresenceTracker,
    ResidentCameraStream,
    run_presence_cycle,
)
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.config import ActivityCameraConfig

logger = logging.getLogger(__name__)

MAX_CAMERA_FACT_ATTEMPTS = 2


def _error_text(exc: BaseException) -> str:
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _base_record(
    *,
    frame_id: str,
    captured_at: datetime,
    image_path: str | None,
    status: str,
    facts: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "frame_id": frame_id,
        "captured_at": captured_at.isoformat(timespec="seconds"),
        "image_path": image_path,
        "status": status,
        "facts": facts,
        "provenance": provenance or {},
        "error": error,
    }


def _adopted_facts(raw_facts: dict[str, Any]) -> dict[str, Any]:
    person = raw_facts.get("person_present")
    if person not in PRESENCE_VALUES:
        raise ValueError(f"person_present is invalid: {person!r}")
    raw_object_use = raw_facts.get("object_use")
    if not isinstance(raw_object_use, dict):
        raise ValueError("object_use is missing")
    object_use: dict[str, str] = {}
    for obj in MODEL_HAND_OBJECTS:
        state = raw_object_use.get(obj)
        if state not in OBJECT_USE_VALUES:
            raise ValueError(f"object_use[{obj!r}] is invalid: {state!r}")
        object_use[obj] = str(state)
    return {"person_present": str(person), "object_use": object_use}


def _display_image_path(image_path: Path) -> str:
    """Return a short local path for the JSONL record (never sent externally)."""
    screenshot_root = Path(config.SCREENSHOT_PATH)
    try:
        return image_path.relative_to(screenshot_root.parent).as_posix()
    except ValueError:
        return str(image_path)


def _config_error(settings: ActivityCameraConfig) -> str | None:
    inference = settings.inference
    if not inference.enabled or inference.provider == "none":
        return None
    if inference.prompt_version != FACT_PROMPT_VERSION:
        return f"Unsupported prompt_version for daily camera: {inference.prompt_version!r}"
    if inference.provider == "opencode_go":
        if not inference.allow_external:
            return (
                "provider 'opencode_go' requires "
                "activity_camera.inference.allow_external: true"
            )
        try:
            config.ensure_external_allowed("Camera fact extraction")
        except RuntimeError as exc:
            return str(exc)
    elif inference.provider == "ollama":
        try:
            ollama_systemone_url(inference.base_url)
        except Exception as exc:
            return _error_text(exc)
    return None


def _make_provenance(
    settings: ActivityCameraConfig,
    *,
    attempt: int,
    latency_seconds: float | None,
    usage: Any = None,
    list_cost_usd: float | None = None,
) -> dict[str, Any]:
    inference = settings.inference
    return {
        "provider": inference.provider,
        "model": inference.model,
        "prompt_version": inference.prompt_version,
        "attempt": attempt,
        "latency_seconds": (
            round(float(latency_seconds), 3)
            if latency_seconds is not None
            else None
        ),
        "usage": usage,
        "list_cost_usd": list_cost_usd,
    }


def _extract_cost(usage: Any) -> float | None:
    if not isinstance(usage, dict):
        return None
    opencode = usage.get("opencode")
    if isinstance(opencode, dict):
        value = opencode.get("list_cost")
        if isinstance(value, (int, float)):
            return float(value)
    value = usage.get("cost")
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def _infer_frame(
    settings: ActivityCameraConfig,
    image_path: Path,
    captured_at: datetime,
    *,
    ollama_caller: Callable[..., dict[str, Any]] = call_ollama_systemone,
    opencode_caller: Callable[..., dict[str, Any]] = call_systemone,
    prepare_image_fn: Callable[[Path, Path], Path] = prepare_image_for_systemone,
) -> tuple[str, dict[str, Any] | None, dict[str, Any], str | None]:
    """Run bounded fact extraction for one frame.

    Returns ``(status, facts, provenance, error)``. Configuration errors are
    rejected before any request is sent. Responses are validated before
    normalization; raw response bodies are never stored or returned.
    """
    inference = settings.inference
    questions = build_fact_questions(inference.prompt_version)
    max_attempts = min(int(inference.max_attempts), MAX_CAMERA_FACT_ATTEMPTS)

    with tempfile.TemporaryDirectory(prefix="activity_camera_facts_") as tmp_dir:
        prepared_path = Path(tmp_dir) / "prepared.jpg"
        prepare_image_fn(image_path, prepared_path)
        call_inputs = build_fact_call_inputs(
            {"captured_at": captured_at.isoformat(timespec="seconds")},
            provider=inference.provider,
            prepared_image_path=prepared_path,
        )
        state = call_inputs["state"]
        assets = call_inputs.get("assets")
        images = call_inputs.get("images")

        total_latency = 0.0
        last_error: str | None = None
        last_usage: Any = None
        last_cost: float | None = None
        attempts = 0

        for attempt in range(1, max_attempts + 1):
            attempts = attempt
            started = time.monotonic()
            call_elapsed: float | None = None
            try:
                if inference.provider == "ollama":
                    data = ollama_caller(
                        model=inference.model,
                        state=state,
                        questions=questions,
                        images=images,
                        base_url=inference.base_url,
                        timeout_seconds=inference.timeout_seconds,
                    )
                else:
                    data = opencode_caller(
                        model=inference.model,
                        state=state,
                        questions=questions,
                        assets=assets,
                        timeout_seconds=inference.timeout_seconds,
                    )
            except Exception as exc:
                if call_elapsed is None:
                    total_latency += max(0.0, time.monotonic() - started)
                # Do not persist provider messages: they can contain raw
                # response bodies or model-proposed option values.
                last_error = f"model_request_failed:{type(exc).__name__}"
                continue
            call_elapsed = time.monotonic() - started
            total_latency += call_elapsed
            try:
                if not isinstance(data, dict):
                    raise ValueError("response is not an object")
                usage = data.get("usage")
                last_usage = usage
                last_cost = _extract_cost(usage)
                answers = data.get("answers")
                validation_errors = validate_answers(answers, questions)
                if validation_errors:
                    raise ValueError("response failed validation")
                normalized = normalize_fact_answers(
                    answers, inference.prompt_version
                )
                facts = _adopted_facts(normalized)
            except Exception as exc:
                last_error = f"invalid_model_response:{type(exc).__name__}"
                continue
            provenance = _make_provenance(
                settings,
                attempt=attempt,
                latency_seconds=total_latency,
                usage=last_usage,
                list_cost_usd=last_cost,
            )
            return "done", facts, provenance, None

        provenance = _make_provenance(
            settings,
            attempt=attempts,
            latency_seconds=total_latency,
            usage=last_usage,
            list_cost_usd=last_cost,
        )
        return "failed", None, provenance, last_error


def run_capture_cycle(
    settings: ActivityCameraConfig,
    *,
    now: datetime | None = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    is_locked_fn: Callable[[], bool] = is_screen_locked,
    list_cameras_fn: Callable[[], list[CameraDevice]] = list_cameras,
    select_camera_fn: Callable[..., CameraDevice] = select_camera,
    capture_frame_fn: Callable[..., Path] = capture_camera_frame,
    ollama_caller: Callable[..., dict[str, Any]] = call_ollama_systemone,
    opencode_caller: Callable[..., dict[str, Any]] = call_systemone,
    prepare_image_fn: Callable[[Path, Path], Path] = prepare_image_for_systemone,
) -> dict[str, Any] | None:
    """Capture and evaluate one frame; return a record or None when disabled."""
    if not settings.enabled:
        return None

    captured_at = now or now_provider()
    if captured_at.tzinfo is None:
        captured_at = captured_at.astimezone()
    frame_id = captured_at.isoformat(timespec="seconds")

    if is_locked_fn():
        logger.info("camera capture skipped because the screen is locked")
        return _base_record(
            frame_id=frame_id,
            captured_at=captured_at,
            image_path=None,
            status="capture_skipped",
            provenance=_make_provenance(
                settings, attempt=0, latency_seconds=None
            ),
            error="screen_locked",
        )

    try:
        devices = list_cameras_fn()
        device = select_camera_fn(
            devices,
            index=settings.device.index,
            query=settings.device.name,
        )
    except Exception as exc:
        logger.error("camera selection failed: %s", exc)
        return _base_record(
            frame_id=frame_id,
            captured_at=captured_at,
            image_path=None,
            status="capture_skipped",
            provenance=_make_provenance(
                settings, attempt=0, latency_seconds=None
            ),
            error=_error_text(exc),
        )

    save_dir = (
        Path(config.SCREENSHOT_PATH)
        / captured_at.strftime("%Y")
        / captured_at.strftime("%m")
        / captured_at.strftime("%d")
    )
    target_path = save_dir / (
        f"camera_{captured_at.strftime('%Y-%m-%d_%H-%M-%S')}.jpg"
    )
    temporary_path = save_dir / f".{target_path.name}.tmp"
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
        try:
            capture_frame_fn(
                device.index,
                temporary_path,
                warmup_frames=settings.warmup_frames,
            )
            if not temporary_path.exists() or temporary_path.stat().st_size <= 0:
                raise RuntimeError("Camera capture produced an empty frame")
            os.replace(temporary_path, target_path)
        finally:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                logger.warning(
                    "failed to remove temporary camera frame %s",
                    temporary_path,
                )
    except Exception as exc:
        logger.error("camera capture failed: %s", exc)
        return _base_record(
            frame_id=frame_id,
            captured_at=captured_at,
            image_path=None,
            status="capture_skipped",
            provenance=_make_provenance(
                settings, attempt=0, latency_seconds=None
            ),
            error=_error_text(exc),
        )

    display_path = _display_image_path(target_path)
    if not settings.inference.enabled or settings.inference.provider == "none":
        return _base_record(
            frame_id=frame_id,
            captured_at=captured_at,
            image_path=display_path,
            status="inference_skipped",
            provenance=_make_provenance(
                settings, attempt=0, latency_seconds=None
            ),
            error="inference_disabled",
        )

    config_error = _config_error(settings)
    if config_error is not None:
        logger.error("camera inference configuration error: %s", config_error)
        return _base_record(
            frame_id=frame_id,
            captured_at=captured_at,
            image_path=display_path,
            status="inference_skipped",
            provenance=_make_provenance(
                settings, attempt=0, latency_seconds=None
            ),
            error=config_error,
        )

    try:
        status, facts, provenance, error = _infer_frame(
            settings,
            target_path,
            captured_at,
            ollama_caller=ollama_caller,
            opencode_caller=opencode_caller,
            prepare_image_fn=prepare_image_fn,
        )
    except Exception as exc:
        logger.error("camera fact extraction setup failed: %s", exc)
        status = "failed"
        facts = None
        provenance = _make_provenance(
            settings, attempt=0, latency_seconds=None
        )
        error = _error_text(exc)
    return _base_record(
        frame_id=frame_id,
        captured_at=captured_at,
        image_path=display_path,
        status=status,
        facts=facts,
        provenance=provenance,
        error=error,
    )


def run_camera_sampler(
    settings: ActivityCameraConfig,
    *,
    once: bool = False,
    duration_seconds: float | None = None,
    capture_cycle_fn: Callable[..., dict[str, Any] | None] | None = None,
    presence_cycle_fn: Callable[..., dict[str, Any] | None] | None = None,
    interval_seconds: float | None = None,
    presence_interval_seconds: float | None = None,
    stream_factory: Callable[[int], Any] | None = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run camera cycles until stopped. Returns written row count.

    Facts capture runs every ``interval_seconds``. Local-Vision presence
    sampling additionally runs every ``presence.interval_seconds`` from one
    resident stream (paused around facts captures so the device is never
    opened twice); ``--once`` keeps the historical single facts cycle.
    """
    interval = (
        settings.interval_seconds
        if interval_seconds is None
        else float(interval_seconds)
    )
    if interval <= 0:
        raise ValueError("interval_seconds must be positive")
    presence_interval = (
        settings.presence.interval_seconds
        if presence_interval_seconds is None
        else float(presence_interval_seconds)
    )
    if presence_interval <= 0:
        raise ValueError("presence interval_seconds must be positive")
    if duration_seconds is not None and duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")

    presence_enabled = (
        settings.enabled
        and not once
        and (presence_cycle_fn is not None or settings.presence.enabled)
    )
    stream: Any | None = None
    tracker = PresenceTracker(
        present_hold_seconds=settings.presence.present_hold_seconds,
        absent_confirm_seconds=settings.presence.absent_confirm_seconds,
        min_confidence=settings.presence.min_confidence,
    )
    presence_fn = presence_cycle_fn
    if presence_enabled and presence_fn is None:
        try:
            devices = list_cameras()
            device = select_camera(
                devices,
                index=settings.device.index,
                query=settings.device.name,
            )
            factory = stream_factory or (lambda idx: ResidentCameraStream(idx))
            stream = factory(device.index)
            stream.start()

            def presence_fn(settings, *, now, _stream=stream, _tracker=tracker):  # type: ignore[no-redef]
                return run_presence_cycle(stream=_stream, tracker=_tracker, now=now)

        except Exception as exc:
            logger.warning("camera presence stream unavailable: %s", exc)
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    logger.debug(
                        "failed to stop camera presence stream", exc_info=True
                    )
            stream = None
            presence_enabled = False

    stop = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop
        stop = True

    previous_handlers: dict[int, Any] = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous_handlers[sig] = signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            pass

    emitted = 0
    started_wall = now_provider()
    next_fact_at = started_wall
    next_presence_at = started_wall
    last_now = started_wall
    try:
        while not stop:
            now = now_provider()
            if now < last_now - timedelta(seconds=1):
                # Wall clock stepped backwards: re-arm deadlines on the new
                # clock instead of sleeping through the jump.
                started_wall = now
                next_fact_at = now + timedelta(seconds=interval)
                next_presence_at = now + timedelta(seconds=presence_interval)
            last_now = now
            if duration_seconds is not None and (
                now - started_wall
            ).total_seconds() >= duration_seconds:
                break

            if presence_enabled and presence_fn is not None and now >= next_presence_at:
                try:
                    presence_record = presence_fn(settings, now=now)
                except Exception:
                    logger.exception("camera presence cycle failed")
                    presence_record = None
                if presence_record is not None:
                    sampled_at = datetime.fromisoformat(
                        str(presence_record["sampled_at"])
                    )
                    append_presence_record(
                        settings.facts_dir, sampled_at.date(), presence_record
                    )
                    emitted += 1
                    logger.info(
                        "camera presence status=%s presence=%s sampled_at=%s",
                        presence_record.get("status"),
                        presence_record.get("presence"),
                        presence_record.get("sampled_at"),
                    )
                next_presence_at = now_provider() + timedelta(
                    seconds=presence_interval
                )

            if settings.enabled and now >= next_fact_at:
                if stream is not None:
                    stream.pause()
                try:
                    if capture_cycle_fn is None:
                        record = run_capture_cycle(settings, now=now_provider())
                    else:
                        record = capture_cycle_fn(settings, now=now_provider())
                finally:
                    if stream is not None and not stop:
                        try:
                            stream.resume()
                        except Exception:
                            logger.warning(
                                "camera presence stream resume failed", exc_info=True
                            )
                if record is not None:
                    captured_at = datetime.fromisoformat(
                        str(record["captured_at"])
                    )
                    append_camera_fact_record(
                        settings.facts_dir,
                        captured_at.date(),
                        record,
                    )
                    emitted += 1
                    logger.info(
                        "camera cycle status=%s frame_id=%s",
                        record.get("status"),
                        record.get("frame_id"),
                    )
                next_fact_at = now_provider() + timedelta(seconds=interval)
            elif not settings.enabled:
                next_fact_at = now + timedelta(seconds=interval)

            if once or stop:
                break

            deadlines = [next_fact_at]
            if presence_enabled:
                deadlines.append(next_presence_at)
            if duration_seconds is not None:
                deadlines.append(
                    started_wall + timedelta(seconds=float(duration_seconds))
                )
            sleep_for = (min(deadlines) - now_provider()).total_seconds()
            if sleep_for > 0:
                remaining = sleep_for
                while remaining > 0 and not stop:
                    chunk = min(1.0, remaining)
                    sleep(chunk)
                    remaining -= chunk
    finally:
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                logger.debug("failed to stop camera presence stream", exc_info=True)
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
        description="Capture desk-camera frames and record adopted facts locally."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one capture cycle and exit",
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
        help="Rotating log path (default: <facts_dir>/camera_sampler.log)",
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
    settings = config.ACTIVITY_CAMERA_CONFIG
    log_file = (
        None
        if args.no_log_file
        else (args.log_file or Path(settings.facts_dir) / "camera_sampler.log")
    )
    configure_logging(log_file, verbose=args.verbose)
    if config.ACTIVITY_CAMERA_CONFIG_ERROR:
        logger.error(
            "invalid activity_camera configuration: %s",
            config.ACTIVITY_CAMERA_CONFIG_ERROR,
        )
        return 2
    logger.info(
        "starting activity camera sampler enabled=%s interval=%ss provider=%s model=%s facts_dir=%s",
        settings.enabled,
        settings.interval_seconds,
        settings.inference.provider,
        settings.inference.model,
        settings.facts_dir,
    )
    emitted = run_camera_sampler(
        settings,
        once=args.once,
        duration_seconds=args.duration,
    )
    logger.info("activity camera sampler stopped; emitted=%d", emitted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
