"""Citable evidence lines for AI planner proposal generation.

The planner may only propose items the person explicitly wrote down. Copying a
Japanese sentence out of the notes and comparing it verbatim is brittle (a
single punctuation difference fails), so this module extracts the citable
lines itself and assigns short stable IDs (``[E1]``, ``[E2]``, ...). The LLM
cites an ID instead of copying text, and validation becomes a set lookup.

Citable sections are intentions, tasks, memos, and reflections
(``今日の目標`` / ``今日のタスク`` / ``メモ`` / ``今日の気づき・振り返り``).
Each line keeps its originating section kind (``goal`` / ``task`` / ``memo`` /
``reflection``) so the prompt can apply stricter rules to reflection lines:
only an explicit future matter, deadline, or unfinished item may become a
candidate; past activity and completion reports must not be turned into
speculative next work. Machine written sections (today's schedule / tasks
written from Apple by ``write_today_schedule``, weather, location) and habit
trackers remain excluded, as do machine-generated memo context lines
(``aihub-context`` marker; see ``utils.daily_note_context``). Checked (``[x]``) tasks are never citable, and a
completed spelling of a task suppresses the same wording from older notes so
a finished item does not resurrect. A missing daily note yields no lines; the
template fallback in ``utils.reader`` is deliberately not used.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from obsidian_ai_hub.utils.daily_note_context import strip_context_lines

logger = logging.getLogger(__name__)

RECENT_DAYS = 7
MAX_LINES = 40
MAX_LINE_CHARS = 200
MIN_LINE_CHARS = 2

# Section headings whose body counts as a person's explicit intent. Reflection
# lines are included, but only explicit future matters / deadlines /
# unfinished items in them may become candidates (enforced by the prompt);
# past activity and completion reports must not be turned into tasks.
SECTION_GOAL = "goal"
SECTION_TASK = "task"
SECTION_MEMO = "memo"
SECTION_REFLECTION = "reflection"

_KEYWORD_TO_SECTION = {
    "今日の目標": SECTION_GOAL,
    "今日のタスク": SECTION_TASK,
    "メモ": SECTION_MEMO,
    "気づき": SECTION_REFLECTION,
    "振り返り": SECTION_REFLECTION,
}
CITABLE_SECTION_KEYWORDS = tuple(_KEYWORD_TO_SECTION)

_SECTION_LABELS = {
    SECTION_GOAL: "目標",
    SECTION_TASK: "タスク",
    SECTION_MEMO: "メモ",
    SECTION_REFLECTION: "振り返り",
}

_HEADING_RE = re.compile(r"^(#{1,6})\s*(.*)$")
_FENCE_RE = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
_CHECKED_TASK_RE = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+)?(?:\d+[.)]\s+)?\[[xX]\]")
_LINE_MARKER_RE = re.compile(
    r"^\s*(?:>\s*)*(?:[-*+]\s+)?(?:\d+[.)]\s+)?(?:\[[ xX]\]\s*)?"
)
_PLACEHOLDERS = ("<%", "{{", "await dv")
# Punctuation and spacing that carry no meaning for the quote rescue path.
_NOISE_RE = re.compile(r"[\s。、，．,.!?！？「」『』()（）\[\]【】:：;；\-–—〜~・*_`>]+")


@dataclass(frozen=True)
class EvidenceLine:
    ref: str
    date: date
    text: str
    section: str = SECTION_MEMO


def section_label(section: str) -> str:
    """Return the Japanese label for a section kind, defaulting to memo."""
    return _SECTION_LABELS.get(section or SECTION_MEMO, "メモ")


def _section_for_title(title: str) -> str | None:
    """Map a level-1/2 heading title to a section kind, or None when not citable."""
    for keyword, section in _KEYWORD_TO_SECTION.items():
        if keyword in title:
            return section
    return None


def _is_checked_task(raw: str) -> bool:
    """Return True when the raw line is a checked (completed) Markdown task."""
    return bool(_CHECKED_TASK_RE.match(raw))


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    return text[end + 4 :]


def _strip_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text)


def _clean_line(raw: str) -> str:
    cleaned = _LINE_MARKER_RE.sub("", raw)
    cleaned = cleaned.replace("**", "").replace("__", "")
    cleaned = cleaned.strip()
    if len(cleaned) < MIN_LINE_CHARS:
        return ""
    if any(token in cleaned for token in _PLACEHOLDERS):
        return ""
    if len(cleaned) > MAX_LINE_CHARS:
        cleaned = cleaned[: MAX_LINE_CHARS - 1].rstrip() + "…"
    return cleaned


def extract_citable_lines_with_sections(text: str) -> list[tuple[str, str]]:
    """Return ``(line, section)`` pairs from citable sections, in document order.

    Checked (``[x]``) tasks are excluded here as well. Callers that need the
    completed wording to suppress older duplicates should use
    :func:`_extract_lines_with_meta` directly.
    """
    return [
        (line_text, section)
        for line_text, section, is_checked in _extract_lines_with_meta(text)
        if line_text and not is_checked
    ]


def _extract_lines_with_meta(text: str) -> list[tuple[str, str, bool]]:
    """Extract ``(cleaned, section, is_checked)`` triples in document order.

    ``is_checked`` is True for completed Markdown tasks (``- [x]``). Checked
    lines are returned with their cleaned wording so callers can suppress the
    same wording from older notes, but they must never become evidence.
    """
    body = strip_context_lines(_strip_code_fences(_strip_frontmatter(text)))

    triples: list[tuple[str, str, bool]] = []
    current_section: str | None = None
    in_citable_section = False
    for raw in body.splitlines():
        heading = _HEADING_RE.match(raw)
        if heading:
            level = len(heading.group(1))
            if level <= 2:
                section = _section_for_title(heading.group(2))
                in_citable_section = section is not None
                current_section = section
            continue
        if not in_citable_section or current_section is None:
            continue
        checked = _is_checked_task(raw)
        cleaned = _clean_line(raw)
        if not cleaned:
            continue
        if checked:
            triples.append((cleaned, current_section, True))
            continue
        triples.append((cleaned, current_section, False))
    return triples


def extract_citable_lines(text: str) -> list[str]:
    """Return lines from citable sections of one note, in document order."""
    return [line for line, _ in extract_citable_lines_with_sections(text)]


def _read_daily_note(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        logger.exception("Failed to read daily note for planner evidence: %s", path)
        return ""


def collect_citable_lines(
    *,
    days: int = RECENT_DAYS,
    reference_date: date | None = None,
) -> list[EvidenceLine]:
    """Collect citable lines from the last ``days`` daily notes, newest first.

    Identical text repeated across days (habit-like items) is kept once, and
    the newest occurrence wins. Checked (``[x]``) tasks never become evidence,
    and a wording completed in a newer note suppresses the same wording from
    older notes so a finished item does not resurrect from a stale entry.
    """
    from obsidian_ai_hub.utils import reader

    if days < 1:
        raise ValueError("days must be positive")
    end = reference_date or date.today()

    evidence: list[EvidenceLine] = []
    seen: set[str] = set()
    completed: set[str] = set()
    for offset in range(days):
        day = end - timedelta(days=offset)
        try:
            content = _read_daily_note(reader.get_daily_note_path(day))
        except OSError:
            logger.exception("Failed to resolve daily note path for %s", day)
            continue
        if not content:
            continue
        triples = _extract_lines_with_meta(content)
        day_completed = {
            normalize_for_match(cleaned)
            for cleaned, _, is_checked in triples
            if is_checked and normalize_for_match(cleaned)
        }
        for cleaned, section, is_checked in triples:
            if is_checked:
                continue
            key = normalize_for_match(cleaned)
            if not key or key in seen:
                continue
            if key in completed or key in day_completed:
                seen.add(key)
                continue
            seen.add(key)
            evidence.append(
                EvidenceLine(
                    ref=f"E{len(evidence) + 1}",
                    date=day,
                    text=cleaned,
                    section=section,
                )
            )
            if len(evidence) >= MAX_LINES:
                return evidence
        completed.update(day_completed)
    return evidence


def normalize_for_match(text: str) -> str:
    """Normalize text for the quote rescue path (not for ID lookups)."""
    normalized = unicodedata.normalize("NFKC", text or "")
    return _NOISE_RE.sub("", normalized).casefold()


def build_evidence_index(lines: list[EvidenceLine]) -> dict[str, EvidenceLine]:
    return {line.ref: line for line in lines}


def find_line_by_quote(
    quote: str, lines: list[EvidenceLine], *, min_chars: int = 4
) -> EvidenceLine | None:
    """Rescue path: resolve a quoted fragment to a citable line when possible."""
    needle = normalize_for_match(quote)
    if len(needle) < min_chars:
        return None
    for line in lines:
        if needle in normalize_for_match(line.text):
            return line
    return None
