"""SQLite store for coding sessions, messages, and runs."""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.database import get_db_connection

JST = ZoneInfo("Asia/Tokyo")

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(JST).isoformat()


def _notify_coding_status_change(run: dict[str, Any]) -> None:
    status = run.get("status")
    run_id = run["run_id"]
    session_id = run.get("session_id")

    if status == "waiting_user":
        category = "action_required"
        title = "【要対応】コーディングアシスタントからの質問があります"
    elif status == "failed":
        category = "failure"
        title = "【失敗】コーディング処理が失敗しました"
    elif status == "interrupted":
        category = "failure"
        title = "【中断】コーディング処理が中断されました"
    elif status == "timed_out":
        category = "failure"
        title = "【時間上限到達】コーディング処理が制限時間を超えました"
    else:
        return

    session_title = "コーディングセッション"
    if session_id:
        try:
            sess = get_session(session_id)
            if sess and sess.get("title"):
                session_title = sess["title"]
        except Exception:
            pass

    try:
        from obsidian_ai_hub.notifications import (
            NotificationEvent,
            publish_notification,
            sanitize_notification_body,
        )

        event = NotificationEvent(
            event_type="coding",
            target_id=run_id,
            relative_link=f"/coding?session_id={session_id}",
            category=category,
            title=title,
            body=sanitize_notification_body(session_title),
        )
        publish_notification(event)
    except Exception as exc:
        logger.warning("Failed to publish coding notification for %s: %s", run_id, exc)


CODING_NON_TERMINAL_STATUSES = frozenset(
    {"queued", "running", "cancelling", "waiting_user"}
)
CODING_TERMINAL_STATUSES = frozenset(
    {"completed", "failed", "cancelled", "interrupted", "timed_out"}
)
CODING_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelling", "interrupted", "failed"}),
    "running": frozenset(
        {
            "completed",
            "failed",
            "cancelled",
            "cancelling",
            "waiting_user",
            "interrupted",
            "timed_out",
        }
    ),
    "cancelling": frozenset({"cancelled", "failed", "interrupted", "completed", "timed_out"}),
    "waiting_user": frozenset(
        {
            "running",
            "completed",
            "failed",
            "cancelled",
            "interrupted",
            "cancelling",
            "queued",
            "timed_out",
        }
    ),
}

CODING_EVENT_TYPES = frozenset(
    {
        "orchestrator_start",
        "orchestrator_tool_call_detected",
        "orchestrator_tool_call_start",
        "orchestrator_tool_call_end",
        "orchestrator_message",
        "cli_request",
        "worker_start",
        "worker_done",
        "text_append",
        "acp_thought_append",
        "acp_tool_call",
        "acp_tool_call_update",
        "acp_plan",
        "user_question",
        "elicitation_response",
        "done",
        "error",
        "cancelled",
        "timed_out",
    }
)


def _has_run_id_column(conn: sqlite3.Connection) -> bool:
    """Return True if coding_messages.run_id column exists (v30+).

    Centralizes PRAGMA introspection and handles sqlite3.Error explicitly
    instead of silently hiding DB errors. Used by both write and read paths
    to avoid duplicated schema checks.
    """
    try:
        cur = conn.execute("PRAGMA table_info(coding_messages)")
        cols = [r["name"] for r in cur.fetchall()]
        return "run_id" in cols
    except sqlite3.Error as exc:
        logger.warning("Failed to inspect coding_messages schema: %s", exc)
        return False


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        cur = conn.execute(f"PRAGMA table_info({table})")
        return any(r["name"] == column for r in cur.fetchall())
    except sqlite3.Error as exc:
        logger.warning("Failed to inspect %s schema: %s", table, exc)
        return False


def is_coding_terminal(status: str) -> bool:
    return status in CODING_TERMINAL_STATUSES


def is_coding_non_terminal(status: str) -> bool:
    return status in CODING_NON_TERMINAL_STATUSES


def _validate_coding_transition(from_status: str, to_status: str) -> None:
    if from_status == to_status:
        return
    allowed = CODING_ALLOWED_TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise ValueError(
            f"Coding run transition '{from_status}' -> '{to_status}' is not allowed."
        )


def compute_idempotency_hash(content: str, slash_invocation: Optional[Dict[str, Any]] = None) -> str:
    import hashlib

    if slash_invocation is None:
        # Legacy compat: runs queued before slash support hashed raw content.
        return hashlib.sha256((content or "").encode("utf-8")).hexdigest()
    payload = {
        "content": (content or "").strip(),
        "slash_invocation": slash_invocation,
    }
    dumped = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()


def mark_interrupted_runs_on_startup() -> int:
    """Mark any lingering 'running' runs and tool calls as 'interrupted' on startup."""
    conn = get_db_connection()
    now = _now_iso()
    cursor = conn.execute(
        """
        UPDATE coding_runs
        SET status = 'interrupted',
            finished_at = ?,
            error_message = 'Interrupted due to server restart'
        WHERE status = 'running'
        """,
        (now,),
    )
    count = cursor.rowcount
    conn.execute(
        """
        UPDATE coding_orchestrator_tool_calls
        SET status = 'interrupted',
            finished_at = ?,
            error = 'Interrupted due to server restart'
        WHERE status = 'running'
        """,
        (now,),
    )
    conn.commit()
    conn.close()
    return count


def update_session_acp_id(
    session_id: str, acp_session_id: Optional[str], acp_profile_id: Optional[str] = None
) -> None:
    """Update acp_session_id and optional acp_profile_id for a session."""
    conn = get_db_connection()
    now = _now_iso()
    if acp_profile_id is not None:
        conn.execute(
            "UPDATE coding_sessions SET acp_session_id = ?, acp_profile_id = ?, updated_at = ? WHERE session_id = ?",
            (acp_session_id, acp_profile_id, now, session_id),
        )
    else:
        conn.execute(
            "UPDATE coding_sessions SET acp_session_id = ?, updated_at = ? WHERE session_id = ?",
            (acp_session_id, now, session_id),
        )
    conn.commit()
    conn.close()


