"""Phase 0 gate helpers: model capability check and gate0.md report."""

from __future__ import annotations

import json
import logging
import tempfile
import time
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Callable

from obsidian_ai_hub.activity.camera_validation.capture import (
    now_aware,
    read_frames,
)
from obsidian_ai_hub.activity.camera_validation.systemone import (
    build_image_asset,
    call_ollama_systemone,
    call_systemone,
    elapsed_seconds,
    encode_image_base64,
    prepare_image_for_systemone,
    validate_answers,
)
from obsidian_ai_hub.planner.category_defaults import DEFAULT_CATEGORIES

logger = logging.getLogger(__name__)

DEFAULT_PHASE0_MODELS = (
    "jev-1.14",
    "gpt-6-luna-decision",
    "ollama:d3:4b",
)
DEFAULT_MAX_FRAMES = 2
DEFAULT_CONDITION = "both"
SUPPORTED_CONDITIONS = ("screen_text_only", "camera_only", "both")
OLLAMA_MODEL_PREFIX = "ollama:"


def split_model_spec(model: str) -> tuple[str, str]:
    """Split a validation model spec into (provider, provider_model_id)."""
    cleaned = (model or "").strip()
    if not cleaned:
        raise ValueError("Model spec must not be empty")
    if cleaned.lower().startswith(OLLAMA_MODEL_PREFIX):
        model_id = cleaned[len(OLLAMA_MODEL_PREFIX):].strip()
        if not model_id:
            raise ValueError("Ollama model spec must include a model name")
        return "ollama", model_id
    return "opencode_go", cleaned


def phase0_categories() -> list[dict[str, Any]]:
    """Static active-category catalog for the Phase 0 technical check.

    The production database is deliberately not opened by this validation
    tool. Phase 0 only verifies model image input and typed answers; later
    phases can load user-configured categories separately.
    """
    categories: list[dict[str, Any]] = []
    for item in DEFAULT_CATEGORIES:
        if not item.get("activity_enabled"):
            continue
        categories.append(
            {
                "category_id": item["category_id"],
                "name": item["name"],
                "description": item.get("description") or "",
            }
        )
    return categories


def build_activity_questions(
    categories: list[dict[str, Any]],
) -> dict[str, Any]:
    criteria: dict[str, str] = {}
    for category in categories:
        label = category["name"]
        description = (category.get("description") or "").strip()
        criteria[category["category_id"]] = (
            f"{label}（{description}）" if description else label
        )
    criteria["unknown"] = "判断できない、または画面とカメラ情報だけでは活動を特定できない"

    return {
        "primary_category": {
            "type": "choice",
            "instructions": (
                "画面の情報と添付されたデスク周りのカメラ画像から、"
                "ユーザーがその時点で主に行っている活動に最も近いカテゴリを1つ選んでください。"
                "根拠が足りない場合や複数が考えられる場合は unknown を選んでください。"
            ),
            "criteria": criteria,
        },
        "at_desk": {
            "type": "noul",
            "instructions": "添付されたカメラ画像から、ユーザーがデスクの前にいる可能性が高いですか？",
        },
    }


CAMERA_NOTE = "この state の末尾にある要素は、デスク周りを写したカメラ画像です。"
LOCAL_CAMERA_NOTE = "添付された画像は、デスク周りを写したカメラ画像です。"


def _build_text_context(
    entry: dict[str, Any],
    *,
    condition: str,
) -> dict[str, Any]:
    if condition not in SUPPORTED_CONDITIONS:
        raise ValueError(f"Unsupported condition: {condition}")
    text_context: dict[str, Any] = {
        "captured_at": entry.get("captured_at"),
    }
    if condition in ("screen_text_only", "both"):
        text_context["screen"] = {
            "screen_locked": bool(entry.get("screen_locked")),
            "app_name": entry.get("app_name"),
            "window_title": entry.get("window_title"),
            "ocr_text": entry.get("ocr_text") or "",
            "clipboard_text": entry.get("clipboard_text"),
        }
    return text_context


