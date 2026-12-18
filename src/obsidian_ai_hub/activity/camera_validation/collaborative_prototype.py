"""Local Stage 4 collaborative-recording prototype.

Builds coarse candidate cards from Stage 3 shadow recommendations, then renders
a self-contained HTML screen for reviewing primary activity, concurrent
activities, background information, evidence, confidence, and quick choices.
The prototype never writes to planner tables or production APIs; edits stay in
browser localStorage and an optional downloaded feedback JSON.
"""

from __future__ import annotations

import copy
import html
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from obsidian_ai_hub.planner.category_defaults import DEFAULT_CATEGORIES

logger = logging.getLogger(__name__)

OBJECT_ACTIVITY_LABELS = {
    "smartphone": "スマホ操作",
    "tablet": "タブレット操作",
    "tableware": "飲食",
    "book_paper": "読書・紙",
}
AWAY_QUICK_CHOICES = (
    {"label": "入浴", "action": "set_category", "category": "入浴"},
    {"label": "休憩", "action": "set_category", "category": "趣味・休憩"},
    {"label": "その他", "action": "set_category", "category": "その他"},
    {"label": "記録しない", "action": "dismiss"},
)
SINGLE_FRAME_NOTE_PREFIX = "単発フレームの観測"


def category_names() -> list[str]:
    return [str(item["name"]) for item in DEFAULT_CATEGORIES]


def load_category_options(db_path: Path | None) -> list[str]:
    """Load active planner categories read-only, including user-created ones."""
    if db_path is None:
        return category_names()
    path = Path(db_path).expanduser()
    if not path.exists():
        return category_names()
    uri = path.resolve().as_uri() + "?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        rows = conn.execute(
            "SELECT name FROM categories WHERE archived = 0 "
            "ORDER BY sort_order ASC, category_id ASC"
        ).fetchall()
        names = [str(row[0]) for row in rows if row and row[0]]
        if names:
            return names
    except sqlite3.Error as exc:
        logger.warning("Falling back to default categories: %s", exc)
    finally:
        if conn is not None:
            conn.close()
    return category_names()


