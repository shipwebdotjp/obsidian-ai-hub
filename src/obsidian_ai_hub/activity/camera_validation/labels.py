"""Phase 1: time-block labeling for desk-camera activity validation.

Labels are memory-based answers recorded at the end of each day, using the
camera frames as recall cues. The generated review HTML never includes model
predictions. Labels are stored under ``labels/<date>.json`` inside a validation
run and are treated as immutable once predictions exist for the run.
"""

from __future__ import annotations

import html
import json
import os
import re
from datetime import date as date_type
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from obsidian_ai_hub.activity.camera_validation.capture import now_aware, read_frames
from obsidian_ai_hub.planner.category_defaults import DEFAULT_CATEGORIES

LABEL_SCHEMA_VERSION = 1
DEFAULT_BLOCK_MINUTES = 30
SPECIAL_PRIMARY_CATEGORY_IDS = ("unknown", "away")
VALID_CERTAINTIES = ("clear", "uncertain")
VALID_SOURCES = ("natural", "targeted")
DATE_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")


def validation_categories() -> list[dict[str, Any]]:
    """All built-in categories usable as validation label options.

    The production database is not opened. The full default catalog is used
    because camera observations can cover categories (such as meals) that are
    not screen-inferable in the production classifier.
    """
    return [
        {
            "category_id": item["category_id"],
            "name": item["name"],
            "color": item.get("color"),
        }
        for item in DEFAULT_CATEGORIES
    ]


def validate_date_string(value: str) -> str:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ValueError("date must be YYYY-MM-DD")
    try:
        date_type.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("date must be YYYY-MM-DD") from exc
    return value


def _frame_datetime(frame: dict[str, Any]) -> datetime:
    value = frame.get("captured_at")
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=now_aware().tzinfo)
            return parsed.astimezone()
        except ValueError:
            pass
    frame_id = str(frame.get("frame_id") or "")
    try:
        parsed = datetime.strptime(frame_id[:16], "%Y-%m-%dT%H:%M")
        return parsed.replace(tzinfo=now_aware().tzinfo)
    except ValueError as exc:
        raise ValueError(f"Frame has no usable timestamp: {frame_id!r}") from exc


def frames_for_date(
    frames: list[dict[str, Any]], date: str
) -> list[dict[str, Any]]:
    selected = [
        frame
        for frame in frames
        if str(frame.get("frame_id") or "").startswith(f"{date}T")
        or str(frame.get("captured_at") or "").startswith(date)
    ]
    return sorted(selected, key=lambda frame: _frame_datetime(frame))


def block_bounds(moment: datetime, block_minutes: int) -> tuple[datetime, datetime]:
    if block_minutes <= 0 or block_minutes > 24 * 60:
        raise ValueError("block_minutes must be between 1 and 1440")
    day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    minute_of_day = moment.hour * 60 + moment.minute
    floored = (minute_of_day // block_minutes) * block_minutes
    start = day_start + timedelta(minutes=floored)
    end = start + timedelta(minutes=block_minutes)
    return start, end


def build_review_blocks(
    frames: list[dict[str, Any]],
    date: str,
    *,
    block_minutes: int = DEFAULT_BLOCK_MINUTES,
) -> list[dict[str, Any]]:
    """Group a date's frames into clock-aligned label blocks."""
    validate_date_string(date)
    grouped: dict[str, dict[str, Any]] = {}
    for frame in frames_for_date(frames, date):
        moment = _frame_datetime(frame)
        start, end = block_bounds(moment, block_minutes)
        block_id = f"{date}T{start.strftime('%H:%M')}-{end.strftime('%H:%M')}"
        block = grouped.setdefault(
            block_id,
            {
                "block_id": block_id,
                "date": date,
                "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds"),
                "frames": [],
            },
        )
        block["frames"].append(
            {
                "frame_id": frame.get("frame_id"),
                "captured_at": frame.get("captured_at"),
                "camera_image": frame.get("camera_image"),
                "camera_ok": bool(frame.get("camera_ok")),
                "sharpness": frame.get("sharpness"),
                "low_sharpness": bool(frame.get("low_sharpness")),
            }
        )
    ordered = sorted(grouped.values(), key=lambda block: block["block_id"])
    for block in ordered:
        block["frames"].sort(key=lambda item: str(item.get("frame_id") or ""))
    return ordered


