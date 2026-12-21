"""Morning-focus orchestration: preconditions, generation, single write."""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from obsidian_ai_hub.daily_interview.models import coerce_target_date
from obsidian_ai_hub.morning_focus.context import (
    TODAY_GOAL_HEADER,
    build_morning_focus_context,
    has_user_written_goal,
)
from obsidian_ai_hub.morning_focus.generator import (
    MorningFocusGenerationError,
    generate_suggestion,
)
from obsidian_ai_hub.morning_focus.models import MorningFocusSuggestion
from obsidian_ai_hub.utils import reader
from obsidian_ai_hub.utils.daily_note_context import (
    MORNING_FOCUS_END_MARKER,
    MORNING_FOCUS_START_MARKER,
)
from obsidian_ai_hub.utils.daily_note_writer import (
    DailyNoteBusy,
    write_ai_block_if_section_empty,
)

logger = logging.getLogger(__name__)


def _result(
    status: str,
    target_date: date,
    *,
    reason: str | None = None,
    error: str | None = None,
    suggestion: MorningFocusSuggestion | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": status,
        "written": status == "written",
        "target_date": target_date.isoformat(),
    }
    if reason:
        payload["reason"] = reason
    if error:
        payload["error"] = error
    if suggestion is not None and status == "written":
        payload["suggestion"] = {
            "focus": suggestion.focus,
            "reason": suggestion.reason,
            "question": suggestion.question,
            "alternative": suggestion.alternative,
        }
    return payload


def _read_existing_note(daily_file: Any) -> str:
    if not daily_file.exists():
        return ""
    return daily_file.read_text(encoding="utf-8")


def run_morning_focus(
    target_date: object = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Generate today's morning focus block and write it once.

    Preconditions (before calling the LLM):
    - an existing AI focus block for the day -> skipped ``already_generated``
    - the user already wrote under ``## 🚩今日の目標`` -> skipped ``user_written``
    - no usable material from any source -> skipped ``no_material``
    - the model returns an empty suggestion -> skipped ``no_focus``

    Any generation/validation failure returns status ``error`` and writes
    nothing. A concurrent/precondition race at write time returns skipped and
    never overwrites.
    """
    day = coerce_target_date(target_date, now=now)
    daily_file = reader.get_daily_note_path(day)

    try:
        existing = _read_existing_note(daily_file)
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Failed to read daily note for %s: %s", day, exc)
        return _result("error", day, reason="read_error", error=str(exc))

    if MORNING_FOCUS_START_MARKER in existing or MORNING_FOCUS_END_MARKER in existing:
        return _result("skipped", day, reason="already_generated")
    if has_user_written_goal(existing):
        return _result("skipped", day, reason="user_written")

    try:
        context = build_morning_focus_context(day)
    except Exception as exc:
        logger.exception("Morning focus context gathering failed for %s", day)
        return _result("error", day, reason="context_error", error=str(exc))
    if not context.has_material():
        return _result("skipped", day, reason="no_material")

    try:
        suggestion = generate_suggestion(context)
    except MorningFocusGenerationError as exc:
        logger.warning("Morning focus generation failed for %s: %s", day, exc)
        return _result(
            "error", day, reason=exc.reason, error=str(exc)
        )

    if suggestion is None:
        return _result("skipped", day, reason="no_focus")

    try:
        written = write_ai_block_if_section_empty(
            daily_file,
            header=TODAY_GOAL_HEADER,
            marker_start=MORNING_FOCUS_START_MARKER,
            marker_end=MORNING_FOCUS_END_MARKER,
            lines=suggestion.to_block_lines(),
        )
    except DailyNoteBusy as exc:
        logger.warning("Morning focus write skipped for %s: %s", day, exc)
        return _result("skipped", day, reason="daily_note_busy")
    except (OSError, ValueError) as exc:
        logger.warning("Morning focus write failed for %s: %s", day, exc)
        return _result("error", day, reason="write_error", error=str(exc))

    if not written:
        logger.info(
            "Morning focus skipped for %s: existing block or user content at write time",
            day,
        )
        return _result("skipped", day, reason="existing_block_or_user_content")

    logger.info("Wrote morning focus for %s", day)
    return _result("written", day, suggestion=suggestion)
