"""Read-only Stage 3 shadow recommendation prototype.

Combines the PC time layer (activity pilot), existing screen summaries
(activity_logs), and adopted facts-v2 camera observations for selected frames.
It never writes to activity_logs, planner tables, or any production API; output
is written only under the local validation run folder.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import Counter, defaultdict
from datetime import date as date_type
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from obsidian_ai_hub.activity import pilot_analysis
from obsidian_ai_hub.activity.camera_validation.capture import read_frames
from obsidian_ai_hub.activity.camera_validation.facts import (
    FACT_PROMPT_VERSION,
    load_fact_labels,
    load_fact_prediction_records,
    select_initial_success_predictions,
)
from obsidian_ai_hub.planner import activity_candidates

logger = logging.getLogger(__name__)

STATE_LABELS = {
    "active_input": "PC操作あり",
    "passive_engaged": "前面表示（操作なし）",
    "idle_afk": "待機",
    "away": "ロック・離席",
    "unknown": "不明",
}
OBJECT_LABELS = {
    "smartphone": "スマホ",
    "tablet": "タブレット",
    "tableware": "食器",
    "book_paper": "書籍・紙",
}
OBJECT_USE_LABELS = {
    "in_use": "使用中",
    "placed_only": "置いてあるだけ",
    "not_visible": "写っていない",
    "unknown": "判別不能",
}
CHANGE_TYPE_LABELS = {
    "prevents_misassertion": "誤断定防止（画面のみの活動断定をカメラの不在・不明で弱めた）",
    "useful_info_loss": "有用な情報の喪失（カメラ不明で在席の確かな情報が不明に）",
    "new_misrecognition": "新たな誤認（カメラの在席判定が参照ラベルと逆）",
    "adds_off_pc_activity": "PC外の並行活動を追加（使用中の手元の物を検出）",
    "no_change": "大きな変化なし",
    "unknown_reference": "参照ラベルが不明で比較不能",
    "no_screen_activity": "画面活動の要約なし",
}


def default_db_path() -> Path:
    from obsidian_ai_hub.utils import config

    return Path(config.MEMORY_SQLITE_PATH)


def load_v2_predictions(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Load first successful facts-v2 predictions keyed by frame_id."""
    records = [
        record
        for record in load_fact_prediction_records(Path(run_dir))
        if record.get("prompt_version") == FACT_PROMPT_VERSION
    ]
    selected = select_initial_success_predictions(records)
    result: dict[str, dict[str, Any]] = {}
    for record in selected.values():
        frame_id = record.get("frame_id")
        facts = record.get("facts")
        if isinstance(frame_id, str) and isinstance(facts, dict):
            result[frame_id] = {
                "facts": facts,
                "model": record.get("model"),
                "prompt_version": record.get("prompt_version"),
                "requested_at": record.get("requested_at"),
            }
    return result


def load_reference_presence(
    run_dir: Path,
    day: date_type,
    frames: Sequence[dict[str, Any]],
) -> dict[str, str]:
    """Load human fact labels only as an evaluation reference (not input)."""
    labels = load_fact_labels(Path(run_dir), frames=list(frames))
    prefix = f"{day.isoformat()}T"
    return {
        frame_id: str(entry.get("person_present"))
        for frame_id, entry in labels.items()
        if str(frame_id).startswith(prefix)
        and entry.get("person_present") is not None
    }


def _frame_datetime(frame: dict[str, Any]) -> datetime:
    captured = frame.get("captured_at")
    if isinstance(captured, str) and captured.strip():
        try:
            return pilot_analysis.parse_datetime(captured.strip())
        except (TypeError, ValueError):
            pass
    frame_id = str(frame.get("frame_id") or "")
    try:
        return pilot_analysis.parse_datetime(frame_id)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Frame has no usable timestamp: {frame.get('frame_id')!r}"
        ) from exc