def _parse_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _time_block(entry: dict[str, Any]) -> tuple[str, str]:
    candidate = entry.get("current_candidate")
    if candidate and candidate.get("match") == "contains":
        try:
            start = _parse_dt(str(candidate["start_at"]))
            end = _parse_dt(str(candidate["end_at"]))
            return (
                f"{start.strftime('%H:%M')}〜{end.strftime('%H:%M')}",
                "current_candidate",
            )
        except (KeyError, TypeError, ValueError):
            pass
    moment = _parse_dt(str(entry["captured_at"]))
    floored_minute = (moment.minute // 15) * 15
    start = moment.replace(minute=floored_minute, second=0, microsecond=0)
    end = start + timedelta(minutes=15)
    return (
        f"{start.strftime('%H:%M')}〜{end.strftime('%H:%M')}",
        "screen_block",
    )


def _extract_background(summary: str, category: str | None) -> list[dict[str, Any]]:
    background: list[dict[str, Any]] = []
    if "BGM" in summary and category not in ("インプット・読書", "趣味・休憩"):
        background.append(
            {"label": "YouTube（BGM）", "source": "screen_summary", "removable": True}
        )
    return background


PC_STATE_LABELS = {
    "active_input": "PC操作あり",
    "passive_engaged": "前面表示（操作なし）",
    "idle_afk": "待機",
    "away": "ロック・離席",
    "unknown": "不明",
}


def _screen_summary(entry: dict[str, Any]) -> dict[str, Any] | None:
    screen = entry.get("screen") or {}
    if not screen:
        return None
    return {
        "observed_at": screen.get("occurred_at"),
        "distance_minutes": screen.get("distance_minutes"),
        "category": screen.get("category"),
        "summary": screen.get("summary"),
    }


def _pc_summary(entry: dict[str, Any]) -> dict[str, Any]:
    pc = entry.get("pc") or {}
    return {
        "observed_at": entry.get("captured_at"),
        "state": pc.get("state_at_frame"),
        "app_name": pc.get("app_name_at_frame"),
        "state_seconds": pc.get("state_seconds"),
        "top_foreground": pc.get("top_foreground"),
    }


def _camera_summary(entry: dict[str, Any]) -> dict[str, Any]:
    camera = entry.get("camera") or {}
    return {
        "observed_at": camera.get("observed_at") or entry.get("captured_at"),
        "scope": "single_frame",
        "person_present": camera.get("person_present"),
        "in_use_objects": camera.get("in_use_objects") or [],
        "object_use": camera.get("object_use"),
        "head_direction_diagnostic": camera.get("head_direction_diagnostic"),
    }


def _evidence_summary(entries: list[dict[str, Any]]) -> dict[str, Any]:
    screens = [
        screen
        for entry in entries
        if (screen := _screen_summary(entry)) is not None
    ]
    pcs = [_pc_summary(entry) for entry in entries]
    cameras = [_camera_summary(entry) for entry in entries]
    unknowns: list[str] = []
    for entry in entries:
        for note in entry.get("shadow_recommendation", {}).get("unknowns") or []:
            if note not in unknowns:
                unknowns.append(str(note))
    return {
        "screen": screens[0] if screens else None,
        "screens": screens,
        "pc": pcs[0],
        "pcs": pcs,
        "camera": cameras[0],
        "cameras": cameras,
        "unknowns": unknowns,
    }


def _confidence(entries: list[dict[str, Any]], status: str) -> str:
    if status not in ("present", "present_with_in_use"):
        return "low"
    for entry in entries:
        screen = entry.get("screen") or {}
        pc = entry.get("pc") or {}
        if not screen:
            return "medium"
        if screen.get("distance_minutes", 99) > 5:
            return "medium"
        if pc.get("state_at_frame") not in ("active_input", "passive_engaged"):
            return "medium"
        notes = [
            note
            for note in (
                entry.get("shadow_recommendation", {}).get("unknowns") or []
            )
            if not str(note).startswith(SINGLE_FRAME_NOTE_PREFIX)
        ]
        if notes:
            return "medium"
    return "high"


def _headline(
    entries: list[dict[str, Any]],
    *,
    status: str,
    category: str | None,
    summary: str,
    pc_state_label: str,
) -> str:
    entry = entries[0]
    time_text = str(entry.get("captured_at") or "")[11:16]
    category_text = category or "不明"
    short_summary = summary[:70]
    if status == "likely_away":
        return (
            f"離席の可能性: 画面では{category_text}が表示されていたが、"
            f"{time_text}の撮影時点では在席を確認できなかった。"
        )
    if status == "unknown_conflict":
        return (
            f"未確定: 画面では{category_text}が表示され、PC状態は{pc_state_label}だったが、"
            f"{time_text}の撮影時点では在席を確認できず、観測が競合している。"
        )
    if status == "presence_unknown":
        return (
            f"在席未確認: 画面では{category_text}が表示されていたが、"
            f"{time_text}の撮影では在席を判別できなかった。"
        )
    if status == "unknown_no_camera":
        return (
            f"カメラ未確認: 画面では{category_text}（PC状態: {pc_state_label}）。"
            "カメラ観測はない。"
        )
    if status == "mixed_observations":
        observations = []
        for item in entries:
            item_time = str(item.get("captured_at") or "")[11:16]
            person = (item.get("camera") or {}).get("person_present")
            person_text = {
                "present": "在席確認",
                "absent": "在席を確認できず",
                "unknown": "在席は判別不能",
            }.get(str(person), "カメラ予測なし")
            observations.append(f"{item_time} {person_text}")
        return (
            f"区間内で観測が混在: 画面では{category_text}。"
            f"撮影時点の観測: {' / '.join(observations)}（単発観測）。"
        )
    in_use: list[str] = []
    for item in entries:
        camera = item.get("camera") or {}
        for obj in camera.get("in_use_objects") or []:
            label = OBJECT_ACTIVITY_LABELS.get(obj, obj)
            if label not in in_use:
                in_use.append(label)
    suffix = "在席を確認"
    if in_use:
        suffix += "し、" + "・".join(in_use) + "を使用中"
    summary_part = f"（{short_summary}）" if short_summary else ""
    return f"画面では{category_text}{summary_part}。{time_text}の撮影時点では{suffix}。"


def _card_from_entries(
    entries: list[dict[str, Any]], date_value: Any
) -> dict[str, Any]:
    first = entries[0]
    statuses = [
        str(
            (entry.get("shadow_recommendation") or {}).get("status")
            or "unknown_no_camera"
        )
        for entry in entries
    ]
    unique_statuses = list(dict.fromkeys(statuses))
    presence_statuses = {"present", "present_with_in_use"}
    if set(unique_statuses) <= presence_statuses:
        status = (
            "present_with_in_use"
            if "present_with_in_use" in unique_statuses
            else "present"
        )
    elif len(unique_statuses) == 1:
        status = unique_statuses[0]
    else:
        status = "mixed_observations"
    screen = first.get("screen") or {}
    candidate = first.get("current_candidate") or {}
    category = screen.get("category") or candidate.get("category")
    summary = str(screen.get("summary") or candidate.get("summary") or "")
    pc_state = str((first.get("pc") or {}).get("state_at_frame") or "unknown")
    pc_state_label = PC_STATE_LABELS.get(pc_state, pc_state)
    time_label, time_source = _time_block(first)
    in_use_objects: list[str] = []
    for entry in entries:
        for obj in (entry.get("camera") or {}).get("in_use_objects") or []:
            if obj not in in_use_objects:
                in_use_objects.append(obj)
    concurrent = [
        {
            "label": OBJECT_ACTIVITY_LABELS.get(item, item),
            "source": "camera.facts-v2",
            "removable": True,
        }
        for item in in_use_objects
    ]
    background: list[dict[str, Any]] = []
    seen_background: set[str] = set()
    for entry in entries:
        entry_screen = entry.get("screen") or {}
        entry_category = entry_screen.get("category") or (
            (entry.get("current_candidate") or {}).get("category")
        )
        entry_summary = str(
            entry_screen.get("summary")
            or (entry.get("current_candidate") or {}).get("summary")
            or ""
        )
        for item in _extract_background(str(entry_summary), entry_category):
            if item["label"] not in seen_background:
                seen_background.add(item["label"])
                background.append(item)
    confidence = _confidence(entries, status)
    if status == "likely_away":
        primary = {
            "category": None,
            "title": "離席の可能性",
            "suggested_screen_category": category,
            "is_placeholder": True,
        }
    elif status == "unknown_conflict":
        primary = {
            "category": None,
            "title": "未確定（観測競合）",
            "suggested_screen_category": category,
            "is_placeholder": True,
        }
    elif status in ("presence_unknown", "unknown_no_camera"):
        primary = {
            "category": None,
            "title": "未確定",
            "suggested_screen_category": category,
            "is_placeholder": True,
        }
    else:
        primary = {
            "category": category,
            "title": category or "未確定",
            "suggested_screen_category": category,
            "is_placeholder": category is None,
        }
    quick_choices: list[dict[str, Any]] = []
    if status in (
        "likely_away",
        "unknown_conflict",
        "presence_unknown",
        "unknown_no_camera",
        "mixed_observations",
    ):
        if category and status in (
            "unknown_conflict",
            "presence_unknown",
            "unknown_no_camera",
        ):
            quick_choices.append(
                {
                    "label": f"画面候補を採用（{category}）",
                    "action": "accept_screen",
                    "category": category,
                }
            )
        quick_choices.extend(copy.deepcopy(list(AWAY_QUICK_CHOICES)))
    frame_ids = [str(entry.get("frame_id")) for entry in entries]
    return {
        "candidate_id": f"proto_{frame_ids[0]}",
        "date": date_value,
        "frame_id": frame_ids[0],
        "frame_ids": frame_ids,
        "captured_at": first.get("captured_at"),
        "time_label": time_label,
        "time_source": time_source,
        "status": status,
        "confidence": confidence,
        "primary_activity": primary,
        "concurrent_activities": concurrent,
        "background_info": background,
        "evidence": _evidence_summary(entries),
        "quick_choices": quick_choices,
        "headline": _headline(
            entries,
            status=status,
            category=category,
            summary=summary,
            pc_state_label=pc_state_label,
        ),
    }


def build_candidate_cards(shadow_report: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert shadow recommendation entries into coarse editable cards.

    Multiple frames that fall in the same candidate block are grouped so a
    coarse planner record can show all timestamped observations as evidence
    without turning each single frame into its own record.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in shadow_report.get("entries") or []:
        time_label, time_source = _time_block(entry)
        key = (time_label, time_source)
        grouped.setdefault(key, []).append(entry)
    return [
        _card_from_entries(entries, shadow_report.get("date"))
        for entries in grouped.values()
    ]


def render_prototype_html(
    *,
    run_label: str,
    date: str,
    cards: list[dict[str, Any]],
    categories: Sequence[str] | None = None,
) -> str:
    bootstrap = {
        "run_label": run_label,
        "date": date,
        "categories": list(categories) if categories else category_names(),
        "cards": cards,
    }
    template = json.dumps(bootstrap, ensure_ascii=False).replace("</", "<\\/")
    safe_run_label = html.escape(str(run_label))
    safe_date = html.escape(str(date))
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>協調記録プロトタイプ {safe_date} / {safe_run_label}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #111827; }}
  header {{ position: sticky; top: 0; z-index: 5; background: #ffffffee; backdrop-filter: blur(8px); border-bottom: 1px solid #e5e7eb; padding: 12px 0; margin-bottom: 14px; }}
  h1 {{ font-size: 1.15rem; margin: 0 0 6px; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .muted {{ color: #64748b; font-size: 0.85rem; }}
  .progress {{ font-weight: 600; margin-left: auto; }}
  button, select, input, textarea {{ font: inherit; }}
  button {{ padding: 6px 10px; border-radius: 6px; border: 1px solid #cbd5e1; background: white; cursor: pointer; }}
  button.primary {{ background: #2563eb; color: white; border-color: #2563eb; }}
  button.danger {{ border-color: #fecaca; color: #b91c1c; }}
  button.chip {{ padding: 3px 8px; font-size: 0.82rem; }}
  .card {{ background: white; border: 1px solid #e5e7eb; border-radius: 10px; padding: 14px; margin: 0 auto 14px; max-width: 980px; }}
  .card-header {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 6px; }}
  .time {{ font-weight: 700; font-size: 1.05rem; }}
  .badge {{ font-size: 0.78rem; border-radius: 999px; padding: 2px 8px; border: 1px solid #cbd5e1; }}
  .conf-high {{ background: #ecfdf5; border-color: #86efac; color: #166534; }}
  .conf-medium {{ background: #fffbeb; border-color: #fcd34d; color: #92400e; }}
  .conf-low {{ background: #fef2f2; border-color: #fecaca; color: #991b1b; }}
  .headline {{ font-size: 1rem; line-height: 1.55; margin: 4px 0 10px; }}
  .section {{ margin: 8px 0; }}
  .section-title {{ font-size: 0.82rem; color: #475569; font-weight: 700; margin-bottom: 4px; }}
  .row {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
  .chip {{ display: inline-flex; align-items: center; gap: 4px; border: 1px solid #e2e8f0; border-radius: 999px; padding: 2px 6px 2px 8px; font-size: 0.85rem; background: #f8fafc; }}
  .chip button {{ border: none; padding: 1px 4px; background: transparent; font-size: 0.78rem; }}
  select, input[type=text], textarea {{ padding: 5px 8px; border: 1px solid #cbd5e1; border-radius: 6px; }}
  textarea {{ width: 100%; min-height: 44px; box-sizing: border-box; }}
  details {{ margin-top: 8px; font-size: 0.85rem; }}
  summary {{ cursor: pointer; color: #334155; }}
  .evidence-block {{ white-space: pre-wrap; background: #f8fafc; border-radius: 6px; padding: 8px; margin-top: 6px; }}
  .actions {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; align-items: center; }}
  .decision {{ font-weight: 700; }}
  .decision-record {{ color: #047857; }}
  .decision-dismiss {{ color: #b91c1c; }}
  .decision-later {{ color: #92400e; }}
  .card.modified {{ border-color: #93c5fd; }}
</style>
</head>
<body>
<header>
  <h1>協調記録プロトタイプ: {safe_date} <span style="font-weight:400">/ {safe_run_label}</span></h1>
  <div class="toolbar">
    <button id="downloadBtn" class="primary">フィードバックJSONをダウンロード</button>
    <button id="resetBtn" class="danger">この画面の編集をリセット</button>
    <span id="savedLabel" class="muted"></span>
    <span id="progress" class="progress"></span>
  </div>
  <div class="muted">ローカル試作です。プランナーDBや activity_logs には書き込みません。編集はブラウザの localStorage に保存されます。</div>
</header>
<main id="root"></main>
<script id="bootstrap" type="application/json">{template}</script>
<script>
(() => {{
  const data = JSON.parse(document.getElementById('bootstrap').textContent);
  const storageKey = `activity-collab-prototype:${{data.run_label}}:${{data.date}}`;
  const cardsById = Object.fromEntries(data.cards.map(card => [card.candidate_id, card]));
  const categoryChoices = Array.from(new Set([
    ...data.categories,
    ...data.cards.map(card => card.primary_activity.category).filter(Boolean)
  ]));

  function clone(v) {{ return JSON.parse(JSON.stringify(v)); }}
  function initialCardState(card) {{
    return {{
      primary_category: card.primary_activity.category,
      primary_title: card.primary_activity.title,
      concurrent_activities: clone(card.concurrent_activities || []),
      background_info: clone(card.background_info || []),
      decision: 'later',
      recalled_text: ''
    }};
  }}
  function initialState() {{
    const cards = {{}};
    for (const card of data.cards) cards[card.candidate_id] = initialCardState(card);
    return {{
      cards,
      metrics: {{
        primary_changes: 0,
        swaps: 0,
        concurrent_added: 0,
        concurrent_removed: 0,
        background_added: 0,
        background_removed: 0
      }}
    }};
  }}
  function loadState() {{
    try {{
      const raw = localStorage.getItem(storageKey);
      if (raw) {{
        const parsed = JSON.parse(raw);
        if (parsed && parsed.cards && parsed.metrics
          && data.cards.every(card => parsed.cards[card.candidate_id])) return parsed;
      }}
    }} catch (e) {{ console.warn(e); }}
    return initialState();
  }}
  function saveState() {{
    try {{
      localStorage.setItem(storageKey, JSON.stringify(state));
      document.getElementById('savedLabel').textContent = '保存済み ' + new Date().toLocaleTimeString();
    }} catch (e) {{ console.warn(e); }}
  }}
  function isModified(card, cardState) {{
    const initial = initialCardState(card);
    return cardState.primary_title !== initial.primary_title
      || cardState.primary_category !== initial.primary_category
      || JSON.stringify(cardState.concurrent_activities.map(a => a.label)) !== JSON.stringify(initial.concurrent_activities.map(a => a.label))
      || JSON.stringify(cardState.background_info.map(a => a.label)) !== JSON.stringify(initial.background_info.map(a => a.label));
  }}
  function updateProgress() {{
    const total = data.cards.length;
    const decided = data.cards.filter(card => state.cards[card.candidate_id].decision !== 'later').length;
    document.getElementById('progress').textContent = `確認済み ${{decided}} / ${{total}}`;
  }}
  function el(tag, className, text) {{
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }}
  function confidenceLabel(value) {{
    return value === 'high' ? '確かさ: 高' : (value === 'medium' ? '確かさ: 中' : '確かさ: 低');
  }}
  function evidenceText(evidence) {{
    const lines = [];
    const screens = Array.isArray(evidence.screens) && evidence.screens.length
      ? evidence.screens : (evidence.screen ? [evidence.screen] : []);
    if (screens.length) {{
      for (const screen of screens) {{
        lines.push(`画面要約 (${{screen.observed_at ? screen.observed_at.slice(11,16) : '-'}} / 差 ${{screen.distance_minutes}}分): ${{screen.category || '不明'}} / ${{screen.summary || ''}}`);
      }}
    }} else {{
      lines.push('画面要約: なし');
    }}
    const pcs = Array.isArray(evidence.pcs) && evidence.pcs.length
      ? evidence.pcs : (evidence.pc ? [evidence.pc] : []);
    for (const pc of pcs) {{
      const states = Object.entries(pc.state_seconds || {{}}).filter(([_, v]) => v > 0).map(([k, v]) => `${{k}}=${{Math.round(v)}}s`).join(', ');
      lines.push(`PC状態 (${{pc.observed_at ? pc.observed_at.slice(11,16) : '-'}}): ${{pc.state || 'unknown'}} / アプリ: ${{pc.app_name || '-'}} / 5分窓: ${{states}}`);
    }}
    const cameras = Array.isArray(evidence.cameras) && evidence.cameras.length
      ? evidence.cameras : (evidence.camera ? [evidence.camera] : []);
    for (const camera of cameras) {{
      lines.push(`カメラ（単発観測 ${{camera.observed_at ? camera.observed_at.slice(11,16) : '-'}}）: 在席=${{camera.person_present}} / 使用中=${{JSON.stringify(camera.in_use_objects || [])}} / object_use=${{JSON.stringify(camera.object_use || {{}})}}`);
    }}
    if (evidence.unknowns && evidence.unknowns.length) {{
      lines.push('不明・注意: ' + evidence.unknowns.join(' / '));
    }}
    return lines.join('\\n');
  }}
  function applyQuickChoice(card, cardState, choice) {{
    if (choice.action === 'dismiss') {{
      cardState.decision = 'dismiss';
    }} else if (choice.action === 'set_category' || choice.action === 'accept_screen') {{
      cardState.primary_category = choice.category;
      cardState.primary_title = choice.category;
      state.metrics.primary_changes += 1;
    }}
    saveState();
    render();
  }}
  function swapToPrimary(card, cardState, index) {{
    const item = cardState.concurrent_activities[index];
    if (!item) return;
    const oldTitle = cardState.primary_title;
    cardState.concurrent_activities.splice(index, 1);
    if (oldTitle) {{
      cardState.concurrent_activities.push({{ label: oldTitle, source: 'primary_swap', removable: true }});
    }}
    cardState.primary_title = item.label;
    cardState.primary_category = categoryChoices.includes(item.label) ? item.label : null;
    state.metrics.swaps += 1;
    saveState();
    render();
  }}
  function renderCard(card) {{
    const cardState = state.cards[card.candidate_id];
    const section = el('section', 'card' + (isModified(card, cardState) ? ' modified' : ''));
    const header = el('div', 'card-header');
    header.appendChild(el('span', 'time', card.time_label));
    header.appendChild(el('span', 'badge conf-' + card.confidence, confidenceLabel(card.confidence)));
    if (card.status) {{
      header.appendChild(el('span', 'muted', card.status));
    }}
    if (cardState.decision !== 'later') {{
      header.appendChild(el('span', 'decision decision-' + cardState.decision, cardState.decision === 'record' ? '記録する' : '違う'));
    }}
    section.appendChild(header);
    section.appendChild(el('div', 'headline', card.headline));

    const primarySection = el('div', 'section');
    primarySection.appendChild(el('div', 'section-title', '主活動'));
    const primaryRow = el('div', 'row');
    const select = document.createElement('select');
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = card.primary_activity.is_placeholder ? `未確定（${{card.primary_activity.title}}）` : '未選択';
    select.appendChild(noneOpt);
    for (const category of categoryChoices) {{
      const opt = document.createElement('option');
      opt.value = category;
      opt.textContent = category;
      select.appendChild(opt);
    }}
    select.value = cardState.primary_category || '';
    select.addEventListener('change', () => {{
      cardState.primary_category = select.value || null;
      cardState.primary_title = select.value || '未確定';
      state.metrics.primary_changes += 1;
      saveState(); render();
    }});
    primaryRow.appendChild(select);
    if (cardState.primary_title && !cardState.primary_category) {{
      primaryRow.appendChild(el('span', 'muted', `現在の主活動: ${{cardState.primary_title}}`));
    }}
    primarySection.appendChild(primaryRow);
    if (card.quick_choices && card.quick_choices.length) {{
      const quickRow = el('div', 'row');
      quickRow.style.marginTop = '6px';
      for (const choice of card.quick_choices) {{
        const btn = el('button', 'chip', choice.label);
        btn.addEventListener('click', () => applyQuickChoice(card, cardState, choice));
        quickRow.appendChild(btn);
      }}
      primarySection.appendChild(quickRow);
    }}
    section.appendChild(primarySection);

    const concurrentSection = el('div', 'section');
    concurrentSection.appendChild(el('div', 'section-title', '並行活動（時間集計は主活動と別枠）'));
    const concurrentRow = el('div', 'row');
    cardState.concurrent_activities.forEach((item, index) => {{
      const chip = el('span', 'chip');
      chip.appendChild(el('span', '', item.label));
      const swap = el('button', '', '主活動にする');
      swap.addEventListener('click', () => swapToPrimary(card, cardState, index));
      const remove = el('button', '', '×');
      remove.addEventListener('click', () => {{
        cardState.concurrent_activities.splice(index, 1);
        state.metrics.concurrent_removed += 1;
        saveState(); render();
      }});
      chip.append(swap, remove);
      concurrentRow.appendChild(chip);
    }});
    if (!cardState.concurrent_activities.length) {{
      concurrentRow.appendChild(el('span', 'muted', 'なし'));
    }}
    concurrentSection.appendChild(concurrentRow);
    const addConcurrentRow = el('div', 'row');
    addConcurrentRow.style.marginTop = '6px';
    const concurrentInput = document.createElement('input');
    concurrentInput.type = 'text';
    concurrentInput.placeholder = '並行活動を追加（例: タブレット操作）';
    const addConcurrentBtn = el('button', '', '追加');
    addConcurrentBtn.addEventListener('click', () => {{
      const text = concurrentInput.value.trim();
      if (!text) return;
      cardState.concurrent_activities.push({{ label: text, source: 'manual', removable: true }});
      state.metrics.concurrent_added += 1;
      saveState(); render();
    }});
    addConcurrentRow.append(concurrentInput, addConcurrentBtn);
    concurrentSection.appendChild(addConcurrentRow);
    section.appendChild(concurrentSection);

    const bgSection = el('div', 'section');
    bgSection.appendChild(el('div', 'section-title', '背景情報（時間集計に含めない）'));
    const bgRow = el('div', 'row');
    cardState.background_info.forEach((item, index) => {{
      const chip = el('span', 'chip');
      chip.appendChild(el('span', '', item.label));
      const remove = el('button', '', '×');
      remove.addEventListener('click', () => {{
        cardState.background_info.splice(index, 1);
        state.metrics.background_removed += 1;
        saveState(); render();
      }});
      chip.appendChild(remove);
      bgRow.appendChild(chip);
    }});
    if (!cardState.background_info.length) bgRow.appendChild(el('span', 'muted', 'なし'));
    bgSection.appendChild(bgRow);
    const addBgRow = el('div', 'row');
    addBgRow.style.marginTop = '6px';
    const bgInput = document.createElement('input');
    bgInput.type = 'text';
    bgInput.placeholder = '背景情報を追加（例: YouTube BGM）';
    const addBgBtn = el('button', '', '追加');
    addBgBtn.addEventListener('click', () => {{
      const text = bgInput.value.trim();
      if (!text) return;
      cardState.background_info.push({{ label: text, source: 'manual', removable: true }});
      state.metrics.background_added += 1;
      saveState(); render();
    }});
    addBgRow.append(bgInput, addBgBtn);
    bgSection.appendChild(addBgRow);
    section.appendChild(bgSection);

    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = '根拠と不明点を表示';
    const block = el('div', 'evidence-block', evidenceText(card.evidence));
    details.append(summary, block);
    section.appendChild(details);

    const recalledSection = el('div', 'section');
    recalledSection.appendChild(el('div', 'section-title', '候補を見て思い出した活動・補足'));
    const recalled = document.createElement('textarea');
    recalled.value = cardState.recalled_text || '';
    recalled.addEventListener('input', () => {{
      cardState.recalled_text = recalled.value;
      saveState();
    }});
    recalledSection.appendChild(recalled);
    section.appendChild(recalledSection);

    const actions = el('div', 'actions');
    for (const [value, label] of [['record', '記録する'], ['dismiss', '違う'], ['later', 'あとで']]) {{
      const btn = el('button', value === 'record' ? 'primary' : '', label);
      btn.addEventListener('click', () => {{
        cardState.decision = value;
        saveState(); render();
      }});
      actions.appendChild(btn);
    }}
    actions.appendChild(el('span', 'muted', '※この試作では確定してもDBに書き込みません'));
    section.appendChild(actions);
    return section;
  }}
  function render() {{
    const root = document.getElementById('root');
    root.textContent = '';
    for (const card of data.cards) root.appendChild(renderCard(card));
    updateProgress();
  }}
  function buildFeedback() {{
    const metrics = clone(state.metrics);
    metrics.cards_total = data.cards.length;
    metrics.cards_modified = data.cards.filter(card => isModified(card, state.cards[card.candidate_id])).length;
    metrics.decisions = {{ record: 0, dismiss: 0, later: 0 }};
    metrics.recalled_texts = 0;
    for (const card of data.cards) {{
      const cardState = state.cards[card.candidate_id];
      metrics.decisions[cardState.decision] = (metrics.decisions[cardState.decision] || 0) + 1;
      if ((cardState.recalled_text || '').trim()) metrics.recalled_texts += 1;
    }}
    return {{
      run_label: data.run_label,
      date: data.date,
      generated_at: new Date().toISOString(),
      metrics,
      initial_cards: data.cards,
      user_cards: state.cards
    }};
  }}
  document.getElementById('downloadBtn').addEventListener('click', () => {{
    const blob = new Blob([JSON.stringify(buildFeedback(), null, 2)], {{ type: 'application/json' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `collaborative-feedback-${{data.date}}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }});
  document.getElementById('resetBtn').addEventListener('click', () => {{
    localStorage.removeItem(storageKey);
    state = initialState();
    saveState();
    render();
  }});
  let state = loadState();
  render();
}})();
</script>
</body>
</html>
"""


def generate_collaborative_prototype(
    *,
    run_dir: Path,
    day: str,
    shadow_path: Path | None = None,
    output_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Generate Stage 4 prototype JSON/HTML from Stage 3 shadow output."""
    run_dir = Path(run_dir)
    source = (
        Path(shadow_path)
        if shadow_path
        else run_dir / "shadow" / day / "shadow_recommendations.json"
    )
    document = json.loads(source.read_text(encoding="utf-8"))
    cards = build_candidate_cards(document)
    categories = load_category_options(db_path)
    target_dir = (
        Path(output_dir) if output_dir else run_dir / "prototype" / day
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    cards_path = target_dir / "candidate_cards.json"
    html_path = target_dir / "collaborative_recording.html"
    cards_path.write_text(
        json.dumps(
            {
                "run_label": run_dir.name,
                "date": day,
                "source_shadow": str(source),
                "categories": categories,
                "cards": cards,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    html_path.write_text(
        render_prototype_html(
            run_label=run_dir.name,
            date=day,
            cards=cards,
            categories=categories,
        ),
        encoding="utf-8",
    )
    return {
        "cards": cards,
        "cards_path": str(cards_path),
        "html_path": str(html_path),
    }