def mark_running_tool_calls_interrupted_for_run(
    run_id: str, error: str = "User cancelled execution"
) -> int:
    """Mark any running tool calls for a run as interrupted."""
    conn = get_db_connection()
    try:
        now = _now_iso()
        cursor = conn.execute(
            """
            UPDATE coding_orchestrator_tool_calls
            SET status = 'interrupted',
                finished_at = ?,
                error = ?
            WHERE run_id = ? AND status = 'running'
            """,
            (now, error, run_id),
        )
        count = cursor.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def create_orchestrator_tool_call(
    call_id: str,
    run_id: str,
    phase: str,
    phase_turn: int,
    iteration: int,
    call_index: int,
    call_key: str,
    tool_name: str,
    args: Dict[str, Any] | str,
    provider_call_id: Optional[str] = None,
    orchestrator_message_id: Optional[str] = None,
    status: str = "running",
) -> Dict[str, Any]:
    """Create a running orchestrator tool call record."""
    conn = get_db_connection()
    try:
        now = _now_iso()
        args_json = (
            args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        )

        conn.execute(
            """
            INSERT INTO coding_orchestrator_tool_calls (
                call_id, run_id, phase, phase_turn, iteration, call_index, call_key,
                orchestrator_message_id, tool_name, args_json, status, provider_call_id, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                call_id,
                run_id,
                phase,
                phase_turn,
                iteration,
                call_index,
                call_key,
                orchestrator_message_id,
                tool_name,
                args_json,
                status,
                provider_call_id,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_orchestrator_tool_call(call_id) or {}


def update_orchestrator_tool_call(
    call_id: str,
    status: str,
    result: Optional[str] = None,
    error: Optional[str] = None,
    orchestrator_message_id: Optional[str] = None,
    finished_at: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Update orchestrator tool call status, result, error, or message linkage."""
    conn = get_db_connection()
    try:
        now = finished_at or _now_iso()
        updates = ["status = ?", "finished_at = ?"]
        params = [status, now]

        if result is not None:
            updates.append("result = ?")
            params.append(result)
        if error is not None:
            updates.append("error = ?")
            params.append(error)
        if orchestrator_message_id is not None:
            updates.append("orchestrator_message_id = ?")
            params.append(orchestrator_message_id)

        params.append(call_id)
        sql = f"UPDATE coding_orchestrator_tool_calls SET {', '.join(updates)} WHERE call_id = ?"
        conn.execute(sql, tuple(params))
        conn.commit()
    finally:
        conn.close()
    return get_orchestrator_tool_call(call_id)


def associate_orchestrator_tool_calls_with_message(
    run_id: str,
    phase_turn: int,
    orchestrator_message_id: str,
) -> int:
    """Link pending tool calls for (run_id, phase_turn) to the created orchestrator message."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            UPDATE coding_orchestrator_tool_calls
            SET orchestrator_message_id = ?
            WHERE run_id = ? AND phase_turn = ? AND orchestrator_message_id IS NULL
            """,
            (orchestrator_message_id, run_id, phase_turn),
        )
        count = cursor.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def get_orchestrator_tool_call(call_id: str, conn=None) -> Optional[Dict[str, Any]]:
    """Get orchestrator tool call record by call_id."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    cursor = conn.execute(
        "SELECT * FROM coding_orchestrator_tool_calls WHERE call_id = ?", (call_id,)
    )
    row = cursor.fetchone()
    if close_conn:
        conn.close()

    if not row:
        return None
    d = dict(row)
    if d.get("args_json"):
        try:
            d["args"] = json.loads(d["args_json"])
        except (json.JSONDecodeError, TypeError):
            d["args"] = {}
    else:
        d["args"] = {}
    return d


def list_orchestrator_tool_calls_for_run(
    run_id: str, conn=None
) -> List[Dict[str, Any]]:
    """List all orchestrator tool calls for a run."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    cursor = conn.execute(
        """
        SELECT * FROM coding_orchestrator_tool_calls
        WHERE run_id = ?
        ORDER BY phase_turn ASC, iteration ASC, call_index ASC
        """,
        (run_id,),
    )
    rows = cursor.fetchall()
    if close_conn:
        conn.close()

    res = []
    for r in rows:
        d = dict(r)
        if d.get("args_json"):
            try:
                d["args"] = json.loads(d["args_json"])
            except (json.JSONDecodeError, TypeError):
                d["args"] = {}
        else:
            d["args"] = {}
        res.append(d)
    return res


def list_orchestrator_tool_calls_for_session(
    session_id: str,
) -> List[Dict[str, Any]]:
    """List all orchestrator tool calls for a session across runs."""
    conn = get_db_connection()
    cursor = conn.execute(
        """
        SELECT tc.* FROM coding_orchestrator_tool_calls tc
        JOIN coding_runs r ON r.run_id = tc.run_id
        WHERE r.session_id = ?
        ORDER BY tc.phase_turn ASC, tc.iteration ASC, tc.call_index ASC
        """,
        (session_id,),
    )
    rows = cursor.fetchall()
    conn.close()

    res = []
    for r in rows:
        d = dict(r)
        if d.get("args_json"):
            try:
                d["args"] = json.loads(d["args_json"])
            except (json.JSONDecodeError, TypeError):
                d["args"] = {}
        else:
            d["args"] = {}
        res.append(d)
    return res


# Tools that require a parent AI-agent run context and can therefore never
# succeed from the coding Coordinator. The coding session has no agent run and
# no agent_id (see coding_sessions schema), so agent_delegate is kept out of
# the coding catalog: it is neither selectable nor bound to the Coordinator
# LLM. Mirrors tasks/capabilities.EXCLUDED_TOOL_IDS for Task capabilities.
CODING_EXCLUDED_TOOL_IDS: frozenset[str] = frozenset({"agent_delegate"})


def list_available_coding_tools() -> List[Dict[str, Any]]:
    """Return registry tools offered to the coding workspace.

    ``agent_delegate`` is excluded because it needs a parent agent run
    (``agent_id``) that the coding Coordinator does not have; exposing it would
    offer a tool that can only fail.

    The registry import stays local so importing this store (e.g. from a HITL
    handler module) does not chain-load Vault search / embedding dependencies.
    """
    from obsidian_ai_hub.agents import registry

    return [
        t
        for t in registry.list_available_tools()
        if t["tool_id"] not in CODING_EXCLUDED_TOOL_IDS
    ]


def get_all_available_tool_ids() -> List[str]:
    """Return all registered tool IDs available to the coding workspace."""
    return [t["tool_id"] for t in list_available_coding_tools()]


def get_user_default_tool_ids(conn=None) -> List[str]:
    """Retrieve user default tool IDs from coding_settings.

    If setting is missing or invalid, falls back to all available tool IDs.
    """
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    cursor = conn.execute(
        "SELECT setting_value FROM coding_settings WHERE setting_key = 'default_tool_ids'"
    )
    row = cursor.fetchone()
    if close_conn:
        conn.close()

    if row and row["setting_value"]:
        try:
            val = json.loads(row["setting_value"])
            if isinstance(val, list):
                all_tools = set(get_all_available_tool_ids())
                return [t for t in val if isinstance(t, str) and t in all_tools]
        except (json.JSONDecodeError, TypeError):
            pass

    return get_all_available_tool_ids()


