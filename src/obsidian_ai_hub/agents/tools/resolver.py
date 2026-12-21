"""Tool id expansion and LangChain tool resolution."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, Dict, List

from langchain_core.tools import BaseTool

from .catalog import EXCLUDED_CATALOG_TOOL_IDS, TOOL_COMPANIONS
from .common import _trusted_notebook_id

logger = logging.getLogger(__name__)


def _current_tool_definitions() -> Dict[str, Dict[str, Any]]:
    """Return the live catalog, honoring monkeypatches on the registry facade."""
    from obsidian_ai_hub.agents import registry as registry_module

    return registry_module.TOOL_DEFINITIONS


def _expand_tool_ids(tool_ids: Sequence[str]) -> List[str]:
    """Append companion tool ids for known primary ids (deduped by caller)."""
    catalog = _current_tool_definitions()
    expanded: List[str] = []
    for tid in tool_ids:
        if not tid:
            continue
        expanded.append(tid)
        if tid in catalog:
            expanded.extend(TOOL_COMPANIONS.get(tid, ()))
    return expanded


def list_available_tools() -> List[Dict[str, Any]]:
    """Return catalog metadata for user-configurable tools (excluding system tools like ask_user)."""
    catalog = _current_tool_definitions()
    available = []
    for tool_id, meta in catalog.items():
        if tool_id in EXCLUDED_CATALOG_TOOL_IDS:
            continue
        available.append(
            {
                "tool_id": tool_id,
                "name": meta["name"],
                "description": meta["description"],
            }
        )
    return available


def resolve_tools(tool_ids: Sequence[str]) -> List[BaseTool]:
    """Validate tool_ids, deduplicate, and return active LangChain BaseTool objects."""
    catalog = _current_tool_definitions()
    tools: List[BaseTool] = []
    seen = set()
    for tid in _expand_tool_ids(tool_ids):
        if not tid or tid in seen:
            continue
        if tid == "notebook_search_sources":
            # Notebook-session-only tool; no context means no Notebook scope.
            continue
        seen.add(tid)
        meta = catalog.get(tid)
        if not meta:
            logger.warning("Requested tool_id '%s' is not in server registry; skipping", tid)
            continue
        if "get_tools" in meta and callable(meta["get_tools"]):
            multi_tools = meta["get_tools"]()
            if isinstance(multi_tools, list):
                tools.extend(multi_tools)
            else:
                tools.append(multi_tools)
        elif "get_tool" in meta and callable(meta["get_tool"]):
            tool_obj = meta["get_tool"]()
            tools.append(tool_obj)
    return tools


def resolve_tools_with_context(
    tool_ids: Sequence[str], trusted_ctx: Dict[str, Any]
) -> List[BaseTool]:
    """Like resolve_tools but binds trusted execution context to context-aware tools.

    Tools that define ``get_tool_with_context`` receive the trusted_ctx
    (agent_id, session_id, run_id, etc.) and can embed it in their closure
    without exposing it to the LLM.

    The trusted_ctx snapshot is shallow-copied per tool so the binding cannot
    be mutated after this function returns (callers may reuse the dict across
    runs or async tasks).
    """
    catalog = _current_tool_definitions()
    tools: List[BaseTool] = []
    seen = set()
    notebook_id = _trusted_notebook_id(trusted_ctx)
    effective_ids = list(tool_ids)
    if notebook_id and "notebook_search_sources" not in effective_ids:
        # Notebook sessions always get the scoped read tool regardless of the
        # Agent's configured tool selection.
        effective_ids.append("notebook_search_sources")
    for tid in _expand_tool_ids(effective_ids):
        if not tid or tid in seen:
            continue
        if tid == "notebook_search_sources" and not notebook_id:
            # Never expose the Notebook tool to ordinary chat sessions.
            continue
        seen.add(tid)
        meta = catalog.get(tid)
        if not meta:
            logger.warning("Requested tool_id '%s' is not in server registry; skipping", tid)
            continue
        if "get_tools_with_context" in meta and callable(meta["get_tools_with_context"]):
            ctx_snapshot = dict(trusted_ctx) if trusted_ctx is not None else {}
            try:
                multi_tools = meta["get_tools_with_context"](ctx_snapshot)
                if isinstance(multi_tools, list):
                    tools.extend(multi_tools)
                else:
                    tools.append(multi_tools)
            except Exception as exc:
                logger.exception("Failed to create contextual tools %s: %s", tid, exc)
                raise
        elif "get_tools" in meta and callable(meta["get_tools"]):
            multi_tools = meta["get_tools"]()
            if isinstance(multi_tools, list):
                tools.extend(multi_tools)
            else:
                tools.append(multi_tools)
        elif "get_tool_with_context" in meta and callable(meta["get_tool_with_context"]):
            ctx_snapshot = dict(trusted_ctx) if trusted_ctx is not None else {}
            try:
                tool_obj = meta["get_tool_with_context"](ctx_snapshot)  # type: ignore[operator]
                tools.append(tool_obj)
            except Exception as exc:
                logger.exception("Failed to create contextual tool %s: %s", tid, exc)
                raise
        elif "get_tool" in meta and callable(meta["get_tool"]):
            tool_obj = meta["get_tool"]()
            tools.append(tool_obj)
    return tools
