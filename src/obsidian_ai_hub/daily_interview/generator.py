"""LLM question generation, validation, HITL registration, and reminder."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date
from typing import Any

from obsidian_ai_hub.hitl.service import register_run_and_questions
from obsidian_ai_hub.utils import config, llm_client, prompt

from obsidian_ai_hub.daily_interview.context import DailyInterviewContext
from obsidian_ai_hub.daily_interview.models import (
    DISPLAY_TYPE,
    HANDLER_NAME,
    QUESTION_SET_ID,
    TITLE,
    GeneratedQuestion,
    build_questions_data,
    checkpoint_for_date,
    clamp_max_questions,
    run_id_for_date,
    validate_generated_questions,
)

logger = logging.getLogger(__name__)


class DailyInterviewGenerationError(RuntimeError):
    """Question generation failed before any Run was created."""

    def __init__(self, message: str, *, reason: str = "llm_error") -> None:
        super().__init__(message)
        self.reason = reason


def parse_llm_json_response(response: str) -> Any:
    """Parse raw JSON, tolerating an enclosing Markdown code fence."""
    cleaned = (response or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2:
            cleaned = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
    return json.loads(cleaned)


def render_questions_prompt(
    context: DailyInterviewContext,
    target_date: date,
    max_questions: int,
) -> str:
    return prompt.render_prompt(
        config.DAILY_INTERVIEW_PROMPT_PATH,
        {
            "target_date": target_date.isoformat(),
            "day_timeline": context.day_timeline_text,
            "daily_note": context.daily_note or "(なし)",
            "recent_interviews": context.recent_interviews,
            "max_questions": clamp_max_questions(max_questions),
        },
    )


def generate_questions(
    context: DailyInterviewContext,
    target_date: date,
    max_questions: int,
) -> list[GeneratedQuestion]:
    """Call the LLM once and return validated, de-duplicated questions."""
    limit = clamp_max_questions(max_questions)
    provider = config.DAILY_INTERVIEW_PROVIDER or config.MAKE_TODAY_TARGET_PROVIDER
    model = config.DAILY_INTERVIEW_MODEL or config.MAKE_TODAY_TARGET_MODEL
    try:
        rendered = render_questions_prompt(context, target_date, limit)
    except (OSError, KeyError, ValueError) as exc:
        logger.warning("Daily interview prompt render failed: %s", exc)
        raise DailyInterviewGenerationError(
            f"Failed to render prompt: {exc}", reason="prompt_error"
        ) from exc

    try:
        response = llm_client.generate_llm_response(
            provider=provider,
            model=model,
            prompt=rendered,
            max_tokens=4096,
            temperature=0.2,
        )
    except Exception as exc:
        logger.warning("Daily interview LLM call failed: %s", type(exc).__name__)
        raise DailyInterviewGenerationError(
            f"LLM call failed: {exc}", reason="llm_error"
        ) from exc

    try:
        parsed = parse_llm_json_response(response)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Daily interview LLM returned invalid JSON: %s", exc)
        raise DailyInterviewGenerationError(
            f"Invalid JSON from LLM: {exc}", reason="invalid_json"
        ) from exc

    try:
        questions = validate_generated_questions(parsed, max_questions=limit)
    except ValueError as exc:
        logger.warning("Daily interview LLM output shape invalid: %s", exc)
        raise DailyInterviewGenerationError(
            f"Invalid LLM output: {exc}", reason="invalid_json"
        ) from exc
    return questions


def _notify_daily_interview(run_id: str) -> None:
    """Publish one best-effort reminder after the Run transaction commits."""
    try:
        from obsidian_ai_hub.notifications import (
            NotificationEvent,
            publish_notification_result,
        )

        event = NotificationEvent(
            event_type="daily_interview",
            target_id=run_id,
            relative_link=f"/daily-interview?run_id={run_id}",
            category="reminder",
            title="今日の振り返り",
            body="今日の活動から質問を用意しました（任意で回答できます）",
        )
        publish_notification_result(event)
    except Exception as exc:
        logger.warning(
            "Daily interview notification failed after commit for run %s: %s",
            run_id,
            exc,
        )


def register_daily_interview(
    run_id: str,
    target_date: date,
    questions: list[GeneratedQuestion],
    *,
    conn: sqlite3.Connection | None = None,
) -> None:
    """Register the HITL Run/questions and publish the reminder notification."""
    questions_data = build_questions_data(questions, target_date)
    register_run_and_questions(
        run_id=run_id,
        handler=HANDLER_NAME,
        checkpoint=checkpoint_for_date(target_date),
        question_set_id=QUESTION_SET_ID,
        questions_data=questions_data,
        conn=conn,
        title=TITLE,
        description=f"{target_date.isoformat()} の振り返り（任意）",
        display_type=DISPLAY_TYPE,
        completion_mode="explicit",
    )
    logger.info(
        "Registered daily interview run %s with %d questions",
        run_id,
        len(questions_data),
    )
    _notify_daily_interview(run_id)


__all__ = [
    "DailyInterviewGenerationError",
    "generate_questions",
    "parse_llm_json_response",
    "register_daily_interview",
    "render_questions_prompt",
    "run_id_for_date",
]
