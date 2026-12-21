"""Deterministic morning-focus context gathering.

All inputs are read-only and local. Missing or unavailable optional sources
produce empty context so one absent source never blocks the morning focus.
No LLM is called here.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable

from obsidian_ai_hub.daily_interview.context import collect_recent_interactions
from obsidian_ai_hub.day_context import service as day_context_service
from obsidian_ai_hub.utils import reader
from obsidian_ai_hub.utils.daily_note_context import (
    extract_section_body,
    section_has_user_content,
    strip_context_lines,
    strip_html_comment_lines,
)
from obsidian_ai_hub.utils.vault_files import read_vault_file, resolve_vault_dir

logger = logging.getLogger(__name__)

TODAY_GOAL_HEADER = "## 🚩今日の目標"
MAX_SECTION_CHARS = 1600
MAX_RECENT_DAY_CHARS = 500
MAX_INTERVIEW_CHARS = 1000
MAX_VAULT_FILE_CHARS = 2500
MAX_HEALTH_CHARS = 1200
MAX_LINE_CHARS = 3000
MAX_SUMMARY_CHARS = 1600
MAX_TODO_CHARS = 800

_TODAY_KEYWORDS = (
    "今日の目標",
    "今日の予定",
    "今日のタスク",
    "メモ",
    "気づき",
    "振り返り",
    "日次インタビュー",
)
_RECENT_KEYWORDS = ("メモ", "気づき", "振り返り", "日次インタビュー")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE_RE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
_PLACEHOLDER_RE = re.compile(r"^[-*]\s*\[\s*\]\s*$")


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    return text[end + 4 :]


def _strip_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text or "")


def _is_ignorable_line(stripped: str) -> bool:
    if not stripped:
        return True
    if stripped.startswith("<!--") and stripped.endswith("-->"):
        return True
    if _PLACEHOLDER_RE.match(stripped):
        return True
    return False


def has_user_written_goal(note_text: str) -> bool:
    """True when ``## 🚩今日の目標`` contains anything written by the user."""
    if not note_text:
        return False
    body = extract_section_body(note_text, TODAY_GOAL_HEADER)
    if not body:
        return False
    return section_has_user_content(body)


def extract_daily_note_sections(
    note_text: str,
    keywords: Iterable[str],
    *,
    max_chars: int = MAX_SECTION_CHARS,
) -> str:
    """Return user-relevant sections of a daily note, length-limited."""
    if not note_text:
        return ""
    keyword_tuple = tuple(keywords)
    body = strip_context_lines(
        _strip_code_fences(_strip_frontmatter(note_text))
    )
    blocks: list[str] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_heading, current_lines
        if current_heading and current_lines:
            blocks.append(current_heading + "\n" + "\n".join(current_lines))
        current_heading = None
        current_lines = []

    for raw in body.splitlines():
        heading = _HEADING_RE.match(raw)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level <= 2:
                flush()
                if any(keyword in title for keyword in keyword_tuple):
                    current_heading = raw.strip()
                else:
                    current_heading = None
                continue
            if current_heading:
                current_lines.append(raw.strip())
            continue
        if current_heading is None:
            continue
        stripped = raw.strip()
        if _is_ignorable_line(stripped):
            continue
        current_lines.append(raw.rstrip())
    flush()
    return _truncate("\n\n".join(blocks), max_chars)


def _read_existing(path: Any) -> str:
    try:
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Skipping unreadable note %s: %s", path, exc)
        return ""


def _frontmatter_state(note_text: str) -> str:
    """Return the note's sleep/mood frontmatter fields as one short line."""
    if not note_text or not note_text.startswith("---"):
        return ""
    end = note_text.find("\n---", 3)
    if end == -1:
        return ""
    values: list[str] = []
    for raw in note_text[3:end].splitlines():
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not value:
            continue
        if key == "sleep":
            values.append(f"睡眠: {value}")
        elif key == "mood":
            values.append(f"気分: {value}")
    return " / ".join(values)


def _read_daily_note(day: date) -> str:
    return _read_existing(reader.get_daily_note_path(day))


