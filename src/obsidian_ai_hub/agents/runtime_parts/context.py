"""Prior-context formatting and tool-result extraction helpers."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from .common import (
    _PRIOR_RUN_MAX_CHARS,
    _PRIOR_TOOL_ARGS_MAX_CHARS,
    _PRIOR_TOOL_ERROR_MAX_CHARS,
    _PRIOR_TOOL_RESULTS_MAX_RUNS,
    _PRIOR_TOOL_RESULT_MAX_CHARS,
    runtime_facade,
)

def _shorten_prior_text(text: str, limit: int) -> str:
    """Shorten text to ``limit`` chars, marking truncation with lengths."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n…(truncated, showing first {limit} chars of {len(text)} chars)"


def _format_prior_tool_call(record: Dict[str, Any]) -> str:
    """Format one persisted tool-call record for prior-turn carry-over."""
    facade = runtime_facade()
    call_id = str(record.get("id") or record.get("call_id") or "unknown")
    tool_name = str(record.get("tool_name") or record.get("name") or "unknown")
    status = str(record.get("status") or "unknown")
    raw_args = record.get("args")
    if isinstance(raw_args, str):
        args_str = raw_args
    else:
        try:
            args_str = json.dumps(raw_args, ensure_ascii=False)
        except (TypeError, ValueError):
            args_str = str(raw_args)
    args_str = facade._shorten_prior_text(args_str, _PRIOR_TOOL_ARGS_MAX_CHARS)
    raw_error = record.get("error")
    if raw_error is None:
        error_str = "none"
    else:
        error_str = facade._shorten_prior_text(str(raw_error), _PRIOR_TOOL_ERROR_MAX_CHARS)
    raw_result = record.get("result")
    if raw_result is None:
        result_str = ""
    elif isinstance(raw_result, str):
        result_str = raw_result
    else:
        try:
            result_str = json.dumps(raw_result, ensure_ascii=False)
        except (TypeError, ValueError):
            result_str = str(raw_result)
    if len(result_str) <= _PRIOR_TOOL_RESULT_MAX_CHARS:
        result_part = result_str
    else:
        result_part = (
            f"{result_str[:_PRIOR_TOOL_RESULT_MAX_CHARS]}"
            f"\n…(excerpt: showing first {_PRIOR_TOOL_RESULT_MAX_CHARS} chars"
            f" of {len(result_str)} chars)"
        )
    return (
        f"- call_id={call_id} tool={tool_name} status={status} "
        f"args={args_str} error={error_str} result={result_part}"
    )


def _format_prior_tool_records(
    records: List[Dict[str, Any]], budget: int = _PRIOR_RUN_MAX_CHARS
) -> str:
    """Format tool-call records within ``budget`` chars, omitting oldest first."""
    if not records:
        return "(no tool calls)"
    facade = runtime_facade()
    formatted = [facade._format_prior_tool_call(r) for r in records]
    total = len(formatted)
    for keep in range(total, 0, -1):
        omitted = total - keep
        kept_parts = formatted[total - keep :]
        if omitted > 0:
            omission_line = (
                f"(omitted {omitted} older call(s) due to 4000-char budget)"
            )
            candidate = omission_line + "\n" + "\n".join(kept_parts)
        else:
            candidate = "\n".join(kept_parts)
        if len(candidate) <= budget:
            return candidate
    # Even the newest single call does not fit; truncate it to the budget.
    omitted = total - 1
    omission_line = (
        f"(omitted {omitted} older call(s) due to 4000-char budget)"
        if omitted > 0
        else ""
    )
    overhead = len(omission_line) + 1 if omission_line else 0
    allowed = max(0, budget - overhead - 60)
    newest = formatted[-1]
    if len(newest) > allowed and allowed > 0:
        newest = newest[:allowed] + "\n…(truncated to fit 4000-char run budget)"
    candidate = (omission_line + "\n" if omission_line else "") + newest
    return candidate[:budget]


def _format_prior_run(
    run_id: str, records: List[Dict[str, Any]], budget: int = _PRIOR_RUN_MAX_CHARS
) -> str:
    """Format one prior run section, bounded by ``budget`` chars."""
    header = f"[run run_id={run_id} calls={len(records)}]"
    remaining = budget - len(header) - 1
    if remaining <= 0:
        return header[:budget]
    calls_text = runtime_facade()._format_prior_tool_records(records, remaining)
    section = f"{header}\n{calls_text}"
    return section[:budget]


def _select_prior_runs(
    runs: Sequence[Dict[str, Any]],
    current_run_id: Optional[str],
    limit: int = _PRIOR_TOOL_RESULTS_MAX_RUNS,
) -> List[Dict[str, Any]]:
    """Select the most recent succeeded runs that hold tool calls."""
    filtered = [
        r
        for r in runs
        if r.get("status") == "succeeded"
        and r.get("run_id") != current_run_id
        and isinstance(r.get("tool_calls"), list)
        and len(r.get("tool_calls") or []) > 0
    ]
    if len(filtered) > limit:
        return filtered[-limit:]
    return filtered


