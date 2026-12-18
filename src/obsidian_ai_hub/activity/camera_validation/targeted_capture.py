"""Guided local capture UI for Stage 2-2 targeted scenes.

The human follows the displayed instruction, creates that state at the desk,
and clicks the capture button. Ground-truth facts are fixed in the scenario
definition before capture, so no retroactive frame labeling is needed.
Data stays in the local validation run folder (git-ignored).
"""

from __future__ import annotations

import copy
import html
import json
import logging
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote, urlparse

from obsidian_ai_hub.activity.camera_validation.camera import CameraDevice
from obsidian_ai_hub.activity.camera_validation.capture import (
    capture_once,
    now_aware,
    read_frames,
    unique_frame_id,
)

logger = logging.getLogger(__name__)

DEFAULT_FRAMES_PER_SCENE = 2
DEFAULT_WARMUP_FRAMES = 2
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 0

OBJECT_USE_STATES = ("in_use", "placed_only", "not_visible", "unknown")

_TEMPLATE_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "pc_desk_idle",
        "title": "PC操作（物は置いてあるだけ）",
        "instruction": (
            "PC画面を見て、キーボードかマウスを操作してください。"
            "スマホ・タブレット・マグカップ・メモパッドは机の上に置いたまま、"
            "手に取らないでください。"
        ),
        "keep": (
            "PC画面は変えず、同じ姿勢を保ちます。"
            "置いてある物の位置も変えません。"
        ),
        "expected_facts": {
            "person_present": "present",
            "head_direction": "pc",
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "placed_only",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
        },
    },
    {
        "id": "away",
        "title": "離席",
        "instruction": (
            "椅子から離れて、カメラに写らない位置へ移動してください。"
            "PC画面と机の上の物はそのままにしてください。"
        ),
        "keep": "カメラに人物が写らない状態を保ちます。",
        "expected_facts": {
            "person_present": "absent",
            "head_direction": "unknown",
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "placed_only",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
        },
    },
    {
        "id": "smartphone_use",
        "title": "スマホを使っている",
        "instruction": (
            "スマホを手に取り、画面を見て操作してください（スクロールや入力など）。"
            "PC画面は見ず、ほかの物は机の上に置いたままにしてください。"
        ),
        "keep": "スマホを手に持って操作している状態を保ちます。",
        "expected_facts": {
            "person_present": "present",
            "head_direction": "hand",
            "object_use": {
                "smartphone": "in_use",
                "tablet": "placed_only",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
        },
    },
    {
        "id": "tablet_use",
        "title": "タブレットを使っている",
        "instruction": (
            "タブレットを手に取り、画面を見て操作してください。"
            "スマホ・マグカップ・メモパッドは置いたままにしてください。"
        ),
        "keep": "タブレットを手に持って操作している状態を保ちます。",
        "expected_facts": {
            "person_present": "present",
            "head_direction": "hand",
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "in_use",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
        },
    },
    {
        "id": "meal_use",
        "title": "飲食している（食器を使用中）",
        "instruction": (
            "マグカップを持ち上げて飲む、または食べ物を食べる動作をしてください。"
            "スマホ・タブレット・メモパッドは置いたままにしてください。"
        ),
        "keep": "食器や食べ物を手元で使っている状態を保ちます。",
        "expected_facts": {
            "person_present": "present",
            "head_direction": "hand",
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "placed_only",
                "tableware": "in_use",
                "book_paper": "placed_only",
            },
        },
    },
    {
        "id": "book_paper_use",
        "title": "書籍・紙を見ている／書いている",
        "instruction": (
            "メモパッドやノートを手に取って見る、またはペンで書く動作をしてください。"
            "スマホ・タブレット・マグカップは置いたままにしてください。"
        ),
        "keep": "書籍・紙を手元で見ている／書いている状態を保ちます。",
        "expected_facts": {
            "person_present": "present",
            "head_direction": "hand",
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "placed_only",
                "tableware": "placed_only",
                "book_paper": "in_use",
            },
        },
    },
)


