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
    read_frames,
    run_capture_session,
)
from obsidian_ai_hub.activity.camera_validation.labels import (
    DEFAULT_BLOCK_MINUTES,
    build_label_template,
    build_review_blocks,
    normalize_and_validate_labels,
    render_label_page_html,
    save_labels,
    validate_date_string,
    validation_categories,
)
from obsidian_ai_hub.activity.camera_validation.facts import (
    DEFAULT_FACT_MODELS,
    DEFAULT_FACT_TIMEOUT_SECONDS,
    FACT_PROMPT_VERSION,
    SUPPORTED_FACT_PROMPT_VERSIONS,
    build_fact_label_template,
    normalize_and_validate_facts,
    render_fact_label_page_html,
    render_facts_report,
    render_targeted_facts_report,
    run_fact_extraction,
    save_facts,
)
from obsidian_ai_hub.activity.camera_validation.phase0 import (
    DEFAULT_CONDITION,
    DEFAULT_MAX_FRAMES,
    DEFAULT_PHASE0_MODELS,
    render_gate0_report,
    run_model_check,
)
from obsidian_ai_hub.activity.camera_validation.targeted_capture import (
    DEFAULT_FRAMES_PER_SCENE,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_WARMUP_FRAMES,
    TargetedCaptureController,
    create_server,
)
from obsidian_ai_hub.activity.camera_validation.shadow_recommendation import (
    default_db_path,
    generate_shadow_recommendations,
)
from obsidian_ai_hub.activity.camera_validation.collaborative_prototype import (
    generate_collaborative_prototype,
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
            resume=args.resume,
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
    if args.no_report:
        return 0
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


def _cmd_label_page(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    if args.block_minutes <= 0 or args.block_minutes > 24 * 60:
        print("--block-minutes must be between 1 and 1440", file=sys.stderr)
        return 2

    frames = read_frames(run_dir)
    try:
        blocks = build_review_blocks(
            frames, date, block_minutes=args.block_minutes
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not blocks:
        print(f"No frames found for {date} in {run_dir}", file=sys.stderr)
        return 1

    categories = validation_categories()
    labels_path = run_dir / "labels" / f"{date}.json"
    if labels_path.exists():
        try:
            initial_labels = normalize_and_validate_labels(
                json.loads(labels_path.read_text(encoding="utf-8")),
                date=date,
                frames=frames,
                categories=categories,
                block_minutes=args.block_minutes,
            )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(
                f"Existing labels {labels_path} are unusable ({exc}); "
                "starting from an empty template",
                file=sys.stderr,
            )
            try:
                initial_labels = build_label_template(
                    frames, date, block_minutes=args.block_minutes
                )
            except ValueError as template_exc:
                print(str(template_exc), file=sys.stderr)
                return 2
    else:
        try:
            initial_labels = build_label_template(
                frames, date, block_minutes=args.block_minutes
            )
        except ValueError as template_exc:
            print(str(template_exc), file=sys.stderr)
            return 2

    page_path = run_dir / "labels" / f"{date}.review.html"
    html = render_label_page_html(
        run_label=args.run_label,
        date=date,
        blocks=blocks,
        categories=categories,
        initial_labels=initial_labels,
        page_dir=page_path.parent,
        run_dir=run_dir,
    )
    try:
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(html, encoding="utf-8")
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Review page: {page_path}")
    print(f"Blocks: {len(blocks)} / Frames: {sum(len(b['frames']) for b in blocks)}")
    return 0


def _cmd_import_labels(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1

    source_path = Path(args.file).expanduser()
    if not source_path.exists():
        print(f"Labels file does not exist: {source_path}", file=sys.stderr)
        return 1
    try:
        document = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Failed to read labels JSON: {exc}", file=sys.stderr)
        return 1

    try:
        labels_path, _normalized, progress = save_labels(
            run_dir,
            date,
            document,
            categories=validation_categories(),
            block_minutes=None,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        f"Saved labels: {labels_path} "
        f"(blocks={progress['blocks_total']}, complete={progress['blocks_complete']}, "
        f"incomplete={progress['blocks_incomplete']})"
    )
    return 0


def _cmd_fact_label_page(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    frames = read_frames(run_dir)
    try:
        display_frames = build_fact_label_template(frames, date)["frames"]
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not display_frames:
        print(f"No frames found for {date} in {run_dir}", file=sys.stderr)
        return 1
    facts_path = run_dir / "facts" / f"{date}.json"
    if facts_path.exists():
        try:
            initial_labels = normalize_and_validate_facts(
                json.loads(facts_path.read_text(encoding="utf-8")),
                date=date,
                frames=frames,
            )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(
                f"Existing facts {facts_path} are unusable ({exc}); "
                "starting from an empty template",
                file=sys.stderr,
            )
            initial_labels = build_fact_label_template(frames, date)
    else:
        initial_labels = build_fact_label_template(frames, date)

    page_path = run_dir / "facts" / f"{date}.review.html"
    html = render_fact_label_page_html(
        run_label=args.run_label,
        date=date,
        frames=frames,
        initial_labels=initial_labels,
        page_dir=page_path.parent,
        run_dir=run_dir,
    )
    try:
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(html, encoding="utf-8")
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Fact review page: {page_path}")
    print(f"Frames: {len(display_frames)}")
    return 0


def _cmd_import_facts(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    source_path = Path(args.file).expanduser()
    if not source_path.exists():
        print(f"Facts file does not exist: {source_path}", file=sys.stderr)
        return 1
    try:
        document = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Failed to read facts JSON: {exc}", file=sys.stderr)
        return 1
    try:
        facts_path, _normalized, progress = save_facts(
            run_dir, date, document
        )
    except (ValueError, FileExistsError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"Saved facts: {facts_path} "
        f"(frames={progress['frames_total']}, complete={progress['frames_complete']}, "
        f"incomplete={progress['frames_incomplete']})"
    )
    return 0


def _cmd_extract_facts(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.timeout_seconds <= 0:
        print("--timeout-seconds must be positive", file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    models = tuple(model.strip() for model in args.models.split(",") if model.strip())
    try:
        results = run_fact_extraction(
            run_dir,
            frame_ids=args.frame_id or None,
            models=models,
            max_frames=args.max_frames,
            allow_remote=args.allow_remote,
            timeout_seconds=args.timeout_seconds,
            prompt_version=args.prompt_version,
        )
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    attempts = len(results)
    valid = sum(1 for row in results if row.get("ok") and row.get("valid"))
    failed = sum(1 for row in results if not row.get("ok"))
    invalid = sum(1 for row in results if row.get("ok") and not row.get("valid"))
    print(
        f"Fact extraction: attempts={attempts} valid={valid} "
        f"invalid={invalid} failed={failed}"
    )
    print(f"Predictions: {run_dir / 'fact_predictions'}")
    return 0


def _cmd_facts_report(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    try:
        report_path = render_facts_report(
            run_dir, prompt_version=args.prompt_version
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(report_path)
    return 0


def _cmd_targeted_facts_report(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    try:
        report_path = render_targeted_facts_report(
            run_dir, prompt_version=args.prompt_version
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(report_path)
    return 0


def _cmd_targeted_capture(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not 0 <= args.port <= 65535:
        print("--port must be between 0 and 65535", file=sys.stderr)
        return 2
    if args.frames_per_scene <= 0:
        print("--frames-per-scene must be positive", file=sys.stderr)
        return 2
    if args.warmup_frames < 0:
        print("--warmup-frames must be non-negative", file=sys.stderr)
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
    try:
        controller = TargetedCaptureController(
            run_dir=run_dir,
            device=device,
            run_label=args.run_label,
            frames_per_scene=args.frames_per_scene,
            warmup_frames=args.warmup_frames,
            resume=args.resume,
        )
        server = create_server(controller, host=args.host, port=args.port)
    except (FileExistsError, ValueError, OSError, OverflowError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"Camera: [{device.index}] {device.name}")
    print(f"Run dir: {run_dir}")
    print(f"Open in browser: {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_open:
        import webbrowser

        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    state = controller.state()
    print(
        f"Captured {state['total_captured']} / {state['total_required']} "
        f"frames. State: {run_dir / 'metadata' / 'targeted_capture.json'}"
    )
    return 0


def _cmd_shadow_recommendations(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    try:
        report = generate_shadow_recommendations(
            run_dir=run_dir,
            day=date,
            pilot_dir=Path(args.pilot_dir),
            db_path=db_path,
            frame_ids=args.frame_id or None,
        )
    except (ValueError, OSError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Shadow JSON: {report['json_path']}")
    print(f"Shadow report: {report['markdown_path']}")
    print(f"Frames: {report['summary']['total_frames']}")
    print(f"Changes: {report['summary']['change_counts']}")
    return 0


def _cmd_collaborative_prototype(args: argparse.Namespace) -> int:
    try:
        run_dir = resolve_run_dir(args.output_root, args.run_label)
        date = validate_date_string(args.date)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not run_dir.exists():
        print(f"Run dir does not exist: {run_dir}", file=sys.stderr)
        return 1
    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    try:
        result = generate_collaborative_prototype(
            run_dir=run_dir,
            day=date,
            shadow_path=Path(args.shadow_file).expanduser()
            if args.shadow_file
            else None,
            db_path=db_path,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Prototype HTML: {result['html_path']}")
    print(f"Candidate cards: {result['cards_path']}")
    print(f"Cards: {len(result['cards'])}")
    return 0


def _add_prompt_version_argument(
    parser: argparse.ArgumentParser,
    *,
    choices: tuple[str, ...] = SUPPORTED_FACT_PROMPT_VERSIONS,
) -> None:
    parser.add_argument(
        "--prompt-version",
        choices=choices,
        default=FACT_PROMPT_VERSION,
        help="Fact extraction prompt version",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m obsidian_ai_hub.activity.camera_validation",
        description="Desk-camera activity validation (Phase 0/1 tools)",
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
    capture_parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep existing frames/skips in the run dir and append this session",
    )
    capture_parser.add_argument(
        "--no-report",
        action="store_true",
        help="Do not render gate0.md after capture",
    )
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

    label_page_parser = subparsers.add_parser(
        "label-page", help="Generate an end-of-day labeling HTML page for a date"
    )
    label_page_parser.add_argument("--run-label", required=True)
    label_page_parser.add_argument("--date", required=True)
    label_page_parser.add_argument(
        "--block-minutes", type=int, default=DEFAULT_BLOCK_MINUTES
    )
    label_page_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    label_page_parser.set_defaults(func=_cmd_label_page)

    import_parser = subparsers.add_parser(
        "import-labels", help="Validate and save downloaded label JSON"
    )
    import_parser.add_argument("--run-label", required=True)
    import_parser.add_argument("--date", required=True)
    import_parser.add_argument("--file", required=True)
    import_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    import_parser.set_defaults(func=_cmd_import_labels)

    fact_page_parser = subparsers.add_parser(
        "fact-label-page",
        help="Generate a one-frame-at-a-time fact labeling page for a date",
    )
    fact_page_parser.add_argument("--run-label", required=True)
    fact_page_parser.add_argument("--date", required=True)
    fact_page_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    fact_page_parser.set_defaults(func=_cmd_fact_label_page)

    import_facts_parser = subparsers.add_parser(
        "import-facts", help="Validate and save downloaded fact label JSON"
    )
    import_facts_parser.add_argument("--run-label", required=True)
    import_facts_parser.add_argument("--date", required=True)
    import_facts_parser.add_argument("--file", required=True)
    import_facts_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    import_facts_parser.set_defaults(func=_cmd_import_facts)

    extract_facts_parser = subparsers.add_parser(
        "extract-facts",
        help="Run bounded camera fact extraction and append prediction records",
    )
    extract_facts_parser.add_argument("--run-label", required=True)
    extract_facts_parser.add_argument(
        "--models", default=",".join(DEFAULT_FACT_MODELS)
    )
    extract_facts_parser.add_argument("--frame-id", action="append", default=None)
    extract_facts_parser.add_argument("--max-frames", type=int, default=None)
    extract_facts_parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Explicitly allow sending a small number of camera frames to remote models",
    )
    extract_facts_parser.add_argument(
        "--timeout-seconds", type=float, default=DEFAULT_FACT_TIMEOUT_SECONDS
    )
    _add_prompt_version_argument(extract_facts_parser)
    extract_facts_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    extract_facts_parser.set_defaults(func=_cmd_extract_facts)

    facts_report_parser = subparsers.add_parser(
        "facts-report",
        help="Render facts_report.md from fact labels and predictions",
    )
    facts_report_parser.add_argument("--run-label", required=True)
    _add_prompt_version_argument(facts_report_parser)
    facts_report_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    facts_report_parser.set_defaults(func=_cmd_facts_report)

    targeted_facts_report_parser = subparsers.add_parser(
        "targeted-facts-report",
        help="Render targeted_facts_report.md for Stage 2-2 predeclared scenes",
    )
    targeted_facts_report_parser.add_argument("--run-label", required=True)
    _add_prompt_version_argument(
        targeted_facts_report_parser, choices=(FACT_PROMPT_VERSION,)
    )
    targeted_facts_report_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    targeted_facts_report_parser.set_defaults(func=_cmd_targeted_facts_report)

    targeted_parser = subparsers.add_parser(
        "targeted-capture",
        help="Open a local guided UI for Stage 2-2 targeted scene capture",
    )
    targeted_parser.add_argument("--run-label", required=True)
    targeted_parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    targeted_parser.add_argument("--camera", default=DEFAULT_CAMERA_QUERY)
    targeted_parser.add_argument("--camera-index", type=int, default=None)
    targeted_parser.add_argument(
        "--frames-per-scene", type=int, default=DEFAULT_FRAMES_PER_SCENE
    )
    targeted_parser.add_argument(
        "--warmup-frames", type=int, default=DEFAULT_WARMUP_FRAMES
    )
    targeted_parser.add_argument("--host", default=DEFAULT_HOST)
    targeted_parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    targeted_parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep existing targeted frames in the run dir and continue",
    )
    targeted_parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open the browser automatically",
    )
    targeted_parser.set_defaults(func=_cmd_targeted_capture)

    shadow_parser = subparsers.add_parser(
        "shadow-recommendations",
        help="Generate read-only Stage 3 shadow recommendations for a date",
    )
    shadow_parser.add_argument("--run-label", required=True)
    shadow_parser.add_argument("--date", required=True)
    shadow_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    shadow_parser.add_argument(
        "--pilot-dir",
        default=str(Path("logs") / "activity_pilot"),
    )
    shadow_parser.add_argument(
        "--db",
        default=None,
        help="Application SQLite path (read-only; default: configured memory DB)",
    )
    shadow_parser.add_argument("--frame-id", action="append", default=None)
    shadow_parser.set_defaults(func=_cmd_shadow_recommendations)

    prototype_parser = subparsers.add_parser(
        "collaborative-prototype",
        help="Generate a local Stage 4 collaborative-recording prototype from shadow output",
    )
    prototype_parser.add_argument("--run-label", required=True)
    prototype_parser.add_argument("--date", required=True)
    prototype_parser.add_argument(
        "--output-root", default=str(DEFAULT_OUTPUT_ROOT)
    )
    prototype_parser.add_argument("--shadow-file", default=None)
    prototype_parser.add_argument(
        "--db",
        default=None,
        help="Application SQLite path for reading user categories (read-only)",
    )
    prototype_parser.set_defaults(func=_cmd_collaborative_prototype)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