def _get_prior_runs_for_context(
    session_id: str,
    current_run_id: Optional[str],
    limit: int = _PRIOR_TOOL_RESULTS_MAX_RUNS,
) -> List[Dict[str, Any]]:
    """Fetch the most recent succeeded runs with tool calls for a session."""
    facade = runtime_facade()
    runs = facade.store.list_runs(session_id)
    return facade._select_prior_runs(runs, current_run_id, limit)


def _build_prior_tool_results_block(
    prior_runs: Sequence[Dict[str, Any]],
    resumed_records: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    """Build the <untrusted_prior_tool_results> system-prompt block.

    Returns an empty string when there is nothing to carry over, so callers
    can omit the block entirely instead of sending a "(no results)" placeholder.
    """
    prior_list = list(prior_runs or [])
    cleaned_resumed = [x for x in (resumed_records or []) if isinstance(x, dict)]
    if not prior_list and not cleaned_resumed:
        return ""
    facade = runtime_facade()
    lines = [
        "<untrusted_prior_tool_results>",
        "Covered by [Common safety rules] above. Excerpts only; "
        "re-run the original read tool if you need fresher or wider data.",
    ]
    if prior_list:
        lines.append(f"[prior completed runs: {len(prior_list)}]")
        for r in prior_list:
            records = [x for x in (r.get("tool_calls") or []) if isinstance(x, dict)]
            lines.append(
                facade._format_prior_run(
                    str(r.get("run_id") or "unknown"),
                    records,
                    _PRIOR_RUN_MAX_CHARS,
                )
            )
    if cleaned_resumed:
        lines.append(
            "[current run pre-interruption tool results "
            f"calls={len(cleaned_resumed)}]"
        )
        lines.append(facade._format_prior_tool_records(cleaned_resumed, _PRIOR_RUN_MAX_CHARS))
    lines.append("</untrusted_prior_tool_results>")
    return "\n".join(lines)


def _extract_hitl_run_ids(tool_result: Any) -> list[str]:
    """Extract hitl_run_ids list from tool output JSON string or dict if present."""
    if not tool_result:
        return []

    data = None
    if isinstance(tool_result, dict):
        data = tool_result
    elif isinstance(tool_result, str):
        try:
            data = json.loads(tool_result)
        except (json.JSONDecodeError, TypeError):
            pass

    if not isinstance(data, dict):
        return []

    res: list[str] = []
    if data.get("hitl_run_id"):
        res.append(str(data["hitl_run_id"]))

    raw_ids = data.get("created_hitl_run_ids")
    if isinstance(raw_ids, list):
        for item in raw_ids:
            if isinstance(item, str) and item and item not in res:
                res.append(item)

    return res


def _extract_hitl_run_id(tool_result: Any) -> Optional[str]:
    """Extract first hitl_run_id from tool output JSON string or dict if present."""
    ids = runtime_facade()._extract_hitl_run_ids(tool_result)
    return ids[0] if ids else None


_SOURCE_PRODUCING_TOOLS = frozenset({"notebook_search_sources"})


_MAX_NOTEBOOK_SOURCES = 10


_SOURCE_KEYS = frozenset(
    {
        "notebook_source_id",
        "source_id",
        "representation_id",
        "passage_id",
        "title",
        "position_label",
        "normalized_url",
        "excerpt",
    }
)


def _extract_notebook_sources(
    tool_name: str, tool_result: Any
) -> Optional[list[dict[str, Any]]]:
    """Extract structured ``sources[]`` from a tool result, or None.

    Only :data:`_SOURCE_PRODUCING_TOOLS` are honored; everything else returns
    None so unrelated tool output can never grow a sources field. Entries are
    validated (dict with a non-empty ``passage_id``), reduced to
    :data:`_SOURCE_KEYS`, merged with the matching item text as ``excerpt``,
    and capped at :data:`_MAX_NOTEBOOK_SOURCES`.
    """
    if tool_name not in _SOURCE_PRODUCING_TOOLS:
        return None
    data = None
    if isinstance(tool_result, dict):
        data = tool_result
    elif isinstance(tool_result, str):
        try:
            data = json.loads(tool_result)
        except (json.JSONDecodeError, TypeError):
            return None
    if not isinstance(data, dict):
        return None
    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        return None
    raw_items = data.get("items")
    excerpts: dict[str, str] = {}
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            pid = item.get("passage_id")
            text = item.get("text")
            if isinstance(pid, str) and pid and isinstance(text, str) and text:
                excerpts.setdefault(pid, text)
    sources: list[dict[str, Any]] = []
    for entry in raw_sources:
        if not isinstance(entry, dict):
            continue
        passage_id = entry.get("passage_id")
        if not isinstance(passage_id, str) or not passage_id:
            continue
        cleaned = {
            key: entry[key]
            for key in _SOURCE_KEYS
            if key in entry and key != "excerpt"
        }
        excerpt = excerpts.get(passage_id)
        if excerpt is not None:
            cleaned["excerpt"] = excerpt[:2000]
        sources.append(cleaned)
        if len(sources) >= _MAX_NOTEBOOK_SOURCES:
            break
    return sources or None
