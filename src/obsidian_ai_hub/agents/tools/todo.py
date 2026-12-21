"""ToDo agent tools."""

from __future__ import annotations

import json
import logging

from langchain_core.tools import tool

from .common import EXPECTED_TOOL_EXCEPTIONS, _sanitize_unexpected_error
from .schemas import (
    TodoAddInput,
    TodoEditProposalInput,
    TodoListInput,
    TodoToggleInput,
)

logger = logging.getLogger(__name__)

@tool(args_schema=TodoListInput)
def todo_list() -> str:
    """List the configured no-deadline ToDo note (sections, items, file_revision).

    Returns the structured view used by the ToDo screen. The note path and
    Vault come from config, never from tool arguments. Excluded (memo) sections
    and the raw file body are not returned.
    """
    try:
        from obsidian_ai_hub.web.services import todo as todo_service

        return json.dumps(todo_service.get_todo(actor="agent"), ensure_ascii=False)
    except (LookupError, *EXPECTED_TOOL_EXCEPTIONS) as exc:
        logger.warning("todo_list failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("todo_list failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)


@tool(args_schema=TodoAddInput)
def todo_add(section_ordinal: int, text: str, file_revision: str) -> str:
    """Append one task line to a ToDo section.

    The configured ToDo note is the only writable target. Requires the current
    file_revision; a stale revision stops with an error and writes nothing.
    """
    try:
        from obsidian_ai_hub.web.services import todo as todo_service

        result = todo_service.add_item(
            section_ordinal, text, file_revision, actor="agent"
        )
        return json.dumps(result, ensure_ascii=False)
    except (LookupError, *EXPECTED_TOOL_EXCEPTIONS) as exc:
        logger.warning("todo_add failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("todo_add failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)


@tool(args_schema=TodoToggleInput)
def todo_toggle(
    item_id: str, expected_text: str, checked: bool, file_revision: str
) -> str:
    """Check or uncheck a ToDo item by moving it between sections.

    Checking moves the item to the completed section; unchecking moves it back
    to the first open section. The item identity and expected_text are verified
    before writing.
    """
    try:
        from obsidian_ai_hub.web.services import todo as todo_service

        result = todo_service.toggle_item(
            item_id, expected_text, checked, file_revision, actor="agent"
        )
        return json.dumps(result, ensure_ascii=False)
    except (LookupError, *EXPECTED_TOOL_EXCEPTIONS) as exc:
        logger.warning("todo_toggle failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("todo_toggle failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)


@tool(args_schema=TodoEditProposalInput)
def todo_edit_proposal(
    item_id: str, expected_text: str, new_text: str, file_revision: str
) -> str:
    """Propose an edit to an existing ToDo line (HITL approval required).

    IMPORTANT: This tool does NOT write the ToDo note. It registers a
    Human-In-The-Loop approval run. The edit is applied only after the user
    approves, and only if the item still matches expected_text.
    """
    try:
        from obsidian_ai_hub.todo import hitl as todo_hitl
        from obsidian_ai_hub.web.services import todo as todo_service
        from obsidian_ai_hub.todo.markdown import validate_item_text

        view = todo_service.get_todo(actor="agent")
        if view["file_revision"] != file_revision:
            return json.dumps(
                {"error": "The ToDo file changed since it was read; reload and retry."},
                ensure_ascii=False,
            )
        target = None
        for section in view["sections"]:
            for item in section["items"]:
                if item["id"] == item_id:
                    target = item
                    break
            if target is not None:
                break
        if target is None:
            return json.dumps(
                {"error": f"Item {item_id!r} not found"}, ensure_ascii=False
            )
        if target["text"] != expected_text:
            return json.dumps(
                {"error": f"Item {item_id!r} text changed; reload and retry."},
                ensure_ascii=False,
            )
        cleaned = validate_item_text(new_text)
        registration = todo_hitl.register_todo_edit_approval(
            item_id,
            expected_text,
            cleaned,
            file_revision,
            item_label=target["text"],
        )
        if registration is None:
            return json.dumps(
                {"error": "Failed to register HITL ToDo proposal"},
                ensure_ascii=False,
            )
        if not registration.created:
            return json.dumps(
                {
                    "status": "not_registered",
                    "hitl_run_id": registration.run_id,
                    "message": (
                        "同じ変更の承認は既に終了しているか回答済みのため、"
                        "新しい承認リクエストは作成していません。"
                    ),
                    "item_id": item_id,
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "status": "proposed",
                "hitl_run_id": registration.run_id,
                "message": (
                    "ToDo本文変更の承認リクエスト（HITL）を作成しました "
                    f"(ID: {registration.run_id})"
                ),
                "item_id": item_id,
                "new_text": cleaned,
            },
            ensure_ascii=False,
        )
    except (LookupError, *EXPECTED_TOOL_EXCEPTIONS) as exc:
        logger.warning("todo_edit_proposal failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("todo_edit_proposal failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)
