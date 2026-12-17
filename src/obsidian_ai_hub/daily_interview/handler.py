"""HITL handler ``daily_interview.apply_answers``.

Writes answered daily interview questions into the target day's daily note as
one marker-guarded block. The HITL question rows remain the source of truth,
so a failed write can be retried with ``daily interview apply --run-id``.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.hitl.dispatcher import HitlContext, HitlResult
from obsidian_ai_hub.utils import daily_note_writer, reader

from obsidian_ai_hub.daily_interview.models import (
    DAILY_INTERVIEW_HEADER,
    build_qa_lines,
    collect_answered_pairs,
    marker_for_date,
    parse_target_date_from_checkpoint,
)

logger = logging.getLogger(__name__)


def write_daily_interview_answers(
    target_date: date,
    pairs: list[tuple[dict[str, Any], str]],
) -> bool:
    """Append the formatted Q&A block once; returns whether it was written."""
    lines = build_qa_lines(pairs)
    daily_file = reader.get_daily_note_path(target_date)
    return daily_note_writer.append_block_once(
        daily_file,
        DAILY_INTERVIEW_HEADER,
        marker_for_date(target_date),
        lines,
    )


def apply_answers(context: HitlContext) -> HitlResult:
    """HITL handler: append non-empty answered questions to the daily note."""
    try:
        target_date = parse_target_date_from_checkpoint(context.checkpoint)
    except ValueError as exc:
        return HitlResult.fail(str(exc))

    run = hitl_store.get_run(context.run_id, context.conn)
    if run is None:
        return HitlResult.fail(f"Run {context.run_id} not found")
    active_set_id = run.get("active_question_set_id")
    if not active_set_id:
        return HitlResult.fail(f"Active question set not found for run {context.run_id}")

    questions = hitl_store.get_questions_by_set(
        context.run_id, active_set_id, context.conn
    )
    pairs = collect_answered_pairs(questions, context.raw_answers_by_question_key)
    if not pairs:
        logger.info(
            "No non-empty answered questions for daily interview run %s; nothing written",
            context.run_id,
        )
        return HitlResult.complete()

    try:
        written = write_daily_interview_answers(target_date, pairs)
    except Exception as exc:
        logger.exception(
            "Failed to write daily interview answers for run %s", context.run_id
        )
        return HitlResult.fail(
            f"Failed to write daily interview answers for {target_date.isoformat()}: {exc}"
        )

    logger.info(
        "Daily interview run %s applied (%d answers, written=%s)",
        context.run_id,
        len(pairs),
        written,
    )
    return HitlResult.complete()


__all__ = [
    "apply_answers",
    "write_daily_interview_answers",
]
