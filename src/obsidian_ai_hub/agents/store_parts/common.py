"""Shared DB connection, row conversion, validation and constants for the agent store."""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Generator, Optional, Sequence

from obsidian_ai_hub.database import get_db_connection

# Keep the original logger name so existing logging configuration and filters
# continue to observe agent-store messages after the split.
logger = logging.getLogger("obsidian_ai_hub.agents.store")


def store_facade():
    """Return the compatibility facade module for late-bound internal calls.

    Public store functions must honor monkeypatches applied to
    ``obsidian_ai_hub.agents.store`` attributes, so cross-function calls look
    them up on the facade at call time instead of capturing module-local
    bindings.
    """
    from obsidian_ai_hub.agents import store as store_module

    return store_module


def now_iso() -> str:
    """Return the current UTC timestamp via the facade (monkeypatch-aware)."""
    return store_facade()._now_iso()

@contextmanager
def auto_connection(
    conn: Optional[sqlite3.Connection] = None,
) -> Generator[tuple[sqlite3.Connection, bool], None, None]:
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        yield conn, close_conn
    finally:
        if close_conn:
            conn.close()


@contextmanager
def write_transaction(
    conn: sqlite3.Connection,
    is_generated: bool,
) -> Generator[None, None, None]:
    """Run a write block atomically without changing caller transaction ownership.

    A generated connection commits on success and rolls back on failure like
    ``with conn:``. A caller-supplied connection keeps its outer transaction
    open; our writes are guarded by a savepoint so a failed insert never leaves
    a partial row (e.g. an orphan user message) behind.
    """
    if is_generated:
        with conn:
            yield
        return

    if conn.in_transaction:
        # The caller already owns an open transaction: isolate our writes in a
        # savepoint so a failure undoes only this block.
        savepoint = f"oaih_write_{uuid.uuid4().hex[:8]}"
        conn.execute(f"SAVEPOINT {savepoint}")
        try:
            yield
        except BaseException:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            except sqlite3.Error as rollback_exc:
                # Never mask the original failure if the transaction/savepoint
                # was already rolled back by SQLite.
                logger.warning(
                    "Failed to roll back savepoint %s: %s", savepoint, rollback_exc
                )
            raise
        else:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return

    # No caller transaction yet: let sqlite3 open its implicit transaction on
    # the first write, matching the previous caller-owned connection contract.
    # On failure, roll back only the transaction opened by this block.
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_tool_ids(tool_ids: Sequence[str]) -> list[str]:
    from obsidian_ai_hub.agents.registry import TOOL_COMPANIONS, TOOL_DEFINITIONS

    valid = []
    for tid in tool_ids:
        if tid not in TOOL_DEFINITIONS:
            raise ValueError(f"Unknown tool ID: '{tid}'")
        if tid not in valid:
            valid.append(tid)
        # Persist read-only companions so the saved selection matches what
        # resolution actually grants at run time.
        for companion in TOOL_COMPANIONS.get(tid, ()):
            if companion not in valid:
                valid.append(companion)
    return valid


def _validate_delegate_agent_ids(
    delegate_agent_ids: Sequence[str] | None,
    self_agent_id: Optional[str],
    conn: sqlite3.Connection,
) -> list[str]:
    if not delegate_agent_ids:
        return []

    valid: list[str] = []
    for target_id in delegate_agent_ids:
        if not isinstance(target_id, str):
            continue
        clean_id = target_id.strip()
        if not clean_id:
            continue
        if self_agent_id and clean_id == self_agent_id:
            raise ValueError("Agent cannot set itself as a delegate target.")
        if clean_id in valid:
            continue

        cursor = conn.execute("SELECT 1 FROM agents WHERE agent_id = ?;", (clean_id,))
        if not cursor.fetchone():
            raise ValueError(f"Delegate target agent '{clean_id}' does not exist.")
        valid.append(clean_id)

    return valid


