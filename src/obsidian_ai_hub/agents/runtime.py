"""LLM conversation runtime and SSE event stream generator for AI agents.

This module remains the compatibility import surface for the runtime.  The
implementation is split under :mod:`obsidian_ai_hub.agents.runtime_parts`:
shared constants in ``common``, prior-context/tool-result helpers in
``context``, delegation/subagent execution in ``delegation``, streaming and
message/tool-validation helpers in ``streaming``, and the main
``generate_agent_stream`` loop in ``agent_stream``.
"""

from __future__ import annotations

from .runtime_parts.common import (
    SYSTEM_SAFETY_PROMPT,
    _PRIOR_TOOL_RESULTS_MAX_RUNS,
    _PRIOR_RUN_MAX_CHARS,
    _PRIOR_TOOL_RESULT_MAX_CHARS,
    _PRIOR_TOOL_ARGS_MAX_CHARS,
    _PRIOR_TOOL_ERROR_MAX_CHARS,
    DEFAULT_AGENT_MAX_TOKENS,
    logger,
)
from .runtime_parts.context import (
    _shorten_prior_text,
    _format_prior_tool_call,
    _format_prior_tool_records,
    _format_prior_run,
    _select_prior_runs,
    _get_prior_runs_for_context,
    _build_prior_tool_results_block,
    _extract_hitl_run_ids,
    _extract_hitl_run_id,
    _SOURCE_PRODUCING_TOOLS,
    _MAX_NOTEBOOK_SOURCES,
    _SOURCE_KEYS,
    _extract_notebook_sources,
)
from .runtime_parts.delegation import (
    DelegationContext,
    delegate_subagent,
    execute_subagent_core,
)
from .runtime_parts.streaming import (
    _truncate,
    _format_sse,
    _tool_chunk_value,
    _tool_chunk_index,
    _call_key,
    generate_session_title,
    _build_user_message,
    _stream_llm_turn,
    _validated_tool_calls,
    _resolve_run_tool_ids,
)
from .runtime_parts.agent_stream import (
    generate_agent_stream,
)
from obsidian_ai_hub.agents import notebook_context, registry, store
from obsidian_ai_hub.utils import config, execution_logger
from obsidian_ai_hub.utils.llm_client import create_langchain_llm, generate_llm_response

__all__ = [
    '_build_prior_tool_results_block',
    '_build_user_message',
    '_call_key',
    '_extract_hitl_run_id',
    '_extract_hitl_run_ids',
    '_extract_notebook_sources',
    '_format_prior_run',
    '_format_prior_tool_call',
    '_format_prior_tool_records',
    '_format_sse',
    '_get_prior_runs_for_context',
    '_MAX_NOTEBOOK_SOURCES',
    '_PRIOR_RUN_MAX_CHARS',
    '_PRIOR_TOOL_ARGS_MAX_CHARS',
    '_PRIOR_TOOL_ERROR_MAX_CHARS',
    '_PRIOR_TOOL_RESULT_MAX_CHARS',
    '_PRIOR_TOOL_RESULTS_MAX_RUNS',
    '_resolve_run_tool_ids',
    '_select_prior_runs',
    '_shorten_prior_text',
    '_SOURCE_KEYS',
    '_SOURCE_PRODUCING_TOOLS',
    '_stream_llm_turn',
    '_tool_chunk_index',
    '_tool_chunk_value',
    '_truncate',
    '_validated_tool_calls',
    'config',
    'create_langchain_llm',
    'DEFAULT_AGENT_MAX_TOKENS',
    'delegate_subagent',
    'DelegationContext',
    'execute_subagent_core',
    'execution_logger',
    'generate_agent_stream',
    'generate_llm_response',
    'generate_session_title',
    'logger',
    'notebook_context',
    'registry',
    'store',
    'SYSTEM_SAFETY_PROMPT',
]
