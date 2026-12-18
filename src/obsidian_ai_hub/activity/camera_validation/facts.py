"""Camera fact-labeling and extraction validation (Stage 2-1).

This module evaluates whether the camera can read limited observable facts
(presence, screen devices in the hands, meal cues, image quality) without
asking it for activity categories or intent. It is isolated from production
activity logging and stores everything under the local validation run folder.
"""

from __future__ import annotations

import copy
import html
import json
import logging
import os
import re
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Iterable

from obsidian_ai_hub.activity.camera_validation.capture import (
    now_aware,
    read_frames,
)
from obsidian_ai_hub.activity.camera_validation.labels import (
    frames_for_date,
    validate_date_string,
)
from obsidian_ai_hub.activity.camera_validation.phase0 import split_model_spec
from obsidian_ai_hub.activity.camera_validation.systemone import (
    build_image_asset,
    call_ollama_systemone,
    call_systemone,
    elapsed_seconds,
    encode_image_base64,
    prepare_image_for_systemone,
    validate_answers,
)

logger = logging.getLogger(__name__)

FACT_LABEL_SCHEMA_VERSION = 1
FACT_PROMPT_VERSION_V1 = "facts-v1"
FACT_PROMPT_VERSION = "facts-v2"
SUPPORTED_FACT_PROMPT_VERSIONS = (FACT_PROMPT_VERSION_V1, FACT_PROMPT_VERSION)
OBJECT_USE_VALUES = ("in_use", "placed_only", "not_visible", "unknown")
DEFAULT_FACT_MODELS = ("ollama:d3:4b",)
MAX_REMOTE_FACT_FRAMES = 10
FACT_MAX_ATTEMPTS = 2  # initial try + at most one retry
DEFAULT_FACT_TIMEOUT_SECONDS = 180.0

PRESENCE_VALUES = ("present", "absent", "unknown")
HEAD_DIRECTION_VALUES = ("pc", "hand", "other", "unknown")
HAND_OBJECT_VALUES = (
    "smartphone",
    "tablet",
    "tableware",
    "book_paper",
    "other",
    "unknown",
)
MODEL_HAND_OBJECTS = ("smartphone", "tablet", "tableware", "book_paper")
IMAGE_QUALITY_VALUES = (
    "good",
    "low_sharpness",
    "dark",
    "out_of_frame",
    "unknown",
)
FACT_QUESTIONS_NOTE = (
    "画像だけを見て、写っている事実だけを答えてください。"
    "活動カテゴリ、意図、注意の所在、人物の名前、具体的な行為名"
    "（例: 髭脱毛、漫画を読む）は推測しないでください。"
    "判断できない場合は unknown を選んでください。"
)


def fact_label_complete(entry: dict[str, Any]) -> bool:
    return (
        entry.get("person_present") is not None
        and entry.get("head_direction") is not None
        and entry.get("hand_objects") is not None
        and entry.get("image_quality") is not None
    )


def build_fact_label_template(
    frames: list[dict[str, Any]], date: str
) -> dict[str, Any]:
    validate_date_string(date)
    selected = frames_for_date(frames, date)
    return {
        "schema_version": FACT_LABEL_SCHEMA_VERSION,
        "date": date,
        "frames": [
            {
                "frame_id": frame.get("frame_id"),
                "captured_at": frame.get("captured_at"),
                "camera_image": frame.get("camera_image"),
                "person_present": None,
                "head_direction": None,
                "hand_objects": None,
                "image_quality": None,
                "notes": "",
            }
            for frame in selected
        ],
    }


def _validate_hand_objects(value: Any, frame_id: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"Frame {frame_id}: hand_objects must be a list or null")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in HAND_OBJECT_VALUES:
            raise ValueError(
                f"Frame {frame_id}: invalid hand_objects value {item!r}"
            )
        if item in normalized:
            raise ValueError(f"Frame {frame_id}: duplicate hand_objects value {item!r}")
        normalized.append(item)
    if "unknown" in normalized and len(normalized) > 1:
        raise ValueError(
            f"Frame {frame_id}: hand_objects 'unknown' cannot be combined with others"
        )
    return normalized


def normalize_and_validate_facts(
    document: Any,
    *,
    date: str,
    frames: list[dict[str, Any]],
) -> dict[str, Any]:
    validate_date_string(date)
    if not isinstance(document, dict):
        raise ValueError("Facts document must be a JSON object")
    if document.get("schema_version") != FACT_LABEL_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported schema_version: {document.get('schema_version')!r}"
        )
    if document.get("date") != date:
        raise ValueError(
            f"Facts date {document.get('date')!r} does not match {date!r}"
        )
    entries = document.get("frames")
    if not isinstance(entries, list):
        raise ValueError("frames must be a list")
    template = build_fact_label_template(frames, date)
    expected = template["frames"]
    if not expected:
        raise ValueError(f"No captured frames are available for {date}")
    expected_ids = [item["frame_id"] for item in expected]
    actual_ids = [item.get("frame_id") if isinstance(item, dict) else None for item in entries]
    if actual_ids != expected_ids:
        raise ValueError("frame_ids do not match captured frames for this date")

    normalized: list[dict[str, Any]] = []
    for entry, expected_entry in zip(entries, expected):
        if not isinstance(entry, dict):
            raise ValueError("Each frame entry must be an object")
        frame_id = expected_entry["frame_id"]
        person_present = entry.get("person_present")
        if person_present is not None and person_present not in PRESENCE_VALUES:
            raise ValueError(
                f"Frame {frame_id}: invalid person_present {person_present!r}"
            )
        head_direction = entry.get("head_direction")
        if head_direction is not None and head_direction not in HEAD_DIRECTION_VALUES:
            raise ValueError(
                f"Frame {frame_id}: invalid head_direction {head_direction!r}"
            )
        hand_objects = _validate_hand_objects(entry.get("hand_objects"), frame_id)
        image_quality = entry.get("image_quality")
        if image_quality is not None and image_quality not in IMAGE_QUALITY_VALUES:
            raise ValueError(
                f"Frame {frame_id}: invalid image_quality {image_quality!r}"
            )
        notes = entry.get("notes", "")
        if not isinstance(notes, str):
            raise ValueError(f"Frame {frame_id}: notes must be a string")
        normalized.append(
            {
                "frame_id": frame_id,
                "captured_at": expected_entry.get("captured_at"),
                "person_present": person_present,
                "head_direction": head_direction,
                "hand_objects": hand_objects,
                "image_quality": image_quality,
                "notes": notes,
            }
        )
    return {
        "schema_version": FACT_LABEL_SCHEMA_VERSION,
        "date": date,
        "frames": normalized,
    }


def fact_label_progress(document: dict[str, Any]) -> dict[str, int]:
    entries = document.get("frames") or []
    complete = sum(1 for entry in entries if fact_label_complete(entry))
    return {
        "frames_total": len(entries),
        "frames_complete": complete,
        "frames_incomplete": len(entries) - complete,
    }


def fact_predictions_exist(run_dir: Path) -> bool:
    directory = Path(run_dir) / "fact_predictions"
    if not directory.exists():
        return False
    return any(path.is_file() for path in directory.rglob("*"))


def save_facts(
    run_dir: Path,
    date: str,
    document: Any,
    *,
    frames: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any], dict[str, int]]:
    """Validate and save fact labels, locking them once predictions exist."""
    run_dir = Path(run_dir)
    if frames is None:
        frames = read_frames(run_dir)
    normalized = normalize_and_validate_facts(document, date=date, frames=frames)
    facts_path = run_dir / "facts" / f"{date}.json"
    facts_path.parent.mkdir(parents=True, exist_ok=True)
    if facts_path.exists():
        try:
            existing = json.loads(facts_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if existing == normalized:
            return facts_path, normalized, fact_label_progress(normalized)
        if fact_predictions_exist(run_dir):
            raise FileExistsError(
                "Facts labels are locked because fact predictions already exist for this run"
            )
    # Initial creation is allowed even when local extraction was started before
    # human labeling (the review page never shows predictions). Once a facts
    # file exists, predictions lock further changes.
    temporary_path = facts_path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary_path, facts_path)
    return facts_path, normalized, fact_label_progress(normalized)


