import json
import logging
import sqlite3
from contextvars import ContextVar, Token
from datetime import datetime, timezone, timedelta
import traceback
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple

from obsidian_ai_hub.database import get_db_connection

logger = logging.getLogger(__name__)

# ContextVar to propagate run_id
current_run_id: ContextVar[Optional[str]] = ContextVar("current_run_id", default=None)

# ContextVar to attribute LLM calls to the Agent Run that produces them.
# Separate from ``current_run_id``: ``llm_call_logs.run_id`` is the CLI
# command-run foreign key and must stay NULL for Agent calls.
current_agent_run_id: ContextVar[Optional[str]] = ContextVar(
    "current_agent_run_id", default=None
)

# Set while an ephemeral (temporary) agent conversation runs so its LLM
# calls are never written to the execution log. The conversation rows
# themselves are deleted by TTL purge, but llm_call_logs rows have no FK
# cascade to agent runs and would otherwise be orphaned.
_suppress_execution_logging: ContextVar[bool] = ContextVar(
    "suppress_execution_logging", default=False
)


def suppress_execution_logging() -> Token[bool]:
    """Suppress LLM-call logging in the current context; reset with the token."""
    return _suppress_execution_logging.set(True)


def execution_logging_suppressed() -> bool:
    """Return True when LLM-call logging is suppressed in the current context."""
    return bool(_suppress_execution_logging.get())


def reset_execution_logging(token: Token[bool]) -> None:
    """Reset a token obtained from :func:`suppress_execution_logging`."""
    _suppress_execution_logging.reset(token)


def set_agent_run_id(run_id: str) -> Token[Optional[str]]:
    """Attribute subsequent LLM calls in this context to an Agent Run."""
    return current_agent_run_id.set(str(run_id))


def reset_agent_run_id(token: Token[Optional[str]]) -> None:
    """Reset a token obtained from :func:`set_agent_run_id`."""
    current_agent_run_id.reset(token)


def mask_sensitive_dict(d: Any) -> Any:
    """
    Recursively mask sensitive keys in a dictionary or nested structures.
    Sensitive keys are those containing 'token', 'secret', 'password', or 'api_key' as substrings.
    """
    if isinstance(d, dict):
        masked = {}
        for k, v in d.items():
            if any(substring in k.lower() for substring in ("token", "secret", "password", "api_key")):
                masked[k] = "********"
            else:
                masked[k] = mask_sensitive_dict(v)
        return masked
    elif isinstance(d, list):
        return [mask_sensitive_dict(item) for item in d]
    return d


def cleanup_old_logs_now(days: int = 30) -> dict[str, int]:
    """Clean old execution logs, stale empty Web-chat sessions, and ephemeral sessions.

    Empty chat sessions are retained through their creation day and become
    eligible from the next JST day. Ephemeral sessions are purged by idle TTL
    regardless of messages.  Each domain keeps its own transaction so
    a failed session purge cannot partially roll back an already-completed log
    cleanup; unexpected failures are propagated to the scheduled command.
    """
    conn = get_db_connection()
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with conn:
            llm_result = conn.execute(
                "DELETE FROM llm_call_logs WHERE started_at < ?", (cutoff,)
            )
            command_result = conn.execute(
                "DELETE FROM command_runs WHERE started_at < ?", (cutoff,)
            )
    finally:
        conn.close()

    from obsidian_ai_hub.agents import store as agent_store

    empty_sessions = agent_store.purge_empty_chat_sessions()
    ephemeral_sessions = agent_store.purge_ephemeral_sessions()
    return {
        "llm_call_logs": llm_result.rowcount,
        "command_runs": command_result.rowcount,
        "empty_agent_sessions": empty_sessions,
        "ephemeral_agent_sessions": ephemeral_sessions,
    }