def _format_timeline(day: date) -> str:
    try:
        payload = day_context_service.build_day_timeline(day, max_items=30)
    except (sqlite3.Error, OSError, ValueError, KeyError) as exc:
        logger.warning("Skipping %s timeline: %s", day, exc)
        return ""
    events = list((payload or {}).get("events") or [])
    if not events:
        return ""
    lines = []
    for event in events:
        start = str(event.get("start_at") or "")
        end = str(event.get("end_at") or "")
        start_t = start[11:16] if len(start) >= 16 else start
        end_t = end[11:16] if len(end) >= 16 else end
        if start_t and end_t and end_t != start_t:
            time_text = f"{start_t}〜{end_t}"
        else:
            time_text = start_t
        title = str(event.get("title") or "").strip()
        detail = str(event.get("detail") or "").strip()
        parts = [part for part in (time_text, title) if part]
        line = "- " + " ".join(parts)
        if detail:
            line += f"（{detail}）"
        lines.append(line)
    return _truncate("\n".join(lines), MAX_SECTION_CHARS)


def _format_recent_notes(target_date: date) -> str:
    entries: list[str] = []
    for offset in range(2, 8):
        day = target_date - timedelta(days=offset)
        note = _read_daily_note(day)
        excerpt = extract_daily_note_sections(
            note, _RECENT_KEYWORDS, max_chars=MAX_RECENT_DAY_CHARS
        )
        if excerpt:
            entries.append(f"### {day.isoformat()}\n{excerpt}")
    return _truncate("\n\n".join(entries), MAX_SECTION_CHARS * 2)


def _format_summary(period_type: str, period_key: str, *, limit: int) -> str:
    try:
        from obsidian_ai_hub.line_notification.builder import (
            WEEK_KIND_LABELS,
            format_summary_for_line,
        )
        from obsidian_ai_hub.summary import store as summary_store

        record = summary_store.get_summary_by_period(period_type, period_key)
        if not record:
            return ""
        labels = None
        if period_type == "week":
            labels = WEEK_KIND_LABELS
        elif period_type == "month":
            labels = [
                ("highlights", "ハイライト"),
                ("progress", "目標・プロジェクトの前進"),
                ("changes", "前月からの変化"),
                ("learnings", "学び・整理"),
                ("reflections", "反省・気づき"),
                ("patterns", "パターン・傾向"),
                ("gratitude", "感謝"),
            ]
        return _truncate(format_summary_for_line(record, kind_labels=labels), limit)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Skipping %s summary %s: %s", period_type, period_key, exc)
        return ""


def _week_key(day: date) -> str:
    iso_year, iso_week, _ = day.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def _format_interviews(target_date: date) -> str:
    from obsidian_ai_hub.database import get_db_connection

    conn = None
    try:
        conn = get_db_connection()
        _questions, answers = collect_recent_interactions(target_date, conn)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        logger.warning("Skipping recent daily-interview answers: %s", exc)
        return ""
    finally:
        if conn is not None:
            conn.close()
    if not answers:
        return ""
    lines = [
        f"- {item.get('date', '')}: 質問: {item.get('prompt', '')} ／ 回答: {item.get('answer', '')}"
        for item in answers
    ]
    return _truncate("\n".join(lines), MAX_INTERVIEW_CHARS)


def _format_memories() -> str:
    try:
        from obsidian_ai_hub import memory

        pack = memory.compile_context("make-target")
        return _truncate(str(pack.get("context") or ""), MAX_VAULT_FILE_CHARS)
    except Exception as exc:  # existing best-effort context behavior
        logger.warning("Skipping approved memory context: %s", exc)
        return ""