def build_pc_context(
    intervals: Sequence[pilot_analysis.Interval],
    moment: datetime,
    *,
    window_minutes: int = 5,
) -> dict[str, Any]:
    """Summarize the PC time layer around one camera frame time."""
    window_start = moment - timedelta(minutes=window_minutes)
    window_end = moment + timedelta(minutes=window_minutes)
    state_seconds: defaultdict[str, float] = defaultdict(float)
    label_seconds: defaultdict[str, float] = defaultdict(float)
    state_at_frame = "unknown"
    app_at_frame = None
    title_at_frame = None
    overlapping = 0
    for interval in intervals:
        if interval.end <= window_start or interval.start >= window_end:
            continue
        overlap_start = max(interval.start, window_start)
        overlap_end = min(interval.end, window_end)
        if overlap_end <= overlap_start:
            continue
        overlapping += 1
        state = (
            interval.state
            if interval.state in STATE_LABELS
            else "unknown"
        )
        seconds = (overlap_end - overlap_start).total_seconds()
        state_seconds[state] += seconds
        if state in pilot_analysis.ENGAGED_STATES:
            label = pilot_analysis.classify_activity_label(
                interval.app_name, interval.window_title
            )
            label_seconds[label] += seconds
        if interval.start <= moment < interval.end:
            state_at_frame = state
            app_at_frame = interval.app_name
            title_at_frame = interval.window_title
    top_foreground = [
        {"label": label, "seconds": round(seconds, 1)}
        for label, seconds in sorted(
            label_seconds.items(), key=lambda item: item[1], reverse=True
        )[:5]
    ]
    return {
        "window_start": window_start.isoformat(timespec="seconds"),
        "window_end": window_end.isoformat(timespec="seconds"),
        "state_at_frame": state_at_frame,
        "app_name_at_frame": app_at_frame,
        "window_title_at_frame": title_at_frame,
        "state_seconds": {
            state: round(state_seconds.get(state, 0.0), 1)
            for state in STATE_LABELS
        },
        "top_foreground": top_foreground,
        "interval_count": overlapping,
    }


def nearest_screen_observation(
    baseline_rows: Sequence[dict[str, Any]],
    moment: datetime,
    *,
    max_minutes: float = 10.0,
) -> dict[str, Any] | None:
    """Return the nearest existing 15-minute screen summary within tolerance."""
    best: dict[str, Any] | None = None
    best_distance: float | None = None
    for row in baseline_rows:
        try:
            occurred = pilot_analysis.parse_datetime(row.get("occurred_at"))
        except (TypeError, ValueError):
            continue
        distance = abs((occurred - moment).total_seconds()) / 60
        if distance > max_minutes:
            continue
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best = {
                "occurred_at": occurred.isoformat(timespec="seconds"),
                "distance_minutes": round(distance, 2),
                "app_name": row.get("app_name"),
                "window_title": row.get("window_title"),
                "category": row.get("category"),
                "category_id": row.get("category_id"),
                "summary": row.get("summary"),
            }
    return best