def update_user_default_tool_ids(tool_ids: List[str]) -> List[str]:
    """Validate and save user default tool IDs in coding_settings."""
    all_tools = set(get_all_available_tool_ids())
    clean_ids = [t for t in tool_ids if isinstance(t, str) and t in all_tools]

    conn = get_db_connection()
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO coding_settings (setting_key, setting_value, updated_at)
        VALUES ('default_tool_ids', ?, ?)
        ON CONFLICT(setting_key) DO UPDATE SET
            setting_value = excluded.setting_value,
            updated_at = excluded.updated_at
        """,
        (json.dumps(clean_ids, ensure_ascii=False), now),
    )
    conn.commit()
    conn.close()
    return clean_ids


def get_session_tool_ids(session_id: str, conn=None) -> Optional[List[str]]:
    """Get explicitly configured tool_ids for a session, or None if unconfigured."""
    session = get_session(session_id, conn=conn)
    if not session or session.get("tool_ids_json") is None:
        return None

    try:
        val = json.loads(session["tool_ids_json"])
        if isinstance(val, list):
            all_tools = set(get_all_available_tool_ids())
            return [t for t in val if isinstance(t, str) and t in all_tools]
    except (json.JSONDecodeError, TypeError):
        pass

    return None


def get_effective_session_tool_ids(session_id: str, conn=None) -> List[str]:
    """Get active tool_ids for a session (custom session setting if present, else user defaults)."""
    session_tools = get_session_tool_ids(session_id, conn=conn)
    if session_tools is not None:
        return session_tools
    return get_user_default_tool_ids(conn=conn)


def update_session_tool_ids(
    session_id: str, tool_ids: Optional[List[str]]
) -> Optional[List[str]]:
    """Update custom tool_ids for a session. If tool_ids is None, resets to user default (sets tool_ids_json = NULL)."""
    conn = get_db_connection()
    now = _now_iso()

    if tool_ids is None:
        conn.execute(
            "UPDATE coding_sessions SET tool_ids_json = NULL, updated_at = ? WHERE session_id = ?",
            (now, session_id),
        )
        conn.commit()
        conn.close()
        return None

    all_tools = set(get_all_available_tool_ids())
    clean_ids = [t for t in tool_ids if isinstance(t, str) and t in all_tools]
    val_json = json.dumps(clean_ids, ensure_ascii=False)

    conn.execute(
        "UPDATE coding_sessions SET tool_ids_json = ?, updated_at = ? WHERE session_id = ?",
        (val_json, now, session_id),
    )
    conn.commit()
    conn.close()
    return clean_ids


def create_session(
    project_id: int,
    backend: str,
    repo_path: str,
    title: str = "新しいコーディングセッション",
    external_session_id: Optional[str] = None,
    tool_ids: Optional[List[str]] = None,
    transport: str = "acp",
    acp_session_id: Optional[str] = None,
    acp_profile_id: Optional[str] = None,
    opencode_model: Optional[str] = None,
    orchestrator_provider: Optional[str] = None,
    orchestrator_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a new coding session (ACP-only, OpenCode-only).

    ``transport`` accepts only ``"acp"``; any other value raises ValueError.
    ``backend`` accepts only ``"opencode"``; any other value raises ValueError.
    ``external_session_id`` is retained for reading legacy rows but is no
    longer set for new sessions (always persisted as NULL).
    """
    conn = get_db_connection()
    # Verify project exists
    cursor = conn.execute(
        "SELECT project_id FROM projects WHERE project_id = ?", (project_id,)
    )
    if not cursor.fetchone():
        conn.close()
        raise ValueError(f"Project with id {project_id} does not exist")

    if backend != "opencode":
        conn.close()
        raise ValueError(f"Unknown coding backend '{backend}' (expected 'opencode')")
    clean_transport = (transport or "acp").lower().strip()
    if clean_transport != "acp":
        conn.close()
        raise ValueError(
            f"Unknown coding transport '{transport}' (expected 'acp'). "
            "Direct CLI sessions are no longer supported; create a new ACP session."
        )

    from obsidian_ai_hub.utils.config import (
        resolve_coding_model,
        resolve_effective_coding_model,
        resolve_orchestrator_model,
        resolve_orchestrator_provider,
    )

    session_id = f"cses_{uuid.uuid4().hex[:12]}"
    now = _now_iso()
    if opencode_model in (None, ""):
        effective_new_model: Optional[str] = resolve_effective_coding_model(None)
    else:
        effective_new_model = resolve_coding_model(opencode_model)

    # Orchestrator override is all-or-nothing: both fields unset inherit the
    # global config, while a partial pair is rejected.
    if orchestrator_provider in (None, "") and orchestrator_model in (None, ""):
        orch_provider: Optional[str] = None
        orch_model: Optional[str] = None
    else:
        orch_provider = resolve_orchestrator_provider(orchestrator_provider)
        orch_model = resolve_orchestrator_model(orchestrator_model)

    if tool_ids is None:
        init_tool_ids = get_user_default_tool_ids(conn=conn)
        tool_ids_json = json.dumps(init_tool_ids, ensure_ascii=False)
    else:
        all_tools = set(get_all_available_tool_ids())
        clean_ids = [t for t in tool_ids if isinstance(t, str) and t in all_tools]
        tool_ids_json = json.dumps(clean_ids, ensure_ascii=False)

    has_trans = _has_column(conn, "coding_sessions", "transport")
    has_model = _has_column(conn, "coding_sessions", "opencode_model")

    if has_trans:
        if has_model:
            conn.execute(
                """
                INSERT INTO coding_sessions (
                    session_id, project_id, backend, repo_path, external_session_id, title, tool_ids_json,
                    transport, acp_session_id, acp_profile_id, opencode_model, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    project_id,
                    backend,
                    repo_path,
                    None,
                    title,
                    tool_ids_json,
                    clean_transport,
                    acp_session_id,
                    acp_profile_id,
                    effective_new_model,
                    now,
                    now,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO coding_sessions (
                    session_id, project_id, backend, repo_path, external_session_id, title, tool_ids_json,
                    transport, acp_session_id, acp_profile_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    project_id,
                    backend,
                    repo_path,
                    None,
                    title,
                    tool_ids_json,
                    clean_transport,
                    acp_session_id,
                    acp_profile_id,
                    now,
                    now,
                ),
            )
    else:
        conn.execute(
            """
            INSERT INTO coding_sessions (
                session_id, project_id, backend, repo_path, external_session_id, title, tool_ids_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                project_id,
                backend,
                repo_path,
                None,
                title,
                tool_ids_json,
                now,
                now,
            ),
        )
    has_orch = _has_column(
        conn, "coding_sessions", "orchestrator_provider"
    ) and _has_column(conn, "coding_sessions", "orchestrator_model")
    if has_orch and (orch_provider is not None or orch_model is not None):
        conn.execute(
            "UPDATE coding_sessions SET orchestrator_provider = ?, orchestrator_model = ? "
            "WHERE session_id = ?",
            (orch_provider, orch_model, session_id),
        )
    conn.commit()

    session = get_session(session_id, conn=conn)
    conn.close()
    assert session is not None
    return session


def get_session(session_id: str, conn=None) -> Optional[Dict[str, Any]]:
    """Retrieve a coding session by ID."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    cursor = conn.execute(
        "SELECT * FROM coding_sessions WHERE session_id = ?", (session_id,)
    )
    row = cursor.fetchone()
    if close_conn:
        conn.close()

    if not row:
        return None
    return dict(row)


def find_session_by_title(project_id: int, title: str) -> Optional[Dict[str, Any]]:
    """Find the most recent session for a project with an exact title.

    Used by callers that need a deterministic session per logical work item
    (e.g. system maintenance findings) so retries reuse the same session and
    its ``start_queued_run`` idempotency.
    """
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM coding_sessions WHERE project_id = ? AND title = ? "
            "ORDER BY created_at DESC LIMIT 1;",
            (project_id, title),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)
    finally:
        conn.close()


def list_sessions_by_project(project_id: int) -> List[Dict[str, Any]]:
    """List all coding sessions for a project."""
    conn = get_db_connection()
    cursor = conn.execute(
        "SELECT * FROM coding_sessions WHERE project_id = ? ORDER BY created_at DESC",
        (project_id,),
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _is_on_jst_date(value: str | None, target_date: date) -> bool:
    if not value:
        return False
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST).date() == target_date


def list_daily_session_overviews(target_date: date) -> List[Dict[str, Any]]:
    """Return metadata-only overviews for coding sessions started on a JST date."""
    conn = get_db_connection()
    try:
        session_rows = conn.execute(
            """
            SELECT coding_sessions.session_id, coding_sessions.project_id,
                   coding_sessions.backend, coding_sessions.title,
                   coding_sessions.created_at, projects.display_name AS project_name
            FROM coding_sessions
            INNER JOIN projects ON projects.project_id = coding_sessions.project_id
            ORDER BY coding_sessions.created_at ASC
            """
        ).fetchall()

        overviews = []
        for session in session_rows:
            if not _is_on_jst_date(session["created_at"], target_date):
                continue
            runs = conn.execute(
                """
                SELECT status, started_at FROM coding_runs
                WHERE session_id = ?
                """,
                (session["session_id"],),
            ).fetchall()
            status_counts = Counter(
                row["status"]
                for row in runs
                if _is_on_jst_date(row["started_at"], target_date)
            )
            overviews.append(
                {
                    "project_id": session["project_id"],
                    "project_name": session["project_name"],
                    "session_title": session["title"],
                    "backend": session["backend"],
                    "started_at": session["created_at"],
                    "run_count": sum(status_counts.values()),
                    "run_status_counts": dict(sorted(status_counts.items())),
                }
            )
        return overviews
    finally:
        conn.close()


def _parse_session_ts(value: object) -> datetime | None:
    """Parse a stored session timestamp (naive values are JST for coding)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed


def list_sessions_in_window(
    start_at: datetime,
    end_at: datetime,
    *,
    conn=None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Return sessions whose [created_at, updated_at] overlaps the window.

    Metadata only: session messages are never read here. Timestamps are
    returned as the raw stored strings; naive values follow this store's
    existing convention (JST), so callers normalize with that default.
    """
    if start_at.tzinfo is None:
        start_at = start_at.replace(tzinfo=JST)
    if end_at.tzinfo is None:
        end_at = end_at.replace(tzinfo=JST)
    if end_at < start_at:
        raise ValueError("end_at must not be before start_at")
    if limit is not None and limit <= 0:
        return []

    # Coarse SQL bound in this table's native JST string format (widened by
    # two days to tolerate legacy offset/naive rows) prunes session history;
    # the exact overlap check below still decides membership in Python.
    start_bound = (
        start_at.astimezone(JST) - timedelta(days=2)
    ).isoformat(timespec="seconds")
    end_bound = (
        end_at.astimezone(JST) + timedelta(days=2)
    ).isoformat(timespec="seconds")

    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = conn.execute(
            """
            SELECT coding_sessions.session_id, coding_sessions.project_id,
                   coding_sessions.backend,
                   coding_sessions.title AS session_title,
                   coding_sessions.created_at, coding_sessions.updated_at,
                   projects.display_name AS project_name
            FROM coding_sessions
            INNER JOIN projects ON projects.project_id = coding_sessions.project_id
            WHERE coding_sessions.created_at <= ?
              AND COALESCE(coding_sessions.updated_at, coding_sessions.created_at) >= ?
            ORDER BY coding_sessions.created_at ASC
            """,
            (end_bound, start_bound),
        ).fetchall()
    finally:
        if close_conn:
            conn.close()

    sessions = []
    for row in rows:
        created = _parse_session_ts(row["created_at"])
        updated = _parse_session_ts(row["updated_at"]) or created
        if created is None or updated is None:
            continue
        if created > end_at or updated < start_at:
            continue
        sessions.append(
            {
                "session_id": row["session_id"],
                "project_id": row["project_id"],
                "project_name": row["project_name"],
                "session_title": row["session_title"],
                "backend": row["backend"],
                "started_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
        if limit is not None and len(sessions) >= limit:
            break
    return sessions


def update_session_title(session_id: str, title: str) -> None:
    """Update session title."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("セッションタイトルを入力してください")
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "SELECT session_id FROM coding_sessions WHERE session_id = ?",
            (session_id,),
        )
        if not cursor.fetchone():
            raise FileNotFoundError(f"Session '{session_id}' not found.")
        now = _now_iso()
        conn.execute(
            "UPDATE coding_sessions SET title = ?, updated_at = ? WHERE session_id = ?",
            (clean_title, now, session_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_effective_session_model(session: Optional[Dict[str, Any]]) -> str:
    """Return the session's allowlisted model, else the configured default."""
    from obsidian_ai_hub.utils.config import resolve_effective_coding_model

    return resolve_effective_coding_model((session or {}).get("opencode_model"))


def update_session_model(session_id: str, opencode_model: str) -> Dict[str, Any]:
    """Persist a new session model (allowlist-validated).

    The change is accepted even while a run is active: the in-flight run
    keeps the model frozen at run start, and the new model applies from
    the next message (next run).
    """
    from obsidian_ai_hub.utils.config import resolve_coding_model

    clean_model = resolve_coding_model(opencode_model)
    conn = get_db_connection()
    try:
        if not _has_column(conn, "coding_sessions", "opencode_model"):
            raise ValueError("Session model column is unavailable; run migrations first.")
        cursor = conn.execute(
            "SELECT session_id FROM coding_sessions WHERE session_id = ?",
            (session_id,),
        )
        if not cursor.fetchone():
            raise FileNotFoundError(f"Session '{session_id}' not found.")
        conn.execute(
            "UPDATE coding_sessions SET opencode_model = ?, updated_at = ? WHERE session_id = ?",
            (clean_model, _now_iso(), session_id),
        )
        conn.commit()
    finally:
        conn.close()
    session = get_session(session_id)
    assert session is not None
    return session


def get_effective_session_orchestrator(
    session: Optional[Dict[str, Any]],
) -> tuple[str, str]:
    """Return the session's orchestrator (provider, model), else config defaults."""
    from obsidian_ai_hub.utils.config import resolve_effective_coding_orchestrator

    data = session or {}
    return resolve_effective_coding_orchestrator(
        data.get("orchestrator_provider"), data.get("orchestrator_model")
    )


def update_session_orchestrator(
    session_id: str,
    orchestrator_provider: Optional[str],
    orchestrator_model: Optional[str],
) -> Dict[str, Any]:
    """Persist the session orchestrator override, or clear it when both are unset.

    Provider/model are all-or-nothing: both must be provided together. Clearing
    (both None/empty) makes the session inherit ``coding.orchestrator`` again.
    The change is accepted even while a run is active; the in-flight run keeps
    its frozen orchestrator, and the new values apply from the next message.
    """
    from obsidian_ai_hub.utils.config import (
        resolve_orchestrator_model,
        resolve_orchestrator_provider,
    )

    if orchestrator_provider in (None, "") and orchestrator_model in (None, ""):
        clean_provider: Optional[str] = None
        clean_model: Optional[str] = None
    else:
        clean_provider = resolve_orchestrator_provider(orchestrator_provider)
        clean_model = resolve_orchestrator_model(orchestrator_model)

    conn = get_db_connection()
    try:
        if not (
            _has_column(conn, "coding_sessions", "orchestrator_provider")
            and _has_column(conn, "coding_sessions", "orchestrator_model")
        ):
            raise ValueError("Session orchestrator columns are unavailable; run migrations first.")
        cursor = conn.execute(
            "SELECT session_id FROM coding_sessions WHERE session_id = ?",
            (session_id,),
        )
        if not cursor.fetchone():
            raise FileNotFoundError(f"Session '{session_id}' not found.")
        conn.execute(
            "UPDATE coding_sessions SET orchestrator_provider = ?, orchestrator_model = ?, "
            "updated_at = ? WHERE session_id = ?",
            (clean_provider, clean_model, _now_iso(), session_id),
        )
        conn.commit()
    finally:
        conn.close()
    session = get_session(session_id)
    assert session is not None
    return session


def delete_session(session_id: str) -> bool:
    """Delete a coding session (refuses when a non-terminal run exists)."""
    conn = get_db_connection()
    try:
        active = get_active_run_for_session(session_id)
        if active is not None:
            raise ValueError(
                f"Session '{session_id}' has an active run "
                f"('{active['run_id']}' status={active['status']}); cancel it first."
            )
        cursor = conn.execute(
            "DELETE FROM coding_sessions WHERE session_id = ?", (session_id,)
        )
        conn.commit()
        count = cursor.rowcount
        return count > 0
    finally:
        conn.close()


def get_run_by_idempotency(
    session_id: str, idempotency_key: str
) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        if not _has_column(conn, "coding_runs", "idempotency_key"):
            return None
        cur = conn.execute(
            "SELECT * FROM coding_runs WHERE session_id = ? AND idempotency_key = ?;",
            (session_id, idempotency_key),
        )
        row = cur.fetchone()
        if not row:
            return None
        return _format_run(dict(row))
    finally:
        conn.close()


def update_message_run_id(message_id: str, run_id: str) -> None:
    """Link a message to a run_id."""
    conn = get_db_connection()
    if _has_run_id_column(conn):
        conn.execute(
            "UPDATE coding_messages SET run_id = ? WHERE message_id = ?",
            (run_id, message_id),
        )
        conn.commit()
    conn.close()


def add_message(
    session_id: str, role: str, content: str, run_id: Optional[str] = None
) -> Dict[str, Any]:
    """Add a message to a session.

    run_id is optional and, when provided (e.g., for worker messages), links the
    message to a specific coding run for post-hoc tracing. Column added in v30;
    ignored if migration not yet applied (fallback to without column).

    v30以降: coding_messages.run_id 列が正の関連（canonical）。junction への
    二重書き込みは不要のため行わない。migration前DBでは junction フォールバックで
    関連付けを維持する。
    """
    conn = get_db_connection()
    message_id = f"cmsg_{uuid.uuid4().hex[:12]}"
    now = _now_iso()

    cursor = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM coding_messages WHERE session_id = ?",
        (session_id,),
    )
    seq = cursor.fetchone()[0]

    # v30以降は run_id 列が唯一の正とする。列有無は helper で判定し重複 introspection を避ける。
    has_run_id_col = _has_run_id_column(conn)

    if has_run_id_col and run_id is not None:
        try:
            conn.execute(
                """
                INSERT INTO coding_messages (
                    message_id, session_id, sequence, role, content, created_at, run_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (message_id, session_id, seq, role, content, now, run_id),
            )
        except sqlite3.IntegrityError as exc:
            # Invalid run_id (FK violation) must not be silently hidden;
            # surface the inconsistency for caller handling.
            logger.error(
                "Integrity error inserting coding_messages %s with run_id %s: %s",
                message_id,
                run_id,
                exc,
            )
            conn.close()
            raise
        except sqlite3.Error as exc:
            logger.error(
                "DB error inserting coding_messages %s with run_id %s: %s",
                message_id,
                run_id,
                exc,
            )
            conn.close()
            raise
    else:
        conn.execute(
            """
            INSERT INTO coding_messages (
                message_id, session_id, sequence, role, content, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (message_id, session_id, seq, role, content, now),
        )
        # Fallback for legacy DB without column: still record linkage via junction table if provided
        # migration前は junction が唯一の追跡手段のため、失敗時は警告で継続せず例外を伝播して run を failed にできるようにする
        if run_id is not None:
            try:
                # Ensure junction table exists; create lazily if missing
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS coding_run_worker_messages (
                        run_id TEXT NOT NULL,
                        message_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        PRIMARY KEY (run_id, message_id),
                        FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE,
                        FOREIGN KEY(message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE
                    )
                    """
                )
                # Insert with seq auto
                cur2 = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 FROM coding_run_worker_messages WHERE run_id = ?",
                    (run_id,),
                )
                jseq = cur2.fetchone()[0]
                conn.execute(
                    "INSERT OR IGNORE INTO coding_run_worker_messages (run_id, message_id, seq) VALUES (?, ?, ?)",
                    (run_id, message_id, jseq),
                )
            except sqlite3.Error as exc:
                logger.error(
                    "Failed to record junction linkage for message %s run %s: %s",
                    message_id,
                    run_id,
                    exc,
                )
                conn.close()
                raise
    conn.execute(
        "UPDATE coding_sessions SET updated_at = ? WHERE session_id = ?",
        (now, session_id),
    )
    conn.commit()

    cursor = conn.execute(
        "SELECT * FROM coding_messages WHERE message_id = ?", (message_id,)
    )
    row = cursor.fetchone()
    conn.close()
    assert row is not None
    return dict(row)


def get_latest_user_message(session_id: str) -> Optional[Dict[str, Any]]:
    """Return the most recent user-role message of a coding session, if any."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM coding_messages WHERE session_id = ? AND role = 'user' "
            "ORDER BY sequence DESC LIMIT 1",
            (session_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def list_messages(session_id: str) -> List[Dict[str, Any]]:
    """List all messages for a session ordered by sequence."""
    conn = get_db_connection()
    cursor = conn.execute(
        "SELECT * FROM coding_messages WHERE session_id = ? ORDER BY sequence ASC",
        (session_id,),
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_message(message_id: str) -> Optional[Dict[str, Any]]:
    """Get a message by ID."""
    conn = get_db_connection()
    cursor = conn.execute(
        "SELECT * FROM coding_messages WHERE message_id = ?", (message_id,)
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return dict(row)


def create_run(
    session_id: str,
    user_message_id: str,
    dirty_tree_at_start: Optional[str] = None,
    transport: str = "acp",
    acp_session_id: Optional[str] = None,
    acp_profile_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a coding run (ACP-only)."""
    conn = get_db_connection()
    run_id = f"crun_{uuid.uuid4().hex[:12]}"
    now = _now_iso()

    has_trans = _has_column(conn, "coding_runs", "transport")
    clean_transport = (transport or "acp").lower().strip()
    if clean_transport != "acp":
        conn.close()
        raise ValueError(
            f"Unknown coding transport '{transport}' (expected 'acp'). "
            "Direct CLI runs are no longer supported."
        )

    if has_trans:
        conn.execute(
            """
            INSERT INTO coding_runs (
                run_id, session_id, user_message_id, status, dirty_tree_at_start, started_at,
                transport, acp_session_id, acp_profile_id
            ) VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                session_id,
                user_message_id,
                dirty_tree_at_start,
                now,
                clean_transport,
                acp_session_id,
                acp_profile_id,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO coding_runs (
                run_id, session_id, user_message_id, status, dirty_tree_at_start, started_at
            ) VALUES (?, ?, ?, 'running', ?, ?)
            """,
            (run_id, session_id, user_message_id, dirty_tree_at_start, now),
        )
    conn.commit()

    run = get_run(run_id, conn=conn)
    conn.close()
    assert run is not None
    _notify_coding_status_change(run)
    return run


_HITL_UNSET: Any = object()


def update_run(
    run_id: str,
    orchestrator_message_id: Optional[str] = None,
    worker_message_id: Optional[str] = None,
    status: Optional[str] = None,
    error_message: Optional[str] = None,
    finished_at: Optional[str] = None,
    diagnostics_json: Optional[str] = None,
    hitl_run_id: Any = _HITL_UNSET,
) -> Dict[str, Any]:
    """Update run fields."""
    conn = get_db_connection()
    updates = []
    params = []

    if orchestrator_message_id is not None:
        updates.append("orchestrator_message_id = ?")
        params.append(orchestrator_message_id)
    if worker_message_id is not None:
        updates.append("worker_message_id = ?")
        params.append(worker_message_id)
    if status is not None:
        updates.append("status = ?")
        params.append(status)
    if error_message is not None:
        updates.append("error_message = ?")
        params.append(error_message)
    if finished_at is not None:
        updates.append("finished_at = ?")
        params.append(finished_at)
    if diagnostics_json is not None:
        updates.append("diagnostics_json = ?")
        params.append(diagnostics_json)
    if hitl_run_id is not _HITL_UNSET:
        updates.append("hitl_run_id = ?")
        params.append(hitl_run_id)

    if updates:
        sql = f"UPDATE coding_runs SET {', '.join(updates)} WHERE run_id = ?"
        params.append(run_id)
        conn.execute(sql, tuple(params))
        conn.commit()

    run = get_run(run_id, conn=conn)
    conn.close()
    assert run is not None
    return run


def append_run_worker_message(run_id: str, message_id: str) -> None:
    """Persist ordered linkage between run and worker message for P1-2 (idempotent).

    v30以降は coding_messages.run_id 列が唯一の正であり、junction への二重書き込みは
    不要のため行わない。migration前（列不存在）のみ junction で関連付けを行う。
    いずれの経路でも DB エラーは sqlite3.Error として明示的にログし、呼び出し元へ
    例外を伝播して run を failed に遷移させられるようにする。
    """
    conn = get_db_connection()
    try:
        has_run_id_col = _has_run_id_column(conn)
        # v30以降は add_message 側で run_id 列へ既に書き込み済みのため冗長呼び出しは不要
        if has_run_id_col:
            return

        # migration前互換: junction でのみ追跡
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS coding_run_worker_messages (
                run_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                PRIMARY KEY (run_id, message_id),
                FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE,
                FOREIGN KEY(message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE
            )
            """
        )
        cur = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM coding_run_worker_messages WHERE run_id = ?",
            (run_id,),
        )
        jseq = cur.fetchone()[0]
        try:
            conn.execute(
                "INSERT OR IGNORE INTO coding_run_worker_messages (run_id, message_id, seq) VALUES (?, ?, ?)",
                (run_id, message_id, jseq),
            )
            conn.commit()
        except sqlite3.Error as exc:
            logger.error(
                "Failed to append junction linkage run %s message %s (has_run_id_col=%s): %s",
                run_id,
                message_id,
                has_run_id_col,
                exc,
            )
            raise
    finally:
        conn.close()


def list_worker_messages_for_run(run_id: str) -> List[Dict[str, Any]]:
    """List all worker messages belonging to a run in creation order.

    v30以降は coding_messages.run_id 列を優先して取得し、行が存在すればそれを
    正とする。存在しない場合のみ junction テーブルへフォールバックする
    （migration前互換）。
    """
    conn = get_db_connection()
    try:
        # Prefer run_id column on coding_messages if available (helperで重複排除)
        if _has_run_id_column(conn):
            try:
                cur2 = conn.execute(
                    "SELECT * FROM coding_messages WHERE run_id = ? AND role = 'worker' ORDER BY sequence ASC",
                    (run_id,),
                )
                rows = cur2.fetchall()
                if rows:
                    return [dict(r) for r in rows]
            except sqlite3.Error as exc:
                logger.warning(
                    "Failed to query coding_messages by run_id %s: %s", run_id, exc
                )
        # Fallback to junction table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS coding_run_worker_messages (
                run_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                PRIMARY KEY (run_id, message_id),
                FOREIGN KEY(run_id) REFERENCES coding_runs(run_id) ON DELETE CASCADE,
                FOREIGN KEY(message_id) REFERENCES coding_messages(message_id) ON DELETE CASCADE
            )
            """
        )
        cur = conn.execute(
            """
            SELECT cm.* FROM coding_messages cm
            JOIN coding_run_worker_messages j ON j.message_id = cm.message_id
            WHERE j.run_id = ? ORDER BY j.seq ASC
            """,
            (run_id,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def _format_run(run_dict: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not run_dict:
        return None
    r = dict(run_dict)
    diag_str = r.get("diagnostics_json")
    if diag_str:
        try:
            r["diagnostics"] = json.loads(diag_str)
        except (json.JSONDecodeError, TypeError):
            r["diagnostics"] = None
    else:
        r["diagnostics"] = None

    slash_str = r.get("slash_invocation_json")
    if slash_str:
        try:
            r["slash_invocation"] = json.loads(slash_str)
        except (json.JSONDecodeError, TypeError):
            r["slash_invocation"] = None
    else:
        r["slash_invocation"] = None
    return r


def get_run(run_id: str, conn=None) -> Optional[Dict[str, Any]]:
    """Get run by ID."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    cursor = conn.execute("SELECT * FROM coding_runs WHERE run_id = ?", (run_id,))
    row = cursor.fetchone()
    if close_conn:
        conn.close()

    if not row:
        return None
    return _format_run(dict(row))


def list_runs_for_session(session_id: str) -> List[Dict[str, Any]]:
    """List all coding_runs for a session ordered by started_at ASC."""
    conn = get_db_connection()
    cursor = conn.execute(
        "SELECT * FROM coding_runs WHERE session_id = ? ORDER BY started_at ASC",
        (session_id,),
    )
    rows = cursor.fetchall()
    conn.close()
    return [r for r in (_format_run(dict(row)) for row in rows) if r is not None]


def find_run_by_idempotency_key(
    session_id: str, idempotency_key: str
) -> Optional[Dict[str, Any]]:
    """Return the run stored for a session idempotency key, if any."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT * FROM coding_runs WHERE session_id = ? AND idempotency_key = ?;",
            (session_id, idempotency_key),
        ).fetchone()
        if row is None:
            return None
        return _format_run(dict(row))
    finally:
        conn.close()


def get_active_run_for_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Get the currently active (non-terminal) run for a session if any."""
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in CODING_NON_TERMINAL_STATUSES)
        cursor = conn.execute(
            f"SELECT * FROM coding_runs WHERE session_id = ? AND status IN ({placeholders}) "
            "ORDER BY started_at DESC LIMIT 1",
            (session_id, *sorted(CODING_NON_TERMINAL_STATUSES)),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _format_run(dict(row))
    finally:
        conn.close()


def get_latest_run_for_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Get the latest run for a session."""
    conn = get_db_connection()
    cursor = conn.execute(
        "SELECT * FROM coding_runs WHERE session_id = ? ORDER BY started_at DESC LIMIT 1",
        (session_id,),
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return _format_run(dict(row))


def start_queued_run(
    session_id: str,
    content: str,
    idempotency_key: Optional[str] = None,
    idempotency_hash: Optional[str] = None,
    created_instance_id: Optional[str] = None,
    slash_invocation: Optional[Dict[str, Any]] = None,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Queue a coding run with idempotency and active-run guard."""
    clean_content = (content or "").strip()
    if not clean_content:
        raise ValueError("Message content must not be empty.")
    clean_key = (idempotency_key or "").strip() or None
    if clean_key is not None and idempotency_hash is None:
        idempotency_hash = compute_idempotency_hash(clean_content, slash_invocation)
    elif clean_key is None:
        idempotency_hash = None

    slash_json = json.dumps(slash_invocation, ensure_ascii=False) if slash_invocation else None

    conn = get_db_connection()
    try:
        session = get_session(session_id, conn=conn)
        if not session:
            raise FileNotFoundError(f"Session '{session_id}' not found.")
        has_idem = _has_column(conn, "coding_runs", "idempotency_key")
        has_slash_col = _has_column(conn, "coding_runs", "slash_invocation_json")
        if slash_invocation is not None and not has_slash_col:
            raise ValueError("slash_invocation requires slash_invocation_json column (run migration v36).")
        if clean_key is not None and has_idem:
            cur = conn.execute(
                "SELECT * FROM coding_runs WHERE session_id = ? AND idempotency_key = ?;",
                (session_id, clean_key),
            )
            row = cur.fetchone()
            if row is not None:
                existing = _format_run(dict(row))
                assert existing is not None
                if (existing.get("idempotency_hash") or None) != (
                    idempotency_hash or None
                ):
                    raise ValueError(
                        f"Idempotency key conflict for session '{session_id}'."
                    )
                user_msg = get_message(str(existing["user_message_id"]))
                assert user_msg is not None
                return user_msg, existing

        placeholders = ",".join("?" for _ in CODING_NON_TERMINAL_STATUSES)
        cur = conn.execute(
            f"SELECT run_id FROM coding_runs WHERE session_id = ? AND status IN ({placeholders}) LIMIT 1;",
            (session_id, *sorted(CODING_NON_TERMINAL_STATUSES)),
        )
        if cur.fetchone() is not None:
            raise ValueError(
                f"Session '{session_id}' already has an active run; cancel it first."
            )
        # Legacy 'direct_cli' sessions and legacy 'codex' backends are
        # read-only: reject before persisting the user message so a failed
        # queue leaves no orphan message behind.
        if str((session or {}).get("backend") or "") != "opencode":
            conn.close()
            raise ValueError(
                f"Session '{session_id}' uses retired backend "
                f"'{(session or {}).get('backend')}'. "
                "Codex sessions are read-only; create a new OpenCode session."
            )
        if str((session or {}).get("transport") or "acp") != "acp":
            conn.close()
            raise ValueError(
                f"Session '{session_id}' uses retired transport "
                f"'{(session or {}).get('transport')}'. "
                "Direct CLI sessions are read-only; create a new ACP session."
            )
        try:
            user_msg = add_message(session_id, role="user", content=clean_content)
        except Exception:
            conn.close()
            # add_message manages its own connection; reopen for run insert
            conn = get_db_connection()
            raise
        # add_message committed + closed its own conn; our conn may be stale for
        # sequence but run insert uses fresh transaction below.
        user_msg_id = user_msg["message_id"]
        run_id = f"crun_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        # Runs inherit the session's saved transport/profile (already
        # validated as OpenCode/ACP above).
        session_transport = str((session or {}).get("transport") or "acp")
        session_acp_id = (session or {}).get("acp_session_id")
        session_acp_profile = (session or {}).get("acp_profile_id")
        has_run_transport = _has_column(conn, "coding_runs", "transport")
        transport_cols = ""
        transport_placeholders = ""
        transport_values: tuple = ()
        if has_run_transport:
            transport_cols = ", transport, acp_session_id, acp_profile_id"
            transport_placeholders = ", ?, ?, ?"
            transport_values = (session_transport, session_acp_id, session_acp_profile)

        def _cleanup_orphan_user_message() -> None:
            # add_message committed on its own connection, so a failed run
            # insert must remove that message to avoid leaving an orphan user
            # message behind (including idempotent replay/conflict races).
            try:
                conn.execute(
                    "DELETE FROM coding_messages WHERE message_id = ?;",
                    (user_msg_id,),
                )
                conn.commit()
            except sqlite3.Error as cleanup_exc:
                conn.rollback()
                logger.warning(
                    "Failed to clean up orphan coding message %s after run insert failure: %s",
                    user_msg_id,
                    cleanup_exc,
                )

        try:
            if has_idem and has_slash_col:
                conn.execute(
                    f"""
                    INSERT INTO coding_runs (
                        run_id, session_id, user_message_id, status, dirty_tree_at_start,
                        started_at, idempotency_key, idempotency_hash,
                        created_instance_id, worker_instance_id, slash_invocation_json
                        {transport_cols}
                    ) VALUES (?, ?, ?, 'queued', NULL, ?, ?, ?, ?, NULL, ?{transport_placeholders})
                    """,
                    (
                        run_id,
                        session_id,
                        user_msg_id,
                        now,
                        clean_key,
                        idempotency_hash,
                        created_instance_id,
                        slash_json,
                        *transport_values,
                    ),
                )
            elif has_idem:
                conn.execute(
                    f"""
                    INSERT INTO coding_runs (
                        run_id, session_id, user_message_id, status, dirty_tree_at_start,
                        started_at, idempotency_key, idempotency_hash,
                        created_instance_id, worker_instance_id
                        {transport_cols}
                    ) VALUES (?, ?, ?, 'queued', NULL, ?, ?, ?, ?, NULL{transport_placeholders})
                    """,
                    (
                        run_id,
                        session_id,
                        user_msg_id,
                        now,
                        clean_key,
                        idempotency_hash,
                        created_instance_id,
                        *transport_values,
                    ),
                )
            else:
                if slash_invocation is not None:
                    raise ValueError("slash_invocation requires slash_invocation_json column (run migration v36).")
                conn.execute(
                    """
                    INSERT INTO coding_runs (
                        run_id, session_id, user_message_id, status, dirty_tree_at_start, started_at
                    ) VALUES (?, ?, ?, 'queued', NULL, ?)
                    """,
                    (run_id, session_id, user_msg_id, now),
                )
            conn.commit()
        except sqlite3.IntegrityError as e:
            conn.rollback()
            _cleanup_orphan_user_message()
            # Classify from committed state rather than SQLite's error text
            # (which names columns, not the partial index name).
            # (a) Idempotency race: same key inserted concurrently.
            if clean_key is not None:
                existing = get_run_by_idempotency(session_id, clean_key)
                if existing is not None:
                    if (existing.get("idempotency_hash") or None) != (
                        idempotency_hash or None
                    ):
                        raise ValueError(
                            f"Idempotency key conflict for session '{session_id}'."
                        ) from e
                    umsg = get_message(str(existing["user_message_id"]))
                    assert umsg is not None
                    return umsg, existing
            # (b) Single-active partial index race: concurrent start won.
            active = get_active_run_for_session(session_id)
            if active is not None:
                raise ValueError(
                    f"Session '{session_id}' already has an active run; cancel it first."
                ) from e
            # (c) Unrelated integrity failure.
            raise
        except Exception:
            # Any other insert/commit failure after add_message must also not
            # leave the committed user message orphaned.
            conn.rollback()
            _cleanup_orphan_user_message()
            raise
        # Link user message to run when column exists (best effort, non-fatal
        # for queue path if FK races; worker re-checks).
        try:
            if _has_run_id_column(conn):
                conn.execute(
                    "UPDATE coding_messages SET run_id = ? WHERE message_id = ?;",
                    (run_id, user_msg_id),
                )
                conn.commit()
        except sqlite3.Error as exc:
            logger.warning(
                "Failed to link queued user message %s: %s", user_msg_id, exc
            )
        run = get_run(run_id, conn=conn)
        assert run is not None
        return user_msg, run
    finally:
        try:
            conn.close()
        except Exception:
            pass


def claim_queued_run(worker_instance_id: str) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cur = conn.execute(
            "SELECT * FROM coding_runs WHERE status = 'queued' ORDER BY started_at ASC LIMIT 1;"
        )
        row = cur.fetchone()
        if row is None:
            return None
        run_id = row["run_id"]
        if _has_column(conn, "coding_runs", "worker_instance_id"):
            cur2 = conn.execute(
                "UPDATE coding_runs SET status = 'running', worker_instance_id = ? "
                "WHERE run_id = ? AND status = 'queued';",
                (worker_instance_id, run_id),
            )
        else:
            cur2 = conn.execute(
                "UPDATE coding_runs SET status = 'running' WHERE run_id = ? AND status = 'queued';",
                (run_id,),
            )
        if cur2.rowcount == 0:
            conn.rollback()
            return None
        conn.commit()
        return get_run(run_id, conn=conn)
    finally:
        conn.close()


def transition_run_status(
    run_id: str,
    to_status: str,
    error_message: Optional[str] = None,
    finished: bool = False,
) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        run = get_run(run_id, conn=conn)
        if not run:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        from_status = str(run["status"])
        _validate_coding_transition(from_status, to_status)
        if from_status == to_status:
            return run
        now = _now_iso()
        if finished:
            cur = conn.execute(
                "UPDATE coding_runs SET status = ?, error_message = COALESCE(?, error_message), finished_at = ? "
                "WHERE run_id = ? AND status = ?;",
                (to_status, error_message, now, run_id, from_status),
            )
        elif error_message is not None:
            cur = conn.execute(
                "UPDATE coding_runs SET status = ? , error_message = ? WHERE run_id = ? AND status = ?;",
                (to_status, error_message, run_id, from_status),
            )
        else:
            cur = conn.execute(
                "UPDATE coding_runs SET status = ? WHERE run_id = ? AND status = ?;",
                (to_status, run_id, from_status),
            )
        if cur.rowcount == 0:
            current = get_run(run_id, conn=conn)
            raise ValueError(
                f"Coding run '{run_id}' changed concurrently "
                f"(expected '{from_status}', now '{(current or {}).get('status')}')."
            )
        conn.commit()
        updated = get_run(run_id, conn=conn)
        assert updated is not None
        _notify_coding_status_change(updated)
        return updated
    finally:
        conn.close()


def request_cancel_run(run_id: str) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        last_status: Optional[str] = None
        for _ in range(3):
            run = get_run(run_id, conn=conn)
            if not run:
                raise FileNotFoundError(f"Run '{run_id}' not found.")
            status = str(run["status"])
            if status in CODING_TERMINAL_STATUSES:
                return run
            if status == "cancelling":
                return run
            _validate_coding_transition(status, "cancelling")
            last_status = status
            cur = conn.execute(
                "UPDATE coding_runs SET status = 'cancelling' WHERE run_id = ? AND status = ?;",
                (run_id, status),
            )
            if cur.rowcount > 0:
                conn.commit()
                updated = get_run(run_id, conn=conn)
                assert updated is not None
                return updated
            # CAS missed because another transition won; retry against the
            # fresh status when cancellation is still allowed.
            conn.rollback()

        current = get_run(run_id, conn=conn)
        if current is None:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        current_status = str(current["status"])
        if (
            current_status in CODING_TERMINAL_STATUSES
            or current_status == "cancelling"
        ):
            return current
        raise ValueError(
            f"Coding run '{run_id}' changed concurrently "
            f"(expected '{last_status}', now '{current_status}')."
        )
    finally:
        conn.close()


def mark_other_instances_interrupted(current_instance_id: str) -> int:
    conn = get_db_connection()
    try:
        now = _now_iso()
        has_worker = _has_column(conn, "coding_runs", "worker_instance_id")
        has_created = _has_column(conn, "coding_runs", "created_instance_id")
        placeholders = ",".join("?" for _ in CODING_NON_TERMINAL_STATUSES)
        base = list(sorted(CODING_NON_TERMINAL_STATUSES))
        if has_worker and has_created:
            cur = conn.execute(
                f"UPDATE coding_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted due to server restart'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders}) AND NOT "
                "(COALESCE(worker_instance_id, '') = ? OR COALESCE(created_instance_id, '') = ?);",
                (now, *base, current_instance_id, current_instance_id),
            )
        else:
            cur = conn.execute(
                f"UPDATE coding_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted due to server restart'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders});",
                (now, *base),
            )
        conn.execute(
            "UPDATE coding_orchestrator_tool_calls SET status = 'interrupted', "
            "finished_at = COALESCE(finished_at, ?), "
            "error = COALESCE(error, 'Interrupted due to server restart') "
            "WHERE status = 'running';",
            (now,),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def mark_own_runs_interrupted(owner_instance_id: str) -> int:
    owner_id = owner_instance_id.strip() if isinstance(owner_instance_id, str) else ""
    if not owner_id:
        raise ValueError("owner_instance_id is required to interrupt owned runs.")
    conn = get_db_connection()
    try:
        now = _now_iso()
        has_worker = _has_column(conn, "coding_runs", "worker_instance_id")
        has_created = _has_column(conn, "coding_runs", "created_instance_id")
        placeholders = ",".join("?" for _ in CODING_NON_TERMINAL_STATUSES)
        base = list(sorted(CODING_NON_TERMINAL_STATUSES))
        if has_worker and has_created:
            cur = conn.execute(
                f"UPDATE coding_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders}) AND "
                "(worker_instance_id = ? OR (worker_instance_id IS NULL AND created_instance_id = ?));",
                (now, *base, owner_id, owner_id),
            )
        elif has_created:
            cur = conn.execute(
                f"UPDATE coding_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders}) AND created_instance_id = ?;",
                (now, *base, owner_id),
            )
        elif has_worker:
            cur = conn.execute(
                f"UPDATE coding_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders}) AND worker_instance_id = ?;",
                (now, *base, owner_id),
            )
        else:
            # Legacy schema without ownership columns: never interrupt all
            # runs regardless of owner.
            return 0
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def append_run_event(run_id: str, event_type: str, payload: Dict[str, Any]) -> int:
    if event_type not in CODING_EVENT_TYPES:
        raise ValueError(f"Unknown coding event type: '{event_type}'")
    conn = get_db_connection()
    try:
        if get_run(run_id, conn=conn) is None:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        import datetime as _dt

        now = _dt.datetime.now(JST).isoformat()
        payload_json = json.dumps(payload, ensure_ascii=False)
        cur = conn.execute(
            "INSERT INTO coding_run_events (run_id, event_type, payload_json, created_at) "
            "VALUES (?, ?, ?, ?);",
            (run_id, event_type, payload_json, now),
        )
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def list_run_events(
    run_id: str, after_id: int = 0, limit: int = 500
) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        try:
            cur = conn.execute(
                "SELECT event_id, run_id, event_type, payload_json, created_at "
                "FROM coding_run_events WHERE run_id = ? AND event_id > ? "
                "ORDER BY event_id ASC LIMIT ?;",
                (run_id, after_id, limit),
            )
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return []
            raise
        out: List[Dict[str, Any]] = []
        for row in cur.fetchall():
            try:
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
            except (json.JSONDecodeError, TypeError):
                payload = {}
            out.append(
                {
                    "event_id": row["event_id"],
                    "run_id": row["run_id"],
                    "event_type": row["event_type"],
                    "payload": payload,
                    "created_at": row["created_at"],
                }
            )
        return out
    finally:
        conn.close()


def purge_old_run_events(retention_days: int = 7) -> int:
    import datetime as _dt

    cutoff = (
        _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=retention_days)
    ).isoformat()
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in CODING_TERMINAL_STATUSES)
        try:
            cur = conn.execute(
                f"DELETE FROM coding_run_events WHERE run_id IN ("
                f"SELECT run_id FROM coding_runs WHERE status IN ({placeholders}) "
                f"AND finished_at IS NOT NULL AND finished_at < ?);",
                (*sorted(CODING_TERMINAL_STATUSES), cutoff),
            )
            conn.commit()
            return cur.rowcount
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return 0
            raise
    finally:
        conn.close()