def _format_coach() -> str:
    from obsidian_ai_hub.coach.store import CoachStore
    from obsidian_ai_hub.database import get_db_connection

    conn = None
    try:
        conn = get_db_connection()
        store = CoachStore()
        goals = store.list_goals(conn, status="active")
        lines: list[str] = []
        for goal in goals:
            focus = store.get_active_focus_for_goal(conn, goal["goal_id"])
            latest = store.get_latest_reflection_for_goal(conn, goal["goal_id"])
            chunk = [f"- Goal: {goal.get('statement') or ''}（理由: {goal.get('reason') or ''}）"]
            if focus:
                chunk.append(f"  - 現在のFocus: {focus.get('name') or ''}")
            if latest:
                reflection_parts = []
                for label, key in (
                    ("できたこと", "worked_well"),
                    ("難しさ", "difficult_reason"),
                    ("気づき", "learnings"),
                    ("次週", "next_week_scope"),
                ):
                    value = str(latest.get(key) or "").strip()
                    if value:
                        reflection_parts.append(f"{label}: {value}")
                if reflection_parts:
                    chunk.append(
                        f"  - Reflection({latest.get('iso_week_monday') or ''}): "
                        + " ／ ".join(reflection_parts)
                    )
            lines.append("\n".join(chunk))
        return _truncate("\n".join(lines), MAX_SUMMARY_CHARS)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        logger.warning("Skipping coach context: %s", exc)
        return ""
    finally:
        if conn is not None:
            conn.close()


def _format_ai_vault(target_date: date) -> str:
    try:
        base = resolve_vault_dir("ai")
    except (KeyError, ValueError, OSError) as exc:
        logger.warning("Skipping AI Vault context; vault not available: %s", exc)
        return ""
    parts: list[str] = []
    for relative in ("observer/index.md", "observer/understanding.md"):
        try:
            raw = read_vault_file(relative, vault_id="ai", actor="human").raw
            text = raw.decode("utf-8", errors="replace")
        except (FileNotFoundError, ValueError, PermissionError, OSError):
            continue
        text = _truncate(text, MAX_VAULT_FILE_CHARS)
        if text:
            parts.append(f"### {relative}\n{text}")
    daily_dir = base / "observer" / "daily"
    if daily_dir.is_dir():
        candidates = sorted(
            p for p in daily_dir.glob("*.md") if p.stem <= target_date.isoformat()
        )
        for path in candidates[-2:]:
            relative = f"observer/daily/{path.name}"
            try:
                raw = read_vault_file(relative, vault_id="ai", actor="human").raw
                text = _truncate(raw.decode("utf-8", errors="replace"), 1200)
            except (FileNotFoundError, ValueError, PermissionError, OSError):
                continue
            if text:
                parts.append(f"### {relative}\n{text}")
    return _truncate("\n\n".join(parts), MAX_VAULT_FILE_CHARS * 2)


def _format_health(target_date: date) -> str:
    from obsidian_ai_hub.healthcare.metrics import CURATED_METRICS, daily_values_for_metric
    from obsidian_ai_hub.healthcare.store import get_healthcare_db_connection

    start = target_date - timedelta(days=7)
    end = target_date - timedelta(days=1)
    try:
        conn = get_healthcare_db_connection()
    except (RuntimeError, OSError, sqlite3.Error) as exc:
        logger.warning("Skipping health context: %s", exc)
        return ""
    try:
        lines: list[str] = []
        for metric in CURATED_METRICS:
            daily = daily_values_for_metric(
                conn, metric, start.isoformat(), end.isoformat()
            )
            if not daily:
                continue
            recent = sorted(daily.items())[-7:]
            values = ", ".join(f"{day[5:]}={round(value, 1)}" for day, value in recent)
            lines.append(f"- {metric['label']}({metric['unit']}): {values}")
        return _truncate("\n".join(lines), MAX_HEALTH_CHARS)
    except (sqlite3.Error, ValueError, KeyError) as exc:
        logger.warning("Skipping health metrics: %s", exc)
        return ""
    finally:
        conn.close()


def _format_line(target_date: date) -> str:
    from obsidian_ai_hub.line.tools import recent_messages

    since = (target_date - timedelta(days=7)).isoformat()
    try:
        result = recent_messages(
            since=since, until=target_date.isoformat(), limit=40
        )
    except (sqlite3.Error, ValueError) as exc:
        logger.warning("Skipping LINE context: %s", exc)
        return ""
    messages = result.get("messages") or []
    if not messages:
        return ""
    lines = []
    for msg in messages:
        sent_at = str(msg.get("sent_at") or "")[:16].replace("T", " ")
        room = str(msg.get("room") or "")
        speaker = str(msg.get("speaker") or "")
        if not speaker:
            speaker = "自分" if msg.get("side") == "me" else "相手"
        text = str(msg.get("text") or "").strip()
        if not text and msg.get("kind") and msg.get("kind") != "text":
            text = f"（{msg.get('kind')}）"
        lines.append(f"- {sent_at} [{room}] {speaker}: {text}")
    return _truncate("\n".join(lines), MAX_LINE_CHARS)