def upsert_job_state(
    job_id: str,
    *,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[Exception] = None,
    now_iso: Optional[str] = None,
) -> None:
    """Upsert a single job_state row for a high-frequency job.

    Three modes:
    - Empty success (no work attempted): increment consecutive_empty_count,
      keep last_processed_at, clear last_error_*.
    - Non-empty success (work attempted): reset consecutive_empty_count to 0;
      update last_processed_at only when processed > 0; refresh latest counts;
      clear last_error_*.
    - Failure (exception raised): update last_error_*; leave
      consecutive_empty_count and last_processed_at unchanged.

    `result` is the dict returned by the command (processed/skipped/failed).
    """
    conn = get_db_connection()
    try:
        now = now_iso or datetime.now(timezone.utc).isoformat()
        processed = int((result or {}).get("processed", 0) or 0)
        skipped = int((result or {}).get("skipped", 0) or 0)
        failed = int((result or {}).get("failed", 0) or 0)
        is_empty = processed == 0 and failed == 0
        is_error = error is not None

        # Current row, used only to derive increments/preserved fields. The
        # write below is a single atomic upsert, so a concurrent first-write
        # cannot raise IntegrityError on the primary key.
        cur = conn.execute("SELECT * FROM job_state WHERE job_id = ?", (job_id,))
        row = cur.fetchone()

        if row is None:
            if is_error:
                consecutive_empty = 0
                last_processed = None
                last_error_at = now
                last_error_msg = str(error)
                last_error_type = type(error).__name__
            elif is_empty:
                consecutive_empty = 1
                last_processed = None
                last_error_at = None
                last_error_msg = None
                last_error_type = None
            else:
                consecutive_empty = 0
                last_processed = now if processed > 0 else None
                last_error_at = None
                last_error_msg = None
                last_error_type = None
        else:
            if is_error:
                consecutive_empty = row["consecutive_empty_count"]
                last_processed = row["last_processed_at"]
                last_error_at = now
                last_error_msg = str(error)
                last_error_type = type(error).__name__
            elif is_empty:
                consecutive_empty = row["consecutive_empty_count"] + 1
                last_processed = row["last_processed_at"]
                last_error_at = None
                last_error_msg = None
                last_error_type = None
            else:
                consecutive_empty = 0
                last_processed = now if processed > 0 else row["last_processed_at"]
                last_error_at = None
                last_error_msg = None
                last_error_type = None

        conn.execute(
            """
            INSERT INTO job_state (
                job_id, last_check_at, consecutive_empty_count,
                last_processed_at, last_error_at, last_error_message, last_error_type,
                processed_count, skipped_count, failed_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                last_check_at = excluded.last_check_at,
                consecutive_empty_count = excluded.consecutive_empty_count,
                last_processed_at = excluded.last_processed_at,
                last_error_at = excluded.last_error_at,
                last_error_message = excluded.last_error_message,
                last_error_type = excluded.last_error_type,
                processed_count = excluded.processed_count,
                skipped_count = excluded.skipped_count,
                failed_count = excluded.failed_count,
                updated_at = excluded.updated_at
            """,
            (
                job_id, now, consecutive_empty,
                last_processed, last_error_at, last_error_msg, last_error_type,
                processed, skipped, failed, now,
            ),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to upsert job state: %s", e)
    finally:
        conn.close()


def suppress_command_run(run_id: str) -> bool:
    """Delete a command run that turned out to be an empty no-op run.

    Removes the command_runs row and, via ON DELETE CASCADE, any child LLM
    call logs. Refuses to delete when LLM call logs exist for the run, since
    that indicates real work happened and the logs must be preserved.

    Returns True when the run was suppressed.
    """
    conn = get_db_connection()
    try:
        cur = conn.execute(
            "SELECT 1 FROM llm_call_logs WHERE run_id = ? LIMIT 1", (run_id,)
        )
        if cur.fetchone() is not None:
            return False
        conn.execute("DELETE FROM command_runs WHERE run_id = ?", (run_id,))
        conn.commit()
        return True
    except Exception as e:
        logger.error("Failed to suppress command run: %s", e)
        return False
    finally:
        conn.close()


def list_job_states() -> List[Dict[str, Any]]:
    """Return all job_state rows ordered by most recent check first."""
    conn = get_db_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM job_state ORDER BY last_check_at DESC"
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def start_command_run(run_id: str, command: str, args: Dict[str, Any]) -> None:
    """Logs the start of a command run."""
    conn = get_db_connection()
    try:
        started_at = datetime.now(timezone.utc).isoformat()
        args_json = json.dumps(mask_sensitive_dict(args), ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO command_runs (run_id, command, args_json, started_at, status)
            VALUES (?, ?, ?, ?, 'running')
            """,
            (run_id, command, args_json, started_at),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to start command run: %s", e)
    finally:
        conn.close()


def succeed_command_run(run_id: str, result: Any) -> None:
    """Logs the success of a command run with a summary of the result.

    Only transitions rows still in ``running``: a row already reclaimed as
    failed (e.g. by stale recovery racing a long-lived process) is never
    resurrected, so the audit trail and the collector's recovery-time
    reporting stay intact.
    """
    conn = get_db_connection()
    try:
        finished_at = datetime.now(timezone.utc).isoformat()
        # Create summary (up to 2000 chars)
        if result is None:
            summary = "No return value"
        else:
            summary = str(result)[:2000]

        conn.execute(
            """
            UPDATE command_runs
            SET finished_at = ?, status = 'succeeded', summary = ?
            WHERE run_id = ? AND status = 'running'
            """,
            (finished_at, summary, run_id),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to succeed command run: %s", e)
    finally:
        conn.close()


def fail_command_run(
    run_id: str,
    exc: BaseException,
    *,
    summary: Optional[str] = None,
) -> None:
    """Logs the failure of a command run with traceback.

    Only transitions rows still in ``running``; never overwrites a terminal
    status recorded earlier (see :func:`succeed_command_run`). ``summary`` is
    stored for failures that still produced a useful overview (for example a
    partial backup), while ordinary failures keep it unset.
    """
    conn = get_db_connection()
    try:
        finished_at = datetime.now(timezone.utc).isoformat()
        exc_type = type(exc).__name__
        exc_msg = str(exc)
        tb_str = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

        conn.execute(
            """
            UPDATE command_runs
            SET finished_at = ?, status = 'failed', summary = COALESCE(?, summary),
                exception_type = ?, exception_message = ?, traceback = ?
            WHERE run_id = ? AND status = 'running'
            """,
            (finished_at, summary, exc_type, exc_msg, tb_str, run_id),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to fail command run: %s", e)
    finally:
        conn.close()


class BackupTargetLike(Protocol):
    """Structural type for backup target results persisted with a run."""

    source: str
    destination: str
    status: str
    error_message: Optional[str]


def record_backup_run_targets(
    run_id: str,
    targets: Sequence[BackupTargetLike],
) -> None:
    """Persist per-target backup outcomes for a command run.

    The sequence is stored in the order the targets were attempted. Existing
    rows for the same order are replaced so a retried log write does not
    duplicate targets.
    """
    if not targets:
        return
    conn = get_db_connection()
    try:
        with conn:
            for order, target in enumerate(targets, start=1):
                conn.execute(
                    """
                    INSERT INTO backup_run_targets (
                        run_id, target_order, source, destination, status, error_message
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, target_order) DO UPDATE SET
                        source = excluded.source,
                        destination = excluded.destination,
                        status = excluded.status,
                        error_message = excluded.error_message
                    """,
                    (
                        run_id,
                        order,
                        target.source,
                        target.destination,
                        target.status,
                        target.error_message,
                    ),
                )
    except Exception as e:
        logger.error("Failed to record backup run targets: %s", e)
    finally:
        conn.close()


# Rows are only ever transitioned to a terminal status, so a killed process
# cannot be distinguished from a still-running one by status alone. The
# recovery below marks such orphans as ``failed`` with the StaleRunning
# pseudo exception type instead of introducing new statuses: the
# command_runs/llm_call_logs CHECK constraints, the API literals and the
# Web UI filters all keep their 3-value (running/succeeded/failed) contract.
STALE_RUNNING_EXCEPTION_TYPE = "StaleRunning"
STALE_RUNNING_MESSAGE = "No terminal status recorded"


def _resolve_stale_hours(stale_hours: Optional[int]) -> int:
    if stale_hours is not None:
        return int(stale_hours)
    from obsidian_ai_hub.utils import config

    return int(config.SYSTEM_MAINTENANCE_STALE_RUNNING_HOURS)


def _as_utc(now: Optional[datetime]) -> datetime:
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return ref.astimezone(timezone.utc)


def finalize_command_run_unless_terminal(
    run_id: str,
    *,
    exception_type: str = "Interrupted",
    message: Optional[str] = None,
    now_iso: Optional[str] = None,
) -> bool:
    """Best-effort backstop: mark a still-``running`` command run as ``failed``.

    Used in CLI ``finally`` blocks so every in-process exit path leaves a
    terminal status. The update is conditional on ``status='running'``, so it
    is a no-op (returns False) when the run was already finalized — e.g. by
    the normal succeed/fail path or by ``suppress_command_run``. Never raises.
    """
    conn = None
    try:
        conn = get_db_connection()
        finished_at = now_iso or datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            UPDATE command_runs
            SET finished_at = ?, status = 'failed', exception_type = ?, exception_message = ?
            WHERE run_id = ? AND status = 'running'
            """,
            (finished_at, exception_type, message or STALE_RUNNING_MESSAGE, run_id),
        )
        conn.commit()
        return bool(cur.rowcount)
    except Exception as e:
        logger.error("Failed to finalize command run: %s", e)
        return False
    finally:
        if conn is not None:
            conn.close()


def recover_stale_command_runs(
    stale_hours: Optional[int] = None,
    *,
    now: Optional[datetime] = None,
) -> int:
    """Transition orphaned ``running`` command runs to ``failed``.

    Targets rows older than ``stale_hours`` (default
    ``SYSTEM_MAINTENANCE_STALE_RUNNING_HOURS``) — i.e. runs whose process was
    killed before it could record a terminal status. Records the recovery
    time as ``finished_at`` so the row is reported exactly once by the
    failure collector. Only ever touches rows still in ``running``, so
    repeated calls never double-update or double-notify. Raises on DB errors
    so the scheduler can log them loudly.
    """
    ref = _as_utc(now)
    finished_at = ref.isoformat()
    cutoff = (ref - timedelta(hours=_resolve_stale_hours(stale_hours))).isoformat()
    message = f"{STALE_RUNNING_MESSAGE} (recovered at {finished_at})"
    conn = None
    try:
        conn = get_db_connection()
        cur = conn.execute(
            """
            UPDATE command_runs
            SET finished_at = ?, status = 'failed',
                exception_type = ?, exception_message = ?
            WHERE status = 'running' AND started_at < ?
            """,
            (finished_at, STALE_RUNNING_EXCEPTION_TYPE, message, cutoff),
        )
        conn.commit()
        return cur.rowcount or 0
    finally:
        if conn is not None:
            conn.close()


def recover_stale_llm_calls(
    stale_hours: Optional[int] = None,
    *,
    now: Optional[datetime] = None,
) -> int:
    """Transition orphaned ``running`` LLM call logs to ``failed``.

    Same contract as :func:`recover_stale_command_runs`: only rows older than
    the cutoff that are still ``running`` are touched, the recovery time is
    stored so the collector reports each row once, and DB errors propagate.
    """
    ref = _as_utc(now)
    finished_at = ref.isoformat()
    cutoff = (ref - timedelta(hours=_resolve_stale_hours(stale_hours))).isoformat()
    message = f"{STALE_RUNNING_MESSAGE} (recovered at {finished_at})"
    conn = None
    try:
        conn = get_db_connection()
        cur = conn.execute(
            """
            UPDATE llm_call_logs
            SET finished_at = ?, status = 'failed',
                exception_type = ?, exception_message = ?
            WHERE status = 'running' AND started_at < ?
            """,
            (finished_at, STALE_RUNNING_EXCEPTION_TYPE, message, cutoff),
        )
        conn.commit()
        return cur.rowcount or 0
    finally:
        if conn is not None:
            conn.close()


MAX_TOOL_CALL_RESULT_LENGTH = 20000


def process_tool_call_result(result: Any) -> Optional[str]:
    """
    Mask sensitive keys if result is JSON / dict / list, convert to string,
    and cap at 20,000 characters with an explicit truncation marker.
    """
    if result is None:
        return None

    res_str: str
    if isinstance(result, (dict, list)):
        masked = mask_sensitive_dict(result)
        res_str = json.dumps(masked, ensure_ascii=False)
    elif isinstance(result, str):
        stripped = result.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(result)
                masked = mask_sensitive_dict(parsed)
                res_str = json.dumps(masked, ensure_ascii=False)
            except Exception:
                res_str = result
        else:
            res_str = result
    else:
        res_str = str(result)

    if len(res_str) > MAX_TOOL_CALL_RESULT_LENGTH:
        trunc_marker = "\n...（保存表示用に 20,000 文字で省略）"
        allowed_len = MAX_TOOL_CALL_RESULT_LENGTH - len(trunc_marker)
        if allowed_len > 0:
            res_str = res_str[:allowed_len] + trunc_marker
        else:
            res_str = res_str[:MAX_TOOL_CALL_RESULT_LENGTH]

    return res_str


def format_tool_call_item(tool_call: Dict[str, Any]) -> Dict[str, Any]:
    """Format a tool call dictionary for storage and API exposure."""
    call_id = str(tool_call.get("call_id") or "")
    provider_call_id = tool_call.get("provider_call_id")
    if provider_call_id is not None:
        provider_call_id = str(provider_call_id)
    tool_name = str(tool_call.get("tool_name") or tool_call.get("name") or "")
    args = mask_sensitive_dict(tool_call.get("args", {}))
    status = str(tool_call.get("status") or "requested")
    raw_result = tool_call.get("result")
    result = process_tool_call_result(raw_result) if raw_result is not None else None
    error = tool_call.get("error")
    if error is not None:
        error = str(error)

    return {
        "call_id": call_id,
        "provider_call_id": provider_call_id,
        "tool_name": tool_name,
        "args": args,
        "status": status,
        "result": result,
        "error": error,
    }


def update_llm_call_tool_calls(
    call_id: str, tool_calls: List[Dict[str, Any]]
) -> None:
    """Updates the tool_calls_json column for an existing LLM call log row."""
    if execution_logging_suppressed():
        return
    conn = get_db_connection()
    try:
        formatted = [format_tool_call_item(tc) for tc in tool_calls]
        tool_calls_json = json.dumps(formatted, ensure_ascii=False)
        conn.execute(
            """
            UPDATE llm_call_logs
            SET tool_calls_json = ?
            WHERE call_id = ?
            """,
            (tool_calls_json, call_id),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to update LLM call tool calls: %s", e)
    finally:
        conn.close()


def start_llm_call(
    call_id: str,
    run_id: Optional[str],
    provider: str,
    model: str,
    temperature: float,
    max_tokens: int,
    prompt: str,
    system_prompt: Optional[str] = None,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    agent_run_id: Optional[str] = None,
) -> None:
    """Logs the start of an LLM call.

    ``agent_run_id`` defaults to the current Agent Run context, so every LLM
    turn, tool loop, and delegated call inside an Agent execution is
    attributed without changing each call site.
    """
    if execution_logging_suppressed():
        return
    if agent_run_id is None:
        agent_run_id = current_agent_run_id.get()
    conn = get_db_connection()
    try:
        started_at = datetime.now(timezone.utc).isoformat()
        tool_calls_json = "[]"
        if tool_calls:
            formatted = [format_tool_call_item(tc) for tc in tool_calls]
            tool_calls_json = json.dumps(formatted, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO llm_call_logs (
                call_id, run_id, agent_run_id, provider, model, temperature, max_tokens, prompt, system_prompt, started_at, status, tool_calls_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)
            """,
            (call_id, run_id, agent_run_id, provider, model, temperature, max_tokens, prompt, system_prompt, started_at, tool_calls_json),
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to start LLM call: %s", e)
    finally:
        conn.close()


def succeed_llm_call(
    call_id: str,
    response: str,
    prompt_tokens: Optional[int],
    completion_tokens: Optional[int],
    total_tokens: Optional[int],
    finish_reason: Optional[str],
    tool_calls: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Logs the success of an LLM call."""
    if execution_logging_suppressed():
        return
    conn = get_db_connection()
    try:
        finished_at = datetime.now(timezone.utc).isoformat()
        if tool_calls is not None:
            formatted = [format_tool_call_item(tc) for tc in tool_calls]
            tool_calls_json = json.dumps(formatted, ensure_ascii=False)
            conn.execute(
                """
                UPDATE llm_call_logs
                SET response = ?, prompt_tokens = ?, completion_tokens = ?, total_tokens = ?, finish_reason = ?, finished_at = ?, status = 'succeeded', tool_calls_json = ?
                WHERE call_id = ? AND status = 'running'
                """,
                (response, prompt_tokens, completion_tokens, total_tokens, finish_reason, finished_at, tool_calls_json, call_id),
            )
        else:
            conn.execute(
                """
                UPDATE llm_call_logs
                SET response = ?, prompt_tokens = ?, completion_tokens = ?, total_tokens = ?, finish_reason = ?, finished_at = ?, status = 'succeeded'
                WHERE call_id = ? AND status = 'running'
                """,
                (response, prompt_tokens, completion_tokens, total_tokens, finish_reason, finished_at, call_id),
            )
        conn.commit()
    except Exception as e:
        logger.error("Failed to succeed LLM call: %s", e)
    finally:
        conn.close()


def fail_llm_call(
    call_id: str,
    exc: BaseException,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    diagnostics: Optional[Dict[str, Any]] = None,
) -> None:
    """Logs the failure of an LLM call.

    ``diagnostics`` holds redacted, provider-inquiry-ready details (HTTP
    status, request ID, attempt count, response-body summary) which are
    appended to the stored exception message as structured JSON.
    """
    if execution_logging_suppressed():
        return
    conn = get_db_connection()
    try:
        finished_at = datetime.now(timezone.utc).isoformat()
        exc_type = type(exc).__name__
        exc_msg = str(exc)
        if diagnostics:
            exc_msg = (
                f"{exc_msg}\n[llm-diagnostics] "
                f"{json.dumps(mask_sensitive_dict(diagnostics), ensure_ascii=False, sort_keys=True)}"
            )
        tb_str = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))

        if tool_calls is not None:
            formatted = [format_tool_call_item(tc) for tc in tool_calls]
            tool_calls_json = json.dumps(formatted, ensure_ascii=False)
            conn.execute(
                """
                UPDATE llm_call_logs
                SET finished_at = ?, status = 'failed', exception_type = ?, exception_message = ?, traceback = ?, tool_calls_json = ?
                WHERE call_id = ? AND status = 'running'
                """,
                (finished_at, exc_type, exc_msg, tb_str, tool_calls_json, call_id),
            )
        else:
            conn.execute(
                """
                UPDATE llm_call_logs
                SET finished_at = ?, status = 'failed', exception_type = ?, exception_message = ?, traceback = ?
                WHERE call_id = ? AND status = 'running'
                """,
                (finished_at, exc_type, exc_msg, tb_str, call_id),
            )
        conn.commit()
    except Exception as e:
        logger.error("Failed to fail LLM call: %s", e)
    finally:
        conn.close()


def _escape_like_literal(value: str) -> str:
    """Escape LIKE wildcards so % _ \\ are matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_execution_logs(
    kind: Optional[str] = None,
    status: Optional[str] = None,
    command: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    q: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    List execution logs (command runs, LLM calls or both) sorted by started_at DESC.
    """
    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    conn = get_db_connection()
    try:
        queries = []
        params_runs = []
        params_llm = []

        # Command runs sub-query
        if kind is None or kind == "command":
            conds = []
            if status:
                conds.append("status = ?")
                params_runs.append(status)
            if command:
                conds.append("command LIKE ?")
                params_runs.append(f"%{command}%")
            if q:
                pattern = f"%{_escape_like_literal(q)}%"
                q_cols = (
                    "command",
                    "args_json",
                    "summary",
                    "exception_type",
                    "exception_message",
                    "traceback",
                )
                conds.append(
                    "("
                    + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in q_cols)
                    + ")"
                )
                params_runs.extend([pattern] * len(q_cols))
            if from_date:
                conds.append("started_at >= ?")
                params_runs.append(from_date)
            if to_date:
                conds.append("started_at <= ?")
                params_runs.append(to_date)

            where_clause = " WHERE " + " AND ".join(conds) if conds else ""
            cmd_q = f"SELECT run_id AS id, 'command' AS kind, status, command AS name, started_at, finished_at, summary FROM command_runs{where_clause}"
            queries.append((cmd_q, params_runs))

        # LLM call logs sub-query
        if kind is None or kind == "llm":
            conds = []
            if status:
                conds.append("status = ?")
                params_llm.append(status)
            if command:
                conds.append("(provider LIKE ? OR model LIKE ?)")
                params_llm.append(f"%{command}%")
                params_llm.append(f"%{command}%")
            if q:
                pattern = f"%{_escape_like_literal(q)}%"
                q_cols = (
                    "provider",
                    "model",
                    "prompt",
                    "system_prompt",
                    "response",
                    "exception_type",
                    "exception_message",
                    "traceback",
                )
                conds.append(
                    "("
                    + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in q_cols)
                    + ")"
                )
                params_llm.extend([pattern] * len(q_cols))
            if from_date:
                conds.append("started_at >= ?")
                params_llm.append(from_date)
            if to_date:
                conds.append("started_at <= ?")
                params_llm.append(to_date)

            where_clause = " WHERE " + " AND ".join(conds) if conds else ""
            llm_q = f"SELECT call_id AS id, 'llm' AS kind, status, (provider || '/' || model) AS name, started_at, finished_at, NULL AS summary FROM llm_call_logs{where_clause}"
            queries.append((llm_q, params_llm))

        full_query_parts = []
        all_params = []
        for q_str, q_params in queries:
            full_query_parts.append(q_str)
            all_params.extend(q_params)

        combined_sql = " UNION ALL ".join(full_query_parts)

        data_sql = f"SELECT * FROM ({combined_sql}) ORDER BY started_at DESC LIMIT ? OFFSET ?"
        count_sql = f"SELECT COUNT(*) as total FROM ({combined_sql})"

        cursor = conn.cursor()
        cursor.execute(count_sql, all_params)
        total = cursor.fetchone()["total"]

        cursor.execute(data_sql, all_params + [limit, offset])
        rows = cursor.fetchall()
        items = [dict(row) for row in rows]

        return items, total
    finally:
        conn.close()