def build_label_template(
    frames: list[dict[str, Any]],
    date: str,
    *,
    block_minutes: int = DEFAULT_BLOCK_MINUTES,
) -> dict[str, Any]:
    blocks = build_review_blocks(frames, date, block_minutes=block_minutes)
    return {
        "schema_version": LABEL_SCHEMA_VERSION,
        "date": date,
        "block_minutes": block_minutes,
        "blocks": [
            {
                "block_id": block["block_id"],
                "date": date,
                "start": block["start"],
                "end": block["end"],
                "frame_ids": [item["frame_id"] for item in block["frames"]],
                "source": "natural",
                "primary_category_id": None,
                "concurrent_category_ids": [],
                "certainty": None,
                "exception_frames": [],
                "notes": "",
            }
            for block in blocks
        ],
    }


def _validate_label_block(
    block: Any,
    *,
    expected_block: dict[str, Any],
    date: str,
    category_ids: set[str],
) -> dict[str, Any]:
    if not isinstance(block, dict):
        raise ValueError("Each block must be an object")
    block_id = block.get("block_id")
    if block_id != expected_block["block_id"]:
        raise ValueError(f"Unexpected block_id: {block_id!r}")

    frame_ids = block.get("frame_ids")
    expected_frame_ids = expected_block["frame_ids"]
    if not isinstance(frame_ids, list) or frame_ids != expected_frame_ids:
        raise ValueError(
            f"Block {block_id}: frame_ids do not match captured frames"
        )

    primary = block.get("primary_category_id")
    if primary is not None:
        if not isinstance(primary, str) or (
            primary not in category_ids
            and primary not in SPECIAL_PRIMARY_CATEGORY_IDS
        ):
            raise ValueError(
                f"Block {block_id}: invalid primary_category_id {primary!r}"
            )

    concurrent = block.get("concurrent_category_ids", [])
    if not isinstance(concurrent, list) or any(
        not isinstance(item, str) or item not in category_ids
        for item in concurrent
    ):
        raise ValueError(
            f"Block {block_id}: concurrent_category_ids must be category IDs"
        )

    certainty = block.get("certainty")
    if certainty is not None and certainty not in VALID_CERTAINTIES:
        raise ValueError(f"Block {block_id}: invalid certainty {certainty!r}")

    source = block.get("source", "natural")
    if source not in VALID_SOURCES:
        raise ValueError(f"Block {block_id}: invalid source {source!r}")

    exceptions_raw = block.get("exception_frames", [])
    if not isinstance(exceptions_raw, list):
        raise ValueError(f"Block {block_id}: exception_frames must be a list")
    exceptions: list[dict[str, Any]] = []
    seen_exception_ids: set[str] = set()
    for item in exceptions_raw:
        if not isinstance(item, dict):
            raise ValueError(f"Block {block_id}: invalid exception frame entry")
        frame_id = item.get("frame_id")
        if not isinstance(frame_id, str) or frame_id not in expected_frame_ids:
            raise ValueError(
                f"Block {block_id}: exception frame {frame_id!r} is not in block"
            )
        if frame_id in seen_exception_ids:
            raise ValueError(
                f"Block {block_id}: duplicate exception frame {frame_id!r}"
            )
        seen_exception_ids.add(frame_id)
        exception_category = item.get("category_id")
        if not isinstance(exception_category, str) or (
            exception_category not in category_ids
            and exception_category != "unknown"
        ):
            raise ValueError(
                f"Block {block_id}: invalid exception category {exception_category!r}"
            )
        note = item.get("note", "")
        if not isinstance(note, str):
            raise ValueError(f"Block {block_id}: exception note must be a string")
        exceptions.append(
            {
                "frame_id": frame_id,
                "category_id": exception_category,
                "note": note,
            }
        )

    notes = block.get("notes", "")
    if not isinstance(notes, str):
        raise ValueError(f"Block {block_id}: notes must be a string")

    return {
        "block_id": block_id,
        "date": date,
        "start": expected_block["start"],
        "end": expected_block["end"],
        "frame_ids": list(expected_frame_ids),
        "source": source,
        "primary_category_id": primary,
        "concurrent_category_ids": list(dict.fromkeys(concurrent)),
        "certainty": certainty,
        "exception_frames": exceptions,
        "notes": notes,
    }


