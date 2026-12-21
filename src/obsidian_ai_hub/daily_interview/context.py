"""Context pack for daily interview question generation.

The pack contains only today's observable context: the Step 0 day timeline,
the user-authored sections of today's daily note, and the questions/answers
from recent daily interviews. Approved long-term memories and people data are
deliberately excluded.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.utils import reader
from obsidian_ai_hub.utils.daily_note_context import strip_context_lines

from obsidian_ai_hub.daily_interview.models import (
    DISPLAY_TYPE,
    coerce_target_date,
    format_answer_display,
    parse_target_date_from_checkpoint,
)

logger = logging.getLogger(__name__)

TIMELINE_MAX_ITEMS = 30
DAILY_NOTE_MAX_CHARS = 4000
RECENT_QUESTIONS_DAYS = 7
RECENT_ANSWERS_DAYS = 3
RECENT_RUNS_LIMIT = 50

DAILY_INTERVIEW_SECTION_KEYWORD = "日次インタビュー"
DAILY_NOTE_SECTION_KEYWORDS = (
    "今日の目標",
    "今日のタスク",
    "メモ",
    "今日の気づき・振り返り",
    "気づき",
    "振り返り",
)

_HEADING_RE = re.compile(r"^(#{1,6})\s*(.*)$")
_FENCE_RE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)


@dataclass
class DailyInterviewContext:
    """Validated inputs for one daily interview generation."""

    target_date: date
    day_timeline: list[dict[str, Any]] = field(default_factory=list)
    daily_note: str = ""
    recent_questions: list[dict[str, str]] = field(default_factory=list)
    recent_answers: list[dict[str, str]] = field(default_factory=list)

    @property
    def day_timeline_text(self) -> str:
        return render_day_timeline(self.day_timeline)

    @property
    def recent_interviews(self) -> str:
        return render_recent_interviews(self.recent_questions, self.recent_answers)

    def is_empty(self) -> bool:
        """True when there is no usable context to ask about.

        Recent questions alone do not make context: without a timeline, note
        excerpt, or recent answer there is nothing to ground a question in.
        """
        return not self.day_timeline and not self.daily_note and not self.recent_answers


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    return text[end + 4 :]


def _strip_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text)


def extract_daily_note_excerpt(
    note_text: str, *, max_chars: int = DAILY_NOTE_MAX_CHARS
) -> str:
    """Return the user-authored sections of a daily note, length-limited.

    ``aihub-context`` lines and the generated daily interview section are
    excluded.
    """
    if not note_text:
        return ""
    body = strip_context_lines(
        _strip_code_fences(_strip_frontmatter(note_text))
    )
    collected: list[str] = []
    in_section = False
    for raw in body.splitlines():
        heading = _HEADING_RE.match(raw)
        if heading:
            level = len(heading.group(1))
            if level <= 2:
                title = heading.group(2).strip()
                if DAILY_INTERVIEW_SECTION_KEYWORD in title:
                    in_section = False
                else:
                    in_section = any(
                        keyword in title for keyword in DAILY_NOTE_SECTION_KEYWORDS
                    )
                if in_section:
                    collected.append(raw)
                continue
        if in_section:
            collected.append(raw)

    excerpt = "\n".join(collected).strip()
    if max_chars > 0 and len(excerpt) > max_chars:
        excerpt = excerpt[: max_chars - 1].rstrip() + "…"
    return excerpt


def read_daily_note_excerpt(target_date: date) -> str:
    """Read *target_date*'s daily note and return its user-written excerpt."""
    path = reader.get_daily_note_path(target_date)
    if not path.exists():
        return ""
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Failed to read daily note for %s: %s", target_date, exc)
        return ""
    return extract_daily_note_excerpt(content)


def _time_part(value: object) -> str:
    text = str(value or "")
    if len(text) >= 16 and "T" in text:
        return text[11:16]
    return text


def render_day_timeline(events: list[dict[str, Any]]) -> str:
    if not events:
        return "(なし)"
    lines: list[str] = []
    for event in events:
        start = _time_part(event.get("start_at"))
        end = _time_part(event.get("end_at"))
        if start and end and end != start:
            range_text = f"{start}〜{end}"
        else:
            range_text = start
        kind = event.get("kind") or event.get("source") or ""
        title = str(event.get("title") or "").strip()
        detail = str(event.get("detail") or "").strip()
        parts = [part for part in (range_text, f"[{kind}]" if kind else "", title) if part]
        line = "- " + " ".join(parts)
        if detail:
            line += f"（{detail}）"
        project = event.get("project_name")
        if project and str(project) not in title:
            line += f" @{project}"
        lines.append(line)
    return "\n".join(lines)


