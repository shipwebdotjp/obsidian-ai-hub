"""HITL approval for AI text edits to the ToDo note.

The AI never writes the note directly for existing-line edits: it registers a
deterministic approval run. Only after a human approves does the handler apply
the edit (actor ``internal``), re-verifying the item identity and the expected
text so a drifted target fails without writing.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Optional

from obsidian_ai_hub.hitl.dispatcher import HitlContext, HitlResult
from obsidian_ai_hub.hitl.service import register_run_and_questions

logger = logging.getLogger(__name__)

HANDLER_NAME = "todo.apply_approved_change"
DISPLAY_TYPE = "ToDo変更"
QUESTION_SET_ID = "confirm_todo"


def _build_run_id(
    item_id: str, expected_text: str, new_text: str, file_revision: str
) -> str:
    identity = "\x00".join((item_id, expected_text, new_text, file_revision))
    digest = hashlib.sha1(identity.encode("utf-8")).hexdigest()[:12]
    return f"hrun_todo_{digest}"


@dataclass(frozen=True)
class TodoApprovalRegistration:
    run_id: str
    created: bool


def register_todo_edit_approval(
    item_id: str,
    expected_text: str,
    new_text: str,
    file_revision: str,
    item_label: Optional[str] = None,
) -> Optional[TodoApprovalRegistration]:
    """Register a HITL run asking the user to approve a ToDo text edit.

    Returns ``None`` when registration failed. ``created`` is False when an
    existing run was reused because it is already finalized or answered; the
    caller must not report a fresh approval request in that case.
    """
    run_id = _build_run_id(item_id, expected_text, new_text, file_revision)
    label = (item_label or expected_text).strip()
    description = f"「{label}」→「{new_text.strip()}」"

    questions_data = [
        {
            "question_key": "action",
            "question_type": "select",
            "display_text": f"このToDoの本文を変更しますか？\n{description}",
            "title": "ToDo変更",
            "prompt": "このToDoの本文を変更しますか？",
            "choices": [
                {
                    "value": "approve",
                    "label": "承認",
                    "description": "ToDoの本文を変更します。",
                },
                {
                    "value": "decline",
                    "label": "変更しない",
                    "description": "ToDoは変更しません。",
                },
            ],
            "is_required": 1,
            "context_json": {
                "type": "todo_edit",
                "item_id": item_id,
                "expected_text": expected_text,
                "new_text": new_text,
                "file_revision": file_revision,
            },
        }
    ]

    checkpoint = json.dumps(
        {
            "type": "todo_edit",
            "item_id": item_id,
            "expected_text": expected_text,
            "new_text": new_text,
            "file_revision": file_revision,
            "phase": "awaiting_approval",
        },
        ensure_ascii=False,
    )

    try:
        # Re-registration must never re-arm a run that already has an answer.
        # Existing questions keep their status/answer, and the run is
        # re-evaluated to ready_to_resume when no required question is pending,
        # so a failed or cancelled run would otherwise execute this handler
        # with the preserved approval and no fresh human decision.
        from obsidian_ai_hub.hitl.store import get_question, get_run

        existing = get_run(run_id)
        if existing is not None:
            question = get_question(run_id, QUESTION_SET_ID, "action")
            already_answered = question is not None and (
                question.get("answer") is not None
                or question.get("status") != "pending"
            )
            if existing.get("status") != "pending_user" or already_answered:
                logger.info(
                    "ToDo approval run %s is already finalized or answered "
                    "(status=%s); skipping re-registration",
                    run_id,
                    existing.get("status"),
                )
                return TodoApprovalRegistration(run_id=run_id, created=False)

        register_run_and_questions(
            run_id=run_id,
            handler=HANDLER_NAME,
            checkpoint=checkpoint,
            question_set_id=QUESTION_SET_ID,
            questions_data=questions_data,
            display_type=DISPLAY_TYPE,
            title="ToDo変更",
            description=description,
        )
    except Exception:
        logger.exception("Failed to register ToDo approval HITL run")
        return None

    return TodoApprovalRegistration(run_id=run_id, created=True)


def apply_approved_todo_change(ctx: HitlContext) -> HitlResult:
    """Apply an approved ToDo text edit exactly once."""
    checkpoint: dict = {}
    if ctx.checkpoint:
        try:
            checkpoint = json.loads(ctx.checkpoint)
        except (TypeError, ValueError):
            checkpoint = {}

    answer = ctx.answers_by_question_key.get("action")
    if not answer:
        return HitlResult.fail("Action answer not found in active question set answers.")
    if isinstance(answer, dict):
        answer = answer.get("value", answer)

    if answer not in ("approve", "decline"):
        return HitlResult.fail(f"Unexpected action answer: {answer!r}")

    if answer != "approve":
        logger.info("ToDo approval run %s declined", ctx.run_id)
        return HitlResult.complete(
            checkpoint=json.dumps({**checkpoint, "phase": "declined"})
        )

    if checkpoint.get("phase") == "applied":
        logger.info("ToDo change for run %s already applied; skipping", ctx.run_id)
        return HitlResult.complete(checkpoint=ctx.checkpoint)

    item_id = checkpoint.get("item_id")
    expected_text = checkpoint.get("expected_text")
    new_text = checkpoint.get("new_text")
    if not item_id or expected_text is None or new_text is None:
        return HitlResult.fail("Missing item_id/expected_text/new_text in checkpoint")

    from obsidian_ai_hub.todo.markdown import (
        TodoConflictError,
        TodoNotFoundError,
        TodoStructureError,
    )
    from obsidian_ai_hub.web.services import todo as todo_service

    try:
        todo_service.apply_approved_edit(item_id, expected_text, new_text)
    except (TodoNotFoundError, TodoConflictError, TodoStructureError, ValueError) as exc:
        return HitlResult.fail(f"ToDo change was not applied: {exc}")

    return HitlResult.complete(
        checkpoint=json.dumps({**checkpoint, "phase": "applied"})
    )
