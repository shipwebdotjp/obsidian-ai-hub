"""Local selection marks and notes for NEWS articles.

Articles are read from the external read-only news database and are retained
there indefinitely, so this store keeps only the user's decision: a
``candidate`` / ``selected`` mark and a free-form note, keyed by the external
article id. No article content is copied.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from obsidian_ai_hub.database import get_db_connection

MARK_STATUSES = ("candidate", "selected")

_MARK_COLUMNS = "article_id, status, note, marked_at, updated_at"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _mark_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    return {
        "status": row["status"],
        "note": row["note"],
        "marked_at": row["marked_at"],
        "updated_at": row["updated_at"],
    }


class NewsMarkStore:
    """Read and write NEWS marks in the application SQLite database."""

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self._external_conn = conn

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Yield an external connection, or open and close our own."""
        if self._external_conn is not None:
            yield self._external_conn
            return
        conn = get_db_connection()
        try:
            yield conn
        finally:
            conn.close()

    def get_marks(self) -> dict[str, dict[str, Any]]:
        """Return every mark keyed by article id."""
        with self._connection() as conn:
            rows = conn.execute(f"SELECT {_MARK_COLUMNS} FROM news_marks").fetchall()
        return {row["article_id"]: _mark_dict(row) for row in rows}

    def set_mark(
        self, article_id: str, *, status: str, note: str | None
    ) -> tuple[dict[str, Any], bool, str | None]:
        """Create or update one mark and report whether it was created.

        The insert is atomic so concurrent first-time writes produce exactly
        one ``created`` result.  ``marked_at`` is preserved on update.  The
        previous note is returned so callers can detect note-only changes.
        """
        if status not in MARK_STATUSES:
            raise ValueError(f"invalid mark status: {status}")
        text = note.strip() if isinstance(note, str) else ""
        stored_note = text or None
        now = _now_iso()
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT note FROM news_marks WHERE article_id = ?",
                (article_id,),
            ).fetchone()
            previous_note = existing["note"] if existing is not None else None
            cursor = conn.execute(
                """
                INSERT INTO news_marks (article_id, status, note, marked_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(article_id) DO NOTHING
                """,
                (article_id, status, stored_note, now, now),
            )
            created = cursor.rowcount > 0
            if not created:
                conn.execute(
                    """
                    UPDATE news_marks
                    SET status = ?, note = ?, updated_at = ?
                    WHERE article_id = ?
                    """,
                    (status, stored_note, now, article_id),
                )
            conn.commit()
            row = conn.execute(
                f"SELECT {_MARK_COLUMNS} FROM news_marks WHERE article_id = ?",
                (article_id,),
            ).fetchone()
        return _mark_dict(row), created, previous_note

    def delete_mark(self, article_id: str) -> bool:
        """Delete one mark. Returns whether a row existed."""
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM news_marks WHERE article_id = ?", (article_id,)
            )
            conn.commit()
            return cursor.rowcount > 0