def load_current_candidates(
    db_path: Path | None,
    day: date_type,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Read current planner activity candidates using a read-only connection."""
    if db_path is None:
        return []
    path = Path(db_path).expanduser()
    if not path.exists():
        logger.warning("planner database does not exist: %s", path)
        return []
    uri = path.resolve().as_uri() + "?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return activity_candidates.list_activity_candidates(
            day, day, now=now, conn=conn
        )
    except sqlite3.Error as exc:
        logger.warning("Cannot read current activity candidates: %s", exc)
        return []
    finally:
        if conn is not None:
            conn.close()


def match_current_candidate(
    candidates: Sequence[dict[str, Any]],
    moment: datetime,
    *,
    max_distance_minutes: float = 5.0,
) -> dict[str, Any] | None:
    """Find the candidate containing the frame time or nearest within tolerance."""
    best: dict[str, Any] | None = None
    best_distance: float | None = None
    for candidate in candidates:
        try:
            start = pilot_analysis.parse_datetime(candidate.get("start_at"))
            end = pilot_analysis.parse_datetime(candidate.get("end_at"))
        except (TypeError, ValueError):
            continue
        if start <= moment < end:
            return _candidate_summary(candidate, match="contains", distance=0.0)
        distance = min(
            abs((moment - start).total_seconds()),
            abs((moment - end).total_seconds()),
        ) / 60
        if distance <= max_distance_minutes and (
            best_distance is None or distance < best_distance
        ):
            best_distance = distance
            best = _candidate_summary(
                candidate, match="nearest", distance=distance
            )
    return best


def _candidate_summary(
    candidate: dict[str, Any],
    *,
    match: str,
    distance: float,
) -> dict[str, Any]:
    return {
        "candidate_id": candidate.get("candidate_id"),
        "title": candidate.get("title"),
        "category": candidate.get("category"),
        "category_id": candidate.get("category_id"),
        "start_at": candidate.get("start_at"),
        "end_at": candidate.get("end_at"),
        "summary": candidate.get("summary"),
        "match": match,
        "distance_minutes": round(distance, 2),
    }


def _camera_interpretation(
    facts: dict[str, Any] | None, moment: datetime
) -> tuple[str, str]:
    time_text = moment.strftime("%H:%M")
    if not facts:
        return "unknown_no_camera", "カメラ観測（facts-v2）なし。"
    person = facts.get("person_present")
    object_use = facts.get("object_use") or {}
    in_use = [
        OBJECT_LABELS.get(obj, obj)
        for obj, state in object_use.items()
        if state == "in_use"
    ]
    placed = [
        OBJECT_LABELS.get(obj, obj)
        for obj, state in object_use.items()
        if state == "placed_only"
    ]
    if person == "absent":
        return (
            "likely_away",
            f"撮影時点（{time_text}）では在席を確認できない（離席の可能性）。",
        )
    if person == "unknown":
        return (
            "presence_unknown",
            f"撮影時点（{time_text}）では在席を判別できない（暗さ・画角・遮蔽など）。",
        )
    if person == "present":
        parts = [f"撮影時点（{time_text}）では在席を確認。"]
        if in_use:
            parts.append("使用中の手元の物: " + "、".join(in_use) + "。")
        if placed:
            parts.append("置いてあるだけ: " + "、".join(placed) + "。")
        if not in_use and not placed:
            parts.append("手元の物の使用は確認できない。")
        status = "present_with_in_use" if in_use else "present"
        return status, "".join(parts)
    return "unknown_no_camera", "カメラ観測の在席値が不明。"


def classify_change(
    *,
    screen_has_activity: bool,
    camera_presence: str | None,
    reference_presence: str | None,
    in_use_objects: Sequence[str],
) -> str:
    if not screen_has_activity:
        return "no_screen_activity"
    if camera_presence == "absent":
        if reference_presence == "absent":
            return "prevents_misassertion"
        if reference_presence == "present":
            return "new_misrecognition"
        return "unknown_reference"
    if camera_presence in (None, "unknown"):
        if reference_presence == "absent":
            return "prevents_misassertion"
        if reference_presence == "present":
            return "useful_info_loss"
        return "unknown_reference"
    if camera_presence == "present":
        if reference_presence == "absent":
            return "new_misrecognition"
        if reference_presence == "present":
            if in_use_objects:
                return "adds_off_pc_activity"
            return "no_change"
        return "unknown_reference"
    return "unknown_reference"


def build_shadow_entry(
    *,
    frame: dict[str, Any],
    prediction: dict[str, Any] | None,
    pc_context: dict[str, Any],
    screen_obs: dict[str, Any] | None,
    current_candidate: dict[str, Any] | None,
    reference_presence: str | None,
) -> dict[str, Any]:
    frame_id = str(frame.get("frame_id"))
    moment = _frame_datetime(frame)
    facts = prediction.get("facts") if prediction else None
    camera = {
        "observed_at": moment.isoformat(timespec="seconds"),
        "scope": "single_frame",
        "prompt_version": (
            prediction.get("prompt_version") if prediction else None
        ),
        "model": prediction.get("model") if prediction else None,
        "person_present": facts.get("person_present") if facts else None,
        "object_use": (facts.get("object_use") if facts else None),
        "in_use_objects": list(facts.get("in_use_objects") or [])
        if facts
        else [],
        "head_direction_diagnostic": facts.get("head_direction")
        if facts
        else None,
        "image_quality": facts.get("image_quality") if facts else None,
    }
    status, camera_text = _camera_interpretation(facts, moment)
    conflict_notes: list[str] = []
    if (
        facts
        and facts.get("person_present") == "absent"
        and pc_context.get("state_at_frame") == "active_input"
    ):
        conflict_notes.append(
            "同一時刻にPC操作あり（"
            f"{pc_context.get('app_name_at_frame') or '不明'}）とカメラ不在の観測が競合"
        )
    if conflict_notes:
        status = "unknown_conflict"
        camera_text += "観測が競合するため、在席・離席は確定できない。"
    screen_has_activity = bool(
        current_candidate
        or (screen_obs and (screen_obs.get("summary") or screen_obs.get("category")))
    )
    unknown_notes = [
        "単発フレームの観測であり、この時刻以外の区間全体の在席・離席は確定しない",
        *conflict_notes,
    ]
    if facts is None:
        unknown_notes.append("このフレームのfacts-v2予測がない")
    elif facts.get("person_present") == "unknown":
        unknown_notes.append("撮影時点の在席は判別不能")
    if screen_obs is None:
        unknown_notes.append("撮影時刻の前後10分以内に画面要約がない")
    elif screen_obs["distance_minutes"] > 5:
        unknown_notes.append(
            f"画面要約は撮影時刻と約{screen_obs['distance_minutes']:.1f}分ずれている"
        )
    if pc_context["state_at_frame"] == "unknown":
        unknown_notes.append("撮影時刻のPC状態が不明（10秒サンプルなし）")
    object_use = facts.get("object_use") if facts else None
    if isinstance(object_use, dict) and any(
        state == "unknown" for state in object_use.values()
    ):
        unknown_notes.append("一部の手元の物は判別不能")
    if current_candidate and current_candidate.get("match") == "nearest":
        unknown_notes.append(
            f"現行候補は撮影時刻に含まれず、約{current_candidate['distance_minutes']:.1f}分離れている"
        )

    screen_text = (
        f"画面要約（{screen_obs['occurred_at'][11:16]}）: "
        f"{screen_obs.get('category') or '不明'} / "
        f"{(screen_obs.get('summary') or '').strip()}"
        if screen_obs
        else "画面要約: なし"
    )
    pc_label = STATE_LABELS.get(
        pc_context["state_at_frame"], pc_context["state_at_frame"]
    )
    pc_text = f"PC状態（撮影時刻）: {pc_label}"
    if pc_context.get("app_name_at_frame"):
        pc_text += f"（{pc_context['app_name_at_frame']}）"
    recommendation_text = "。".join(
        part.strip("。") for part in (screen_text, pc_text, camera_text) if part
    ) + "。"

    change_type = classify_change(
        screen_has_activity=screen_has_activity,
        camera_presence=camera["person_present"],
        reference_presence=reference_presence,
        in_use_objects=camera["in_use_objects"],
    )
    return {
        "frame_id": frame_id,
        "captured_at": moment.isoformat(timespec="seconds"),
        "pc": pc_context,
        "screen": screen_obs,
        "current_candidate": current_candidate,
        "camera": camera,
        "screen_only": {
            "source": "current_candidate"
            if current_candidate
            else ("screen_observation" if screen_obs else None),
            "category": (
                current_candidate.get("category") if current_candidate else None
            )
            or (screen_obs.get("category") if screen_obs else None),
            "summary": (
                current_candidate.get("summary") if current_candidate else None
            )
            or (screen_obs.get("summary") if screen_obs else None),
            "start_at": current_candidate.get("start_at")
            if current_candidate
            else None,
            "end_at": current_candidate.get("end_at")
            if current_candidate
            else None,
        },
        "shadow_recommendation": {
            "primary_activity": None,
            "status": status,
            "screen_facts": screen_obs,
            "pc_facts": pc_context,
            "camera_facts": camera,
            "text": recommendation_text,
            "unknowns": unknown_notes,
        },
        "comparison": {
            "change_type": change_type,
            "reference_presence": reference_presence,
        },
    }


def render_shadow_markdown(report: dict[str, Any]) -> str:
    total_frames = report["summary"]["total_frames"]
    prediction_frames = report["summary"].get("camera_prediction_frames", 0)
    facts_line = (
        f"facts-v2 使用: はい（`{FACT_PROMPT_VERSION}` / "
        f"{prediction_frames}/{total_frames} フレーム）"
        if prediction_frames
        else "facts-v2 使用: なし（カメラ予測なし）"
    )
    lines: list[str] = [
        "# 段階3 シャドー推薦レポート",
        "",
        f"- run: `{report['run_label']}` / date: {report['date']}",
        f"- {facts_line}",
        f"- 対象フレーム: {total_frames}",
        "",
        "本番の `activity_logs`・プランナー・既存APIは書き換えていません。"
        "カメラ観測は撮影時刻の単発事実として扱い、区間全体へ拡張していません。",
        "",
        "## 変化の内訳",
        "",
        "| 区分 | 件数 | 意味 |",
        "|---|---:|---|",
    ]
    for change_type, count in report["summary"]["change_counts"].items():
        lines.append(
            f"| `{change_type}` | {count} | {CHANGE_TYPE_LABELS.get(change_type, '-')} |"
        )
    lines.append("")
    lines.append("## フレームごとの確認")
    lines.append("")
    for entry in report["entries"]:
        frame_id = entry["frame_id"]
        time_text = entry["captured_at"][11:16]
        camera = entry["camera"]
        pc = entry["pc"]
        screen = entry["screen"]
        candidate = entry["current_candidate"]
        comparison = entry["comparison"]
        lines.extend(
            [
                f"### {time_text} (`{frame_id}`)",
                "",
                f"- 変化: `{comparison['change_type']}` / 状態: `{entry['shadow_recommendation']['status']}`",
                f"- 参照ラベル（事実ラベルのperson_present）: {comparison.get('reference_presence')} / カメラv2: {camera.get('person_present')}",
                f"- PC状態（撮影時刻）: {STATE_LABELS.get(pc['state_at_frame'], pc['state_at_frame'])}"
                + (
                    f" / アプリ: {pc['app_name_at_frame']}"
                    if pc.get("app_name_at_frame")
                    else ""
                ),
                "- PC 5分窓: "
                + ", ".join(
                    f"{STATE_LABELS.get(state, state)}={pilot_analysis.format_duration(seconds)}"
                    for state, seconds in pc["state_seconds"].items()
                    if seconds
                )
                + (
                    " / 前面上位: "
                    + ", ".join(
                        f"{item['label']}={pilot_analysis.format_duration(item['seconds'])}"
                        for item in pc["top_foreground"]
                    )
                    if pc.get("top_foreground")
                    else ""
                ),
                "- 画面要約: "
                + (
                    f"{str(screen.get('occurred_at') or '')[11:16]}（差 {screen.get('distance_minutes')}分）"
                    f" {screen.get('category') or '-'} / {str(screen.get('summary') or '')[:120]}"
                    if screen
                    else "なし"
                ),
                "- 現行候補: "
                + (
                    f"{candidate.get('title')} {str(candidate.get('start_at') or '')[11:16]}〜"
                    f"{str(candidate.get('end_at') or '')[11:16]}"
                    f"（{candidate.get('match')}） / {str(candidate.get('summary') or '')[:100]}"
                    if candidate
                    else "なし"
                ),
                "- カメラ事実（単発観測）: "
                + (
                    f"在席={camera.get('person_present')} / "
                    f"使用中={[OBJECT_LABELS.get(item, item) for item in camera.get('in_use_objects') or []]} / "
                    f"向き(診断)={camera.get('head_direction_diagnostic')}"
                    if camera.get("person_present") is not None
                    else "予測なし"
                ),
                "- シャドー推薦: " + entry["shadow_recommendation"]["text"],
                "- 不明・注意: "
                + " / ".join(entry["shadow_recommendation"]["unknowns"]),
                "",
            ]
        )
    lines.extend(
        [
            "## 注意",
            "",
            "- 参照ラベルは Phase 1 の事実ラベル（`facts/2026-12-17.json`）の `person_present` で、"
            "推薦生成には使わず比較表示にのみ使っている。",
            "- カメラは Phase 1 時点の iPhone SE、対象は代表フレーム少数。区間全体の離席認定には"
            "連続した観測が必要。",
            "",
        ]
    )
    return "\n".join(lines)


def generate_shadow_recommendations(
    *,
    run_dir: Path,
    day: str,
    pilot_dir: Path,
    db_path: Path | None = None,
    frame_ids: Sequence[str] | None = None,
    output_dir: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build and save shadow recommendation artifacts under the run folder."""
    day_value = date_type.fromisoformat(day)
    run_dir = Path(run_dir)
    frames = read_frames(run_dir)
    frames_by_id = {
        str(frame.get("frame_id")): frame
        for frame in frames
        if frame.get("frame_id")
    }
    predictions = load_v2_predictions(run_dir)
    if frame_ids:
        selected_frames: list[dict[str, Any]] = []
        missing: list[str] = []
        for frame_id in frame_ids:
            if frame_id in frames_by_id:
                frame = frames_by_id[frame_id]
                if _frame_datetime(frame).date() != day_value:
                    raise ValueError(
                        f"Frame {frame_id} does not belong to {day}"
                    )
                selected_frames.append(frame)
            else:
                missing.append(frame_id)
        if missing:
            raise ValueError(f"Frame IDs not found: {', '.join(missing)}")
    else:
        date_frames = [
            frame
            for frame in frames
            if str(frame.get("frame_id") or "").startswith(f"{day}T")
        ]
        with_predictions = [
            frame
            for frame in date_frames
            if str(frame.get("frame_id")) in predictions
        ]
        selected_frames = with_predictions or date_frames
    selected_frames.sort(key=lambda frame: _frame_datetime(frame))

    samples = pilot_analysis.load_samples(pilot_dir, day_value, day_value)
    intervals = pilot_analysis.build_intervals(samples)
    baseline_rows = pilot_analysis.load_baseline_rows(
        db_path, day_value, day_value
    )
    current_candidates = load_current_candidates(db_path, day_value, now=now)
    references = load_reference_presence(run_dir, day_value, frames)

    entries: list[dict[str, Any]] = []
    for frame in selected_frames:
        frame_id = str(frame.get("frame_id"))
        moment = _frame_datetime(frame)
        pc_context = build_pc_context(intervals, moment)
        screen_obs = nearest_screen_observation(baseline_rows, moment)
        current_candidate = match_current_candidate(
            current_candidates, moment
        )
        entries.append(
            build_shadow_entry(
                frame=frame,
                prediction=predictions.get(frame_id),
                pc_context=pc_context,
                screen_obs=screen_obs,
                current_candidate=current_candidate,
                reference_presence=references.get(frame_id),
            )
        )

    change_counts = Counter(
        entry["comparison"]["change_type"] for entry in entries
    )
    status_counts = Counter(
        entry["shadow_recommendation"]["status"] for entry in entries
    )
    reference_counts = Counter(
        entry["comparison"]["reference_presence"] or "none" for entry in entries
    )
    camera_counts = Counter(
        entry["camera"].get("person_present") or "missing" for entry in entries
    )
    camera_prediction_frames = sum(
        count for name, count in camera_counts.items() if name != "missing"
    )
    summary = {
        "total_frames": len(entries),
        "camera_prediction_frames": camera_prediction_frames,
        "change_counts": dict(change_counts),
        "status_counts": dict(status_counts),
        "reference_presence_counts": dict(reference_counts),
        "camera_v2_presence_counts": dict(camera_counts),
    }
    report: dict[str, Any] = {
        "run_label": run_dir.name,
        "date": day,
        "prompt_version": FACT_PROMPT_VERSION,
        "summary": summary,
        "entries": entries,
    }
    target_dir = Path(output_dir) if output_dir else (run_dir / "shadow" / day)
    target_dir.mkdir(parents=True, exist_ok=True)
    json_path = target_dir / "shadow_recommendations.json"
    markdown_path = target_dir / "shadow_recommendations.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    markdown_path.write_text(
        render_shadow_markdown(report), encoding="utf-8"
    )
    return {
        **report,
        "json_path": str(json_path),
        "markdown_path": str(markdown_path),
    }