def build_targeted_scenarios(
    frames_per_scene: int = DEFAULT_FRAMES_PER_SCENE,
) -> list[dict[str, Any]]:
    """Return ordered scenario definitions with pre-declared expected facts."""
    if isinstance(frames_per_scene, bool) or not isinstance(frames_per_scene, int):
        raise ValueError("frames_per_scene must be a positive integer")
    if frames_per_scene <= 0:
        raise ValueError("frames_per_scene must be positive")
    scenarios: list[dict[str, Any]] = []
    for index, template in enumerate(_TEMPLATE_SCENARIOS):
        expected = template["expected_facts"]
        object_states = expected.get("object_use") or {}
        for name, state in object_states.items():
            if state not in OBJECT_USE_STATES:
                raise ValueError(f"Invalid object_use state for {name}: {state!r}")
        scenarios.append(
            {
                "index": index,
                "id": template["id"],
                "title": template["title"],
                "instruction": template["instruction"],
                "keep": template["keep"],
                "expected_facts": copy.deepcopy(expected),
                "frames_required": frames_per_scene,
            }
        )
    return scenarios


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as handle:
            handle.seek(-1, 2)
            if handle.read(1) != b"\n":
                prefix = "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(prefix + json.dumps(record, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed record in %s: %r", path, line[:200])
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _remove_unreferenced_frame(run_dir: Path, entry: dict[str, Any]) -> None:
    relative = entry.get("camera_image")
    if not isinstance(relative, str) or not relative:
        return
    run_root = Path(run_dir).resolve()
    frames_root = (run_root / "frames").resolve()
    try:
        target = (run_root / relative).resolve()
        target.relative_to(run_root)
        target.relative_to(frames_root)
    except (ValueError, OSError):
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        logger.warning("Failed to remove unreferenced frame %s", target)


def load_targeted_ground_truth(run_dir: Path) -> dict[str, dict[str, Any]]:
    """Return pre-declared targeted-scene ground truth keyed by frame_id."""
    result: dict[str, dict[str, Any]] = {}
    for entry in read_frames(Path(run_dir)):
        if entry.get("source") != "targeted":
            continue
        frame_id = entry.get("frame_id")
        expected = entry.get("expected_facts")
        if isinstance(frame_id, str) and isinstance(expected, dict):
            result[frame_id] = {
                "scenario_id": entry.get("scenario_id"),
                "scenario_title": entry.get("scenario_title"),
                "expected_facts": copy.deepcopy(expected),
            }
    return result