def _normalize_advanced_params(raw: Any) -> dict[str, Any]:
    """Normalize user-supplied advanced_params to the stored shape.

    Stored shape: {"max_tokens": int, "reasoning": {"effort": str}}
    No range checks; only structural sanitization. Empty/invalid values are dropped.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    # max_tokens: accept int-like value
    if "max_tokens" in raw:
        val = raw["max_tokens"]
        if val is not None and val != "":
            try:
                # Allow string numbers from JSON/form
                iv = int(val)  # type: ignore[arg-type]
                out["max_tokens"] = iv
            except (ValueError, TypeError):
                # Invalid value: drop silently (API validation will have rejected
                # non-int via Pydantic if sent strictly; this is for loose storage)
                pass
    # reasoning.effort: free text in phase 1
    if "reasoning" in raw and isinstance(raw["reasoning"], dict):
        effort = raw["reasoning"].get("effort")
        if isinstance(effort, str):
            clean = effort.strip()
            if clean:
                out["reasoning"] = {"effort": clean}
    # Also accept flat reasoning_effort for backward/looser input shape
    elif "reasoning_effort" in raw and isinstance(raw["reasoning_effort"], str):
        clean = raw["reasoning_effort"].strip()
        if clean:
            out["reasoning"] = {"effort": clean}
    return out


def _advanced_params_from_row(row: sqlite3.Row) -> dict[str, Any]:
    try:
        raw_json = row["advanced_params_json"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        return {}
    if not raw_json:
        return {}
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return {}
    normalized = _normalize_advanced_params(parsed)
    # If stored value was already normalized, return as-is but ensure shape
    # If raw_json contained extra keys, normalized will have dropped them
    return normalized


def _advanced_params_to_json(params: Any) -> str:
    normalized = _normalize_advanced_params(params if params is not None else {})
    return json.dumps(normalized, ensure_ascii=False)


def _normalize_default_vault_ids(raw: Any) -> list[str]:
    """Normalize user-supplied default Vault IDs to a non-empty ID list.

    Shape-only normalization: non-empty strings, deduped in order. Unknown
    IDs are kept (registry membership is checked at use time); an empty
    result falls back to ``["main"]``.
    """
    ids: list[str] = []
    if isinstance(raw, (list, tuple)):
        candidates = list(raw)
    elif raw is None:
        candidates = []
    else:
        candidates = [raw]
    for item in candidates:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if cleaned and cleaned not in ids:
            ids.append(cleaned)
    return ids or ["main"]


def _default_vault_ids_from_row(row: sqlite3.Row) -> list[str]:
    try:
        raw_json = row["default_vault_ids_json"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        return ["main"]
    if not raw_json:
        return ["main"]
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return ["main"]
    return _normalize_default_vault_ids(parsed)


def _default_vault_ids_to_json(ids: Any) -> str:
    return json.dumps(_normalize_default_vault_ids(ids), ensure_ascii=False)


def _row_to_agent(row: sqlite3.Row) -> dict[str, Any]:
    tool_ids = []
    if row["tool_ids_json"]:
        try:
            tool_ids = json.loads(row["tool_ids_json"])
        except (json.JSONDecodeError, TypeError):
            tool_ids = []
    delegate_agent_ids = []
    try:
        raw_del = row["delegate_agent_ids_json"]  # type: ignore[index]
        if raw_del:
            parsed_del = json.loads(raw_del)
            if isinstance(parsed_del, list):
                delegate_agent_ids = [str(x) for x in parsed_del if isinstance(x, str)]
    except (IndexError, KeyError, ValueError, json.JSONDecodeError, TypeError):
        delegate_agent_ids = []

    advanced_params = _advanced_params_from_row(row)
    try:
        pinned_at = row["pinned_at"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        pinned_at = None
    return {
        "agent_id": row["agent_id"],
        "name": row["name"],
        "system_prompt": row["system_prompt"],
        "provider": row["provider"],
        "model": row["model"],
        "tool_ids": tool_ids,
        "delegate_agent_ids": delegate_agent_ids,
        "default_vault_ids": _default_vault_ids_from_row(row),
        "advanced_params": advanced_params,
        "pinned_at": pinned_at,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
    try:
        pinned_at = row["pinned_at"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        pinned_at = None
    try:
        title_is_edited = bool(row["title_is_edited"])  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        title_is_edited = False
    try:
        is_ephemeral = bool(row["is_ephemeral"])  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        is_ephemeral = False
    return {
        "session_id": row["session_id"],
        "agent_id": row["agent_id"],
        "title": row["title"],
        "title_is_edited": title_is_edited,
        "pinned_at": pinned_at,
        "source": _safe_row_get(row, "source"),
        # Notebook-bound sessions carry the trusted Notebook id (v97 column).
        # Regular chat / Task / Workflow sessions keep None.
        "notebook_id": _safe_row_get(row, "notebook_id"),
        "is_ephemeral": is_ephemeral,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
    attachments: list[dict[str, Any]] = []
    # attachments_json added in v24; tolerate missing column on pre-migration rows
    try:
        raw = row["attachments_json"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        raw = None
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                attachments = [item for item in parsed if isinstance(item, dict)]
        except (json.JSONDecodeError, TypeError):
            attachments = []
    context_refs: list[dict[str, Any]] = []
    # context_refs_json added in v55; tolerate missing column on pre-migration rows
    try:
        raw_refs = row["context_refs_json"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        raw_refs = None
    if raw_refs:
        try:
            parsed_refs = json.loads(raw_refs)
            if isinstance(parsed_refs, list):
                context_refs = [
                    item for item in parsed_refs if isinstance(item, dict)
                ]
        except (json.JSONDecodeError, TypeError):
            context_refs = []
    return {
        "message_id": row["message_id"],
        "session_id": row["session_id"],
        "sequence": row["sequence"],
        "role": row["role"],
        "content": row["content"],
        "attachments": attachments,
        "context_refs": context_refs,
        "created_at": row["created_at"],
    }


AGENT_SESSION_SOURCES = frozenset({"chat", "notebook", "task", "workflow", "realtime"})


EMPTY_CHAT_SESSION_TITLE = "新しい会話"


EPHEMERAL_SESSION_TTL_HOURS = 24


AGENT_NON_TERMINAL_STATUSES = frozenset({"queued", "running", "cancelling", "waiting_user"})


AGENT_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "interrupted"})


AGENT_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelling", "interrupted", "failed"}),
    "running": frozenset(
        {"succeeded", "failed", "cancelled", "cancelling", "waiting_user", "interrupted"}
    ),
    "cancelling": frozenset({"cancelled", "failed", "interrupted", "succeeded"}),
    "waiting_user": frozenset(
        {"running", "succeeded", "failed", "cancelled", "interrupted", "cancelling", "queued"}
    ),
}


AGENT_EVENT_TYPES = frozenset(
    {
        "thinking",
        "tool_call_detected",
        "tool_call_start",
        "tool_call_end",
        "text_append",
        "user_question",
        "done",
        "error",
        "cancelled",
    }
)


def _safe_row_get(row: sqlite3.Row, key: str) -> Any | None:
    try:
        return row[key]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        return None


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r["name"] == column for r in cur.fetchall())
    except sqlite3.Error:
        return False


def is_agent_terminal(status: str) -> bool:
    return status in AGENT_TERMINAL_STATUSES


def is_agent_non_terminal(status: str) -> bool:
    return status in AGENT_NON_TERMINAL_STATUSES


def _validate_agent_transition(from_status: str, to_status: str) -> None:
    if from_status == to_status:
        return
    allowed = AGENT_ALLOWED_TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise ValueError(
            f"Agent run transition '{from_status}' -> '{to_status}' is not allowed."
        )


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    used_tools = []
    if row["used_tools_json"]:
        try:
            used_tools = json.loads(row["used_tools_json"])
        except (json.JSONDecodeError, TypeError):
            used_tools = []

    created_hitl_run_ids = []
    if row["created_hitl_run_ids_json"]:
        try:
            created_hitl_run_ids = json.loads(row["created_hitl_run_ids_json"])
        except (json.JSONDecodeError, TypeError):
            created_hitl_run_ids = []

    tool_calls: list[dict[str, Any]] = []
    # tool_calls_json added in v22; tolerate missing column on pre-migration rows
    try:
        raw = row["tool_calls_json"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        raw = None
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                tool_calls = parsed
        except (json.JSONDecodeError, TypeError):
            tool_calls = []

    try:
        hitl_run_id = row["hitl_run_id"]  # type: ignore[index]
    except (IndexError, KeyError, ValueError):
        hitl_run_id = None

    slash_invocation = None
    try:
        raw_slash = row["slash_invocation_json"]  # type: ignore[index]
        if raw_slash:
            slash_invocation = json.loads(raw_slash)
    except (IndexError, KeyError, ValueError, json.JSONDecodeError, TypeError):
        slash_invocation = None

    return {
        "run_id": row["run_id"],
        "session_id": row["session_id"],
        "user_message_id": row["user_message_id"],
        "assistant_message_id": row["assistant_message_id"],
        "status": row["status"],
        "hitl_run_id": hitl_run_id,
        "slash_invocation": slash_invocation,
        "used_tools": used_tools,
        "created_hitl_run_ids": created_hitl_run_ids,
        "tool_calls": tool_calls,
        "error_message": row["error_message"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "idempotency_key": _safe_row_get(row, "idempotency_key"),
        "idempotency_hash": _safe_row_get(row, "idempotency_hash"),
        "created_instance_id": _safe_row_get(row, "created_instance_id"),
        "worker_instance_id": _safe_row_get(row, "worker_instance_id"),
    }


_PINNED_AT_UNSET: Any = object()