def _json_for_script(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def render_fact_label_page_html(
    *,
    run_label: str,
    date: str,
    frames: list[dict[str, Any]],
    initial_labels: dict[str, Any],
    page_dir: Path,
    run_dir: Path,
) -> str:
    """Render a one-frame-at-a-time fact labeling page (no predictions/metrics)."""
    display_frames = []
    for frame in frames_for_date(frames, date):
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
            }
        )
    template = _json_for_script(
        {
            "run_label": run_label,
            "date": date,
            "frames": display_frames,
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
<title>カメラ事実ラベル {safe_date} / {safe_run_label}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #111827; }}
  header {{ position: sticky; top: 0; z-index: 5; background: #ffffffee; backdrop-filter: blur(8px); border-bottom: 1px solid #e5e7eb; padding: 12px 0; margin-bottom: 16px; }}
  h1 {{ font-size: 1.15rem; margin: 0 0 6px; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .progress {{ font-weight: 600; margin-left: auto; }}
  button, select, input, textarea {{ font: inherit; }}
  button {{ padding: 6px 12px; border-radius: 6px; border: 1px solid #cbd5e1; background: white; cursor: pointer; }}
  button.primary {{ background: #2563eb; color: white; border-color: #2563eb; }}
  button:disabled {{ opacity: 0.45; cursor: default; }}
  .card {{ background: white; border: 1px solid #e5e7eb; border-radius: 10px; padding: 14px; max-width: 980px; margin: 0 auto 16px; }}
  .note {{ background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 8px 10px; font-size: 0.85rem; margin-bottom: 10px; }}
  .frame-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }}
  .frame-head .time {{ font-weight: 700; }}
  .image-wrap {{ background: #f1f5f9; border-radius: 8px; text-align: center; margin-bottom: 12px; }}
  .image-wrap img {{ max-width: 100%; max-height: 62vh; cursor: zoom-in; }}
  .fields {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }}
  fieldset {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 8px 10px; margin: 0; }}
  legend {{ font-size: 0.85rem; font-weight: 600; padding: 0 4px; }}
  .options {{ display: flex; flex-direction: column; gap: 4px; font-size: 0.88rem; }}
  .options label {{ display: flex; gap: 6px; align-items: center; }}
  .full {{ grid-column: 1 / -1; }}
  textarea {{ width: 100%; box-sizing: border-box; min-height: 54px; padding: 5px 8px; border: 1px solid #cbd5e1; border-radius: 6px; }}
  .saved {{ color: #047857; font-size: 0.85rem; }}
  .error {{ color: #b91c1c; white-space: pre-wrap; }}
  .modal {{ position: fixed; inset: 0; background: #000c; display: none; align-items: center; justify-content: center; z-index: 20; }}
  .modal img {{ max-width: 96vw; max-height: 94vh; }}
  .modal.open {{ display: flex; }}
  .nav {{ display: flex; gap: 8px; justify-content: space-between; margin-top: 12px; }}
</style>
</head>
<body>
<header>
  <h1>カメラ事実ラベル: {safe_date} <span style="font-weight:400">/ {safe_run_label}</span></h1>
  <div class="toolbar">
    <button id="downloadBtn" class="primary">JSONをダウンロード</button>
    <label>JSONを読み込む <input id="loadInput" type="file" accept="application/json"></label>
    <label><input type="checkbox" id="autoCarry" checked> 次へ進むとき未回答なら前の回答を引き継ぐ</label>
    <span id="savedLabel" class="saved"></span>
    <span id="progress" class="progress"></span>
  </div>
  <div id="error" class="error"></div>
</header>
<main>
  <div class="note">
    画像から読み取れる事実だけを回答してください。記憶や推測で活動内容（例: 漫画、髭脱毛）を書かないでください。
    手元の対象は、手に持っているものだけでなく、机の上など画像内で確認できるものもチェックしてください。
    食器にはマグカップ・水筒など飲み物の容器も含み、書籍・紙にはメモパッドやノートも含みます。
    PC周辺機器（キーボード・マイク・モニター・スピーカー等）や据え置き家電は「その他」に含めないでください。
    人物が不在のときは身体・顔の向きは「判別不能」です。
    何も写っていないと確認できる場合だけ「該当なし」、暗さ・ブレ・画角外などで判別できない場合は「判別不能」を選んでください。
    判断できない項目は「判別不能」を選んでください。自動の品質指標は回答への誘導を避けるため表示していません。
  </div>
  <div id="card" class="card"></div>
</main>
<div id="modal" class="modal" onclick="this.classList.remove('open')"><img id="modalImg" alt=""></div>
<script id="bootstrap" type="application/json">{template}</script>
<script>
(() => {{
  const data = JSON.parse(document.getElementById('bootstrap').textContent);
  const storageKey = `activity-camera-facts:${{data.run_label}}:${{data.date}}`;
  const presenceOptions = [['present', '在席'], ['absent', '不在'], ['unknown', '判別不能']];
  const headOptions = [['pc', 'PC方向'], ['hand', '手元方向'], ['other', 'その他'], ['unknown', '判別不能']];
  const objectOptions = [['smartphone', 'スマホ'], ['tablet', 'タブレット'], ['tableware', '食器'], ['book_paper', '書籍・紙'], ['other', 'その他']];
  const qualityOptions = [['good', '良好'], ['low_sharpness', 'ピント甘い'], ['dark', '暗い'], ['out_of_frame', '画角外'], ['unknown', '判別不能']];
  let currentIndex = 0;
  let labels;

  function clone(v) {{ return JSON.parse(JSON.stringify(v)); }}
  function defaultFrame(display) {{
    const initial = data.initial_labels?.frames?.find(f => f.frame_id === display.frame_id);
    if (initial) return clone(initial);
    return {{
      frame_id: display.frame_id, captured_at: display.captured_at,
      person_present: null, head_direction: null,
      hand_objects: null, image_quality: null, notes: ''
    }};
  }}
  function defaultLabels() {{
    return {{ schema_version: {FACT_LABEL_SCHEMA_VERSION}, date: data.date, frames: data.frames.map(defaultFrame) }};
  }}
  function isCompatible(doc) {{
    if (!doc || doc.date !== data.date || doc.schema_version !== {FACT_LABEL_SCHEMA_VERSION} || !Array.isArray(doc.frames)) return false;
    if (doc.frames.length !== data.frames.length) return false;
    return doc.frames.every((f, i) => f.frame_id === data.frames[i].frame_id);
  }}
  function isUnanswered(frame) {{
    return frame.person_present === null && frame.head_direction === null
      && frame.hand_objects === null && frame.image_quality === null;
  }}
  function copyFrameAnswers(source, target) {{
    target.person_present = source.person_present;
    target.head_direction = source.head_direction;
    target.hand_objects = source.hand_objects === null ? null : clone(source.hand_objects);
    target.image_quality = source.image_quality;
  }}
  function carryFromPrevious(targetIndex, force) {{
    if (targetIndex <= 0) return;
    const target = labels.frames[targetIndex];
    if (!force && !isUnanswered(target)) return;
    copyFrameAnswers(labels.frames[targetIndex - 1], target);
    saveLocal();
  }}
  function loadLabels() {{
    try {{
      const saved = localStorage.getItem(storageKey);
      if (saved) {{
        const parsed = JSON.parse(saved);
        if (isCompatible(parsed)) return parsed;
      }}
    }} catch (e) {{ console.warn(e); }}
    return defaultLabels();
  }}
  function saveLocal() {{
    try {{
      localStorage.setItem(storageKey, JSON.stringify(labels));
      document.getElementById('savedLabel').textContent = '保存済み ' + new Date().toLocaleTimeString();
    }} catch (e) {{ console.warn(e); }}
    updateProgress();
  }}
  function updateProgress() {{
    const total = labels.frames.length;
    const done = labels.frames.filter(f => f.person_present !== null && f.head_direction !== null && f.hand_objects !== null && f.image_quality !== null).length;
    document.getElementById('progress').textContent = `入力済み ${{done}} / ${{total}} フレーム`;
  }}
  function optionsHtml(name, options, value) {{
    const items = `<label><input type="radio" name="${{name}}" value="" ${{value === null ? 'checked' : ''}}> 未回答</label>` +
      options.map(([v, text]) => `<label><input type="radio" name="${{name}}" value="${{v}}" ${{value === v ? 'checked' : ''}}> ${{text}}</label>`).join('');
    return `<div class="options">${{items}}</div>`;
  }}
  function handHtml(value) {{
    const isNone = Array.isArray(value) && value.length === 0;
    const isUnknown = Array.isArray(value) && value.includes('unknown');
    const noneChecked = value === null ? '' : (isNone ? 'checked' : '');
    const items = [
      `<label><input type="checkbox" id="handNone" ${{noneChecked}}> 該当なし（写っていない）</label>`,
      `<label><input type="checkbox" id="handUnknown" ${{isUnknown ? 'checked' : ''}}> 判別不能</label>`
    ].concat(objectOptions.map(([v, text]) =>
      `<label><input type="checkbox" class="handObj" value="${{v}}" ${{Array.isArray(value) && value.includes(v) ? 'checked' : ''}}> ${{text}}</label>`
    )).join('');
    return `<div class="options">${{items}}</div>`;
  }}
  function render() {{
    const card = document.getElementById('card');
    const display = data.frames[currentIndex];
    const frame = labels.frames[currentIndex];
    card.textContent = '';

    const head = document.createElement('div');
    head.className = 'frame-head';
    const time = document.createElement('span');
    time.className = 'time';
    time.textContent = `${{currentIndex + 1}} / ${{data.frames.length}}　${{display.captured_at ? display.captured_at.slice(11, 16) : display.frame_id.slice(11, 16)}}`;
    const id = document.createElement('span');
    id.textContent = display.frame_id;
    head.append(time, id);
    card.appendChild(head);

    const imageWrap = document.createElement('div');
    imageWrap.className = 'image-wrap';
    if (display.image) {{
      const img = document.createElement('img');
      img.src = display.image;
      img.alt = display.frame_id;
      img.addEventListener('click', () => {{
        document.getElementById('modalImg').src = display.image;
        document.getElementById('modal').classList.add('open');
      }});
      imageWrap.appendChild(img);
    }} else {{
      imageWrap.textContent = '画像なし';
    }}
    card.appendChild(imageWrap);

    const fields = document.createElement('div');
    fields.className = 'fields';

    function addFieldset(legend, innerHtml) {{
      const fs = document.createElement('fieldset');
      const lg = document.createElement('legend');
      lg.textContent = legend;
      fs.appendChild(lg);
      fs.insertAdjacentHTML('beforeend', innerHtml);
      fields.appendChild(fs);
      return fs;
    }}

    const presenceFs = addFieldset('人物', optionsHtml('person_present', presenceOptions, frame.person_present));
    presenceFs.querySelectorAll('input').forEach(input => input.addEventListener('change', () => {{
      frame.person_present = input.value || null; saveLocal();
    }}));

    const headFs = addFieldset('身体・顔の向き', optionsHtml('head_direction', headOptions, frame.head_direction));
    headFs.querySelectorAll('input').forEach(input => input.addEventListener('change', () => {{
      frame.head_direction = input.value || null; saveLocal();
    }}));

    const handFs = addFieldset('手元の対象（手元・机の上、複数選択）', handHtml(frame.hand_objects));
    const handNone = handFs.querySelector('#handNone');
    const handUnknown = handFs.querySelector('#handUnknown');
    const objectInputs = Array.from(handFs.querySelectorAll('.handObj'));
    function syncHandUi() {{
      const value = frame.hand_objects;
      const isNone = Array.isArray(value) && value.length === 0;
      const isUnknown = Array.isArray(value) && value.includes('unknown');
      handNone.checked = isNone;
      handUnknown.checked = isUnknown;
      objectInputs.forEach(input => {{
        input.checked = Array.isArray(value) && value.includes(input.value);
        input.disabled = isNone || isUnknown;
      }});
    }}
    handNone.addEventListener('change', () => {{
      frame.hand_objects = handNone.checked ? [] : null;
      syncHandUi(); saveLocal();
    }});
    handUnknown.addEventListener('change', () => {{
      frame.hand_objects = handUnknown.checked ? ['unknown'] : null;
      syncHandUi(); saveLocal();
    }});
    objectInputs.forEach(input => input.addEventListener('change', () => {{
      const selected = objectInputs.filter(item => item.checked).map(item => item.value);
      frame.hand_objects = selected.length ? selected : null;
      syncHandUi(); saveLocal();
    }}));
    syncHandUi();

    const qualityFs = addFieldset('画像品質', optionsHtml('image_quality', qualityOptions, frame.image_quality));
    qualityFs.querySelectorAll('input').forEach(input => input.addEventListener('change', () => {{
      frame.image_quality = input.value || null; saveLocal();
    }}));

    const notesFs = document.createElement('fieldset');
    notesFs.className = 'full';
    const notesLg = document.createElement('legend');
    notesLg.textContent = 'メモ（任意）';
    const notes = document.createElement('textarea');
    notes.value = frame.notes || '';
    notes.addEventListener('input', () => {{ frame.notes = notes.value; saveLocal(); }});
    notesFs.append(notesLg, notes);
    fields.appendChild(notesFs);

    card.appendChild(fields);

    const nav = document.createElement('div');
    nav.className = 'nav';
    const prev = document.createElement('button');
    prev.textContent = '← 前へ';
    prev.disabled = currentIndex === 0;
    prev.addEventListener('click', () => {{ currentIndex -= 1; render(); }});
    const carry = document.createElement('button');
    carry.textContent = '前の回答を引き継ぐ';
    carry.title = 'いま表示しているフレームの回答を前のフレームからコピーします（メモはコピーしません）';
    carry.disabled = currentIndex === 0;
    carry.addEventListener('click', () => {{
      carryFromPrevious(currentIndex, true);
      render();
    }});
    const next = document.createElement('button');
    next.textContent = '次へ →';
    next.className = 'primary';
    next.disabled = currentIndex >= data.frames.length - 1;
    next.addEventListener('click', () => {{
      const nextIndex = currentIndex + 1;
      if (document.getElementById('autoCarry').checked) {{
        carryFromPrevious(nextIndex, false);
      }}
      currentIndex = nextIndex;
      render();
    }});
    nav.append(prev, carry, next);
    card.appendChild(nav);
    updateProgress();
  }}
  function showError(message) {{
    document.getElementById('error').textContent = message || '';
  }}
  document.getElementById('downloadBtn').addEventListener('click', () => {{
    const blob = new Blob([JSON.stringify(labels, null, 2)], {{ type: 'application/json' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `facts-${{data.date}}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }});
  document.getElementById('loadInput').addEventListener('change', event => {{
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {{
      try {{
        const parsed = JSON.parse(reader.result);
        if (!isCompatible(parsed)) {{ showError('この日付・フレーム構成の JSON ではありません'); return; }}
        labels = parsed; showError(''); saveLocal(); render();
      }} catch (e) {{ showError('JSON を読み込めませんでした: ' + e); }}
    }};
    reader.readAsText(file);
  }});
  labels = loadLabels();
  render();
}})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Fact extraction (typed camera questions)
# ---------------------------------------------------------------------------


def _base_fact_questions() -> dict[str, Any]:
    return {
        "person_present": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 画像内に人の姿（顔・上半身・体の一部）が写っているかを選んでください。"
            ),
            "criteria": {
                "present": "人の姿（顔・上半身・体の一部）が画像内にはっきり写っている",
                "absent": "画像内に人の姿が写っていない（空のデスク・部屋など）",
                "unknown": "暗さ・ぶれ・画角などで人の有無を判断できない",
            },
        },
        "head_direction": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 人の顔・視線の向きを選んでください。写っていない・判別できない場合は unknown です。"
            ),
            "criteria": {
                "pc": "顔・視線がPC画面の方向を向いている",
                "hand": "顔・視線が手元・机の方向を向いている",
                "other": "その他の方向を向いている",
                "unknown": "判別できない、または人・顔が写っていない",
            },
        },
        "observed_action": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 画像から見える一般的な動作を1つ選んでください（診断用で、活動カテゴリではありません）。"
            ),
            "criteria": {
                "none": "目立つ手元の操作は見えない",
                "holding_device": "端末（スマホ・タブレット等）を手に持っている",
                "eating": "食事・飲食の動作をしている",
                "operating_computer": "PCの操作（キーボード・マウス等）をしている",
                "other": "その他のはっきり見える動作がある",
                "unknown": "判別できない",
            },
        },
        "image_quality": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE + " 画像の品質・画角を選んでください。"
            ),
            "criteria": {
                "good": "判定に使える画質（明るさ・ピント・画角がおおむね良好）",
                "low_sharpness": "ピントが甘い・ぶれている",
                "dark": "暗くて見えにくい",
                "out_of_frame": "人物・手元が画角外で写っていない",
                "unknown": "画質を判断できない",
            },
        },
        "primary_evidence": {
            "type": "choice",
            "instructions": FACT_QUESTIONS_NOTE + " 判断の主な根拠を選んでください。",
            "criteria": {
                "person_and_hands": "人（顔・体）と手元の両方が写っている",
                "person_only": "人（顔・体）は写っているが手元は明確でない",
                "hands_or_objects_only": "手や物は写っているが人物全体は明確でない",
                "empty_scene": "人のいないデスク・部屋が写っている",
                "unclear": "画像が暗い・ぶれ・画角外などで判別しづらい",
            },
        },
    }


def _build_fact_questions_v1() -> dict[str, Any]:
    questions = _base_fact_questions()
    object_questions = {
        "hand_smartphone": (
            "手元・机の上にスマートフォンが写っているかを選んでください。",
            {
                "yes": "スマートフォンが画像内（手元・机の上）に写っている",
                "no": "スマートフォンは写っていない",
                "unknown": "スマートフォンの有無を判断できない",
            },
        ),
        "hand_tablet": (
            "手元・机の上にタブレットが写っているかを選んでください。",
            {
                "yes": "タブレットが画像内（手元・机の上）に写っている",
                "no": "タブレットは写っていない",
                "unknown": "タブレットの有無を判断できない",
            },
        ),
        "hand_tableware": (
            "手元・机の上に食器や食べ物など食事の明確な手掛かりが写っているかを選んでください。",
            {
                "yes": "食器・食べ物・飲み物など食事の明確な手掛かりが写っている",
                "no": "食事の手掛かりは写っていない",
                "unknown": "食事の手掛かりの有無を判断できない",
            },
        ),
        "hand_book_paper": (
            "手元・机の上に書籍や紙の資料が写っているかを選んでください。",
            {
                "yes": "書籍・紙の資料が画像内（手元・机の上）に写っている",
                "no": "書籍・紙の資料は写っていない",
                "unknown": "書籍・紙の資料の有無を判断できない",
            },
        ),
    }
    for question_id, (instruction, criteria) in object_questions.items():
        questions[question_id] = {
            "type": "choice",
            "instructions": FACT_QUESTIONS_NOTE + " " + instruction,
            "criteria": criteria,
        }
    return questions


def _build_fact_questions_v2() -> dict[str, Any]:
    questions = _base_fact_questions()
    object_definitions = {
        "smartphone": (
            "スマートフォン",
            "人がスマートフォンを手に持って画面を見る・操作している",
            "スマートフォンが画像内（机の上など）に写っているが、手に持って操作していない",
        ),
        "tablet": (
            "タブレット",
            "人がタブレットを手に持って画面を見る・操作している",
            "タブレットが画像内（机の上など）に写っているが、手に持って操作していない",
        ),
        "tableware": (
            "食器・飲み物容器・食べ物",
            "人がマグカップ・食器・食べ物を手に持って飲む・食べるなど、飲食に使っている",
            "マグカップ・水筒・食器・食べ物などが置いてあるだけで、手に取って飲食していない",
        ),
        "book_paper": (
            "書籍・紙の資料",
            "人がメモパッド・ノート・本・紙を手に取って読む・書く・めくるなどしている",
            "メモパッド・ノート・本・紙が置いてあるだけで、手に取って見たり書いたりしていない",
        ),
    }
    for obj, (label, in_use, placed_only) in object_definitions.items():
        questions[f"use_{obj}"] = {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + f" {label}について、画像内で使っているのか、置いてあるだけか、"
                "写っていないかを選んでください。"
            ),
            "criteria": {
                "in_use": in_use,
                "placed_only": placed_only,
                "not_visible": f"{label}が画像内に写っていない",
                "unknown": (
                    f"{label}の使用状態・有無を判断できない"
                    "（暗さ・ぶれ・画角外・体や物に隠れているなど）"
                ),
            },
        }
    return questions


def build_fact_questions(
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    """Return System One typed questions limited to observable camera facts."""
    if prompt_version == FACT_PROMPT_VERSION_V1:
        return _build_fact_questions_v1()
    if prompt_version == FACT_PROMPT_VERSION:
        return _build_fact_questions_v2()
    raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")


def _choice(answers: dict[str, Any], question_id: str) -> str | None:
    answer = answers.get(question_id) if isinstance(answers, dict) else None
    if not isinstance(answer, dict):
        return None
    choice = answer.get("choice")
    return choice if isinstance(choice, str) else None


def normalize_fact_answers(
    answers: dict[str, Any],
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    """Convert typed System One answers to the structured fact record."""
    base = {
        "person_present": _choice(answers, "person_present"),
        "head_direction": _choice(answers, "head_direction"),
        "observed_action": _choice(answers, "observed_action"),
        "image_quality": _choice(answers, "image_quality"),
        "primary_evidence": _choice(answers, "primary_evidence"),
    }
    if prompt_version == FACT_PROMPT_VERSION_V1:
        object_choices = {
            obj: _choice(answers, f"hand_{obj}") for obj in MODEL_HAND_OBJECTS
        }
        return {
            **base,
            "hand_object_choices": object_choices,
            "hand_objects": [
                obj
                for obj in MODEL_HAND_OBJECTS
                if object_choices.get(obj) == "yes"
            ],
        }
    if prompt_version != FACT_PROMPT_VERSION:
        raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")
    object_use = {
        obj: _choice(answers, f"use_{obj}") for obj in MODEL_HAND_OBJECTS
    }
    for obj, state in object_use.items():
        if state is not None and state not in OBJECT_USE_VALUES:
            raise ValueError(f"Invalid object_use state for {obj}: {state!r}")
    return {
        **base,
        "object_use": object_use,
        "in_use_objects": [
            obj for obj in MODEL_HAND_OBJECTS if object_use.get(obj) == "in_use"
        ],
        "placed_only_objects": [
            obj
            for obj in MODEL_HAND_OBJECTS
            if object_use.get(obj) == "placed_only"
        ],
    }


def build_fact_call_inputs(
    entry: dict[str, Any],
    *,
    provider: str,
    prepared_image_path: Path,
) -> dict[str, Any]:
    """Build the provider-specific request inputs for one camera frame."""
    text_context: dict[str, Any] = {
        "captured_at": entry.get("captured_at"),
        "camera_note": "添付された画像は、デスク周りを写したカメラ画像です。",
    }
    if provider == "ollama":
        return {
            "state": text_context,
            "images": [encode_image_base64(prepared_image_path)],
        }
    reference, asset = build_image_asset(prepared_image_path)
    return {
        "state": [text_context, reference],
        "assets": {reference: asset},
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


def fact_prediction_path(run_dir: Path, model: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", model).strip("_") or "model"
    return Path(run_dir) / "fact_predictions" / f"{safe}.jsonl"


def load_fact_prediction_records(run_dir: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    directory = Path(run_dir) / "fact_predictions"
    if not directory.exists():
        return records
    for path in sorted(directory.glob("*.jsonl")):
        records.extend(load_fact_prediction_records_for_path(path))
    return records


def _select_frames(
    run_dir: Path,
    frame_ids: list[str] | None,
    max_frames: int | None,
) -> list[dict[str, Any]]:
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
    if max_frames is not None:
        if max_frames <= 0:
            raise ValueError("max_frames must be positive")
        return usable[:max_frames]
    return usable


def run_fact_extraction(
    run_dir: Path,
    *,
    frame_ids: list[str] | None = None,
    models: Iterable[str] = DEFAULT_FACT_MODELS,
    max_frames: int | None = None,
    allow_remote: bool = False,
    timeout_seconds: float = DEFAULT_FACT_TIMEOUT_SECONDS,
    prompt_version: str = FACT_PROMPT_VERSION,
    opencode_caller: Callable[..., dict[str, Any]] = call_systemone,
    ollama_caller: Callable[..., dict[str, Any]] = call_ollama_systemone,
    prepare_image_fn: Callable[[Path, Path], Path] = prepare_image_for_systemone,
    now_provider: Callable[[], datetime] = now_aware,
) -> list[dict[str, Any]]:
    """Run bounded fact extraction and append prediction attempts to JSONL."""
    model_list = [str(model).strip() for model in models if str(model).strip()]
    if not model_list:
        raise ValueError("At least one model is required")
    parsed_models = [(model, *split_model_spec(model)) for model in model_list]
    if any(provider != "ollama" for _, provider, _ in parsed_models) and not allow_remote:
        raise ValueError(
            "Remote models send camera images externally; pass allow_remote=True explicitly"
        )

    run_dir = Path(run_dir)
    selected_frames = _select_frames(run_dir, frame_ids, max_frames)
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if prompt_version not in SUPPORTED_FACT_PROMPT_VERSIONS:
        raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")
    if not selected_frames:
        raise ValueError("No usable frames (with camera_ok) were found in the run")
    if (
        any(provider != "ollama" for _, provider, _ in parsed_models)
        and len(selected_frames) > MAX_REMOTE_FACT_FRAMES
    ):
        raise ValueError(
            f"Remote comparison is limited to {MAX_REMOTE_FACT_FRAMES} frames per run"
        )

    questions = build_fact_questions(prompt_version)
    results: list[dict[str, Any]] = []

    for model, provider, model_id in parsed_models:
        predictions_path = fact_prediction_path(run_dir, model)
        predictions_path.parent.mkdir(parents=True, exist_ok=True)
        existing_rows = load_fact_prediction_records_for_path(predictions_path)
        success_keys = {
            str(row.get("key"))
            for row in existing_rows
            if row.get("key") and row.get("ok") and row.get("valid")
        }
        attempt_counts = Counter(
            str(row.get("key")) for row in existing_rows if row.get("key")
        )

        for entry in selected_frames:
            frame_id = entry.get("frame_id")
            key = f"{frame_id}:{model}:{prompt_version}"
            if key in success_keys:
                continue
            used = int(attempt_counts.get(key, 0))
            remaining = max(0, FACT_MAX_ATTEMPTS - used)
            if remaining == 0:
                continue

            temp_dir_ctx = tempfile.TemporaryDirectory(prefix="fact_extract_")
            try:
                prepared_path: Path | None = None
                preparation_error: Exception | None = None
                try:
                    camera_relative = entry.get("camera_image")
                    if not camera_relative:
                        raise ValueError("Frame has no camera image")
                    source_path = run_dir / camera_relative
                    if not source_path.exists():
                        raise FileNotFoundError(
                            f"Camera frame not found: {source_path}"
                        )
                    candidate_path = Path(temp_dir_ctx.name) / "prepared.jpg"
                    prepare_image_fn(source_path, candidate_path)
                    prepared_path = candidate_path
                except Exception as exc:
                    preparation_error = exc
                if preparation_error is not None:
                    attempt = used + 1
                    requested_at = now_provider()
                    message = str(preparation_error)
                    record = {
                        "key": key,
                        "attempt": attempt,
                        "prompt_version": prompt_version,
                        "model": model,
                        "provider": provider,
                        "model_id": model_id,
                        "frame_id": frame_id,
                        "requested_at": requested_at.isoformat(timespec="seconds"),
                        "completed_at": now_provider().isoformat(timespec="seconds"),
                        "latency_seconds": 0.0,
                        "ok": False,
                        "valid": False,
                        "validation_errors": [],
                        "answers": None,
                        "facts": None,
                        "raw_response": None,
                        "usage": None,
                        "list_cost_usd": None,
                        "error": (
                            f"{type(preparation_error).__name__}: {message}"
                            if message
                            else type(preparation_error).__name__
                        ),
                    }
                    with predictions_path.open("a", encoding="utf-8") as handle:
                        handle.write(
                            json.dumps(record, ensure_ascii=False) + "\n"
                        )
                    results.append(record)
                    attempt_counts[key] = attempt
                    continue
                assert prepared_path is not None

                for offset in range(remaining):
                    attempt = used + offset + 1
                    requested_at = now_provider()
                    record: dict[str, Any] = {
                        "key": key,
                        "attempt": attempt,
                        "prompt_version": prompt_version,
                        "model": model,
                        "provider": provider,
                        "model_id": model_id,
                        "frame_id": frame_id,
                        "requested_at": requested_at.isoformat(timespec="seconds"),
                        "completed_at": None,
                        "latency_seconds": None,
                        "ok": False,
                        "valid": False,
                        "validation_errors": [],
                        "answers": None,
                        "facts": None,
                        "raw_response": None,
                        "usage": None,
                        "list_cost_usd": None,
                        "error": None,
                    }
                    started = time.monotonic()
                    try:
                        call_inputs = build_fact_call_inputs(
                            entry,
                            provider=provider,
                            prepared_image_path=prepared_path,
                        )
                        if provider == "ollama":
                            data = ollama_caller(
                                model=model_id,
                                state=call_inputs["state"],
                                questions=questions,
                                images=call_inputs.get("images"),
                                timeout_seconds=timeout_seconds,
                            )
                        else:
                            data = opencode_caller(
                                model=model_id,
                                state=call_inputs["state"],
                                questions=questions,
                                assets=call_inputs.get("assets"),
                                timeout_seconds=timeout_seconds,
                            )
                        latency = elapsed_seconds(started)
                        record["latency_seconds"] = latency
                        record["completed_at"] = now_provider().isoformat(
                            timespec="seconds"
                        )
                        record["ok"] = True
                        record["raw_response"] = data
                        answers = data.get("answers")
                        record["answers"] = answers
                        usage = data.get("usage")
                        record["usage"] = usage
                        record["list_cost_usd"] = _extract_cost(usage)
                        record["model_returned"] = data.get("model")
                        validation_errors = validate_answers(answers, questions)
                        record["validation_errors"] = validation_errors
                        record["valid"] = len(validation_errors) == 0
                        if record["valid"]:
                            record["facts"] = normalize_fact_answers(
                                answers, prompt_version
                            )
                    except Exception as exc:
                        record["latency_seconds"] = elapsed_seconds(started)
                        record["completed_at"] = now_provider().isoformat(
                            timespec="seconds"
                        )
                        message = str(exc)
                        record["error"] = (
                            f"{type(exc).__name__}: {message}"
                            if message
                            else type(exc).__name__
                        )
                    with predictions_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    results.append(record)
                    attempt_counts[key] = attempt
                    if record["ok"] and record["valid"]:
                        success_keys.add(key)
                        break
            finally:
                temp_dir_ctx.cleanup()
    return results


def load_fact_prediction_records_for_path(path: Path) -> list[dict[str, Any]]:
    if not Path(path).exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        logger.warning("Skipping unreadable prediction file %s: %s", path, exc)
        return records
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            logger.warning(
                "Skipping malformed prediction line in %s: %s", path, exc
            )
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def select_initial_success_predictions(
    records: Iterable[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Keep the earliest successful attempt per key without overwriting it."""
    selected: dict[str, dict[str, Any]] = {}
    for record in sorted(
        records, key=lambda item: (int(item.get("attempt") or 0), str(item.get("requested_at") or ""))
    ):
        key = record.get("key")
        if not key or not (record.get("ok") and record.get("valid")):
            continue
        if key not in selected:
            selected[key] = record
    return selected


def load_fact_labels(
    run_dir: Path,
    *,
    frames: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load all normalized fact labels in a run keyed by frame_id."""
    run_dir = Path(run_dir)
    if frames is None:
        frames = read_frames(run_dir)
    labels: dict[str, dict[str, Any]] = {}
    facts_dir = run_dir / "facts"
    if not facts_dir.exists():
        return labels
    for path in sorted(facts_dir.glob("*.json")):
        date = path.stem
        try:
            validate_date_string(date)
        except ValueError:
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            normalized = normalize_and_validate_facts(
                document, date=date, frames=frames
            )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Skipping unusable facts file %s: %s", path, exc)
            continue
        for entry in normalized["frames"]:
            labels[entry["frame_id"]] = entry
    return labels


# ---------------------------------------------------------------------------
# Evaluation and report
# ---------------------------------------------------------------------------


def _rate(numerator: int | float, denominator: int | float) -> float | None:
    return numerator / denominator if denominator else None


def _classification_metrics(
    pairs: list[tuple[str, str]],
) -> dict[str, Any]:
    if not pairs:
        return {
            "total": 0,
            "human_value_counts": {},
            "model_value_counts": {},
            "exact_match": 0,
            "accuracy_all": None,
            "human_known": 0,
            "human_unknown": 0,
            "accuracy_human_known": None,
            "human_known_model_unknown": 0,
            "human_unknown_model_definite": 0,
            "both_definite": 0,
            "definite_mismatch": 0,
            "definite_mismatch_rate": None,
        }
    human_counts = Counter(human for human, _ in pairs)
    model_counts = Counter(model for _, model in pairs)
    exact = sum(1 for human, model in pairs if human == model)
    human_known = [(human, model) for human, model in pairs if human != "unknown"]
    human_unknown = [(human, model) for human, model in pairs if human == "unknown"]
    correct_known = sum(1 for human, model in human_known if human == model)
    human_known_model_unknown = sum(
        1 for _, model in human_known if model == "unknown"
    )
    human_unknown_model_definite = sum(
        1 for _, model in human_unknown if model != "unknown"
    )
    both_definite = [
        (human, model)
        for human, model in pairs
        if human != "unknown" and model != "unknown"
    ]
    definite_mismatch = sum(1 for human, model in both_definite if human != model)
    return {
        "total": len(pairs),
        "human_value_counts": dict(human_counts),
        "model_value_counts": dict(model_counts),
        "exact_match": exact,
        "accuracy_all": exact / len(pairs),
        "human_known": len(human_known),
        "human_unknown": len(human_unknown),
        "accuracy_human_known": _rate(correct_known, len(human_known)),
        "human_known_model_unknown": human_known_model_unknown,
        "human_unknown_model_definite": human_unknown_model_definite,
        "both_definite": len(both_definite),
        "definite_mismatch": definite_mismatch,
        "definite_mismatch_rate": _rate(definite_mismatch, len(both_definite)),
    }


def _binary_object_metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    base = _classification_metrics(pairs)
    human_yes = sum(1 for human, _ in pairs if human == "yes")
    human_no = sum(1 for human, _ in pairs if human == "no")
    model_yes = sum(1 for _, model in pairs if model == "yes")
    false_positive = sum(
        1 for human, model in pairs if human == "no" and model == "yes"
    )
    false_negative = sum(
        1 for human, model in pairs if human == "yes" and model == "no"
    )
    true_positive = sum(
        1 for human, model in pairs if human == "yes" and model == "yes"
    )
    true_negative = sum(
        1 for human, model in pairs if human == "no" and model == "no"
    )
    return {
        **base,
        "human_yes": human_yes,
        "human_no": human_no,
        "model_yes": model_yes,
        "true_positive": true_positive,
        "true_negative": true_negative,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "false_positive_rate": _rate(false_positive, human_no),
        "false_negative_rate": _rate(false_negative, human_yes),
    }


def _human_object_value(label: dict[str, Any], obj: str) -> str | None:
    hand_objects = label.get("hand_objects")
    if hand_objects is None:
        return None
    if "unknown" in hand_objects:
        return "unknown"
    return "yes" if obj in hand_objects else "no"


def _attribute_metrics(
    *,
    model_facts: dict[str, dict[str, Any]],
    labels: dict[str, dict[str, Any]],
    frame_ids: Iterable[str],
) -> dict[str, Any]:
    eval_ids = [
        frame_id
        for frame_id in frame_ids
        if frame_id in labels and frame_id in model_facts
    ]
    person_pairs: list[tuple[str, str]] = []
    head_pairs: list[tuple[str, str]] = []
    quality_pairs: list[tuple[str, str]] = []
    object_pairs: dict[str, list[tuple[str, str]]] = {
        obj: [] for obj in MODEL_HAND_OBJECTS
    }
    observed_actions: Counter[str] = Counter()
    primary_evidence: Counter[str] = Counter()
    for frame_id in eval_ids:
        label = labels[frame_id]
        facts = model_facts[frame_id]
        person = label.get("person_present")
        model_person = facts.get("person_present")
        if person is not None and model_person is not None:
            person_pairs.append((person, model_person))
        head = label.get("head_direction")
        model_head = facts.get("head_direction")
        if head is not None and model_head is not None:
            head_pairs.append((head, model_head))
        quality = label.get("image_quality")
        model_quality = facts.get("image_quality")
        if quality is not None and model_quality is not None:
            quality_pairs.append((quality, model_quality))
        object_choices = facts.get("hand_object_choices")
        if not isinstance(object_choices, dict):
            object_use = facts.get("object_use")
            object_choices = {}
            if isinstance(object_use, dict):
                for obj in MODEL_HAND_OBJECTS:
                    state = object_use.get(obj)
                    if state in ("in_use", "placed_only"):
                        object_choices[obj] = "yes"
                    elif state == "not_visible":
                        object_choices[obj] = "no"
                    else:
                        object_choices[obj] = "unknown"
        for obj in MODEL_HAND_OBJECTS:
            human = _human_object_value(label, obj)
            model = object_choices.get(obj)
            if human is not None and model is not None:
                object_pairs[obj].append((human, model))
        if facts.get("observed_action") is not None:
            observed_actions[str(facts["observed_action"])] += 1
        if facts.get("primary_evidence") is not None:
            primary_evidence[str(facts["primary_evidence"])] += 1
    return {
        "evaluated_frames": len(eval_ids),
        "person_present": _classification_metrics(person_pairs),
        "hand_objects": {
            obj: _binary_object_metrics(pairs)
            for obj, pairs in object_pairs.items()
        },
        "head_direction": _classification_metrics(head_pairs),
        "image_quality": _classification_metrics(quality_pairs),
        "diagnostics": {
            "observed_action": dict(observed_actions),
            "primary_evidence": dict(primary_evidence),
        },
    }


def summarize_fact_predictions(
    run_dir: Path,
    *,
    frames: list[dict[str, Any]] | None = None,
    labels: dict[str, dict[str, Any]] | None = None,
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    if prompt_version not in SUPPORTED_FACT_PROMPT_VERSIONS:
        raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")
    run_dir = Path(run_dir)
    if frames is None:
        frames = read_frames(run_dir)
    frames_by_id = {
        str(frame.get("frame_id")): frame
        for frame in frames
        if frame.get("frame_id")
    }
    if labels is None:
        labels = load_fact_labels(run_dir, frames=frames)
    records = [
        record
        for record in load_fact_prediction_records(run_dir)
        if record.get("prompt_version") == prompt_version
    ]
    models = sorted({str(record.get("model")) for record in records if record.get("model")})
    summary: dict[str, Any] = {
        "run_dir": str(run_dir),
        "prompt_version": prompt_version,
        "frames_total": len(frames_by_id),
        "labeled_frames": len(labels),
        "labeled_frames_complete": sum(
            1 for entry in labels.values() if fact_label_complete(entry)
        ),
        "prediction_records": len(records),
        "models": {},
    }
    for model in models:
        model_records = [
            record for record in records if record.get("model") == model
        ]
        selected = select_initial_success_predictions(model_records)
        model_facts_by_frame: dict[str, dict[str, Any]] = {}
        for record in selected.values():
            frame_id = record.get("frame_id")
            facts = record.get("facts")
            if isinstance(frame_id, str) and isinstance(facts, dict):
                model_facts_by_frame[frame_id] = facts
        latencies = [
            float(record["latency_seconds"])
            for record in model_records
            if isinstance(record.get("latency_seconds"), (int, float))
        ]
        costs = [
            float(record["list_cost_usd"])
            for record in model_records
            if isinstance(record.get("list_cost_usd"), (int, float))
        ]
        evaluated_ids = sorted(
            frame_id
            for frame_id in model_facts_by_frame
            if frame_id in labels
        )
        metrics = _attribute_metrics(
            model_facts=model_facts_by_frame,
            labels=labels,
            frame_ids=evaluated_ids,
        )
        quality_strata: dict[str, Any] = {}
        for flag in ("low_sharpness", "dim", "low_contrast"):
            quality_strata[flag] = {}
            for flag_value in (True, False):
                subset_ids = [
                    frame_id
                    for frame_id in evaluated_ids
                    if bool(frames_by_id.get(frame_id, {}).get(flag)) == flag_value
                ]
                quality_strata[flag]["true" if flag_value else "false"] = {
                    "frame_count": len(subset_ids),
                    "metrics": _attribute_metrics(
                        model_facts=model_facts_by_frame,
                        labels=labels,
                        frame_ids=subset_ids,
                    ),
                }
        summary["models"][model] = {
            "attempts": len(model_records),
            "failed_attempts": sum(
                1 for record in model_records if not record.get("ok")
            ),
            "invalid_attempts": sum(
                1
                for record in model_records
                if record.get("ok") and not record.get("valid")
            ),
            "successful_frames": len(
                {
                    record.get("frame_id")
                    for record in selected.values()
                    if record.get("frame_id")
                }
            ),
            "evaluated_frames": len(evaluated_ids),
            "latency_seconds_mean": round(mean(latencies), 3) if latencies else None,
            "list_cost_usd_total": round(sum(costs), 8) if costs else None,
            "attributes": metrics,
            "quality_strata": quality_strata,
        }
    return summary


def _format_rate(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.0f}%"


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_facts_report(
    run_dir: Path,
    *,
    output_path: Path | None = None,
    prompt_version: str = FACT_PROMPT_VERSION,
) -> Path:
    """Render facts_report.md from labels and predictions in a run folder."""
    run_dir = Path(run_dir)
    summary = summarize_fact_predictions(run_dir, prompt_version=prompt_version)
    report_path = output_path or (run_dir / "facts_report.md")
    lines: list[str] = [
        "# カメラ事実認識レポート",
        "",
        f"- run: `{run_dir.name}`",
        f"- 生成時刻: {now_aware().isoformat(timespec='seconds')}",
        f"- プロンプト版: `{summary['prompt_version']}`",
        f"- フレーム数: {summary['frames_total']}",
        f"- 事実ラベル: {summary['labeled_frames']} フレーム"
        f"（全項目入力済み {summary['labeled_frames_complete']}）",
        f"- 予測レコード: {summary['prediction_records']}",
        "",
        "画像から読み取れる事実だけを評価します。活動カテゴリの正解率ではありません。",
        "",
    ]
    if not summary["models"]:
        lines.extend(["予測結果がありません。", ""])
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    lines.extend(
        [
            "## モデル別の実行状況",
            "",
            "| モデル | 試行 | 失敗 | 形式不正 | 成功フレーム | 評価対象 | 平均応答 | 費用合計 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for model, model_summary in summary["models"].items():
        latency = model_summary.get("latency_seconds_mean")
        cost = model_summary.get("list_cost_usd_total")
        lines.append(
            "| {model} | {attempts} | {failed} | {invalid} | {success} | {evaluated} | {latency} | {cost} |".format(
                model=_md_cell(model),
                attempts=model_summary["attempts"],
                failed=model_summary["failed_attempts"],
                invalid=model_summary["invalid_attempts"],
                success=model_summary["successful_frames"],
                evaluated=model_summary["evaluated_frames"],
                latency=f"{latency:.2f}s" if isinstance(latency, (int, float)) else "-",
                cost=f"${cost:.6f}" if isinstance(cost, (int, float)) else "-",
            )
        )
    lines.append("")
    if summary["labeled_frames"] == 0:
        lines.extend(
            [
                "事実ラベル（`facts/<date>.json`）がまだありません。"
                "ラベルを取り込むと一致率・不明の扱い・画像品質別の集計が出力されます。",
                "",
            ]
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    for model, model_summary in summary["models"].items():
        lines.extend([f"## {model}", ""])
        metrics = model_summary["attributes"]
        if metrics["evaluated_frames"] == 0:
            lines.extend(["評価できるラベル付きフレームがありません。", ""])
            continue
        lines.append(f"- 評価フレーム: {metrics['evaluated_frames']}")
        lines.append("")
        lines.append(
            "| 属性 | 評価数 | 人間が確実 | 人間確実で一致 | 人間確実でモデル不明 | 人間不明でモデル断定 | 両者断定で不一致 | 断定不一致率 |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for key in ("person_present", "head_direction", "image_quality"):
            item = metrics[key]
            lines.append(
                "| {key} | {total} | {known} | {acc} | {hkm} | {hud} | {dm} | {dmr} |".format(
                    key=key,
                    total=item["total"],
                    known=item["human_known"],
                    acc=_format_rate(item["accuracy_human_known"]),
                    hkm=item["human_known_model_unknown"],
                    hud=item["human_unknown_model_definite"],
                    dm=item["definite_mismatch"],
                    dmr=_format_rate(item["definite_mismatch_rate"]),
                )
            )
        lines.append("")
        lines.append(
            "| 手元の対象 | 評価数 | 人間yes | 人間no | 人間unknown | 誤検出 | 見落とし | 人間確実一致率 | 誤検出率 | 見落とし率 |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for obj, item in metrics["hand_objects"].items():
            lines.append(
                "| {obj} | {total} | {hy} | {hn} | {hu} | {fp} | {fn} | {acc} | {fpr} | {fnr} |".format(
                    obj=obj,
                    total=item["total"],
                    hy=item["human_yes"],
                    hn=item["human_no"],
                    hu=item["human_unknown"],
                    fp=item["false_positive"],
                    fn=item["false_negative"],
                    acc=_format_rate(item["accuracy_human_known"]),
                    fpr=_format_rate(item["false_positive_rate"]),
                    fnr=_format_rate(item["false_negative_rate"]),
                )
            )
        lines.append("")
        small: list[str] = []
        for obj, item in metrics["hand_objects"].items():
            if item["total"] == 0 or item["human_yes"] < 3 or item["human_no"] < 3:
                small.append(
                    f"{obj}(yes={item['human_yes']}, no={item['human_no']})"
                )
        if small:
            lines.append(
                "- 件数が少ない属性（結論付けない）: " + ", ".join(small)
            )
            lines.append("")

        diagnostics = metrics.get("diagnostics") or {}
        lines.append(
            "- 診断用のモデル分布: observed_action="
            f"{diagnostics.get('observed_action') or {}}"
        )
        lines.append(
            "- 診断用のモデル分布: primary_evidence="
            f"{diagnostics.get('primary_evidence') or {}}"
        )
        lines.append("")

        lines.append("### 画像品質による層別")
        lines.append("")
        lines.append(
            "| 品質指標 | 値 | フレーム | 人物一致率（人間確実） | 人物の断定不一致率 | 端末・食器の誤検出合計 | 端末・食器の見落とし合計 |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        for flag, buckets in model_summary["quality_strata"].items():
            for bucket_name, bucket in buckets.items():
                sub = bucket["metrics"]
                person = sub["person_present"]
                fp_total = sum(
                    item["false_positive"]
                    for item in sub["hand_objects"].values()
                )
                fn_total = sum(
                    item["false_negative"]
                    for item in sub["hand_objects"].values()
                )
                lines.append(
                    "| {flag} | {bucket} | {frames} | {acc} | {dmr} | {fp} | {fn} |".format(
                        flag=flag,
                        bucket=bucket_name,
                        frames=bucket["frame_count"],
                        acc=_format_rate(person["accuracy_human_known"]),
                        dmr=_format_rate(person["definite_mismatch_rate"]),
                        fp=fp_total,
                        fn=fn_total,
                    )
                )
        lines.append("")
    lines.extend(
        [
            "## 注意",
            "",
            "- 自然日フレームでは正例・負例が偏ります。件数が少ない属性について性能を結論付けません。",
            "- リモートモデルによる比較は、送信件数と送信対象を記録し、本人の同意範囲で少数フレームに限定します。",
            "- ローカル `ollama:*` は loopback の Ollama にのみ送信します。",
            "",
        ]
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


# ---------------------------------------------------------------------------
# Stage 2-2 targeted-scene evaluation (pre-declared expected facts)
# ---------------------------------------------------------------------------


def _object_use_metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    if not pairs:
        return {
            "total": 0,
            "expected_counts": {},
            "model_counts": {},
            "exact_match": 0,
            "accuracy": None,
            "expected_in_use": 0,
            "model_in_use": 0,
            "in_use_detected": 0,
            "in_use_missed": 0,
            "placed_only_expected": 0,
            "placed_only_detected": 0,
            "placed_only_as_in_use": 0,
            "in_use_as_placed_only": 0,
            "model_unknown": 0,
        }
    expected_counts = Counter(expected for expected, _ in pairs)
    model_counts = Counter(model for _, model in pairs)
    exact = sum(1 for expected, model in pairs if expected == model)
    expected_in_use = expected_counts.get("in_use", 0)
    placed_only_expected = expected_counts.get("placed_only", 0)
    return {
        "total": len(pairs),
        "expected_counts": dict(expected_counts),
        "model_counts": dict(model_counts),
        "exact_match": exact,
        "accuracy": exact / len(pairs),
        "expected_in_use": expected_in_use,
        "model_in_use": model_counts.get("in_use", 0),
        "in_use_detected": sum(
            1 for expected, model in pairs
            if expected == "in_use" and model == "in_use"
        ),
        "in_use_missed": sum(
            1 for expected, model in pairs
            if expected == "in_use" and model != "in_use"
        ),
        "placed_only_expected": placed_only_expected,
        "placed_only_detected": sum(
            1 for expected, model in pairs
            if expected == "placed_only" and model == "placed_only"
        ),
        "placed_only_as_in_use": sum(
            1 for expected, model in pairs
            if expected == "placed_only" and model == "in_use"
        ),
        "in_use_as_placed_only": sum(
            1 for expected, model in pairs
            if expected == "in_use" and model == "placed_only"
        ),
        "model_unknown": model_counts.get("unknown", 0),
    }


def summarize_targeted_predictions(
    run_dir: Path,
    *,
    frames: list[dict[str, Any]] | None = None,
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    """Evaluate v2 object-use / presence predictions against predeclared facts."""
    if prompt_version != FACT_PROMPT_VERSION:
        raise ValueError(
            "Targeted-scene evaluation requires the v2 object_use prompt"
        )
    run_dir = Path(run_dir)
    if frames is None:
        frames = read_frames(run_dir)
    ground_truth: dict[str, dict[str, Any]] = {}
    frame_order: list[str] = []
    scenario_by_frame: dict[str, str | None] = {}
    for frame in frames:
        frame_id = frame.get("frame_id")
        expected = frame.get("expected_facts")
        if (
            isinstance(frame_id, str)
            and frame.get("source") == "targeted"
            and isinstance(expected, dict)
        ):
            ground_truth[frame_id] = expected
            frame_order.append(frame_id)
            scenario_by_frame[frame_id] = frame.get("scenario_id")
    records = [
        record
        for record in load_fact_prediction_records(run_dir)
        if record.get("prompt_version") == prompt_version
    ]
    models = sorted(
        {str(record.get("model")) for record in records if record.get("model")}
    )
    summary: dict[str, Any] = {
        "run_dir": str(run_dir),
        "prompt_version": prompt_version,
        "frames_total": len(ground_truth),
        "prediction_records": len(records),
        "models": {},
    }
    for model in models:
        model_records = [
            record for record in records if record.get("model") == model
        ]
        selected = select_initial_success_predictions(model_records)
        model_facts_by_frame: dict[str, dict[str, Any]] = {}
        for record in selected.values():
            frame_id = record.get("frame_id")
            facts = record.get("facts")
            if isinstance(frame_id, str) and isinstance(facts, dict):
                model_facts_by_frame[frame_id] = facts
        evaluated_ids = [
            frame_id
            for frame_id in frame_order
            if frame_id in ground_truth and frame_id in model_facts_by_frame
        ]
        person_pairs: list[tuple[str, str]] = []
        head_pairs: list[tuple[str, str]] = []
        object_pairs: dict[str, list[tuple[str, str]]] = {
            obj: [] for obj in MODEL_HAND_OBJECTS
        }
        observed_actions: Counter[str] = Counter()
        primary_evidence: Counter[str] = Counter()
        per_frame: list[dict[str, Any]] = []
        for frame_id in evaluated_ids:
            expected = ground_truth[frame_id]
            facts = model_facts_by_frame[frame_id]
            if (
                isinstance(expected.get("person_present"), str)
                and isinstance(facts.get("person_present"), str)
            ):
                person_pairs.append(
                    (expected["person_present"], facts["person_present"])
                )
            if (
                isinstance(expected.get("head_direction"), str)
                and isinstance(facts.get("head_direction"), str)
            ):
                head_pairs.append(
                    (expected["head_direction"], facts["head_direction"])
                )
            expected_objects = expected.get("object_use") or {}
            predicted_objects = facts.get("object_use") or {}
            for obj in MODEL_HAND_OBJECTS:
                expected_state = expected_objects.get(obj)
                predicted_state = predicted_objects.get(obj)
                if isinstance(expected_state, str) and isinstance(
                    predicted_state, str
                ):
                    object_pairs[obj].append((expected_state, predicted_state))
            if facts.get("observed_action") is not None:
                observed_actions[str(facts["observed_action"])] += 1
            if facts.get("primary_evidence") is not None:
                primary_evidence[str(facts["primary_evidence"])] += 1
            per_frame.append(
                {
                    "frame_id": frame_id,
                    "scenario_id": scenario_by_frame.get(frame_id),
                    "expected_person": expected.get("person_present"),
                    "predicted_person": facts.get("person_present"),
                    "expected_head": expected.get("head_direction"),
                    "predicted_head": facts.get("head_direction"),
                    "expected_object_use": copy.deepcopy(expected_objects),
                    "predicted_object_use": copy.deepcopy(predicted_objects),
                }
            )
        latencies = [
            float(record["latency_seconds"])
            for record in model_records
            if isinstance(record.get("latency_seconds"), (int, float))
        ]
        costs = [
            float(record["list_cost_usd"])
            for record in model_records
            if isinstance(record.get("list_cost_usd"), (int, float))
        ]
        summary["models"][model] = {
            "attempts": len(model_records),
            "failed_attempts": sum(
                1 for record in model_records if not record.get("ok")
            ),
            "invalid_attempts": sum(
                1
                for record in model_records
                if record.get("ok") and not record.get("valid")
            ),
            "successful_frames": len(
                {
                    record.get("frame_id")
                    for record in selected.values()
                    if record.get("frame_id")
                }
            ),
            "evaluated_frames": len(evaluated_ids),
            "latency_seconds_mean": round(mean(latencies), 3) if latencies else None,
            "list_cost_usd_total": round(sum(costs), 8) if costs else None,
            "person_present": _classification_metrics(person_pairs),
            "head_direction": _classification_metrics(head_pairs),
            "object_use": {
                obj: _object_use_metrics(pairs)
                for obj, pairs in object_pairs.items()
            },
            "diagnostics": {
                "observed_action": dict(observed_actions),
                "primary_evidence": dict(primary_evidence),
            },
            "per_frame": per_frame,
        }
    return summary


def render_targeted_facts_report(
    run_dir: Path,
    *,
    output_path: Path | None = None,
    prompt_version: str = FACT_PROMPT_VERSION,
) -> Path:
    """Render targeted_facts_report.md for Stage 2-2 predeclared scenes."""
    run_dir = Path(run_dir)
    summary = summarize_targeted_predictions(
        run_dir, prompt_version=prompt_version
    )
    report_path = output_path or (run_dir / "targeted_facts_report.md")
    lines: list[str] = [
        "# 追加シーン（段階2-2）カメラ事実レポート",
        "",
        f"- run: `{run_dir.name}`",
        f"- 生成時刻: {now_aware().isoformat(timespec='seconds')}",
        f"- プロンプト版: `{summary['prompt_version']}`",
        f"- 対象フレーム: {summary['frames_total']}",
        f"- 予測レコード: {summary['prediction_records']}",
        "",
        "撮影前に固定した期待事実との比較です。使用中（in_use）と置いてあるだけ（placed_only）を"
        "分けて集計します。",
        "",
    ]
    if not summary["models"]:
        lines.extend(["予測結果がありません。", ""])
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    lines.extend(
        [
            "## モデル別の実行状況",
            "",
            "| モデル | 試行 | 失敗 | 形式不正 | 成功フレーム | 評価対象 | 平均応答 | 費用合計 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for model, model_summary in summary["models"].items():
        latency = model_summary.get("latency_seconds_mean")
        cost = model_summary.get("list_cost_usd_total")
        lines.append(
            "| {model} | {attempts} | {failed} | {invalid} | {success} | {evaluated} | {latency} | {cost} |".format(
                model=_md_cell(model),
                attempts=model_summary["attempts"],
                failed=model_summary["failed_attempts"],
                invalid=model_summary["invalid_attempts"],
                success=model_summary["successful_frames"],
                evaluated=model_summary["evaluated_frames"],
                latency=(
                    f"{latency:.2f}s"
                    if isinstance(latency, (int, float))
                    else "-"
                ),
                cost=(
                    f"${cost:.6f}"
                    if isinstance(cost, (int, float))
                    else "-"
                ),
            )
        )
    lines.append("")

    for model, model_summary in summary["models"].items():
        lines.extend([f"## {model}", ""])
        lines.append(f"- 評価フレーム: {model_summary['evaluated_frames']}")
        lines.append("")
        person = model_summary["person_present"]
        head = model_summary["head_direction"]
        lines.append(
            "| 属性 | 評価数 | 期待が確実 | 一致 | 断定不一致率 |"
        )
        lines.append("|---|---:|---:|---:|---:|")
        for key, item in (
            ("person_present", person),
            ("head_direction（診断用）", head),
        ):
            lines.append(
                "| {key} | {total} | {known} | {acc} | {dmr} |".format(
                    key=key,
                    total=item["total"],
                    known=item["human_known"],
                    acc=_format_rate(item["accuracy_human_known"]),
                    dmr=_format_rate(item["definite_mismatch_rate"]),
                )
            )
        lines.append("")
        lines.extend(
            [
                "| 対象 | 評価数 | 正解一致 | in_use正解 | 検出 | 見逃し | placed_only正解 | 誤検出(in_use) | in_use→placed_only | モデルunknown |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for obj, item in model_summary["object_use"].items():
            lines.append(
                "| {obj} | {total} | {acc} | {ei} | {det} | {miss} | {po} | {fp} | {to_po} | {unk} |".format(
                    obj=obj,
                    total=item["total"],
                    acc=_format_rate(item["accuracy"]),
                    ei=item["expected_in_use"],
                    det=item["in_use_detected"],
                    miss=item["in_use_missed"],
                    po=item["placed_only_detected"],
                    fp=item["placed_only_as_in_use"],
                    to_po=item["in_use_as_placed_only"],
                    unk=item["model_unknown"],
                )
            )
        lines.append("")
        lines.append("### フレーム別")
        lines.append("")
        object_headers = {
            "smartphone": "スマホ",
            "tablet": "タブレット",
            "tableware": "食器",
            "book_paper": "書籍/紙",
        }
        lines.append(
            "| frame | scenario | 人物 期待→予測 | 向き 期待→予測 | "
            + " | ".join(
                f"{object_headers.get(obj, obj)} 期待→予測"
                for obj in MODEL_HAND_OBJECTS
            )
            + " |"
        )
        lines.append("|---|---|---|---|" + "---|" * len(MODEL_HAND_OBJECTS))
        for row in model_summary["per_frame"]:
            expected_objects = row.get("expected_object_use") or {}
            predicted_objects = row.get("predicted_object_use") or {}
            object_cells = [
                _md_cell(
                    f"{expected_objects.get(obj)}→{predicted_objects.get(obj)}"
                )
                for obj in MODEL_HAND_OBJECTS
            ]
            lines.append(
                "| {frame} | {scenario} | {person} | {head} | {objects} |".format(
                    frame=row["frame_id"],
                    scenario=_md_cell(row.get("scenario_id") or "-"),
                    person=f"{row.get('expected_person')}→{row.get('predicted_person')}",
                    head=f"{row.get('expected_head')}→{row.get('predicted_head')}",
                    objects=" | ".join(object_cells),
                )
            )
        lines.append("")
        diagnostics = model_summary.get("diagnostics") or {}
        lines.append(
            "- 診断用のモデル分布: observed_action="
            f"{diagnostics.get('observed_action') or {}}"
        )
        lines.append(
            "- 診断用のモデル分布: primary_evidence="
            f"{diagnostics.get('primary_evidence') or {}}"
        )
        lines.append("")
    lines.extend(
        [
            "## 注意",
            "",
            "- 期待事実は撮影前にシナリオ定義へ固定したもので、撮影後ラベルではない。",
            "- 自然日フレームとは別集計。自然日と混ぜる場合は run を分けて扱う。",
            "- ローカル `ollama:*` は loopback の Ollama にのみ送信する。",
            "",
        ]
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
