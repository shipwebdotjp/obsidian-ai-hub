"""Agent CRUD operations."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Optional, Sequence

from .common import (
    _PINNED_AT_UNSET,
    _advanced_params_to_json,
    _default_vault_ids_to_json,
    _normalize_advanced_params,
    _normalize_default_vault_ids,
    _row_to_agent,
    _validate_delegate_agent_ids,
    _validate_tool_ids,
    auto_connection,
    now_iso,
    store_facade,
)

def create_agent(
    name: str,
    system_prompt: str,
    tool_ids: Sequence[str] | None = None,
    delegate_agent_ids: Sequence[str] | None = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    advanced_params: dict[str, Any] | None = None,
    default_vault_ids: Sequence[str] | None = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    clean_prompt = (system_prompt or "").strip()
    if not clean_name:
        raise ValueError("Agent name must not be empty.")
    if not clean_prompt:
        raise ValueError("System prompt must not be empty.")

    clean_provider = provider.strip() if provider and provider.strip() else None
    clean_model = model.strip() if model and model.strip() else None
    valid_tool_ids = _validate_tool_ids(tool_ids or [])

    agent_id = f"agent_{uuid.uuid4().hex[:12]}"
    now = now_iso()
    tool_ids_json = json.dumps(valid_tool_ids, ensure_ascii=False)
    advanced_params_json = _advanced_params_to_json(advanced_params)

    with auto_connection(conn) as (active_conn, is_generated):
        valid_delegate_ids = _validate_delegate_agent_ids(
            delegate_agent_ids, self_agent_id=agent_id, conn=active_conn
        )
        delegate_ids_json = json.dumps(valid_delegate_ids, ensure_ascii=False)

        def _do_insert():
            try:
                active_conn.execute(
                    """
                    INSERT INTO agents (agent_id, name, system_prompt, provider, model, tool_ids_json, advanced_params_json, delegate_agent_ids_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        agent_id,
                        clean_name,
                        clean_prompt,
                        clean_provider,
                        clean_model,
                        tool_ids_json,
                        advanced_params_json,
                        delegate_ids_json,
                        now,
                        now,
                    ),
                )
            except sqlite3.OperationalError as e:
                msg = str(e)
                if "delegate_agent_ids_json" in msg:
                    try:
                        active_conn.execute(
                            """
                            INSERT INTO agents (agent_id, name, system_prompt, provider, model, tool_ids_json, advanced_params_json, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                agent_id,
                                clean_name,
                                clean_prompt,
                                clean_provider,
                                clean_model,
                                tool_ids_json,
                                advanced_params_json,
                                now,
                                now,
                            ),
                        )
                    except sqlite3.OperationalError as e2:
                        if "advanced_params_json" in str(e2):
                            active_conn.execute(
                                """
                                INSERT INTO agents (agent_id, name, system_prompt, provider, model, tool_ids_json, created_at, updated_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    agent_id,
                                    clean_name,
                                    clean_prompt,
                                    clean_provider,
                                    clean_model,
                                    tool_ids_json,
                                    now,
                                    now,
                                ),
                            )
                        else:
                            raise
                elif "advanced_params_json" in msg:
                    active_conn.execute(
                        """
                        INSERT INTO agents (agent_id, name, system_prompt, provider, model, tool_ids_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            agent_id,
                            clean_name,
                            clean_prompt,
                            clean_provider,
                            clean_model,
                            tool_ids_json,
                            now,
                            now,
                        ),
                    )
                else:
                    raise

        default_vault_ids_json = _default_vault_ids_to_json(
            default_vault_ids if default_vault_ids is not None else ["main"]
        )

        def _do_vault_ids_update():
            # default_vault_ids lives in its own column (added by migration
            # v78); tolerate pre-migration databases without that column.
            try:
                active_conn.execute(
                    "UPDATE agents SET default_vault_ids_json = ? WHERE agent_id = ?;",
                    (default_vault_ids_json, agent_id),
                )
            except sqlite3.OperationalError as e:
                if "no such column" not in str(e):
                    raise

        try:
            if is_generated:
                with active_conn:
                    _do_insert()
                    _do_vault_ids_update()
            else:
                _do_insert()
                _do_vault_ids_update()
        except sqlite3.IntegrityError as e:
            if "UNIQUE constraint failed" in str(e):
                raise ValueError(f"Agent with name '{clean_name}' already exists.") from e
            raise

        return store_facade().get_agent(agent_id, conn=active_conn)  # type: ignore[return-value]


def list_agents(conn: Optional[sqlite3.Connection] = None) -> list[dict[str, Any]]:
    with auto_connection(conn) as (active_conn, _):
        try:
            cursor = active_conn.execute(
                "SELECT * FROM agents ORDER BY (pinned_at IS NOT NULL) DESC, pinned_at DESC, updated_at DESC;"
            )
        except sqlite3.OperationalError as e:
            if "no such column: pinned_at" in str(e):
                cursor = active_conn.execute("SELECT * FROM agents ORDER BY created_at DESC;")
            else:
                raise
        return [_row_to_agent(row) for row in cursor.fetchall()]


def list_agents_by_recent_usage(
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    """List agents for the /agents sidebar, most recently used first.

    "Used" means a user message was saved in a persistent Web-chat session
    (``source = 'chat'`` and not ephemeral).  CLI conversations share the same
    source and therefore count.  Task / Workflow / Notebook sessions, temporary
    conversations, and empty sessions do not count, and updating an agent's
    settings does not move it.

    Pinned agents come first; within each group, used agents are ordered by
    their latest user message (newest first) and unused agents by creation time
    (newest first).  ``agent_id`` provides a stable final tie-breaker.
    """
    with auto_connection(conn) as (active_conn, _):
        try:
            cursor = active_conn.execute(
                """
                SELECT agents.*
                FROM agents
                LEFT JOIN (
                    SELECT agent_sessions.agent_id AS agent_id,
                           MAX(agent_messages.created_at) AS last_user_message_at
                    FROM agent_sessions
                    INNER JOIN agent_messages
                        ON agent_messages.session_id = agent_sessions.session_id
                    WHERE agent_sessions.source = 'chat'
                      AND COALESCE(agent_sessions.is_ephemeral, 0) = 0
                      AND agent_messages.role = 'user'
                    GROUP BY agent_sessions.agent_id
                ) AS usage ON usage.agent_id = agents.agent_id
                ORDER BY (agents.pinned_at IS NOT NULL) DESC,
                         (usage.last_user_message_at IS NULL) ASC,
                         usage.last_user_message_at DESC,
                         agents.created_at DESC,
                         agents.agent_id ASC;
                """
            )
        except sqlite3.OperationalError as e:
            if "no such column" not in str(e):
                raise
            # Pre-migration database without source/is_ephemeral/pinned_at;
            # fall back to the previous ordering.
            return store_facade().list_agents(conn=active_conn)
        return [_row_to_agent(row) for row in cursor.fetchall()]


def get_agent(agent_id: str, conn: Optional[sqlite3.Connection] = None) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute("SELECT * FROM agents WHERE agent_id = ?;", (agent_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_agent(row)


def update_agent(
    agent_id: str,
    name: Optional[str] = None,
    system_prompt: Optional[str] = None,
    tool_ids: Optional[Sequence[str]] = None,
    delegate_agent_ids: Optional[Sequence[str]] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    advanced_params: Optional[dict[str, Any]] = None,
    pinned_at: Any = _PINNED_AT_UNSET,
    default_vault_ids: Optional[Sequence[str]] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        existing = store_facade().get_agent(agent_id, conn=active_conn)
        if not existing:
            raise FileNotFoundError(f"Agent '{agent_id}' not found.")

        clean_name = name.strip() if name is not None else existing["name"]
        if not clean_name:
            raise ValueError("Agent name must not be empty.")

        clean_prompt = (
            system_prompt.strip() if system_prompt is not None else existing["system_prompt"]
        )
        if not clean_prompt:
            raise ValueError("System prompt must not be empty.")

        clean_provider = (
            provider.strip()
            if provider is not None and provider.strip()
            else (None if provider == "" else existing["provider"])
        )
        clean_model = (
            model.strip()
            if model is not None and model.strip()
            else (None if model == "" else existing["model"])
        )

        valid_tool_ids = (
            _validate_tool_ids(tool_ids) if tool_ids is not None else existing["tool_ids"]
        )
        tool_ids_json = json.dumps(valid_tool_ids, ensure_ascii=False)

        if delegate_agent_ids is not None:
            valid_delegate_ids = _validate_delegate_agent_ids(
                delegate_agent_ids, self_agent_id=agent_id, conn=active_conn
            )
        else:
            valid_delegate_ids = existing.get("delegate_agent_ids", [])
        delegate_ids_json = json.dumps(valid_delegate_ids, ensure_ascii=False)

        # advanced_params: None means keep existing; otherwise normalize and store
        if advanced_params is None:
            advanced_params_norm = existing.get("advanced_params", {})
        else:
            advanced_params_norm = _normalize_advanced_params(advanced_params)
        advanced_params_json = json.dumps(advanced_params_norm, ensure_ascii=False)
        # default_vault_ids: None means keep existing; otherwise normalize.
        if default_vault_ids is None:
            clean_vault_ids = existing.get("default_vault_ids", ["main"])
        else:
            clean_vault_ids = _normalize_default_vault_ids(default_vault_ids)
        default_vault_ids_json = json.dumps(clean_vault_ids, ensure_ascii=False)
        if pinned_at is _PINNED_AT_UNSET:
            clean_pinned_at = existing.get("pinned_at")
        else:
            clean_pinned_at = pinned_at
        now = now_iso()

        def _do_update():
            try:
                active_conn.execute(
                    """
                    UPDATE agents
                    SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, advanced_params_json = ?, delegate_agent_ids_json = ?, pinned_at = ?, updated_at = ?
                    WHERE agent_id = ?
                    """,
                    (
                        clean_name,
                        clean_prompt,
                        clean_provider,
                        clean_model,
                        tool_ids_json,
                        advanced_params_json,
                        delegate_ids_json,
                        clean_pinned_at,
                        now,
                        agent_id,
                    ),
                )
            except sqlite3.OperationalError as e:
                msg = str(e)
                if "delegate_agent_ids_json" in msg:
                    try:
                        active_conn.execute(
                            """
                            UPDATE agents
                            SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, advanced_params_json = ?, pinned_at = ?, updated_at = ?
                            WHERE agent_id = ?
                            """,
                            (
                                clean_name,
                                clean_prompt,
                                clean_provider,
                                clean_model,
                                tool_ids_json,
                                advanced_params_json,
                                clean_pinned_at,
                                now,
                                agent_id,
                            ),
                        )
                    except sqlite3.OperationalError as e2:
                        if "no such column: pinned_at" in str(e2):
                            active_conn.execute(
                                """
                                UPDATE agents
                                SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, advanced_params_json = ?, updated_at = ?
                                WHERE agent_id = ?
                                """,
                                (
                                    clean_name,
                                    clean_prompt,
                                    clean_provider,
                                    clean_model,
                                    tool_ids_json,
                                    advanced_params_json,
                                    now,
                                    agent_id,
                                ),
                            )
                        else:
                            raise
                elif "no such column: pinned_at" in msg:
                    try:
                        active_conn.execute(
                            """
                            UPDATE agents
                            SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, advanced_params_json = ?, updated_at = ?
                            WHERE agent_id = ?
                            """,
                            (
                                clean_name,
                                clean_prompt,
                                clean_provider,
                                clean_model,
                                tool_ids_json,
                                advanced_params_json,
                                now,
                                agent_id,
                            ),
                        )
                    except sqlite3.OperationalError as e2:
                        if "no such column: advanced_params_json" in str(e2):
                            active_conn.execute(
                                """
                                UPDATE agents
                                SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, updated_at = ?
                                WHERE agent_id = ?
                                """,
                                (
                                    clean_name,
                                    clean_prompt,
                                    clean_provider,
                                    clean_model,
                                    tool_ids_json,
                                    now,
                                    agent_id,
                                ),
                            )
                        else:
                            raise
                elif "no such column: advanced_params_json" in msg:
                    active_conn.execute(
                        """
                        UPDATE agents
                        SET name = ?, system_prompt = ?, provider = ?, model = ?, tool_ids_json = ?, updated_at = ?
                        WHERE agent_id = ?
                        """,
                        (
                            clean_name,
                            clean_prompt,
                            clean_provider,
                            clean_model,
                            tool_ids_json,
                            now,
                            agent_id,
                        ),
                    )
                else:
                    raise

        def _do_vault_ids_update():
            try:
                active_conn.execute(
                    "UPDATE agents SET default_vault_ids_json = ? WHERE agent_id = ?;",
                    (default_vault_ids_json, agent_id),
                )
            except sqlite3.OperationalError as e:
                if "no such column" not in str(e):
                    raise

        try:
            if is_generated:
                with active_conn:
                    _do_update()
                    _do_vault_ids_update()
            else:
                _do_update()
                _do_vault_ids_update()
        except sqlite3.IntegrityError as e:
            if "UNIQUE constraint failed" in str(e):
                raise ValueError(f"Agent with name '{clean_name}' already exists.") from e
            raise

        return store_facade().get_agent(agent_id, conn=active_conn)  # type: ignore[return-value]


def delete_agent(agent_id: str, conn: Optional[sqlite3.Connection] = None) -> bool:
    with auto_connection(conn) as (active_conn, is_generated):
        def _execute_delete():
            cursor = active_conn.execute("DELETE FROM agents WHERE agent_id = ?;", (agent_id,))
            if cursor.rowcount == 0:
                return False

            # Remove agent_id from delegate_agent_ids_json of remaining agents
            try:
                rows = active_conn.execute(
                    "SELECT agent_id, delegate_agent_ids_json FROM agents;"
                ).fetchall()
                now = now_iso()
                for row in rows:
                    raw = row["delegate_agent_ids_json"]
                    if not raw:
                        continue
                    try:
                        d_ids = json.loads(raw)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(d_ids, list) and agent_id in d_ids:
                        new_ids = [x for x in d_ids if x != agent_id]
                        new_json = json.dumps(new_ids, ensure_ascii=False)
                        active_conn.execute(
                            "UPDATE agents SET delegate_agent_ids_json = ?, updated_at = ? WHERE agent_id = ?;",
                            (new_json, now, row["agent_id"]),
                        )
            except sqlite3.OperationalError as e:
                if "no such column: delegate_agent_ids_json" not in str(e):
                    raise
            return True

        if is_generated:
            with active_conn:
                return _execute_delete()
        else:
            return _execute_delete()
