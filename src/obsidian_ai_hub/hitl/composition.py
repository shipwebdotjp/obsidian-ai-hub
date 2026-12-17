"""Lazy composition root for HITL handlers.

The resident HITL worker idles most of the time, so importing every feature
module (and, through them, embedding models, torch, or Whisper) at startup only
costs resident memory. Handlers are therefore registered by name with a lazy
wrapper that imports the implementing module and callable only when a claimed
Run is executed.

Import failures are deliberately not swallowed here: the worker's existing
handler-execution error path records them and fails the Run.
"""

from __future__ import annotations

import importlib
from typing import Callable, Dict, Tuple

from obsidian_ai_hub.hitl.dispatcher import (
    HitlContext,
    HitlResult,
    register_handler,
)

# handler name -> (module path, callable attribute)
HANDLER_TARGETS: Dict[str, Tuple[str, str]] = {
    "research.run_approved_suggestion": (
        "obsidian_ai_hub.research.runner",
        "run_approved_suggestion",
    ),
    "memory.apply_maintenance_proposals": (
        "obsidian_ai_hub.memory.maintenance",
        "run_approved_maintenance",
    ),
    "memory.apply_interview_answers": (
        "obsidian_ai_hub.memory.interview",
        "apply_interview_answers",
    ),
    "coach.apply_weekly_checkin": (
        "obsidian_ai_hub.coach.weekly_checkin",
        "apply_weekly_checkin",
    ),
    "daily_interview.apply_answers": (
        "obsidian_ai_hub.daily_interview.handler",
        "apply_answers",
    ),
    "calendar.add_approved_event": (
        "obsidian_ai_hub.calendar.hitl",
        "add_approved_calendar_event",
    ),
    "reminders.add_approved_reminder": (
        "obsidian_ai_hub.reminders.hitl",
        "add_approved_reminder",
    ),
    "todo.apply_approved_change": (
        "obsidian_ai_hub.todo.hitl",
        "apply_approved_todo_change",
    ),
    "agents.ask_user": (
        "obsidian_ai_hub.agents.ask_user_handler",
        "handle_agent_ask_user",
    ),
    "coding.ask_user": (
        "obsidian_ai_hub.agents.ask_user_handler",
        "handle_coding_ask_user",
    ),
    "summary.apply_person_candidates": (
        "obsidian_ai_hub.summary.person_candidates_handler",
        "apply_person_candidates_handler",
    ),
    "line.apply_person_candidates": (
        "obsidian_ai_hub.summary.person_candidates_handler",
        "apply_person_candidates_handler",
    ),
    "tasks.resolve_target": ("obsidian_ai_hub.tasks.hitl", "resolve_task_target"),
    "workflow.hitl_wait": ("obsidian_ai_hub.workflow.hitl", "resolve_workflow_hitl"),
    "system_maintenance.create_coding_tasks": (
        "obsidian_ai_hub.system_maintenance.proposals",
        "run_approved_system_maintenance",
    ),
}


def _lazy_handler(
    name: str, module_path: str, attribute: str
) -> Callable[[HitlContext], HitlResult]:
    """Build a handler that resolves ``module_path.attribute`` on each call."""

    def handler(ctx: HitlContext) -> HitlResult:
        module = importlib.import_module(module_path)
        return getattr(module, attribute)(ctx)

    handler.__name__ = f"lazy_{name.replace('.', '_')}"
    handler.__qualname__ = handler.__name__
    return handler


def register_hitl_handlers() -> None:
    """Register every HITL handler name without importing its implementation."""
    for name, (module_path, attribute) in HANDLER_TARGETS.items():
        register_handler(name, _lazy_handler(name, module_path, attribute))