def build_state_and_assets(
    entry: dict[str, Any],
    *,
    condition: str,
    prepared_image_path: Path | None = None,
) -> tuple[Any, dict[str, dict[str, Any]]]:
    """Build the OpenCode Go System One state/assets for a frame/condition.

    When an image is included, the asset reference must be a whole item of the
    top-level state list for both System One models (the OpenAI Decisions
    compatibility layer rejects a nested reference). Text context therefore
    goes in a preceding list item.
    """
    text_context = _build_text_context(entry, condition=condition)
    assets: dict[str, dict[str, Any]] = {}
    if condition == "screen_text_only":
        return text_context, assets

    if prepared_image_path is None:
        raise ValueError("prepared_image_path is required for camera conditions")
    reference, asset = build_image_asset(prepared_image_path)
    assets[reference] = asset
    text_context["camera_note"] = CAMERA_NOTE
    return [text_context, reference], assets


def build_local_state_and_images(
    entry: dict[str, Any],
    *,
    condition: str,
    prepared_image_path: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Build the local Ollama System One state and top-level images list."""
    text_context = _build_text_context(entry, condition=condition)
    if condition == "screen_text_only":
        return text_context, []
    if prepared_image_path is None:
        raise ValueError("prepared_image_path is required for camera conditions")
    local_state = dict(text_context)
    local_state["camera_note"] = LOCAL_CAMERA_NOTE
    return local_state, [encode_image_base64(prepared_image_path)]


def _select_frames(
    run_dir: Path,
    frame_ids: list[str] | None,
    max_frames: int,
) -> list[dict[str, Any]]:
    if max_frames <= 0:
        raise ValueError("max_frames must be positive")
    frames = read_frames(run_dir)
    usable = [
        frame
        for frame in frames
        if frame.get("camera_ok") and frame.get("camera_image")
    ]
    if frame_ids:
        by_id = {frame.get("frame_id"): frame for frame in usable}
        selected: list[dict[str, Any]] = []
        missing: list[str] = []
        for frame_id in frame_ids:
            if frame_id in by_id:
                selected.append(by_id[frame_id])
            else:
                missing.append(frame_id)
        if missing:
            raise ValueError(f"Frame IDs not found or unusable: {', '.join(missing)}")
        return selected
    return usable[:max_frames]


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


def run_model_check(
    run_dir: Path,
    *,
    frame_ids: list[str] | None = None,
    models: tuple[str, ...] | list[str] = DEFAULT_PHASE0_MODELS,
    max_frames: int = DEFAULT_MAX_FRAMES,
    condition: str = DEFAULT_CONDITION,
    categories: list[dict[str, Any]] | None = None,
    opencode_caller: Callable[..., dict[str, Any]] = call_systemone,
    ollama_caller: Callable[..., dict[str, Any]] = call_ollama_systemone,
    prepare_image_fn: Callable[[Path, Path], Path] = prepare_image_for_systemone,
    now_provider: Callable[[], datetime] = now_aware,
    timeout_seconds: float = 90.0,
) -> list[dict[str, Any]]:
    """Run a small Phase 0 model capability check and persist the results."""
    if condition not in SUPPORTED_CONDITIONS:
        raise ValueError(f"Unsupported condition: {condition}")
    model_list = [str(model).strip() for model in models if str(model).strip()]
    if not model_list:
        raise ValueError("At least one model is required")
    parsed_models = [
        (model, *split_model_spec(model)) for model in model_list
    ]

    run_dir = Path(run_dir)
    selected_frames = _select_frames(run_dir, frame_ids, max_frames)
    if not selected_frames:
        raise ValueError("No usable frames (with camera_ok) were found in the run")

    category_catalog = categories if categories is not None else phase0_categories()
    questions = build_activity_questions(category_catalog)
    results: list[dict[str, Any]] = []

    for model, provider, model_id in parsed_models:
        for entry in selected_frames:
            frame_id = entry.get("frame_id")
            requested_at = now_provider()
            record: dict[str, Any] = {
                "model": model,
                "provider": provider,
                "frame_id": frame_id,
                "condition": condition,
                "requested_at": requested_at.isoformat(timespec="seconds"),
                "completed_at": None,
                "latency_seconds": None,
                "ok": False,
                "valid": False,
                "validation_errors": [],
                "model_returned": None,
                "answers": None,
                "usage": None,
                "list_cost_usd": None,
                "error": None,
            }

            prepared_path: Path | None = None
            temp_dir_ctx = None
            try:
                if condition in ("camera_only", "both"):
                    camera_relative = entry.get("camera_image")
                    if not camera_relative:
                        raise ValueError("Frame has no camera image")
                    source_path = run_dir / camera_relative
                    if not source_path.exists():
                        raise FileNotFoundError(f"Camera frame not found: {source_path}")
                    temp_dir_ctx = tempfile.TemporaryDirectory(
                        prefix="phase0_model_check_"
                    )
                    prepared_path = Path(temp_dir_ctx.name) / "prepared.jpg"
                    prepare_image_fn(source_path, prepared_path)

                def call_provider() -> dict[str, Any]:
                    if provider == "ollama":
                        local_state, images = build_local_state_and_images(
                            entry,
                            condition=condition,
                            prepared_image_path=prepared_path,
                        )
                        return ollama_caller(
                            model=model_id,
                            state=local_state,
                            questions=questions,
                            images=images or None,
                            timeout_seconds=timeout_seconds,
                        )
                    state, assets = build_state_and_assets(
                        entry,
                        condition=condition,
                        prepared_image_path=prepared_path,
                    )
                    return opencode_caller(
                        model=model_id,
                        state=state,
                        questions=questions,
                        assets=assets or None,
                        timeout_seconds=timeout_seconds,
                    )

                started_monotonic = time.monotonic()
                try:
                    data = call_provider()
                    latency = elapsed_seconds(started_monotonic)
                    record["latency_seconds"] = latency
                    record["completed_at"] = now_provider().isoformat(
                        timespec="seconds"
                    )
                    record["model_returned"] = data.get("model")
                    answers = data.get("answers")
                    record["answers"] = answers
                    usage = data.get("usage")
                    record["usage"] = usage
                    record["list_cost_usd"] = _extract_cost(usage)
                    validation_errors = validate_answers(answers, questions)
                    record["validation_errors"] = validation_errors
                    record["valid"] = len(validation_errors) == 0
                    record["ok"] = True
                except Exception as exc:
                    latency = elapsed_seconds(started_monotonic)
                    record["latency_seconds"] = latency
                    record["completed_at"] = now_provider().isoformat(
                        timespec="seconds"
                    )
                    message = str(exc)
                    record["error"] = (
                        f"{type(exc).__name__}: {message}"
                        if message
                        else type(exc).__name__
                    )
            except Exception as exc:
                record["error"] = (
                    f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                )
            finally:
                if temp_dir_ctx is not None:
                    temp_dir_ctx.cleanup()

            results.append(record)

    model_check_path = run_dir / "model_check.jsonl"
    with model_check_path.open("w", encoding="utf-8") as handle:
        for record in results:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    summary = summarize_model_check(
        results,
        checked_at=now_provider(),
        condition=condition,
        models=model_list,
        frame_ids=[frame.get("frame_id") for frame in selected_frames],
    )
    (run_dir / "model_check_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return results


def summarize_model_check(
    results: list[dict[str, Any]],
    *,
    checked_at: datetime,
    condition: str,
    models: list[str],
    frame_ids: list[str | None],
) -> dict[str, Any]:
    per_model: dict[str, dict[str, Any]] = {}
    for model in models:
        rows = [row for row in results if row.get("model") == model]
        latencies = [
            float(row["latency_seconds"])
            for row in rows
            if isinstance(row.get("latency_seconds"), (int, float))
        ]
        input_tokens = []
        list_costs = []
        for row in rows:
            usage = row.get("usage")
            if isinstance(usage, dict):
                value = usage.get("input_tokens")
                if isinstance(value, (int, float)):
                    input_tokens.append(float(value))
            if isinstance(row.get("list_cost_usd"), (int, float)):
                list_costs.append(float(row["list_cost_usd"]))
        per_model[model] = {
            "attempts": len(rows),
            "ok_count": sum(1 for row in rows if row.get("ok")),
            "valid_count": sum(1 for row in rows if row.get("valid")),
            "error_count": sum(1 for row in rows if row.get("error")),
            "latency_seconds_mean": (
                round(mean(latencies), 3) if latencies else None
            ),
            "input_tokens_total": sum(input_tokens) if input_tokens else None,
            "list_cost_usd_total": round(sum(list_costs), 8) if list_costs else None,
        }

    return {
        "checked_at": checked_at.isoformat(timespec="seconds"),
        "condition": condition,
        "models": models,
        "frame_ids": frame_ids,
        "attempts": len(results),
        "ok_count": sum(1 for row in results if row.get("ok")),
        "valid_count": sum(1 for row in results if row.get("valid")),
        "error_count": sum(1 for row in results if row.get("error")),
        "per_model": per_model,
    }


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _render_model_rows(run_dir: Path) -> list[str]:
    records_path = run_dir / "model_check.jsonl"
    if not records_path.exists():
        return []
    rows = []
    for line in records_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed model_check record: %r", line[:200])
            continue
        if not isinstance(record, dict):
            continue
        answers = record.get("answers") if isinstance(record.get("answers"), dict) else {}
        primary = answers.get("primary_category", {})
        primary_choice = (
            primary.get("choice") if isinstance(primary, dict) else None
        )
        rows.append(
            "| {model} | {frame} | {ok} | {valid} | {choice} | {latency} | {tokens} | {cost} | {error} |".format(
                model=record.get("model") or "",
                frame=record.get("frame_id") or "",
                ok="yes" if record.get("ok") else "no",
                valid="yes" if record.get("valid") else "no",
                choice=primary_choice or "-",
                latency=(
                    f"{record.get('latency_seconds'):.2f}s"
                    if isinstance(record.get("latency_seconds"), (int, float))
                    else "-"
                ),
                tokens=(
                    (record.get("usage") or {}).get("input_tokens", "-")
                    if isinstance(record.get("usage"), dict)
                    else "-"
                ),
                cost=(
                    f"{record.get('list_cost_usd'):.6f}"
                    if isinstance(record.get("list_cost_usd"), (int, float))
                    else "-"
                ),
                error=(record.get("error") or "-").replace("|", "/"),
            )
        )
    return rows


def render_gate0_report(run_dir: Path, *, output_path: Path | None = None) -> Path:
    """Render gate0.md from capture/model-check artifacts in a run folder."""
    run_dir = Path(run_dir)
    capture = _load_json(run_dir / "metadata" / "capture_summary.json")
    model_summary = _load_json(run_dir / "model_check_summary.json")
    report_path = output_path or (run_dir / "gate0.md")

    lines: list[str] = [
        "# Phase 0 ゲート結果",
        "",
        f"- run: `{run_dir.name}`",
        f"- 生成時刻: {now_aware().isoformat(timespec='seconds')}",
        "",
        "## 撮影",
        "",
    ]

    if capture:
        device = capture.get("device") or {}
        skew = capture.get("pairing_skew_seconds") or {}
        quality = capture.get("camera_quality") or {}
        sharpness = quality.get("sharpness")
        low_sharpness_frames = quality.get("low_sharpness_frames") or []
        sharpness_line: str | None = None
        if isinstance(sharpness, dict) and sharpness.get("median") is not None:
            sharpness_line = (
                f"- ピント（シャープネス）: median={sharpness.get('median')} / "
                f"低シャープネス={quality.get('low_sharpness_count', 0)}"
            )
            if low_sharpness_frames:
                sharpness_line += (
                    "（フレーム: "
                    + ", ".join(str(item) for item in low_sharpness_frames)
                    + "）"
                )
        capture_lines = [
            f"- カメラ: [{device.get('index')}] {device.get('name')}",
            f"- 取得開始: {capture.get('started_at')} / 終了: {capture.get('ended_at')}",
            f"- 間隔: {capture.get('interval_seconds')} 秒 / 予定時間: {capture.get('duration_seconds')} 秒 / warmup: {capture.get('warmup_frames')}"
            + (
                f"（セッション数: {capture.get('sessions_count')}、最新セッションの設定）"
                if capture.get("sessions_count")
                else ""
            ),
        ]
        if "skipped" in capture:
            skipped = capture.get("skipped") or {}
            capture_lines.extend(
                [
                    f"- フレーム数: 合計 {capture.get('frames_total')}（取得済み）",
                    f"- スキップ: {skipped.get('count')}（内訳: {skipped.get('by_reason')}）",
                    f"- カメラ取得成功: {capture.get('camera_ok_count')} / 画面取得成功: {capture.get('screen_ok_count')} / 失敗フレーム: {capture.get('failure_count')}",
                ]
            )
        else:
            locked = capture.get("locked_capture") or {}
            capture_lines.extend(
                [
                    f"- フレーム数: 合計 {capture.get('frames_total')}（解除中 {capture.get('frames_unlocked')} / ロック中 {capture.get('frames_locked')}）",
                    f"- カメラ取得成功: {capture.get('camera_ok_count')} / 画面取得成功（ロック含む）: {capture.get('screen_ok_count')} / 失敗フレーム: {capture.get('failure_count')}",
                    f"- ロック中撮影: 試行={locked.get('attempted')} / カメラ取得={locked.get('camera_captured_frames')} / 確認済み={locked.get('verified')}",
                ]
            )
        capture_lines_tail = [
            f"- 画面とカメラの取得時刻差（秒）: median={skew.get('median')} max={skew.get('max')} count={skew.get('count')} 目標超過={skew.get('over_target_count')}（目標 {skew.get('target_seconds')} 秒以内）",
            f"- 画質: 平均輝度 median={((quality.get('luminance') or {}).get('median'))} / 暗いフレーム={quality.get('dim_count')} / 低コントラスト={quality.get('low_contrast_count')}",
        ]
        if sharpness_line is not None:
            capture_lines_tail.append(sharpness_line)
        capture_lines_tail.append("")
        capture_lines.extend(capture_lines_tail)
        lines.extend(capture_lines)
        failures = capture.get("failures") or []
        if failures:
            lines.append("### 失敗・警告のあるフレーム")
            lines.append("")
            for failure in failures:
                lines.append(
                    f"- `{failure.get('frame_id')}`: {' / '.join(failure.get('errors') or [])}"
                )
            lines.append("")
        skipped_errors = (capture.get("skipped") or {}).get("errors") or []
        if skipped_errors:
            lines.append("### スキップ時のエラー")
            lines.append("")
            for skipped_error in skipped_errors:
                lines.append(
                    f"- `{skipped_error.get('frame_id')}` ({skipped_error.get('reason')}): "
                    f"{' / '.join(skipped_error.get('errors') or [])}"
                )
            lines.append("")
    else:
        lines.extend(["- 撮影結果なし（`capture_summary.json` 未作成）", ""])

    lines.extend(["## モデル確認", ""])
    if model_summary:
        lines.extend(
            [
                f"- 実施時刻: {model_summary.get('checked_at')} / 条件: {model_summary.get('condition')}",
                f"- 対象フレーム: {', '.join(str(item) for item in (model_summary.get('frame_ids') or []))}",
                f"- 試行: {model_summary.get('attempts')} / 成功: {model_summary.get('ok_count')} / 厳密検証成功: {model_summary.get('valid_count')} / エラー: {model_summary.get('error_count')}",
                "",
            ]
        )
        rows = _render_model_rows(run_dir)
        if rows:
            lines.extend(
                [
                    "| model | frame | ok | valid | primary_category | latency | input_tokens | list_cost_usd | error |",
                    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
                    *rows,
                    "",
                ]
            )
        per_model = model_summary.get("per_model") or {}
        if per_model:
            lines.append("### モデル別")
            lines.append("")
            for model, stats in per_model.items():
                lines.append(
                    f"- `{model}`: attempts={stats.get('attempts')} ok={stats.get('ok_count')} valid={stats.get('valid_count')} errors={stats.get('error_count')} "
                    f"latency_mean={stats.get('latency_seconds_mean')}s input_tokens={stats.get('input_tokens_total')} list_cost_usd={stats.get('list_cost_usd_total')}"
                )
            lines.append("")
    else:
        lines.extend(["- モデル確認なし（`model_check_summary.json` 未作成）", ""])

    lines.extend(
        [
            "## 手動確認・判断",
            "",
            "- [ ] カメラ画像の画角に机の表面と手元（スマホ・タブレット・食事）が入っている",
            "- [ ] カメラ画像の向き・ピント・明るさが実用上問題ない",
            "- [ ] 取得時刻差が目標（2秒以内）に収まっている、または許容できる理由を記録した",
            "- [ ] ロック中の撮影扱い（現行: スキップ）を確認した",
            "- [ ] 候補モデル（リモート・ローカル）が画像入力と System One の型付き回答を返せることを確認した",
            "- [ ] 費用・応答時間を確認し、続行するモデルを決めた",
            "",
            "判断メモ:",
            "",
            "- ロック中撮影: ",
            "- 採用モデル: ",
            "- 画角・設置の修正: ",
            "",
        ]
    )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