class TargetedCaptureController:
    """State machine and persistence for the guided targeted-scene capture."""

    def __init__(
        self,
        *,
        run_dir: Path,
        device: CameraDevice,
        run_label: str,
        frames_per_scene: int = DEFAULT_FRAMES_PER_SCENE,
        warmup_frames: int = DEFAULT_WARMUP_FRAMES,
        scenarios: list[dict[str, Any]] | None = None,
        resume: bool = False,
        now_provider: Callable[[], datetime] = now_aware,
        capture_once_fn: Callable[..., dict[str, Any]] = capture_once,
    ):
        if warmup_frames < 0:
            raise ValueError("warmup_frames must be non-negative")
        self.run_dir = Path(run_dir)
        self.device = device
        self.run_label = run_label
        self.warmup_frames = warmup_frames
        self.now_provider = now_provider
        self.capture_once_fn = capture_once_fn
        self.scenarios = scenarios or build_targeted_scenarios(frames_per_scene)
        self.metadata_dir = self.run_dir / "metadata"
        self.frames_path = self.metadata_dir / "frames.jsonl"
        self.skips_path = self.metadata_dir / "skips.jsonl"
        self.state_path = self.metadata_dir / "targeted_capture.json"
        self._lock = threading.Lock()

        existing = read_frames(self.run_dir) if self.frames_path.exists() else []
        existing_skips = _read_jsonl(self.skips_path)
        if existing and not resume:
            raise FileExistsError(
                f"{self.frames_path} already exists; choose a new run label or pass --resume"
            )
        if any(entry.get("source") != "targeted" for entry in existing):
            raise ValueError(
                "This run contains non-targeted frames; use a separate run label"
            )
        self._counts: dict[str, int] = {}
        self._frame_ids: dict[str, list[str]] = {}
        self._used_ids: set[str] = set()
        self._last_capture: dict[str, Any] | None = None
        self._last_message: str | None = None
        self._last_error: str | None = None
        scenario_ids = {scenario["id"] for scenario in self.scenarios}
        for entry in existing:
            frame_id = entry.get("frame_id")
            if isinstance(frame_id, str):
                self._used_ids.add(frame_id)
            scenario_id = entry.get("scenario_id")
            if scenario_id not in scenario_ids:
                continue
            if isinstance(frame_id, str):
                self._frame_ids.setdefault(scenario_id, []).append(frame_id)
            if entry.get("camera_ok"):
                self._counts[scenario_id] = self._counts.get(scenario_id, 0) + 1
                self._last_capture = self._preview_record(entry)
        for skip in existing_skips:
            frame_id = skip.get("frame_id")
            if isinstance(frame_id, str):
                self._used_ids.add(frame_id)
        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        if existing or not self.frames_path.exists():
            self._write_state_file()

    def _preview_record(self, entry: dict[str, Any]) -> dict[str, Any]:
        relative = entry.get("camera_image")
        preview_url = None
        if isinstance(relative, str) and relative:
            preview_url = "/media/" + quote(relative, safe="/")
        return {
            "frame_id": entry.get("frame_id"),
            "captured_at": entry.get("captured_at"),
            "scenario_id": entry.get("scenario_id"),
            "scenario_title": entry.get("scenario_title"),
            "camera_ok": bool(entry.get("camera_ok")),
            "camera_image": relative,
            "preview_url": preview_url,
            "errors": list(entry.get("errors") or []),
            "expected_facts": copy.deepcopy(entry.get("expected_facts")),
            "low_sharpness": bool(entry.get("low_sharpness")),
            "dim": bool(entry.get("dim")),
            "low_contrast": bool(entry.get("low_contrast")),
        }

    def _current_index(self) -> int | None:
        for index, scenario in enumerate(self.scenarios):
            if self._counts.get(scenario["id"], 0) < scenario["frames_required"]:
                return index
        return None

    def state(self) -> dict[str, Any]:
        with self._lock:
            return self._state_unlocked()

    def _state_unlocked(self) -> dict[str, Any]:
        current_index = self._current_index()
        scenario_states: list[dict[str, Any]] = []
        total_required = 0
        total_captured = 0
        current_scenario = None
        for scenario in self.scenarios:
            captured = self._counts.get(scenario["id"], 0)
            required = scenario["frames_required"]
            total_required += required
            total_captured += min(captured, required)
            completed = captured >= required
            item = {
                **scenario,
                "captured_count": captured,
                "completed": completed,
                "frame_ids": list(self._frame_ids.get(scenario["id"], [])),
            }
            scenario_states.append(item)
            if current_index is not None and scenario["id"] == self.scenarios[current_index]["id"]:
                current_scenario = item
        return {
            "run_label": self.run_label,
            "device": {"index": self.device.index, "name": self.device.name},
            "run_dir": str(self.run_dir),
            "total_required": total_required,
            "total_captured": total_captured,
            "completed": current_index is None,
            "current_index": current_index,
            "current_scenario": copy.deepcopy(current_scenario),
            "scenarios": scenario_states,
            "last_capture": copy.deepcopy(self._last_capture),
            "last_message": self._last_message,
            "last_error": self._last_error,
        }

    def _write_state_file(self) -> None:
        state = self._state_unlocked()
        document = {
            "run_label": self.run_label,
            "device": state["device"],
            "frames_per_scene": self.scenarios[0]["frames_required"]
            if self.scenarios
            else 0,
            "scenarios": state["scenarios"],
            "total_required": state["total_required"],
            "total_captured": state["total_captured"],
            "completed": state["completed"],
            "updated_at": self.now_provider().isoformat(timespec="seconds"),
        }
        self.state_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def capture(self) -> dict[str, Any]:
        with self._lock:
            current_index = self._current_index()
            if current_index is None:
                self._last_message = "すべてのシーンを撮影済みです"
                return {
                    "status": "completed",
                    "message": self._last_message,
                    "state": self._state_unlocked(),
                }
            scenario = self.scenarios[current_index]
            now = self.now_provider()
            frame_id = unique_frame_id(now, self._used_ids)
            try:
                entry = self.capture_once_fn(
                    frame_id=frame_id,
                    run_dir=self.run_dir,
                    device=self.device,
                    warmup_frames=self.warmup_frames,
                )
            except Exception as exc:
                entry = {
                    "frame_id": frame_id,
                    "captured_at": now.isoformat(timespec="seconds"),
                    "device_name": self.device.name,
                    "device_index": self.device.index,
                    "camera_ok": False,
                    "camera_image": None,
                    "errors": [f"capture_once_failed: {type(exc).__name__}: {exc}"],
                }
            self._used_ids.add(frame_id)
            capture_index = self._counts.get(scenario["id"], 0) + 1
            entry = {
                **entry,
                "source": "targeted",
                "scenario_id": scenario["id"],
                "scenario_title": scenario["title"],
                "scenario_index": scenario["index"],
                "capture_index": capture_index,
                "expected_facts": copy.deepcopy(scenario["expected_facts"]),
                "instruction": scenario["instruction"],
            }
            if (
                entry.get("skipped")
                or not entry.get("camera_ok")
                or not entry.get("screen_capture_ok")
            ):
                reason = entry.get("skip_reason") or (
                    "capture_failed"
                    if not entry.get("camera_ok")
                    else "screen_capture_failed"
                )
                _remove_unreferenced_frame(self.run_dir, entry)
                skip_record = {
                    "frame_id": frame_id,
                    "captured_at": entry.get("captured_at")
                    or now.isoformat(timespec="seconds"),
                    "reason": reason,
                    "scenario_id": scenario["id"],
                    "errors": list(entry.get("errors") or []),
                }
                _append_jsonl(self.skips_path, skip_record)
                detail = "; ".join(str(item) for item in skip_record["errors"])
                self._last_error = (
                    f"撮影できませんでした（{reason}）" + (f": {detail}" if detail else "")
                )
                self._last_message = None
                return {
                    "status": "failed",
                    "message": self._last_error,
                    "entry": entry,
                    "state": self._state_unlocked(),
                }
            _append_jsonl(self.frames_path, entry)
            self._counts[scenario["id"]] = capture_index
            self._frame_ids.setdefault(scenario["id"], []).append(frame_id)
            self._last_capture = self._preview_record(entry)
            self._last_error = None
            self._last_message = (
                f"{scenario['title']} を撮影しました"
                f"（{capture_index}/{scenario['frames_required']}）"
            )
            self._write_state_file()
            return {
                "status": "captured",
                "message": self._last_message,
                "entry": self._preview_record(entry),
                "state": self._state_unlocked(),
            }


