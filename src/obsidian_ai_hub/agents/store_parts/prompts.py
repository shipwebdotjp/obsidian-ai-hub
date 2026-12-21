"""Agent prompt template store operations."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any, Optional

from .common import auto_connection, now_iso, store_facade

def _row_to_template(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "template_id": row["template_id"],
        "agent_id": row["agent_id"],
        "name": row["name"],
        "content": row["content"],
        "display_order": row["display_order"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_prompt_templates(
    agent_id: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    with auto_connection(conn) as (active_conn, _):
        # Verify agent exists; if not, return empty (route will handle 404 separately)
        cursor = active_conn.execute(
            "SELECT * FROM agent_prompt_templates WHERE agent_id = ? ORDER BY display_order ASC, created_at ASC;",
            (agent_id,),
        )
        return [_row_to_template(row) for row in cursor.fetchall()]


def get_prompt_template(
    template_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            "SELECT * FROM agent_prompt_templates WHERE template_id = ?;",
            (template_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_template(row)


def create_prompt_template(
    agent_id: str,
    name: str,
    content: str,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    clean_content = (content or "").strip()
    if not clean_name:
        raise ValueError("Template name must not be empty.")
    if not clean_content:
        raise ValueError("Template content must not be empty.")

    with auto_connection(conn) as (active_conn, is_generated):
        agent = store_facade().get_agent(agent_id, conn=active_conn)
        if not agent:
            raise FileNotFoundError(f"Agent '{agent_id}' not found.")

        cursor = active_conn.execute(
            "SELECT COALESCE(MAX(display_order), -1) + 1 FROM agent_prompt_templates WHERE agent_id = ?;",
            (agent_id,),
        )
        next_order = cursor.fetchone()[0]
        template_id = f"atmpl_{uuid.uuid4().hex[:12]}"
        now = now_iso()

        def _insert():
            active_conn.execute(
                """
                INSERT INTO agent_prompt_templates (template_id, agent_id, name, content, display_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (template_id, agent_id, clean_name, clean_content, next_order, now, now),
            )

        if is_generated:
            with active_conn:
                _insert()
        else:
            _insert()

        return store_facade().get_prompt_template(template_id, conn=active_conn)  # type: ignore[return-value]


def update_prompt_template(
    template_id: str,
    name: Optional[str] = None,
    content: Optional[str] = None,
    display_order: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        existing = store_facade().get_prompt_template(template_id, conn=active_conn)
        if not existing:
            raise FileNotFoundError(f"Template '{template_id}' not found.")

        clean_name = name.strip() if name is not None else existing["name"]
        if not clean_name:
            raise ValueError("Template name must not be empty.")

        clean_content = content.strip() if content is not None else existing["content"]
        if not clean_content:
            raise ValueError("Template content must not be empty.")

        clean_order = display_order if display_order is not None else existing["display_order"]
        now = now_iso()

        def _update():
            active_conn.execute(
                """
                UPDATE agent_prompt_templates
                SET name = ?, content = ?, display_order = ?, updated_at = ?
                WHERE template_id = ?
                """,
                (clean_name, clean_content, clean_order, now, template_id),
            )

        if is_generated:
            with active_conn:
                _update()
        else:
            _update()

        return store_facade().get_prompt_template(template_id, conn=active_conn)  # type: ignore[return-value]


def delete_prompt_template(
    template_id: str, conn: Optional[sqlite3.Connection] = None
) -> bool:
    with auto_connection(conn) as (active_conn, is_generated):
        if is_generated:
            with active_conn:
                cursor = active_conn.execute(
                    "DELETE FROM agent_prompt_templates WHERE template_id = ?;",
                    (template_id,),
                )
                return cursor.rowcount > 0
        else:
            cursor = active_conn.execute(
                "DELETE FROM agent_prompt_templates WHERE template_id = ?;",
                (template_id,),
            )
            return cursor.rowcount > 0
