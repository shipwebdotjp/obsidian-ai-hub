"""Daily interview orchestration: idempotent generation, run lookup, recovery."""

from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime
from typing import Any

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.utils import config

from obsidian_ai_hub.daily_interview.context import DailyInterviewContext, build_context_pack
from obsidian_ai_hub.daily_interview.generator import (
    DailyInterviewGenerationError,
    generate_questions,
    register_daily_interview,
)
from obsidian_ai_hub.daily_interview.handler import write_daily_interview_answers
from obsidian_ai_hub.daily_interview.models import (
    DISPLAY_TYPE,
    collect_answered_pairs,
    coerce_target_date,
    clamp_max_questions,
    parse_target_date_from_checkpoint,
    run_id_for_date,
)

logger = logging.getLogger(__name__)


def _generation_result(
    status: str,
    *,
    target_date: date,
    run_id: str,
    created: bool = False,
    question_count: int = 0,
    reason: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "created": created,
        "target_date": target_date.isoformat(),
        "run_id": run_id,
        "question_count": question_count,
        "reason": reason,
        "error": error,
    }


def _existing_question_count(
    run: dict[str, Any], conn: sqlite3.Connection
) -> int:
    active_set_id = run.get("active_question_set_id")
    if not active_set_id:
        return 0
    return len(
        hitl_store.get_questions_by_set(run["run_id"], active_set_id, conn)
    )


def generate_daily_interview(
    target_date: object = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Generate and register one day's interview Run (idempotent per day).

    Returns a result dict whose ``status`` is ``created``, ``existing``,
    ``skipped`` (empty context or no valid questions), or ``error`` (LLM or
    JSON failure; no Run is created).
    """
    day = coerce_target_date(target_date, now=now)
    run_id = run_id_for_date(day)

    conn = get_db_connection()
    try:
        existing = hitl_store.get_run(run_id, conn)
        if existing is not None:
            logger.info("Daily interview run %s already exists; skipping", run_id)
            return _generation_result(
                "existing",
                target_date=day,
                run_id=run_id,
                question_count=_existing_question_count(existing, conn),
                reason="existing_run",
            )

        context = build_context_pack(day, conn=conn)
        if context.is_empty():
            logger.info(
                "Daily interview context is empty for %s; skipping generation",
                day.isoformat(),
            )
            return _generation_result(
                "skipped",
                target_date=day,
                run_id=run_id,
                reason="no_context",
            )

        max_questions = clamp_max_questions(config.DAILY_INTERVIEW_MAX_QUESTIONS)
        try:
            questions = generate_questions(context, day, max_questions)
        except DailyInterviewGenerationError as exc:
            logger.warning(
                "Daily interview generation failed for %s: %s",
                day.isoformat(),
                exc,
            )
            return _generation_result(
                "error",
                target_date=day,
                run_id=run_id,
                reason=exc.reason,
                error=str(exc),
            )

        if not questions:
            logger.info(
                "Daily interview LLM produced no valid questions for %s",
                day.isoformat(),
            )
            return _generation_result(
                "skipped",
                target_date=day,
                run_id=run_id,
                reason="no_questions",
            )

        # Another process may have created the deterministic Run while the LLM
        # was generating; never regenerate an existing Run's questions.
        existing = hitl_store.get_run(run_id, conn)
        if existing is not None:
            logger.info("Daily interview run %s appeared concurrently; skipping", run_id)
            return _generation_result(
                "existing",
                target_date=day,
                run_id=run_id,
                question_count=_existing_question_count(existing, conn),
                reason="existing_run",
            )

        register_daily_interview(run_id, day, questions, conn=conn)
        return _generation_result(
            "created",
            target_date=day,
            run_id=run_id,
            created=True,
            question_count=len(questions),
        )
    finally:
        conn.close()


def get_daily_interview_run(
    target_date: object = None,
    *,
    now: datetime | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """Resolve the deterministic daily interview Run for *target_date*."""
    day = coerce_target_date(target_date, now=now)
    run_id = run_id_for_date(day)
    with hitl_store.auto_connection(conn) as (active_conn, _):
        return hitl_store.get_run(run_id, active_conn)


def get_today_run(
    *,
    now: datetime | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any] | None:
    """Resolve today's (JST) daily interview Run without creating anything."""
    return get_daily_interview_run(None, now=now, conn=conn)


def apply_answers_for_run(run_id: str) -> dict[str, Any]:
    """Re-apply a failed Run's answers to the daily note and mark it completed.

    Only ``failed`` Runs are eligible. The marker-guarded writer prevents a
    duplicate block, and completion is recorded even when the marker already
    exists.
    """
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        raise ValueError("run_id is required")

    conn = get_db_connection()
    try:
        run = hitl_store.get_run(normalized_run_id, conn)
        if run is None:
            raise ValueError(f"Run {normalized_run_id} not found")
        if run.get("status") != "failed":
            raise ValueError(
                f"Run {normalized_run_id} is not failed "
                f"(status: {run.get('status')})"
            )
        target_date = parse_target_date_from_checkpoint(run.get("checkpoint"))
        active_set_id = run.get("active_question_set_id")
        if not active_set_id:
            raise ValueError(
                f"Active question set not found for run {normalized_run_id}"
            )

        questions = hitl_store.get_questions_by_set(
            normalized_run_id, active_set_id, conn
        )
        pairs = collect_answered_pairs(questions)
        written = False
        if pairs:
            try:
                written = write_daily_interview_answers(target_date, pairs)
            except Exception as exc:
                logger.exception(
                    "Failed to re-apply daily interview answers for run %s",
                    normalized_run_id,
                )
                raise RuntimeError(
                    f"Failed to write daily interview answers for "
                    f"{target_date.isoformat()}: {exc}"
                ) from exc

        with conn:
            run["status"] = "completed"
            run["error_message"] = None
            run["lease_owner"] = None
            run["lease_expires_at"] = None
            run["updated_at"] = hitl_store.get_current_iso()
            hitl_store.upsert_run(run, conn)

        logger.info(
            "Re-applied daily interview run %s (%d answers, written=%s)",
            normalized_run_id,
            len(pairs),
            written,
        )
        return {
            "status": "completed",
            "run_id": normalized_run_id,
            "target_date": target_date.isoformat(),
            "answer_count": len(pairs),
            "written": written,
        }
    finally:
        conn.close()


__all__ = [
    "DISPLAY_TYPE",
    "DailyInterviewContext",
    "apply_answers_for_run",
    "generate_daily_interview",
    "get_daily_interview_run",
    "get_today_run",
]