def normalize_and_validate_labels(
    document: Any,
    *,
    date: str,
    frames: list[dict[str, Any]],
    categories: list[dict[str, Any]] | None = None,
    block_minutes: int | None = None,
) -> dict[str, Any]:
    """Validate a label JSON document and normalize block ordering/fields."""
    validate_date_string(date)
    if not isinstance(document, dict):
        raise ValueError("Labels document must be a JSON object")
    if document.get("schema_version") != LABEL_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported schema_version: {document.get('schema_version')!r}"
        )
    if document.get("date") != date:
        raise ValueError(
            f"Labels date {document.get('date')!r} does not match {date!r}"
        )
    doc_block_minutes = document.get("block_minutes")
    if doc_block_minutes is None:
        doc_block_minutes = (
            block_minutes if block_minutes is not None else DEFAULT_BLOCK_MINUTES
        )
    if not isinstance(doc_block_minutes, int) or isinstance(doc_block_minutes, bool):
        raise ValueError("block_minutes must be an integer")
    if block_minutes is not None and doc_block_minutes != block_minutes:
        raise ValueError(
            f"block_minutes mismatch: document={doc_block_minutes}, expected={block_minutes}"
        )

    blocks = document.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("blocks must be a list")

    template = build_label_template(
        frames, date, block_minutes=doc_block_minutes
    )
    expected_blocks = {block["block_id"]: block for block in template["blocks"]}
    if not expected_blocks:
        raise ValueError(f"No captured frames are available for {date}")

    category_list = categories if categories is not None else validation_categories()
    category_ids = {item["category_id"] for item in category_list}

    seen_block_ids: set[str] = set()
    normalized_blocks: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            raise ValueError("Each block must be an object")
        block_id = block.get("block_id")
        if not isinstance(block_id, str) or block_id not in expected_blocks:
            raise ValueError(f"Unexpected block_id: {block_id!r}")
        if block_id in seen_block_ids:
            raise ValueError(f"Duplicate block_id: {block_id!r}")
        seen_block_ids.add(block_id)
        normalized_blocks.append(
            _validate_label_block(
                block,
                expected_block=expected_blocks[block_id],
                date=date,
                category_ids=category_ids,
            )
        )

    missing_blocks = sorted(set(expected_blocks) - seen_block_ids)
    if missing_blocks:
        raise ValueError(f"Missing blocks: {', '.join(missing_blocks)}")

    normalized_blocks.sort(key=lambda block: block["start"])
    return {
        "schema_version": LABEL_SCHEMA_VERSION,
        "date": date,
        "block_minutes": doc_block_minutes,
        "blocks": normalized_blocks,
    }


def label_progress(document: dict[str, Any]) -> dict[str, int]:
    blocks = document.get("blocks") or []
    complete = sum(
        1 for block in blocks if block.get("primary_category_id") is not None
    )
    return {
        "blocks_total": len(blocks),
        "blocks_complete": complete,
        "blocks_incomplete": len(blocks) - complete,
    }


