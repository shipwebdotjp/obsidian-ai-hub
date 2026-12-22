"""Agent run lifecycle, events and idempotency operations."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from .common import (
    AGENT_EVENT_TYPES,
    AGENT_NON_TERMINAL_STATUSES,
    AGENT_TERMINAL_STATUSES,
    EMPTY_CHAT_SESSION_TITLE,
    _has_column,
    _row_to_run,
    _validate_agent_transition,
    auto_connection,
    logger,
    now_iso,
    store_facade,
    write_transaction,
)
from .messages import _attachments_title_source

def _notify_agent_status_change(run: dict[str, Any]) -> None:
    status = run.get("status")
    run_id = run["run_id"]
    session_id = run.get("session_id")

    if status == "waiting_user":
        category = "action_required"
        title = "【要対応】Agentからの質問があります"
    elif status == "failed":
        category = "failure"
        title = "【失敗】Agentの実行が失敗しました"
    elif status == "interrupted":
        category = "failure"
        title = "【中断】Agentの実行が中断されました"
    else:
        return

    session_title = "会話"
    if session_id:
        try:
            sess = store_facade().get_session(session_id)
        except Exception as exc:
            # Without the session row we cannot tell whether it is ephemeral;
            # fail closed so temporary conversation content never reaches the
            # notification store.
            logger.warning(
                "Failed to load session %s while notifying agent run %s; skipping notification: %s",
                session_id,
                run_id,
                exc,
            )
            return
        if sess is None:
            logger.warning(
                "Session %s missing while notifying agent run %s; cannot verify ephemeral state, skipping notification.",
                session_id,
                run_id,
            )
            return
        if sess.get("title"):
            session_title = sess["title"]
        # Ephemeral (temporary) conversations must not leak into the
        # notification store.
        if sess.get("is_ephemeral"):
            return

    try:
        from obsidian_ai_hub.notifications import (
            NotificationEvent,
            publish_notification,
            sanitize_notification_body,
        )

        event = NotificationEvent(
            event_type="agent",
            target_id=run_id,
            relative_link=f"/agents?session_id={session_id}",
            category=category,
            title=title,
            body=sanitize_notification_body(session_title),
        )
        publish_notification(event)
    except Exception as exc:
        logger.warning("Failed to publish agent notification for %s: %s", run_id, exc)


def get_active_run_for_session(
    session_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any] | None:
    """Return the non-terminal run for a session, if any (newest first)."""
    with auto_connection(conn) as (active_conn, _):
        placeholders = ",".join("?" for _ in AGENT_NON_TERMINAL_STATUSES)
        cursor = active_conn.execute(
            f"SELECT * FROM agent_runs WHERE session_id = ? AND status IN ({placeholders}) "
            "ORDER BY started_at DESC LIMIT 1;",
            (session_id, *sorted(AGENT_NON_TERMINAL_STATUSES)),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_run(row)


def get_run_by_idempotency(
    session_id: str,
    idempotency_key: str,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        if not _has_column(active_conn, "agent_runs", "idempotency_key"):
            return None
        cursor = active_conn.execute(
            "SELECT * FROM agent_runs WHERE session_id = ? AND idempotency_key = ?;",
            (session_id, idempotency_key),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_run(row)


def start_user_run(
    session_id: str,
    content: str,
    attachments: Optional[Sequence[dict[str, Any]]] = None,
    context_refs: Optional[Sequence[dict[str, Any]]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    clean_content = content.strip() if content else ""
    attachments_list: list[dict[str, Any]] = []
    if attachments:
        for item in attachments:
            if isinstance(item, dict):
                attachments_list.append(item)
        if attachments_list:
            try:
                attachments_json = json.dumps(attachments_list, ensure_ascii=False)
            except (TypeError, ValueError):
                attachments_json = "[]"
        else:
            attachments_json = "[]"
    else:
        attachments_json = "[]"
    refs_list: list[dict[str, Any]] = []
    if context_refs:
        for ref in context_refs:
            if isinstance(ref, dict):
                refs_list.append(ref)
    try:
        context_refs_json = json.dumps(refs_list, ensure_ascii=False)
    except (TypeError, ValueError):
        context_refs_json = "[]"
        refs_list = []
    # Empty user text is allowed only when at least one attachment or
    # context reference is present.
    if not clean_content and not attachments_list and not refs_list:
        raise ValueError("Message content must not be empty.")

    with auto_connection(conn) as (active_conn, is_generated):
        session = store_facade().get_session(session_id, conn=active_conn)
        if not session:
            raise FileNotFoundError(f"Session '{session_id}' not found.")

        now = now_iso()
        has_refs_col = _has_column(
            active_conn, "agent_messages", "context_refs_json"
        )
        if refs_list and not has_refs_col:
            raise ValueError(
                "context_refs requires context_refs_json column (run migration v55)."
            )

        def _execute_transaction():
            placeholders = ",".join("?" for _ in AGENT_NON_TERMINAL_STATUSES)
            active_row = active_conn.execute(
                f"SELECT run_id FROM agent_runs WHERE session_id = ? AND status IN ({placeholders}) LIMIT 1;",
                (session_id, *sorted(AGENT_NON_TERMINAL_STATUSES)),
            ).fetchone()
            if active_row is not None:
                raise ValueError(
                    f"Session '{session_id}' already has an active run; cancel it first."
                )

            cursor = active_conn.execute(
                "SELECT MAX(sequence) FROM agent_messages WHERE session_id = ?;",
                (session_id,),
            )
            max_seq_row = cursor.fetchone()
            next_seq = (
                max_seq_row[0] if max_seq_row and max_seq_row[0] is not None else 0
            ) + 1

            message_id = f"amsg_{uuid.uuid4().hex[:12]}"
            try:
                if has_refs_col:
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, attachments_json, context_refs_json, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?, ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, attachments_json, context_refs_json, now),
                    )
                else:
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, attachments_json, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, attachments_json, now),
                    )
            except sqlite3.OperationalError as e:
                if "no such column: attachments_json" in str(e):
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, now),
                    )
                else:
                    raise

            run_id = f"arun_{uuid.uuid4().hex[:12]}"
            active_conn.execute(
                """
                INSERT INTO agent_runs (
                    run_id, session_id, user_message_id, assistant_message_id, status,
                    used_tools_json, created_hitl_run_ids_json, error_message, started_at, finished_at
                )
                VALUES (?, ?, ?, NULL, 'running', '[]', '[]', NULL, ?, NULL)
                """,
                (run_id, session_id, message_id, now),
            )

            if session["title"] == EMPTY_CHAT_SESSION_TITLE and next_seq == 1:
                # Empty user text (image-only or context-ref-only) gets a
                # placeholder title so the session does not keep the default
                # "新しい会話" label.
                if clean_content:
                    title_source = clean_content
                elif attachments_list:
                    title_source = _attachments_title_source(attachments_list)
                else:
                    title_source = "ファイルを参照しました"
                title_summary = title_source[:30].replace("\n", " ")
                active_conn.execute(
                    "UPDATE agent_sessions SET title = ?, updated_at = ? WHERE session_id = ?;",
                    (title_summary, now, session_id),
                )
            else:
                active_conn.execute(
                    "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?;",
                    (now, session_id),
                )

            return message_id, run_id

        try:
            with write_transaction(active_conn, is_generated):
                msg_id, run_id = _execute_transaction()
        except sqlite3.IntegrityError as e:
            # Another connection won the single-active partial-index race
            # after our in-transaction guard. The write transaction has been
            # rolled back, so no orphan user message remains.
            active = store_facade().get_active_run_for_session(
                session_id, conn=active_conn
            )
            if active is not None:
                raise ValueError(
                    f"Session '{session_id}' already has an active run; cancel it first."
                ) from e
            raise

        msg = store_facade().get_message(msg_id, conn=active_conn)
        run = store_facade().get_run(run_id, conn=active_conn)
        return msg, run  # type: ignore[return-value]


def complete_run(
    run_id: str,
    assistant_content: str,
    used_tools: Sequence[str] | None = None,
    created_hitl_run_ids: Sequence[str] | None = None,
    tool_calls: Sequence[dict[str, Any]] | None = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    with auto_connection(conn) as (active_conn, is_generated):
        run = store_facade().get_run(run_id, conn=active_conn)
        if not run:
            raise FileNotFoundError(f"Run '{run_id}' not found.")

        session_id = run["session_id"]
        now = now_iso()
        tools_list = list(used_tools) if used_tools else []
        hitl_ids = list(created_hitl_run_ids) if created_hitl_run_ids else []
        tool_calls_list = list(tool_calls) if tool_calls else []
        tool_calls_json = json.dumps(tool_calls_list, ensure_ascii=False)

        def _execute_transaction():
            cursor = active_conn.execute(
                "SELECT MAX(sequence) FROM agent_messages WHERE session_id = ?;",
                (session_id,),
            )
            max_seq_row = cursor.fetchone()
            next_seq = (
                max_seq_row[0] if max_seq_row and max_seq_row[0] is not None else 0
            ) + 1

            assistant_msg_id = f"amsg_{uuid.uuid4().hex[:12]}"

            active_conn.execute(
                """
                INSERT INTO agent_messages (message_id, session_id, sequence, role, content, created_at)
                VALUES (?, ?, ?, 'assistant', ?, ?)
                """,
                (assistant_msg_id, session_id, next_seq, assistant_content, now),
            )

            # tool_calls_json column added in v22; fall back gracefully on old DBs
            try:
                cursor_update = active_conn.execute(
                    """
                    UPDATE agent_runs
                    SET assistant_message_id = ?, status = 'succeeded', used_tools_json = ?,
                        created_hitl_run_ids_json = ?, tool_calls_json = ?, finished_at = ?
                    WHERE run_id = ? AND status = 'running'
                    """,
                    (
                        assistant_msg_id,
                        json.dumps(tools_list, ensure_ascii=False),
                        json.dumps(hitl_ids, ensure_ascii=False),
                        tool_calls_json,
                        now,
                        run_id,
                    ),
                )
            except sqlite3.OperationalError as e:
                if "no such column: tool_calls_json" in str(e):
                    cursor_update = active_conn.execute(
                        """
                        UPDATE agent_runs
                        SET assistant_message_id = ?, status = 'succeeded', used_tools_json = ?,
                            created_hitl_run_ids_json = ?, finished_at = ?
                        WHERE run_id = ? AND status = 'running'
                        """,
                        (
                            assistant_msg_id,
                            json.dumps(tools_list, ensure_ascii=False),
                            json.dumps(hitl_ids, ensure_ascii=False),
                            now,
                            run_id,
                        ),
                    )
                else:
                    raise
            if cursor_update.rowcount == 0:
                raise ValueError(f"Run '{run_id}' is not in 'running' state.")

            active_conn.execute(
                "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?;",
                (now, session_id),
            )

            return assistant_msg_id

        if is_generated:
            with active_conn:
                asst_msg_id = _execute_transaction()
        else:
            asst_msg_id = _execute_transaction()

        msg = store_facade().get_message(asst_msg_id, conn=active_conn)
        updated_run = store_facade().get_run(run_id, conn=active_conn)
        return msg, updated_run  # type: ignore[return-value]


def update_run_hitl(
    run_id: str,
    status: str,
    hitl_run_id: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Update run status and optional hitl_run_id link (e.g. for waiting_user or cancelled)."""
    with auto_connection(conn) as (active_conn, is_generated):
        run = store_facade().get_run(run_id, conn=active_conn)
        if not run:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        from_status = str(run["status"])

        def _do_update() -> int:
            try:
                cursor = active_conn.execute(
                    """
                    UPDATE agent_runs
                    SET status = ?, hitl_run_id = ?
                    WHERE run_id = ? AND status = ?
                    """,
                    (status, hitl_run_id, run_id, from_status),
                )
            except sqlite3.OperationalError as e:
                if "no such column: hitl_run_id" in str(e):
                    logger.warning(
                        "agent_runs.hitl_run_id missing; run %s status updated but HITL link dropped. Run migration v33.",
                        run_id,
                    )
                    cursor = active_conn.execute(
                        """
                        UPDATE agent_runs
                        SET status = ?
                        WHERE run_id = ? AND status = ?
                        """,
                        (status, run_id, from_status),
                    )
                else:
                    raise
            return cursor.rowcount

        if is_generated:
            with active_conn:
                updated = _do_update()
        else:
            updated = _do_update()

        res = store_facade().get_run(run_id, conn=active_conn)
        if res is None:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        if updated == 0:
            current_status = str(res["status"])
            if current_status != status:
                raise ValueError(
                    f"Agent run '{run_id}' changed concurrently "
                    f"(expected '{from_status}', now '{current_status}')."
                )
            return res
        if is_generated:
            store_facade()._notify_agent_status_change(res)
        return res