def _format_people() -> str:
    try:
        from obsidian_ai_hub.web.services.people import list_people

        rows = list_people()
    except (sqlite3.Error, OSError, ValueError, KeyError) as exc:
        logger.warning("Skipping people list: %s", exc)
        return ""
    names = [str(row.get("display_name") or "").strip() for row in rows]
    names = [name for name in names if name]
    if not names:
        return ""
    return _truncate("登録済み人物名: " + "、".join(names[:50]), 600)


def _format_todo() -> str:
    try:
        from obsidian_ai_hub.web.services import todo as todo_service

        data = todo_service.get_todo(actor="human")
    except (LookupError, OSError, ValueError, KeyError, PermissionError, FileNotFoundError) as exc:
        logger.warning("Skipping ToDo note context: %s", exc)
        return ""
    lines: list[str] = []
    for section in data.get("sections") or []:
        items = [item for item in section.get("items") or [] if not item.get("checked")]
        if not items:
            continue
        lines.append(f"- {section.get('heading') or ''}")
        for item in items[:20]:
            text = str(item.get("text") or "").strip()
            if text:
                lines.append(f"  - {text}")
    return _truncate("\n".join(lines), MAX_TODO_CHARS)


def _format_weekly_note(target_date: date) -> str:
    try:
        path = reader.get_weekly_note_path(target_date)
    except (AttributeError, OSError, ValueError):
        return ""
    text = _read_existing(path)
    if not text:
        return ""
    return _truncate(strip_context_lines(text), MAX_SUMMARY_CHARS)


@dataclass
class MorningFocusContext:
    target_date: date
    today_note: str = ""
    yesterday_note: str = ""
    recent_notes: str = ""
    today_timeline: str = ""
    yesterday_timeline: str = ""
    todo: str = ""
    yesterday_summary: str = ""
    weekly_summary: str = ""
    monthly_summary: str = ""
    weekly_note: str = ""
    interviews: str = ""
    long_term_memories: str = ""
    coach: str = ""
    ai_vault: str = ""
    health: str = ""
    line: str = ""
    people: str = ""
    todays_schedule: str = ""
    todays_task: str = ""

    def has_material(self) -> bool:
        values = (
            self.today_note,
            self.yesterday_note,
            self.recent_notes,
            self.today_timeline,
            self.yesterday_timeline,
            self.todo,
            self.yesterday_summary,
            self.weekly_summary,
            self.monthly_summary,
            self.weekly_note,
            self.interviews,
            self.long_term_memories,
            self.coach,
            self.ai_vault,
            self.health,
            self.line,
            self.people,
        )
        for value in values:
            if not value:
                continue
            for line in value.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith("<!--") and stripped.endswith("-->"):
                    continue
                return True
        return False

    def render_sections(self) -> str:
        sections: list[tuple[str, str]] = [
            ("今日のデイリーノート（ユーザー記述）", self.today_note),
            ("昨日のデイリーノート（ユーザー記述）", self.yesterday_note),
            ("直近7日の日記（抜粋）", self.recent_notes),
            ("今日のタイムライン（予定・確定ログ・活動）", self.today_timeline),
            ("昨日のタイムライン（予定・確定ログ・活動）", self.yesterday_timeline),
            ("ToDo（未完了）", self.todo),
            ("昨日のサマリ", self.yesterday_summary),
            ("今週のサマリ", self.weekly_summary),
            ("今月のサマリ", self.monthly_summary),
            ("今週のウィークリーノート", self.weekly_note),
            ("直近3日の日次インタビュー回答", self.interviews),
            ("承認済み長期メモリ（本人の明示）", self.long_term_memories),
            ("CoachのGoal / Focus / Reflection", self.coach),
            ("AI Vaultの観察・理解（仮説を含む）", self.ai_vault),
            ("健康データ（内部判断用・文面に数値を出さない）", self.health),
            ("直近7日のLINE会話（明示的な約束・未返信の質問の確認用）", self.line),
            ("登録済み人物名", self.people),
        ]
        rendered = []
        for title, value in sections:
            body = _truncate(strip_html_comment_lines(value), 4000)
            rendered.append(f"【{title}】\n{body or '(なし)'}")
        return "\n\n".join(rendered)

    def legacy_prompt_values(self) -> dict[str, str]:
        return {
            "today": self.target_date.isoformat(),
            "todays_weekday": self.target_date.strftime("%A"),
            "morning_context": self.render_sections(),
            "todays_schedule": self.todays_schedule or "(なし)",
            "todays_task": self.todays_task or "(なし)",
            "daily_context": self.recent_notes or "(なし)",
            "weekly_note": self.weekly_note or "(なし)",
            "long_term_memories": self.long_term_memories or "(なし)",
        }