def render_recent_interviews(
    recent_questions: list[dict[str, str]],
    recent_answers: list[dict[str, str]],
) -> str:
    lines: list[str] = []
    if recent_questions:
        lines.append("### 直近の質問")
        for item in recent_questions:
            lines.append(f"- {item.get('date', '')}: {item.get('prompt', '')}")
    if recent_answers:
        lines.append("### 直近の回答")
        for item in recent_answers:
            lines.append(
                f"- {item.get('date', '')}: 質問: {item.get('prompt', '')}"
                f" ／ 回答: {item.get('answer', '')}"
            )
    return "\n".join(lines) if lines else "(なし)"


def _run_target_date(run: dict[str, Any]) -> date | None:
    try:
        return parse_target_date_from_checkpoint(run.get("checkpoint"))
    except ValueError:
        pass
    run_id = str(run.get("run_id") or "")
    if run_id.startswith("dint_"):
        try:
            return date.fromisoformat(run_id[len("dint_") :])
        except ValueError:
            return None
    return None


def _collect_recent_interactions(
    target_date: date, conn: Any
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    runs, _total = hitl_store.list_runs(
        limit=RECENT_RUNS_LIMIT,
        offset=0,
        display_type=DISPLAY_TYPE,
        conn=conn,
    )
    questions_window_start = target_date - timedelta(days=RECENT_QUESTIONS_DAYS)
    answers_window_start = target_date - timedelta(days=RECENT_ANSWERS_DAYS)

    relevant: list[tuple[date, dict[str, Any]]] = []
    for run in runs or []:
        run_date = _run_target_date(run)
        if run_date is None:
            continue
        if run_date >= target_date or run_date < questions_window_start:
            continue
        relevant.append((run_date, run))
    relevant.sort(key=lambda item: item[0])

    recent_questions: list[dict[str, str]] = []
    recent_answers: list[dict[str, str]] = []
    for run_date, run in relevant:
        run_id = run.get("run_id")
        question_set_id = run.get("active_question_set_id")
        if not run_id or not question_set_id:
            continue
        questions = hitl_store.get_questions_by_set(run_id, question_set_id, conn)
        for question in questions:
            prompt_text = str(
                question.get("prompt") or question.get("display_text") or ""
            ).strip()
            if not prompt_text:
                continue
            date_text = run_date.isoformat()
            recent_questions.append({"date": date_text, "prompt": prompt_text})
            if run_date < answers_window_start:
                continue
            if question.get("status") != "answered":
                continue
            answer_text = format_answer_display(question, question.get("answer"))
            if not answer_text:
                continue
            recent_answers.append(
                {
                    "date": date_text,
                    "prompt": prompt_text,
                    "answer": answer_text,
                }
            )
    return recent_questions, recent_answers


def collect_recent_interactions(
    target_date: date, conn: Any
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Public wrapper returning recent daily-interview questions and answers."""
    return _collect_recent_interactions(target_date, conn)


def build_context_pack(
    target_date: object = None,
    *,
    conn: Any = None,
) -> DailyInterviewContext:
    """Build the generation context pack for one target day."""
    from obsidian_ai_hub.day_context import service as day_context_service

    day = coerce_target_date(target_date)
    timeline_payload = day_context_service.build_day_timeline(
        day, max_items=TIMELINE_MAX_ITEMS
    )
    events = list((timeline_payload or {}).get("events") or [])
    daily_note = read_daily_note_excerpt(day)

    close_conn = False
    active_conn = conn
    if active_conn is None:
        from obsidian_ai_hub.database import get_db_connection

        active_conn = get_db_connection()
        close_conn = True
    try:
        recent_questions, recent_answers = _collect_recent_interactions(
            day, active_conn
        )
    finally:
        if close_conn:
            active_conn.close()

    return DailyInterviewContext(
        target_date=day,
        day_timeline=events,
        daily_note=daily_note,
        recent_questions=recent_questions,
        recent_answers=recent_answers,
    )
