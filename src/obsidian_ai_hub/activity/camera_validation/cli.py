"""CLI for the desk-camera activity validation (Phase 0)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Sequence

from obsidian_ai_hub.activity.camera_validation.camera import (
    CameraError,
    list_cameras,
    select_camera,
)
from obsidian_ai_hub.activity.camera_validation.capture import (
    DEFAULT_CAMERA_QUERY,
    DEFAULT_DURATION_SECONDS,
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_OUTPUT_ROOT,
    now_aware,
    run_capture_session,
)
from obsidian_ai_hub.activity.camera_validation.phase0 import (
    DEFAULT_CONDITION,
    DEFAULT_MAX_FRAMES,
    DEFAULT_PHASE0_MODELS,
    render_gate0_report,
    run_model_check,
)

RUN_LABEL_RE = re.compile(r"\A[A-Za-z0-9._-]+\Z")


def resolve_run_dir(output_root: Path | str, run_label: str) -> Path:
    if (
        not run_label
        or not RUN_LABEL_RE.match(run_label)
        or run_label in (".", "..")
    ):
        raise ValueError(
            "run_label must contain only letters, digits, dot, underscore, or hyphen"
        )
    return Path(output_root) / run_label


def _default_run_label() -> str:
    return f"gate0_{now_aware().strftime('%Y%m%d_%H%M%S')}"


def _cmd_list_cameras(args: argparse.Namespace) -> int:
    try:
        devices = list_cameras()
    except CameraError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(
            json.dumps(
                [{"index": d.index, "name": d.name} for d in devices],
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for device in devices:
            print(f"[{device.index}] {device.name}")
    return 0


def _cmd_capture(args: argparse.Namespace) -> int:
    run_label = _default_run_label() if args.run_label is None else args.run_label
    try:
        run_dir = resolve_run_dir(args.output_root, run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    try:
        devices = list_cameras()
        device = select_camera(
            devices,
            index=args.camera_index,
            query=args.camera,
        )
    except CameraError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"Camera: [{device.index}] {device.name}")
    print(f"Run dir: {run_dir}")
    try:
        summary = run_capture_session(
            run_dir=run_dir,
            device=device,
            run_label=run_label,
            interval_seconds=args.interval_seconds,
            duration_seconds=args.duration_seconds,
            max_frames=args.max_frames,
            warmup_frames=args.warmup_frames,
        )
    except (FileExistsError, ValueError, CameraError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    skipped = summary.get("skipped") or {}
    print(
        "Captured "
        f"{summary['frames_total']} frames "
        f"(camera_ok={summary['camera_ok_count']}, failures={summary['failure_count']}, "
        f"skipped={skipped.get('count', 0)}, "
        f"locked_skipped={skipped.get('locked_count', 0)})"
    )
    print(f"Summary: {run_dir / 'metadata' / 'capture_summary.json'}")
    try:
        report_path = render_gate0_report(run_dir)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Report: {report_path}")
    return 0


def _cmd_model_check(args: argparse.Namespace) -> int:
    if not args.run_label:
        print("--run-label is required for model-check", file=sys.stderr)
        return 2
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1

    models = tuple(
        model.strip() for model in args.models.split(",") if model.strip()
    )
    try:
        results = run_model_check(
            run_dir,
            frame_ids=args.frame_id or None,
            models=models,
            max_frames=args.max_frames,
            condition=args.condition,
            timeout_seconds=args.timeout_seconds,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    ok_count = sum(1 for row in results if row.get("ok"))
    valid_count = sum(1 for row in results if row.get("valid"))
    error_count = sum(1 for row in results if row.get("error"))
    print(
        f"Model check: attempts={len(results)} ok={ok_count} "
        f"valid={valid_count} errors={error_count}"
    )
    print(f"Results: {run_dir / 'model_check.jsonl'}")
    try:
        report_path = render_gate0_report(run_dir)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Report: {report_path}")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    try:
        report_path = render_gate0_report(run_dir)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(report_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m obsidian_ai_hub.activity.camera_validation",
        description="Desk-camera activity validation (Phase 0 gate tools)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list-cameras", help="List AVFoundation cameras")
    list_parser.add_argument("--json", action="store_true")
    list_parser.set_defaults(func=_cmd_list_cameras)

    capture_parser = subparsers.add_parser(
        "capture", help="Run a timed screen+camera capture session"
    )
    capture_parser.add_argument("--run-label", default=None)
    capture_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    capture_parser.add_argument("--camera", default=DEFAULT_CAMERA_QUERY)
    capture_parser.add_argument("--camera-index", type=int, default=None)
    capture_parser.add_argument(
        "--interval-seconds", type=float, default=DEFAULT_INTERVAL_SECONDS
    )
    capture_parser.add_argument(
        "--duration-seconds", type=float, default=DEFAULT_DURATION_SECONDS
    )
    capture_parser.add_argument("--max-frames", type=int, default=None)
    capture_parser.add_argument("--warmup-frames", type=int, default=0)
    capture_parser.set_defaults(func=_cmd_capture)

    model_parser = subparsers.add_parser(
        "model-check", help="Send selected frames to System One candidate models"
    )
    model_parser.add_argument("--run-label", required=True)
    model_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    model_parser.add_argument(
        "--models", default=",".join(DEFAULT_PHASE0_MODELS)
    )
    model_parser.add_argument("--frame-id", action="append", default=None)
    model_parser.add_argument("--max-frames", type=int, default=DEFAULT_MAX_FRAMES)
    model_parser.add_argument(
        "--condition",
        choices=("screen_text_only", "camera_only", "both"),
        default=DEFAULT_CONDITION,
    )
    model_parser.add_argument("--timeout-seconds", type=float, default=90.0)
    model_parser.set_defaults(func=_cmd_model_check)

    report_parser = subparsers.add_parser(
        "report", help="Render gate0.md from captured artifacts"
    )
    report_parser.add_argument("--run-label", required=True)
    report_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    report_parser.set_defaults(func=_cmd_report)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