def fail_run(
    run_id: str,
    error_message: str,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        run = store_facade().get_run(run_id, conn=active_conn)
        if not run:
            raise FileNotFoundError(f"Run '{run_id}' not found.")

        now = now_iso()

        def _do_fail():
            cursor = active_conn.execute(
                """
                UPDATE agent_runs
                SET status = 'failed', error_message = ?, finished_at = ?
                WHERE run_id = ? AND status = 'running'
                """,
                (error_message, now, run_id),
            )
            return cursor.rowcount

        if is_generated:
            with active_conn:
                rows_affected = _do_fail()
            res = store_facade().get_run(run_id, conn=active_conn)
            assert res is not None
            if rows_affected > 0:
                store_facade()._notify_agent_status_change(res)
            return res
        else:
            _do_fail()
            res = store_facade().get_run(run_id, conn=active_conn)
            assert res is not None
            return res


def get_run(run_id: str, conn: Optional[sqlite3.Connection] = None) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute("SELECT * FROM agent_runs WHERE run_id = ?;", (run_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_run(row)


def list_runs(session_id: str, conn: Optional[sqlite3.Connection] = None) -> list[dict[str, Any]]:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            "SELECT * FROM agent_runs WHERE session_id = ? ORDER BY started_at ASC;",
            (session_id,),
        )
        return [_row_to_run(row) for row in cursor.fetchall()]


def compute_idempotency_hash(
    content: str,
    attachments_json: str = "[]",
    slash_invocation: Optional[dict[str, Any]] = None,
    context_refs: Optional[Sequence[dict[str, Any]]] = None,
) -> str:
    import hashlib

    h = hashlib.sha256()
    h.update((content or "").encode("utf-8"))
    h.update(b"\x00")
    h.update((attachments_json or "[]").encode("utf-8"))
    if slash_invocation:
        h.update(b"\x00")
        canonical_slash = json.dumps(
            slash_invocation, sort_keys=True, ensure_ascii=False
        )
        h.update(canonical_slash.encode("utf-8"))
    refs_list = [r for r in (context_refs or []) if isinstance(r, dict)]
    if refs_list:
        h.update(b"\x00")
        canonical_refs = json.dumps(
            refs_list, sort_keys=True, ensure_ascii=False
        )
        h.update(canonical_refs.encode("utf-8"))
    return h.hexdigest()


def start_queued_run(
    session_id: str,
    content: str,
    attachments: Optional[Sequence[dict[str, Any]]] = None,
    idempotency_key: Optional[str] = None,
    idempotency_hash: Optional[str] = None,
    created_instance_id: Optional[str] = None,
    slash_invocation: Optional[dict[str, Any]] = None,
    context_refs: Optional[Sequence[dict[str, Any]]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Queue a new agent run with idempotency and active-run guard.

    Same idempotency_key resend returns the first run without double save.
    Different body with same key raises ValueError containing 'conflict'.
    Active non-terminal run in the session raises ValueError containing 'active'.
    """
    clean_content = content.strip() if content else ""
    attachments_list: list[dict[str, Any]] = []
    if attachments:
        for item in attachments:
            if isinstance(item, dict):
                attachments_list.append(item)
    refs_list: list[dict[str, Any]] = []
    if context_refs:
        for ref in context_refs:
            if isinstance(ref, dict):
                refs_list.append(ref)
    try:
        attachments_json = json.dumps(attachments_list, ensure_ascii=False)
    except (TypeError, ValueError):
        attachments_json = "[]"
        attachments_list = []
    if not clean_content and not attachments_list and not refs_list:
        raise ValueError("Message content must not be empty.")
    clean_key = (idempotency_key or "").strip() or None
    if clean_key is not None and idempotency_hash is None:
        idempotency_hash = store_facade().compute_idempotency_hash(
            clean_content, attachments_json, slash_invocation, refs_list or None
        )
    elif clean_key is None:
        idempotency_hash = None

    try:
        context_refs_json = json.dumps(refs_list, ensure_ascii=False)
    except (TypeError, ValueError):
        context_refs_json = "[]"
        refs_list = []

    slash_invocation_json = (
        json.dumps(slash_invocation, ensure_ascii=False)
        if slash_invocation
        else None
    )

    with auto_connection(conn) as (active_conn, is_generated):
        session = store_facade().get_session(session_id, conn=active_conn)
        if not session:
            raise FileNotFoundError(f"Session '{session_id}' not found.")

        has_idem_cols = _has_column(active_conn, "agent_runs", "idempotency_key")
        has_slash_col = _has_column(active_conn, "agent_runs", "slash_invocation_json")
        has_refs_col = _has_column(active_conn, "agent_messages", "context_refs_json")
        if refs_list and not has_refs_col:
            raise ValueError("context_refs requires context_refs_json column (run migration v55).")

        def _execute() -> tuple[str, str]:
            # Idempotent replay first: same key returns first run.
            if clean_key is not None and has_idem_cols:
                cur = active_conn.execute(
                    "SELECT * FROM agent_runs WHERE session_id = ? AND idempotency_key = ?;",
                    (session_id, clean_key),
                )
                existing_row = cur.fetchone()
                if existing_row is not None:
                    existing = _row_to_run(existing_row)
                    if (existing.get("idempotency_hash") or None) != (
                        idempotency_hash or None
                    ):
                        raise ValueError(
                            f"Idempotency key conflict for session '{session_id}'."
                        )
                    return str(existing["user_message_id"]), str(existing["run_id"])

            # Active-run guard.
            placeholders = ",".join("?" for _ in AGENT_NON_TERMINAL_STATUSES)
            cur = active_conn.execute(
                f"SELECT run_id FROM agent_runs WHERE session_id = ? AND status IN ({placeholders}) LIMIT 1;",
                (session_id, *sorted(AGENT_NON_TERMINAL_STATUSES)),
            )
            if cur.fetchone() is not None:
                raise ValueError(
                    f"Session '{session_id}' already has an active run; cancel it first."
                )

            now = now_iso()
            cur = active_conn.execute(
                "SELECT MAX(sequence) FROM agent_messages WHERE session_id = ?;",
                (session_id,),
            )
            max_seq_row = cur.fetchone()
            next_seq = (
                max_seq_row[0] if max_seq_row and max_seq_row[0] is not None else 0
            ) + 1
            message_id = f"amsg_{uuid.uuid4().hex[:12]}"
            try:
                if has_refs_col:
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, attachments_json, context_refs_json, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?, ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, attachments_json, context_refs_json, now),
                    )
                else:
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, attachments_json, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, attachments_json, now),
                    )
            except sqlite3.OperationalError as e:
                if "no such column: attachments_json" in str(e):
                    active_conn.execute(
                        """
                        INSERT INTO agent_messages (message_id, session_id, sequence, role, content, created_at)
                        VALUES (?, ?, ?, 'user', ?, ?)
                        """,
                        (message_id, session_id, next_seq, clean_content, now),
                    )
                else:
                    raise
            run_id = f"arun_{uuid.uuid4().hex[:12]}"
            if has_idem_cols and has_slash_col:
                active_conn.execute(
                    """
                    INSERT INTO agent_runs (
                        run_id, session_id, user_message_id, assistant_message_id, status,
                        used_tools_json, created_hitl_run_ids_json, error_message, started_at, finished_at,
                        idempotency_key, idempotency_hash, created_instance_id, worker_instance_id,
                        slash_invocation_json
                    )
                    VALUES (?, ?, ?, NULL, 'queued', '[]', '[]', NULL, ?, NULL, ?, ?, ?, NULL, ?)
                    """,
                    (
                        run_id,
                        session_id,
                        message_id,
                        now,
                        clean_key,
                        idempotency_hash,
                        created_instance_id,
                        slash_invocation_json,
                    ),
                )
            elif has_idem_cols:
                if slash_invocation is not None:
                    raise ValueError("slash_invocation requires slash_invocation_json column (run migration v37).")
                active_conn.execute(
                    """
                    INSERT INTO agent_runs (
                        run_id, session_id, user_message_id, assistant_message_id, status,
                        used_tools_json, created_hitl_run_ids_json, error_message, started_at, finished_at,
                        idempotency_key, idempotency_hash, created_instance_id, worker_instance_id
                    )
                    VALUES (?, ?, ?, NULL, 'queued', '[]', '[]', NULL, ?, NULL, ?, ?, ?, NULL)
                    """,
                    (
                        run_id,
                        session_id,
                        message_id,
                        now,
                        clean_key,
                        idempotency_hash,
                        created_instance_id,
                    ),
                )
            else:
                if slash_invocation is not None:
                    raise ValueError("slash_invocation requires slash_invocation_json column (run migration v37).")
                active_conn.execute(
                    """
                    INSERT INTO agent_runs (
                        run_id, session_id, user_message_id, assistant_message_id, status,
                        used_tools_json, created_hitl_run_ids_json, error_message, started_at, finished_at
                    )
                    VALUES (?, ?, ?, NULL, 'queued', '[]', '[]', NULL, ?, NULL)
                    """,
                    (run_id, session_id, message_id, now),
                )
            if session["title"] == EMPTY_CHAT_SESSION_TITLE and next_seq == 1:
                if clean_content:
                    title_source = clean_content
                elif attachments_list:
                    title_source = _attachments_title_source(attachments_list)
                else:
                    title_source = "ファイルを参照しました"
                title_summary = title_source[:30].replace("\n", " ")
                active_conn.execute(
                    "UPDATE agent_sessions SET title = ?, updated_at = ? WHERE session_id = ?;",
                    (title_summary, now, session_id),
                )
            else:
                active_conn.execute(
                    "UPDATE agent_sessions SET updated_at = ? WHERE session_id = ?;",
                    (now, session_id),
                )
            return message_id, run_id

        try:
            with write_transaction(active_conn, is_generated):
                msg_id, r_id = _execute()
        except sqlite3.IntegrityError as e:
            # The write transaction has been rolled back, so the message
            # inserted above cannot survive as an orphan. Classify the
            # constraint failure from the committed database state rather
            # than SQLite's error text (which names columns, not the partial
            # index).
            # (a) Idempotency race: same key inserted concurrently.
            if clean_key is not None:
                existing = store_facade().get_run_by_idempotency(
                    session_id, clean_key, conn=active_conn
                )
                if existing is not None:
                    if (existing.get("idempotency_hash") or None) != (
                        idempotency_hash or None
                    ):
                        raise ValueError(
                            f"Idempotency key conflict for session '{session_id}'."
                        ) from e
                    msg = store_facade().get_message(
                        existing["user_message_id"], conn=active_conn
                    )
                    return msg, existing  # type: ignore[return-value]
            # (b) Single-active partial index race: concurrent start won.
            active = store_facade().get_active_run_for_session(
                session_id, conn=active_conn
            )
            if active is not None:
                raise ValueError(
                    f"Session '{session_id}' already has an active run; cancel it first."
                ) from e
            # (c) Unrelated integrity failure.
            raise

        msg = store_facade().get_message(msg_id, conn=active_conn)
        run = store_facade().get_run(r_id, conn=active_conn)
        return msg, run  # type: ignore[return-value]


def claim_queued_run(
    worker_instance_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any] | None:
    """Claim the oldest queued run for this worker (queued -> running)."""
    with auto_connection(conn) as (active_conn, is_generated):
        def _execute() -> dict[str, Any] | None:
            cur = active_conn.execute(
                "SELECT * FROM agent_runs WHERE status = 'queued' ORDER BY started_at ASC LIMIT 1;"
            )
            row = cur.fetchone()
            if row is None:
                return None
            run_id = row["run_id"]
            has_worker_col = _has_column(active_conn, "agent_runs", "worker_instance_id")
            if has_worker_col:
                cur2 = active_conn.execute(
                    "UPDATE agent_runs SET status = 'running', worker_instance_id = ? "
                    "WHERE run_id = ? AND status = 'queued';",
                    (worker_instance_id, run_id),
                )
            else:
                cur2 = active_conn.execute(
                    "UPDATE agent_runs SET status = 'running' WHERE run_id = ? AND status = 'queued';",
                    (run_id,),
                )
            if cur2.rowcount == 0:
                return None
            return store_facade().get_run(run_id, conn=active_conn)

        if is_generated:
            with active_conn:
                return _execute()
        else:
            return _execute()


def transition_run_status(
    run_id: str,
    to_status: str,
    error_message: Optional[str] = None,
    finished: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        run = store_facade().get_run(run_id, conn=active_conn)
        if not run:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        from_status = str(run["status"])
        _validate_agent_transition(from_status, to_status)
        if from_status == to_status:
            return run
        now = now_iso()

        def _do() -> None:
            if finished:
                cur = active_conn.execute(
                    "UPDATE agent_runs SET status = ?, error_message = COALESCE(?, error_message), finished_at = ? "
                    "WHERE run_id = ? AND status = ?;",
                    (to_status, error_message, now, run_id, from_status),
                )
            elif error_message is not None:
                cur = active_conn.execute(
                    "UPDATE agent_runs SET status = ?, error_message = ? WHERE run_id = ? AND status = ?;",
                    (to_status, error_message, run_id, from_status),
                )
            else:
                cur = active_conn.execute(
                    "UPDATE agent_runs SET status = ? WHERE run_id = ? AND status = ?;",
                    (to_status, run_id, from_status),
                )
            if cur.rowcount == 0:
                current = store_facade().get_run(run_id, conn=active_conn)
                raise ValueError(
                    f"Agent run '{run_id}' changed concurrently "
                    f"(expected '{from_status}', now '{(current or {}).get('status')}')."
                )

        if is_generated:
            with active_conn:
                _do()
            res = store_facade().get_run(run_id, conn=active_conn)
            assert res is not None
            store_facade()._notify_agent_status_change(res)
            return res
        else:
            _do()
            res = store_facade().get_run(run_id, conn=active_conn)
            assert res is not None
            return res


def request_cancel_run(
    run_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        caller_had_transaction = (
            (not is_generated) and bool(active_conn.in_transaction)
        )
        last_status: Optional[str] = None
        for _ in range(3):
            run = store_facade().get_run(run_id, conn=active_conn)
            if not run:
                raise FileNotFoundError(f"Run '{run_id}' not found.")
            status = str(run["status"])
            if status in AGENT_TERMINAL_STATUSES:
                return run
            if status == "cancelling":
                return run
            _validate_agent_transition(status, "cancelling")
            last_status = status

            def _do() -> int:
                cursor = active_conn.execute(
                    "UPDATE agent_runs SET status = 'cancelling' WHERE run_id = ? AND status = ?;",
                    (run_id, status),
                )
                return cursor.rowcount

            if is_generated:
                with active_conn:
                    updated = _do()
            else:
                updated = _do()
            if updated > 0:
                res = store_facade().get_run(run_id, conn=active_conn)
                if res is None:
                    raise FileNotFoundError(f"Run '{run_id}' not found.")
                return res
            # CAS missed because another transition won; clear our implicit
            # transaction (if any) and retry against the fresh status when
            # cancellation is still allowed (e.g. queued -> running).
            if (
                not is_generated
                and not caller_had_transaction
                and active_conn.in_transaction
            ):
                active_conn.rollback()

        current = store_facade().get_run(run_id, conn=active_conn)
        if current is None:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        current_status = str(current["status"])
        if current_status in AGENT_TERMINAL_STATUSES or current_status == "cancelling":
            return current
        raise ValueError(
            f"Agent run '{run_id}' changed concurrently "
            f"(expected '{last_status}', now '{current_status}')."
        )


def mark_runs_interrupted(
    only_mine: bool = False,
    owner_instance_id: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Mark non-terminal runs as interrupted.

    Shutdown recovery: with only_mine=True interrupts only runs owned by
    owner_instance_id. Without owner filter interrupts all non-terminal runs.
    Returns affected row count.
    """
    with auto_connection(conn) as (active_conn, is_generated):
        now = now_iso()
        placeholders = ",".join("?" for _ in AGENT_NON_TERMINAL_STATUSES)
        params: list[Any] = list(sorted(AGENT_NON_TERMINAL_STATUSES))

        sql = (
            f"UPDATE agent_runs SET status = 'interrupted', "
            f"error_message = COALESCE(error_message, 'Interrupted'), finished_at = COALESCE(finished_at, ?) "
            f"WHERE status IN ({placeholders})"
        )
        full_params: list[Any] = [now, *params]
        if only_mine:
            owner_id = (
                owner_instance_id.strip()
                if isinstance(owner_instance_id, str)
                else ""
            )
            if not owner_id:
                raise ValueError(
                    "owner_instance_id is required when only_mine=True."
                )
            has_worker = _has_column(active_conn, "agent_runs", "worker_instance_id")
            has_created = _has_column(active_conn, "agent_runs", "created_instance_id")
            if has_worker and has_created:
                sql += " AND (worker_instance_id = ? OR (worker_instance_id IS NULL AND created_instance_id = ?))"
                full_params.extend([owner_id, owner_id])
            elif has_created:
                sql += " AND created_instance_id = ?"
                full_params.append(owner_id)
            elif has_worker:
                sql += " AND worker_instance_id = ?"
                full_params.append(owner_id)
            else:
                # Legacy schema without ownership columns: never fall back to
                # interrupting every run belonging to other instances.
                return 0

        def _do() -> int:
            cur = active_conn.execute(sql, tuple(full_params))
            # Also interrupt events? Events are immutable log; terminal event
            # is appended by caller transactionally when possible.
            return cur.rowcount

        if is_generated:
            with active_conn:
                count = _do()
        else:
            count = _do()
        return count


def mark_other_instances_interrupted(
    current_instance_id: str, conn: Optional[sqlite3.Connection] = None
) -> int:
    """Startup recovery: interrupt non-terminal runs not owned by current instance.

    NULL-safe: COALESCE treats missing ownership as not-owned, so orphaned
    queued runs from a dead process are also interrupted.
    """
    with auto_connection(conn) as (active_conn, is_generated):
        now = now_iso()
        has_worker = _has_column(active_conn, "agent_runs", "worker_instance_id")
        has_created = _has_column(active_conn, "agent_runs", "created_instance_id")
        placeholders = ",".join("?" for _ in AGENT_NON_TERMINAL_STATUSES)
        base_params = list(sorted(AGENT_NON_TERMINAL_STATUSES))
        if has_worker and has_created:
            sql = (
                f"UPDATE agent_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted due to server restart'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders}) AND NOT "
                "(COALESCE(worker_instance_id, '') = ? OR COALESCE(created_instance_id, '') = ?)"
            )
            params = [now, *base_params, current_instance_id, current_instance_id]
        else:
            sql = (
                f"UPDATE agent_runs SET status = 'interrupted', "
                "error_message = COALESCE(error_message, 'Interrupted due to server restart'), "
                "finished_at = COALESCE(finished_at, ?) "
                f"WHERE status IN ({placeholders})"
            )
            params = [now, *base_params]

        def _do() -> int:
            cur = active_conn.execute(sql, tuple(params))
            return cur.rowcount

        if is_generated:
            with active_conn:
                return _do()
        else:
            return _do()


def append_run_event(
    run_id: str,
    event_type: str,
    payload: dict[str, Any],
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    if event_type not in AGENT_EVENT_TYPES:
        raise ValueError(f"Unknown agent event type: '{event_type}'")
    # Ensure parent run exists before appending (FK safety + clearer error).
    with auto_connection(conn) as (active_conn, is_generated):
        if store_facade().get_run(run_id, conn=active_conn) is None:
            raise FileNotFoundError(f"Run '{run_id}' not found.")
        now = now_iso()
        payload_json = json.dumps(payload, ensure_ascii=False)

        def _do() -> int:
            cur = active_conn.execute(
                "INSERT INTO agent_run_events (run_id, event_type, payload_json, created_at) "
                "VALUES (?, ?, ?, ?);",
                (run_id, event_type, payload_json, now),
            )
            return int(cur.lastrowid or 0)

        if is_generated:
            with active_conn:
                return _do()
        else:
            return _do()


def list_run_events(
    run_id: str,
    after_id: int = 0,
    limit: int = 500,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    with auto_connection(conn) as (active_conn, _):
        try:
            cursor = active_conn.execute(
                "SELECT event_id, run_id, event_type, payload_json, created_at "
                "FROM agent_run_events WHERE run_id = ? AND event_id > ? "
                "ORDER BY event_id ASC LIMIT ?;",
                (run_id, after_id, limit),
            )
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return []
            raise
        out: list[dict[str, Any]] = []
        for row in cursor.fetchall():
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


def summarize_tool_calls(
    run_id: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    """Count actual tool executions per tool name for one Agent run.

    Counts ``tool_call_start`` events (the invocation, not the detected call)
    and tolerates the events table being absent on old databases. Returns rows
    ordered by descending count, then tool name.
    """
    with auto_connection(conn) as (active_conn, _):
        try:
            cursor = active_conn.execute(
                "SELECT payload_json FROM agent_run_events "
                "WHERE run_id = ? AND event_type = 'tool_call_start' "
                "ORDER BY event_id ASC;",
                (run_id,),
            )
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return []
            raise
        counts: dict[str, int] = {}
        for row in cursor.fetchall():
            try:
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
            except (json.JSONDecodeError, TypeError):
                continue
            name = payload.get("tool_name")
            if not isinstance(name, str) or not name:
                continue
            counts[name] = counts.get(name, 0) + 1
        return [
            {"tool_name": name, "count": count}
            for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]


def purge_old_run_events(retention_days: int = 7, conn: Optional[sqlite3.Connection] = None) -> int:
    """Delete event rows for terminal runs finished more than retention_days ago."""
    from datetime import timedelta

    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    with auto_connection(conn) as (active_conn, is_generated):
        placeholders = ",".join("?" for _ in AGENT_TERMINAL_STATUSES)

        def _do() -> int:
            try:
                cur = active_conn.execute(
                    f"DELETE FROM agent_run_events WHERE run_id IN ("
                    f"SELECT run_id FROM agent_runs WHERE status IN ({placeholders}) "
                    f"AND finished_at IS NOT NULL AND finished_at < ?);",
                    (*sorted(AGENT_TERMINAL_STATUSES), cutoff),
                )
                return cur.rowcount
            except sqlite3.OperationalError as e:
                if "no such table" in str(e):
                    return 0
                raise

        if is_generated:
            with active_conn:
                return _do()
        else:
            return _do()