def render_targeted_page_html(*, run_label: str) -> str:
    safe_run_label = html.escape(str(run_label))
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>追加シーン撮影 / {safe_run_label}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #111827; }}
  header {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 14px; }}
  h1 {{ font-size: 1.15rem; margin: 0; }}
  .muted {{ color: #64748b; font-size: 0.85rem; }}
  .layout {{ display: grid; grid-template-columns: minmax(0, 1fr) 260px; gap: 16px; max-width: 1120px; margin: 0 auto; }}
  @media (max-width: 800px) {{ .layout {{ grid-template-columns: 1fr; }} }}
  .card {{ background: white; border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px; }}
  .scenario-title {{ font-size: 1.25rem; font-weight: 700; margin: 0 0 10px; }}
  .instruction {{ font-size: 1.05rem; line-height: 1.6; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 12px; margin-bottom: 10px; white-space: pre-wrap; }}
  .keep {{ font-size: 0.9rem; color: #334155; margin-bottom: 10px; }}
  .facts {{ font-size: 0.85rem; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px; margin-bottom: 12px; }}
  .facts dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 4px 10px; margin: 6px 0 0; }}
  .facts dt {{ color: #475569; }}
  .facts dd {{ margin: 0; font-weight: 600; }}
  .capture-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin: 12px 0; }}
  button {{ font: inherit; padding: 10px 18px; border-radius: 8px; border: 1px solid #cbd5e1; background: white; cursor: pointer; }}
  button.primary {{ background: #2563eb; color: white; border-color: #2563eb; font-weight: 700; font-size: 1.05rem; padding: 12px 28px; }}
  button:disabled {{ opacity: 0.45; cursor: default; }}
  .status {{ font-weight: 600; }}
  .error {{ color: #b91c1c; white-space: pre-wrap; }}
  .preview {{ margin-top: 12px; }}
  .preview img {{ max-width: 100%; max-height: 50vh; border-radius: 8px; border: 1px solid #e5e7eb; }}
  ol.scenes {{ list-style: none; padding: 0; margin: 0; }}
  ol.scenes li {{ padding: 7px 8px; border-radius: 6px; margin-bottom: 4px; font-size: 0.86rem; border: 1px solid transparent; }}
  ol.scenes li.current {{ background: #eff6ff; border-color: #93c5fd; font-weight: 700; }}
  ol.scenes li.done {{ color: #047857; }}
  .badge {{ font-size: 0.78rem; color: #475569; }}
  .complete {{ font-size: 1.1rem; font-weight: 700; color: #047857; }}
</style>
</head>
<body>
<header>
  <h1>段階2-2 追加シーン撮影</h1>
  <span class="muted">run: {safe_run_label}</span>
  <span id="device" class="muted"></span>
  <span id="progress" class="muted" style="margin-left:auto"></span>
</header>
<div class="layout">
  <main id="main" class="card"></main>
  <aside class="card">
    <div class="muted" style="margin-bottom:8px">シーン一覧</div>
    <ol id="sceneList" class="scenes"></ol>
  </aside>
</div>
<script>
(() => {{
  const labels = {{
    person_present: {{ present: '在席', absent: '不在', unknown: '判別不能' }},
    head_direction: {{ pc: 'PC方向', hand: '手元方向', other: 'その他', unknown: '判別不能' }},
    objectLabel: {{ smartphone: 'スマホ', tablet: 'タブレット', tableware: '食器', book_paper: '書籍・紙' }},
    objectUse: {{ in_use: '使っている', placed_only: '置いてあるだけ', not_visible: '写っていない', unknown: '判別不能' }}
  }};
  let currentState = null;
  let busy = false;

  function factsText(expected) {{
    const rows = [];
    rows.push(['人物', labels.person_present[expected.person_present] || expected.person_present]);
    rows.push(['身体・顔の向き', labels.head_direction[expected.head_direction] || expected.head_direction]);
    const objects = expected.object_use || {{}};
    for (const key of ['smartphone', 'tablet', 'tableware', 'book_paper']) {{
      if (objects[key]) rows.push([labels.objectLabel[key], labels.objectUse[objects[key]] || objects[key]]);
    }}
    return rows;
  }}

  function el(tag, className, text) {{
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }}

  function render() {{
    const state = currentState;
    if (!state) return;
    document.getElementById('device').textContent = `カメラ: [${{state.device.index}}] ${{state.device.name}}`;
    document.getElementById('progress').textContent = `撮影 ${{state.total_captured}} / ${{state.total_required}}`;
    const list = document.getElementById('sceneList');
    list.textContent = '';
    state.scenarios.forEach((scenario, index) => {{
      const item = el('li', scenario.completed ? 'done' : (index === state.current_index ? 'current' : ''));
      item.textContent = `${{index + 1}}. ${{scenario.title}}（${{scenario.captured_count}}/${{scenario.frames_required}}）${{scenario.completed ? ' ✓' : ''}}`;
      list.appendChild(item);
    }});

    const main = document.getElementById('main');
    main.textContent = '';
    if (state.completed) {{
      main.appendChild(el('div', 'complete', 'すべてのシーンの撮影が完了しました。'));
      main.appendChild(el('p', 'muted', `保存先: ${{state.run_dir}}`));
      if (state.last_capture && state.last_capture.preview_url) {{
        const preview = el('div', 'preview');
        const img = el('img');
        img.src = state.last_capture.preview_url + '?t=' + Date.now();
        img.alt = 'last capture';
        preview.appendChild(img);
        main.appendChild(preview);
      }}
      return;
    }}
    const scenario = state.current_scenario;
    main.appendChild(el('h2', 'scenario-title', `シーン ${{state.current_index + 1}} / ${{state.scenarios.length}}: ${{scenario.title}}`));
    main.appendChild(el('div', 'instruction', scenario.instruction));
    main.appendChild(el('div', 'keep', `保つ条件: ${{scenario.keep}}`));
    main.appendChild(el('p', 'muted', 'PC画面は同じまま（例: ブラウザかエディタを開いたまま）にしてください。'));

    const factsBox = el('div', 'facts');
    factsBox.appendChild(el('div', '', '撮影前に決めた正解（評価用）'));
    const dl = el('dl');
    for (const [name, value] of factsText(scenario.expected_facts)) {{
      dl.appendChild(el('dt', '', name));
      dl.appendChild(el('dd', '', value));
    }}
    factsBox.appendChild(dl);
    main.appendChild(factsBox);

    const captureRow = el('div', 'capture-row');
    const button = el('button', 'primary', busy ? '撮影中…' : '撮影');
    button.id = 'captureBtn';
    button.disabled = busy;
    button.addEventListener('click', capture);
    captureRow.appendChild(button);
    captureRow.appendChild(el('span', 'muted', `このシーン: ${{scenario.captured_count}} / ${{scenario.frames_required}} 枚`));
    main.appendChild(captureRow);

    if (state.last_message) main.appendChild(el('div', 'status', state.last_message));
    if (state.last_error) main.appendChild(el('div', 'error', state.last_error));
    if (state.last_capture && state.last_capture.preview_url) {{
      const preview = el('div', 'preview');
      preview.appendChild(el('div', 'muted', `直前の撮影: ${{state.last_capture.scenario_title || ''}} / ${{state.last_capture.frame_id || ''}}`));
      const img = el('img');
      img.src = state.last_capture.preview_url + '?t=' + Date.now();
      img.alt = 'last capture';
      preview.appendChild(img);
      if (state.last_capture.errors && state.last_capture.errors.length) {{
        preview.appendChild(el('div', 'error', state.last_capture.errors.join(' / ')));
      }}
      main.appendChild(preview);
    }}
  }}

  async function refresh() {{
    try {{
      const response = await fetch('/api/state', {{ cache: 'no-store' }});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '状態を取得できません');
      currentState = data;
      render();
    }} catch (error) {{
      const main = document.getElementById('main');
      main.textContent = '';
      main.appendChild(el('div', 'error', String(error)));
    }}
  }}

  async function capture() {{
    if (busy) return;
    busy = true;
    render();
    try {{
      const response = await fetch('/api/capture', {{
        method: 'POST',
        headers: {{ 'X-Targeted-Capture': '1' }}
      }});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '撮影に失敗しました');
      if (data.state) currentState = data.state;
    }} catch (error) {{
      if (currentState) {{
        currentState.last_error = String(error);
        currentState.last_message = null;
      }}
    }} finally {{
      busy = false;
      render();
    }}
  }}

  refresh();
}})();
</script>
</body>
</html>
"""


def _make_handler(controller: TargetedCaptureController):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.debug("targeted capture: " + format, *args)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8")

        def _is_loopback_host_header(self, value: str | None) -> bool:
            if not value:
                return False
            try:
                hostname = urlparse(f"//{value}").hostname
            except ValueError:
                return False
            return hostname in ("127.0.0.1", "localhost", "::1")

        def _request_allowed(self, *, require_capture_header: bool) -> bool:
            if not self._is_loopback_host_header(self.headers.get("Host")):
                return False
            origin = self.headers.get("Origin")
            if origin is not None:
                try:
                    parsed_origin = urlparse(origin)
                except ValueError:
                    return False
                if not self._is_loopback_host_header(
                    parsed_origin.netloc or origin
                ):
                    return False
            if require_capture_header:
                if self.headers.get("X-Targeted-Capture") != "1":
                    return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._request_allowed(require_capture_header=False):
                self._send_json(403, {"error": "forbidden"})
                return
            if parsed.path == "/":
                body = render_targeted_page_html(
                    run_label=controller.run_label
                ).encode("utf-8")
                self._send_bytes(200, body, "text/html; charset=utf-8")
                return
            if parsed.path == "/api/state":
                self._send_json(200, controller.state())
                return
            if parsed.path.startswith("/media/"):
                relative = unquote(parsed.path[len("/media/"):])
                if not relative.lower().endswith((".jpg", ".jpeg")):
                    self._send_json(404, {"error": "not found"})
                    return
                run_root = controller.run_dir.resolve()
                frames_root = (run_root / "frames").resolve()
                try:
                    target = (run_root / relative).resolve()
                    target.relative_to(run_root)
                    target.relative_to(frames_root)
                except (ValueError, OSError):
                    self._send_json(404, {"error": "not found"})
                    return
                if not target.is_file():
                    self._send_json(404, {"error": "not found"})
                    return
                self._send_bytes(200, target.read_bytes(), "image/jpeg")
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._request_allowed(require_capture_header=True):
                self._send_json(403, {"error": "forbidden"})
                return
            if parsed.path != "/api/capture":
                self._send_json(404, {"error": "not found"})
                return
            try:
                result = controller.capture()
            except Exception as exc:
                logger.exception("Unexpected targeted capture error")
                self._send_json(
                    500, {"error": f"{type(exc).__name__}: {exc}"}
                )
                return
            self._send_json(200, result)

    return Handler


def create_server(
    controller: TargetedCaptureController,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("The capture UI must bind to a loopback host")
    handler = _make_handler(controller)
    return ThreadingHTTPServer((host, int(port)), handler)