def build_morning_focus_context(target_date: date) -> MorningFocusContext:
    """Gather the full morning-focus context for *target_date* (JST)."""
    yesterday = target_date - timedelta(days=1)
    today_raw = _read_daily_note(target_date)
    yesterday_raw = _read_daily_note(yesterday)

    today_stripped = strip_context_lines(
        _strip_code_fences(_strip_frontmatter(today_raw))
    )
    todays_schedule = extract_section_body(today_stripped, "## 📅 今日の予定")
    todays_task = extract_section_body(today_stripped, "## ✅ 今日のタスク")
    if not todays_task:
        todays_task = extract_section_body(today_stripped, "## ✅今日のタスク")

    week_key = _week_key(target_date)
    prev_week_key = _week_key(target_date - timedelta(days=7))
    weekly_parts = [
        part
        for part in (
            _format_summary("week", prev_week_key, limit=900),
            _format_summary("week", week_key, limit=900),
        )
        if part
    ]
    previous_month_day = target_date.replace(day=1) - timedelta(days=1)
    month_keys = [
        previous_month_day.strftime("%Y-%m"),
        target_date.strftime("%Y-%m"),
    ]
    monthly_parts: list[str] = []
    for key in dict.fromkeys(month_keys):
        part = _format_summary("month", key, limit=900)
        if part:
            monthly_parts.append(part)

    today_excerpt = extract_daily_note_sections(today_raw, _TODAY_KEYWORDS)
    yesterday_excerpt = extract_daily_note_sections(yesterday_raw, _TODAY_KEYWORDS)
    today_state = _frontmatter_state(today_raw)
    yesterday_state = _frontmatter_state(yesterday_raw)
    if today_state:
        today_excerpt = f"今日の状態: {today_state}\n{today_excerpt}".strip()
    if yesterday_state:
        yesterday_excerpt = f"昨日の状態: {yesterday_state}\n{yesterday_excerpt}".strip()

    return MorningFocusContext(
        target_date=target_date,
        today_note=today_excerpt,
        yesterday_note=yesterday_excerpt,
        recent_notes=_format_recent_notes(target_date),
        today_timeline=_format_timeline(target_date),
        yesterday_timeline=_format_timeline(yesterday),
        todo=_format_todo(),
        yesterday_summary=_format_summary(
            "day", yesterday.isoformat(), limit=MAX_SUMMARY_CHARS
        ),
        weekly_summary=_truncate("\n".join(weekly_parts), MAX_SUMMARY_CHARS),
        monthly_summary=_truncate("\n".join(monthly_parts), MAX_SUMMARY_CHARS),
        weekly_note=_format_weekly_note(target_date),
        interviews=_format_interviews(target_date),
        long_term_memories=_format_memories(),
        coach=_format_coach(),
        ai_vault=_format_ai_vault(target_date),
        health=_format_health(target_date),
        line=_format_line(target_date),
        people=_format_people(),
        todays_schedule=todays_schedule,
        todays_task=todays_task,
    )