def derive_frame_ground_truth(
    frames: list[dict[str, Any]],
    document: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Map every labeled frame to its evaluation ground-truth kind."""
    known_frame_ids = {frame.get("frame_id") for frame in frames}
    results: dict[str, dict[str, Any]] = {}
    for block in document.get("blocks") or []:
        primary = block.get("primary_category_id")
        certainty = block.get("certainty")
        source = block.get("source", "natural")
        exceptions = {
            item["frame_id"]: item
            for item in (block.get("exception_frames") or [])
        }
        for frame_id in block.get("frame_ids") or []:
            if frame_id not in known_frame_ids:
                raise ValueError(
                    f"Labeled frame {frame_id!r} is not present in frames"
                )
            base: dict[str, Any] = {
                "frame_id": frame_id,
                "date": document.get("date"),
                "block_id": block.get("block_id"),
                "source": source,
                "certainty": certainty,
                "block_primary_category_id": primary,
                "concurrent_category_ids": list(
                    block.get("concurrent_category_ids") or []
                ),
                "expected_category_id": None,
                "exception_note": None,
            }
            if primary is None:
                results[frame_id] = {**base, "kind": "incomplete"}
            elif primary in SPECIAL_PRIMARY_CATEGORY_IDS:
                results[frame_id] = {**base, "kind": primary}
            elif certainty == "uncertain":
                results[frame_id] = {**base, "kind": "uncertain"}
            elif frame_id in exceptions:
                exception = exceptions[frame_id]
                results[frame_id] = {
                    **base,
                    "kind": "exception",
                    "expected_category_id": exception.get("category_id"),
                    "exception_note": exception.get("note") or "",
                }
            else:
                results[frame_id] = {
                    **base,
                    "kind": "primary",
                    "expected_category_id": primary,
                }
    return results


def predictions_exist(run_dir: Path) -> bool:
    predictions_dir = Path(run_dir) / "predictions"
    if not predictions_dir.exists():
        return False
    return any(path.is_file() for path in predictions_dir.rglob("*"))


def save_labels(
    run_dir: Path,
    date: str,
    document: Any,
    *,
    frames: list[dict[str, Any]] | None = None,
    categories: list[dict[str, Any]] | None = None,
    block_minutes: int | None = None,
) -> tuple[Path, dict[str, Any], dict[str, int]]:
    """Validate and persist labels, refusing changes once predictions exist."""
    run_dir = Path(run_dir)
    if frames is None:
        frames = read_frames(run_dir)
    normalized = normalize_and_validate_labels(
        document,
        date=date,
        frames=frames,
        categories=categories,
        block_minutes=block_minutes,
    )
    labels_path = run_dir / "labels" / f"{date}.json"
    labels_path.parent.mkdir(parents=True, exist_ok=True)
    if labels_path.exists():
        existing = json.loads(labels_path.read_text(encoding="utf-8"))
        if existing == normalized:
            return labels_path, normalized, label_progress(normalized)
    if predictions_exist(run_dir):
        raise FileExistsError(
            "Labels are locked because predictions already exist for this run"
        )
    temporary_path = labels_path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary_path, labels_path)
    return labels_path, normalized, label_progress(normalized)


def _json_for_script(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False)
    return encoded.replace("</", "<\\/")


def render_label_page_html(
    *,
    run_label: str,
    date: str,
    blocks: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    initial_labels: dict[str, Any],
    page_dir: Path,
    run_dir: Path,
) -> str:
    """Render a self-contained review page without model predictions."""
    display_blocks = []
    for block in blocks:
        display_frames = []
        for frame in block["frames"]:
            camera_image = frame.get("camera_image")
            image_rel = None
            if camera_image:
                image_path = Path(run_dir) / camera_image
                image_rel = Path(
                    os.path.relpath(image_path, start=Path(page_dir))
                ).as_posix()
            display_frames.append(
                {
                    "frame_id": frame.get("frame_id"),
                    "captured_at": frame.get("captured_at"),
                    "image": image_rel,
                    "low_sharpness": bool(frame.get("low_sharpness")),
                    "sharpness": frame.get("sharpness"),
                }
            )
        display_blocks.append(
            {
                "block_id": block["block_id"],
                "start": block["start"],
                "end": block["end"],
                "frames": display_frames,
            }
        )

    classification_options = [
        {"category_id": "unknown", "name": "不明（判断できない）", "color": "#9ca3af"}
    ] + [
        {"category_id": "away", "name": "不在・離席", "color": "#6b7280"}
    ] + list(categories)

    template = _json_for_script(
        {
            "run_label": run_label,
            "date": date,
            "block_minutes": initial_labels.get("block_minutes")
            or DEFAULT_BLOCK_MINUTES,
            "categories": classification_options,
            "concurrent_categories": categories,
            "blocks": display_blocks,
            "initial_labels": initial_labels,
        }
    )
    safe_run_label = html.escape(str(run_label))
    safe_date = html.escape(str(date))

    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Activity ラベル {safe_date} / {safe_run_label}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #111827; }}
  header {{ position: sticky; top: 0; z-index: 5; background: #ffffffee; backdrop-filter: blur(8px); border-bottom: 1px solid #e5e7eb; padding: 12px 0; margin-bottom: 16px; }}
  h1 {{ font-size: 1.15rem; margin: 0 0 6px; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .progress {{ font-weight: 600; margin-left: auto; }}
  button, select, input, textarea {{ font: inherit; }}
  button {{ padding: 6px 12px; border-radius: 6px; border: 1px solid #cbd5e1; background: white; cursor: pointer; }}
  button.primary {{ background: #2563eb; color: white; border-color: #2563eb; }}
  .block {{ background: white; border: 1px solid #e5e7eb; border-radius: 10px; padding: 14px; margin: 14px 0; }}
  .block h2 {{ font-size: 1rem; margin: 0 0 10px; }}
  .thumbs {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 8px; margin-bottom: 12px; }}
  .thumb {{ border: 1px solid #e5e7eb; border-radius: 8px; overflow: hidden; background: #f1f5f9; }}
  .thumb img {{ display: block; width: 100%; height: 135px; object-fit: cover; cursor: zoom-in; }}
  .thumb .meta {{ font-size: 0.78rem; padding: 4px 6px; display: flex; justify-content: space-between; gap: 4px; }}
  .badge {{ color: #b45309; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; }}
  label.field {{ display: flex; flex-direction: column; gap: 4px; font-size: 0.85rem; }}
  select, textarea, input[type=text] {{ padding: 5px 8px; border: 1px solid #cbd5e1; border-radius: 6px; }}
  textarea {{ min-height: 54px; resize: vertical; }}
  .concurrent {{ display: flex; flex-wrap: wrap; gap: 6px; max-height: 120px; overflow: auto; padding: 4px; border: 1px solid #e5e7eb; border-radius: 6px; }}
  .concurrent label {{ font-size: 0.8rem; white-space: nowrap; }}
  details {{ margin-top: 10px; }}
  .exception-row {{ display: grid; grid-template-columns: 1.1fr 1fr 1.5fr; gap: 6px; align-items: center; margin: 4px 0; font-size: 0.82rem; }}
  .modal {{ position: fixed; inset: 0; background: #000c; display: none; align-items: center; justify-content: center; z-index: 20; }}
  .modal img {{ max-width: 96vw; max-height: 94vh; }}
  .modal.open {{ display: flex; }}
  .saved {{ color: #047857; font-size: 0.85rem; }}
  .error {{ color: #b91c1c; white-space: pre-wrap; }}
</style>
</head>
<body>
<header>
  <h1>Activity ラベル: {safe_date} <span style="font-weight:400">/ {safe_run_label}</span></h1>
  <div class="toolbar">
    <button id="downloadBtn" class="primary">JSONをダウンロード</button>
    <label>JSONを読み込む <input id="loadInput" type="file" accept="application/json"></label>
    <button id="clearBtn">この画面の入力を初期化</button>
    <span id="savedLabel" class="saved"></span>
    <span id="progress" class="progress"></span>
  </div>
  <div id="error" class="error"></div>
</header>
<main id="root"></main>
<div id="modal" class="modal" onclick="this.classList.remove('open')"><img id="modalImg" alt=""></div>
<script id="bootstrap" type="application/json">{template}</script>
<script>
(() => {{
  const data = JSON.parse(document.getElementById('bootstrap').textContent);
  const storageKey = `activity-camera-labels:${{data.run_label}}:${{data.date}}`;
  const concurrentCategories = data.concurrent_categories;
  let labels;

  function clone(v) {{ return JSON.parse(JSON.stringify(v)); }}
  function isCompatible(doc) {{
    if (!doc || doc.date !== data.date || !Array.isArray(doc.blocks)) return false;
    if (doc.schema_version !== 1 || doc.block_minutes !== data.block_minutes) return false;
    for (const display of data.blocks) {{
      const block = doc.blocks.find(b => b.block_id === display.block_id);
      if (!block) return false;
      const expectedIds = display.frames.map(f => f.frame_id);
      if (JSON.stringify(block.frame_ids || []) !== JSON.stringify(expectedIds)) return false;
    }}
    return true;
  }}
  function defaultBlockFromInitial(blockId) {{
    const initial = data.initial_labels?.blocks?.find(b => b.block_id === blockId);
    if (initial) return clone(initial);
    const display = data.blocks.find(b => b.block_id === blockId);
    return {{
      block_id: blockId, date: data.date, start: display.start, end: display.end,
      frame_ids: display.frames.map(f => f.frame_id), source: 'natural',
      primary_category_id: null, concurrent_category_ids: [], certainty: null,
      exception_frames: [], notes: ''
    }};
  }}
  function defaultLabels() {{
    return {{
      schema_version: 1, date: data.date, block_minutes: data.initial_labels?.block_minutes || 30,
      blocks: data.blocks.map(b => defaultBlockFromInitial(b.block_id))
    }};
  }}
  function loadLabels() {{
    try {{
      const saved = localStorage.getItem(storageKey);
      if (saved) {{
        const parsed = JSON.parse(saved);
        if (isCompatible(parsed)) return parsed;
        console.warn('Ignoring incompatible saved labels');
      }}
    }} catch (e) {{ console.warn(e); }}
    if (data.initial_labels && isCompatible(data.initial_labels)) {{
      const base = defaultLabels();
      base.block_minutes = data.block_minutes;
      base.blocks = data.blocks.map(b => defaultBlockFromInitial(b.block_id));
      return base;
    }}
    return defaultLabels();
  }}
  function blockState(blockId) {{
    return labels.blocks.find(b => b.block_id === blockId);
  }}
  function saveLocal() {{
    try {{
      localStorage.setItem(storageKey, JSON.stringify(labels));
      document.getElementById('savedLabel').textContent = '保存済み ' + new Date().toLocaleTimeString();
    }} catch (e) {{
      console.warn(e);
    }}
    updateProgress();
  }}
  function updateProgress() {{
    const total = labels.blocks.length;
    const done = labels.blocks.filter(b => b.primary_category_id !== null).length;
    document.getElementById('progress').textContent = `入力済み ${{done}} / ${{total}} ブロック`;
  }}
  function ensureException(block, frameId) {{
    return (block.exception_frames || []).find(e => e.frame_id === frameId);
  }}
  function render() {{
    const root = document.getElementById('root');
    root.textContent = '';
    for (const display of data.blocks) {{
      const block = blockState(display.block_id);
      const section = document.createElement('section');
      section.className = 'block';
      const title = document.createElement('h2');
      title.textContent = `${{display.start.slice(11,16)}}–${{display.end.slice(11,16)}}`;
      section.appendChild(title);

      const thumbs = document.createElement('div');
      thumbs.className = 'thumbs';
      for (const frame of display.frames) {{
        const card = document.createElement('div');
        card.className = 'thumb';
        if (frame.image) {{
          const img = document.createElement('img');
          img.src = frame.image;
          img.loading = 'lazy';
          img.alt = frame.frame_id;
          img.addEventListener('click', () => {{
            document.getElementById('modalImg').src = frame.image;
            document.getElementById('modal').classList.add('open');
          }});
          card.appendChild(img);
        }} else {{
          const placeholder = document.createElement('div');
          placeholder.style.cssText = 'height:135px;display:flex;align-items:center;justify-content:center;color:#64748b';
          placeholder.textContent = '画像なし';
          card.appendChild(placeholder);
        }}
        const meta = document.createElement('div');
        meta.className = 'meta';
        const timeSpan = document.createElement('span');
        timeSpan.textContent = frame.captured_at ? frame.captured_at.slice(11, 16) : frame.frame_id.slice(11, 16);
        meta.appendChild(timeSpan);
        if (frame.low_sharpness) {{
          const badge = document.createElement('span');
          badge.className = 'badge';
          badge.textContent = 'ピント甘い';
          meta.appendChild(badge);
        }}
        card.appendChild(meta);
        thumbs.appendChild(card);
      }}
      section.appendChild(thumbs);

      const grid = document.createElement('div');
      grid.className = 'grid';

      const primaryLabel = document.createElement('label');
      primaryLabel.className = 'field';
      primaryLabel.textContent = '主な活動';
      const primarySelect = document.createElement('select');
      const unsetOpt = document.createElement('option');
      unsetOpt.value = '';
      unsetOpt.textContent = '未入力';
      primarySelect.appendChild(unsetOpt);
      for (const cat of data.categories) {{
        const opt = document.createElement('option');
        opt.value = cat.category_id;
        opt.textContent = `${{cat.name}} (${{cat.category_id}})`;
        primarySelect.appendChild(opt);
      }}
      primarySelect.value = block.primary_category_id || '';
      primarySelect.addEventListener('change', () => {{
        block.primary_category_id = primarySelect.value || null;
        saveLocal();
      }});
      primaryLabel.appendChild(primarySelect);
      grid.appendChild(primaryLabel);

      const certaintyLabel = document.createElement('label');
      certaintyLabel.className = 'field';
      certaintyLabel.textContent = '確信度';
      const certaintySelect = document.createElement('select');
      for (const [value, text] of [['', '未入力'], ['clear', 'はっきり覚えている'], ['uncertain', '曖昧・覚えていない']]) {{
        const opt = document.createElement('option');
        opt.value = value;
        opt.textContent = text;
        certaintySelect.appendChild(opt);
      }}
      certaintySelect.value = block.certainty || '';
      certaintySelect.addEventListener('change', () => {{
        block.certainty = certaintySelect.value || null;
        saveLocal();
      }});
      certaintyLabel.appendChild(certaintySelect);
      grid.appendChild(certaintyLabel);

      const sourceLabel = document.createElement('label');
      sourceLabel.className = 'field';
      sourceLabel.textContent = '区分';
      const sourceSelect = document.createElement('select');
      for (const [value, text] of [['natural', '自然日'], ['targeted', '追加撮影 (targeted)']]) {{
        const opt = document.createElement('option');
        opt.value = value;
        opt.textContent = text;
        sourceSelect.appendChild(opt);
      }}
      sourceSelect.value = block.source || 'natural';
      sourceSelect.addEventListener('change', () => {{
        block.source = sourceSelect.value;
        saveLocal();
      }});
      sourceLabel.appendChild(sourceSelect);
      grid.appendChild(sourceLabel);

      const concurrentLabel = document.createElement('label');
      concurrentLabel.className = 'field';
      concurrentLabel.textContent = '併行していた活動（任意）';
      const concurrentBox = document.createElement('div');
      concurrentBox.className = 'concurrent';
      for (const cat of concurrentCategories) {{
        const itemLabel = document.createElement('label');
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = (block.concurrent_category_ids || []).includes(cat.category_id);
        checkbox.addEventListener('change', () => {{
          const current = new Set(block.concurrent_category_ids || []);
          if (checkbox.checked) current.add(cat.category_id); else current.delete(cat.category_id);
          block.concurrent_category_ids = [...current];
          saveLocal();
        }});
        itemLabel.appendChild(checkbox);
        itemLabel.appendChild(document.createTextNode(' ' + cat.name));
        concurrentBox.appendChild(itemLabel);
      }}
      concurrentLabel.appendChild(concurrentBox);
      grid.appendChild(concurrentLabel);

      const notesLabel = document.createElement('label');
      notesLabel.className = 'field';
      notesLabel.textContent = 'メモ（任意）';
      const notes = document.createElement('textarea');
      notes.value = block.notes || '';
      notes.addEventListener('input', () => {{
        block.notes = notes.value;
        saveLocal();
      }});
      notesLabel.appendChild(notes);
      grid.appendChild(notesLabel);
      section.appendChild(grid);

      const det = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = '例外フレーム（短時間だけ別のことをしたフレーム）';
      det.appendChild(summary);
      for (const frame of display.frames) {{
        const row = document.createElement('div');
        row.className = 'exception-row';
        const existing = ensureException(block, frame.frame_id);
        const checkLabel = document.createElement('label');
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = Boolean(existing);
        checkLabel.appendChild(checkbox);
        checkLabel.appendChild(document.createTextNode(' ' + frame.frame_id.slice(11, 16)));
        const catSelect = document.createElement('select');
        const blankOpt = document.createElement('option');
        blankOpt.value = '';
        blankOpt.textContent = '例外の活動';
        catSelect.appendChild(blankOpt);
        const exceptionCats = data.categories.filter(c => c.category_id !== 'away');
        for (const cat of exceptionCats) {{
          const opt = document.createElement('option');
          opt.value = cat.category_id;
          opt.textContent = `${{cat.name}} (${{cat.category_id}})`;
          catSelect.appendChild(opt);
        }}
        catSelect.value = existing ? existing.category_id : '';
        const noteInput = document.createElement('input');
        noteInput.type = 'text';
        noteInput.placeholder = 'メモ（任意）';
        noteInput.value = existing ? (existing.note || '') : '';
        function syncException() {{
          block.exception_frames = block.exception_frames || [];
          const idx = block.exception_frames.findIndex(e => e.frame_id === frame.frame_id);
          if (!checkbox.checked) {{
            if (idx >= 0) block.exception_frames.splice(idx, 1);
          }} else {{
            const entry = {{ frame_id: frame.frame_id, category_id: catSelect.value || 'unknown', note: noteInput.value }};
            if (idx >= 0) block.exception_frames[idx] = entry; else block.exception_frames.push(entry);
          }}
          saveLocal();
        }}
        checkbox.addEventListener('change', syncException);
        catSelect.addEventListener('change', syncException);
        noteInput.addEventListener('input', syncException);
        row.appendChild(checkLabel);
        row.appendChild(catSelect);
        row.appendChild(noteInput);
        det.appendChild(row);
      }}
      section.appendChild(det);
      root.appendChild(section);
    }}
    updateProgress();
  }}

  document.getElementById('downloadBtn').addEventListener('click', () => {{
    const blob = new Blob([JSON.stringify(labels, null, 2)], {{ type: 'application/json' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `labels-${{data.date}}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }});
  document.getElementById('loadInput').addEventListener('change', async (event) => {{
    const file = event.target.files[0];
    if (!file) return;
    try {{
      const loaded = JSON.parse(await file.text());
      if (!isCompatible(loaded)) throw new Error('日付・ブロック・フレーム構成が一致しません');
      labels = loaded;
      saveLocal();
      render();
      document.getElementById('error').textContent = '';
    }} catch (e) {{
      document.getElementById('error').textContent = String(e);
    }} finally {{
      event.target.value = '';
    }}
  }});
  document.getElementById('clearBtn').addEventListener('click', () => {{
    if (!confirm('この画面の入力内容をローカル保存も含めて初期化しますか？')) return;
    localStorage.removeItem(storageKey);
    labels = defaultLabels();
    saveLocal();
    render();
  }});

  labels = loadLabels();
  render();
  updateProgress();
}})();
</script>
</body>
</html>
"""


__all__ = [
    "LABEL_SCHEMA_VERSION",
    "DEFAULT_BLOCK_MINUTES",
    "SPECIAL_PRIMARY_CATEGORY_IDS",
    "validation_categories",
    "validate_date_string",
    "frames_for_date",
    "block_bounds",
    "build_review_blocks",
    "build_label_template",
    "normalize_and_validate_labels",
    "label_progress",
    "derive_frame_ground_truth",
    "predictions_exist",
    "save_labels",
    "render_label_page_html",
]
