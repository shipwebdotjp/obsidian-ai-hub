"""Agent message queries and title helpers."""

from __future__ import annotations

import sqlite3
from typing import Any, Optional

from .common import _row_to_message, auto_connection

def _attachments_title_source(attachments_list: list[dict[str, Any]]) -> str:
    has_document = any(
        str(item.get("kind") or "") == "document"
        or not str(item.get("mime_type") or "").strip().lower().startswith("image/")
        for item in attachments_list
    )
    return "ファイルを送りました" if has_document else "画像を送りました"


def list_messages(session_id: str, conn: Optional[sqlite3.Connection] = None) -> list[dict[str, Any]]:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            "SELECT * FROM agent_messages WHERE session_id = ? ORDER BY sequence ASC;",
            (session_id,),
        )
        return [_row_to_message(row) for row in cursor.fetchall()]


def get_message(message_id: str, conn: Optional[sqlite3.Connection] = None) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            "SELECT * FROM agent_messages WHERE message_id = ?;", (message_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_message(row)