def get_command_run_detail(run_id: str) -> Optional[Dict[str, Any]]:
    """Returns details of a command run, including its child LLM calls."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM command_runs WHERE run_id = ?", (run_id,))
        row = cursor.fetchone()
        if not row:
            return None

        cmd_detail = dict(row)

        # Fetch children (without heavy prompt/response fields to keep detail payload lightweight, or full rows)
        cursor.execute(
            """
            SELECT call_id, provider, model, temperature, max_tokens, prompt_tokens, completion_tokens, total_tokens, finish_reason, started_at, finished_at, status, exception_type, exception_message
            FROM llm_call_logs
            WHERE run_id = ?
            ORDER BY started_at ASC
            """,
            (run_id,),
        )
        children = [dict(r) for r in cursor.fetchall()]
        cmd_detail["llm_calls"] = children

        if cmd_detail.get("command") == "backup":
            cursor.execute(
                """
                SELECT target_order, source, destination, status, error_message
                FROM backup_run_targets
                WHERE run_id = ?
                ORDER BY target_order ASC, id ASC
                """,
                (run_id,),
            )
            cmd_detail["backup_targets"] = [dict(r) for r in cursor.fetchall()]

        return cmd_detail
    finally:
        conn.close()


def list_llm_calls_for_agent_run(agent_run_id: str) -> List[Dict[str, Any]]:
    """Return compact LLM call summaries explicitly attributed to an Agent Run.

    Only rows with a matching ``agent_run_id`` are returned. Calls from
    before attribution existed, and calls made by CLI commands or Workflow
    ``llm`` Nodes, stay unattributed and are never guessed by timestamp.
    """
    conn = get_db_connection()
    try:
        try:
            cursor = conn.execute(
                """
                SELECT call_id, provider, model, status, started_at, finished_at
                FROM llm_call_logs
                WHERE agent_run_id = ?
                ORDER BY started_at ASC, call_id ASC
                """,
                (agent_run_id,),
            )
        except sqlite3.OperationalError as exc:
            # A connection that predates migration v81 cannot attribute calls;
            # keep the Run detail readable instead of failing the whole GET.
            if "no such column: agent_run_id" in str(exc):
                return []
            raise
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def get_llm_call_detail(call_id: str) -> Optional[Dict[str, Any]]:
    """Returns the full details of an LLM call log."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM llm_call_logs WHERE call_id = ?", (call_id,))
        row = cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        tc_json = d.pop("tool_calls_json", None)
        tool_calls = []
        if tc_json:
            try:
                parsed = json.loads(tc_json)
                if isinstance(parsed, list):
                    tool_calls = [format_tool_call_item(tc) for tc in parsed if isinstance(tc, dict)]
            except Exception:
                tool_calls = []
        d["tool_calls"] = tool_calls
        return d
    finally:
        conn.close()
