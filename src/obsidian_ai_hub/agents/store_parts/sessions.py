"""Agent session, search and cleanup operations."""

from __future__ import annotations

import sqlite3
import uuid
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .common import (
    AGENT_SESSION_SOURCES,
    EMPTY_CHAT_SESSION_TITLE,
    EPHEMERAL_SESSION_TTL_HOURS,
    _PINNED_AT_UNSET,
    _has_column,
    _row_to_session,
    auto_connection,
    now_iso,
    store_facade,
)

def create_session(
    agent_id: str,
    title: Optional[str] = None,
    source: str = "chat",
    ephemeral: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    if source not in AGENT_SESSION_SOURCES:
        raise ValueError(
            f"session source must be one of {sorted(AGENT_SESSION_SOURCES)}; got {source!r}"
        )

    with auto_connection(conn) as (active_conn, is_generated):
        agent = store_facade().get_agent(agent_id, conn=active_conn)
        if not agent:
            raise FileNotFoundError(f"Agent '{agent_id}' not found.")

        session_id = f"asess_{uuid.uuid4().hex[:12]}"
        clean_title = title.strip() if title and title.strip() else EMPTY_CHAT_SESSION_TITLE
        now = now_iso()
        ephemeral_flag = 1 if ephemeral else 0

        def _insert(with_ephemeral: bool) -> None:
            if with_ephemeral:
                active_conn.execute(
                    """
                    INSERT INTO agent_sessions (session_id, agent_id, title, source, is_ephemeral, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, agent_id, clean_title, source, ephemeral_flag, now, now),
                )
            else:
                # Pre-migration database without the is_ephemeral column.
                active_conn.execute(
                    """
                    INSERT INTO agent_sessions (session_id, agent_id, title, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, agent_id, clean_title, source, now, now),
                )

        if is_generated:
            with active_conn:
                try:
                    _insert(True)
                except sqlite3.OperationalError as e:
                    if "no such column: is_ephemeral" not in str(e):
                        raise
                    if ephemeral:
                        raise ValueError(
                            "ephemeral sessions require the is_ephemeral column (run migration v80)."
                        ) from e
                    _insert(False)
        else:
            try:
                _insert(True)
            except sqlite3.OperationalError as e:
                if "no such column: is_ephemeral" not in str(e):
                    raise
                if ephemeral:
                    raise ValueError(
                        "ephemeral sessions require the is_ephemeral column (run migration v80)."
                    ) from e
                _insert(False)

        return store_facade().get_session(session_id, conn=active_conn)  # type: ignore[return-value]


def list_sessions(
    agent_id: str,
    conn: Optional[sqlite3.Connection] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List persistent Web-chat sessions for an agent.

    Task / Workflow / Notebook sessions stay stored for audit, search, and
    daily summaries, but they are not part of the conversation history list:
    Task / Workflow sessions are machine-started, and Notebook sessions belong
    to their Notebook screen. Ephemeral sessions are excluded as well.

    Rows that predate the ``source`` column keep NULL (the v65 migration was
    forward-only for memory extraction). They are human Web chats and remain
    part of the history list, matching the cross-session message search.
    """
    with auto_connection(conn) as (active_conn, _):
        columns = {
            str(row["name"])
            for row in active_conn.execute(
                "PRAGMA table_info(agent_sessions);"
            ).fetchall()
        }

        if columns and "source" in columns:
            where = "agent_id = ? AND (source = 'chat' OR source IS NULL)"
        else:
            # Legacy database without the source column: every row is a chat.
            where = "agent_id = ?"

        if columns and "is_ephemeral" in columns:
            where += " AND COALESCE(is_ephemeral, 0) = 0"

        if columns and "pinned_at" in columns:
            order = (
                "ORDER BY (pinned_at IS NOT NULL) DESC, pinned_at DESC, "
                "updated_at DESC, session_id ASC"
            )
        else:
            order = "ORDER BY updated_at DESC, session_id ASC"

        query = f"SELECT * FROM agent_sessions WHERE {where} {order}"
        params: list[Any] = [agent_id]
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        elif offset > 0:
            # SQLite requires LIMIT to use OFFSET.
            query += " LIMIT -1 OFFSET ?"
            params.append(offset)
        query += ";"

        cursor = active_conn.execute(query, params)
        return [_row_to_session(row) for row in cursor.fetchall()]


def _is_on_jst_date(value: str | None, target_date: date) -> bool:
    if not value:
        return False
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("Asia/Tokyo")).date() == target_date


def list_daily_session_overviews(target_date: date) -> list[dict[str, Any]]:
    """Return metadata-only overviews for agent sessions started on a JST date."""
    with auto_connection() as (conn, _):
        session_rows = conn.execute(
            """
            SELECT agent_sessions.session_id, agent_sessions.title,
                   agent_sessions.created_at, agents.name AS agent_name
            FROM agent_sessions
            INNER JOIN agents ON agents.agent_id = agent_sessions.agent_id
            WHERE COALESCE(agent_sessions.is_ephemeral, 0) = 0
            ORDER BY agent_sessions.created_at ASC
            """
        ).fetchall()

        overviews = []
        for session in session_rows:
            if not _is_on_jst_date(session["created_at"], target_date):
                continue

            messages = conn.execute(
                """
                SELECT role, created_at FROM agent_messages
                WHERE session_id = ?
                """,
                (session["session_id"],),
            ).fetchall()
            runs = conn.execute(
                """
                SELECT status, started_at FROM agent_runs
                WHERE session_id = ?
                """,
                (session["session_id"],),
            ).fetchall()

            message_counts = Counter(
                row["role"]
                for row in messages
                if _is_on_jst_date(row["created_at"], target_date)
            )
            status_counts = Counter(
                row["status"]
                for row in runs
                if _is_on_jst_date(row["started_at"], target_date)
            )
            overviews.append(
                {
                    "agent_name": session["agent_name"],
                    "session_title": session["title"],
                    "started_at": session["created_at"],
                    "message_count": sum(message_counts.values()),
                    "user_message_count": message_counts["user"],
                    "assistant_message_count": message_counts["assistant"],
                    "run_status_counts": dict(sorted(status_counts.items())),
                }
            )
        return overviews


def _parse_session_ts(value: object) -> datetime | None:
    """Parse a stored session timestamp (naive values are UTC for agents)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def list_sessions_in_window(
    start_at: datetime,
    end_at: datetime,
    *,
    conn: Optional[sqlite3.Connection] = None,
    limit: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Return sessions whose [created_at, updated_at] overlaps the window.

    Metadata only: session messages are never read here. Timestamps are
    returned as the raw stored strings; naive values follow this store's
    existing convention (UTC), so callers normalize with that default.
    """
    if start_at.tzinfo is None:
        start_at = start_at.replace(tzinfo=timezone.utc)
    if end_at.tzinfo is None:
        end_at = end_at.replace(tzinfo=timezone.utc)
    if end_at < start_at:
        raise ValueError("end_at must not be before start_at")
    if limit is not None and limit <= 0:
        return []

    # Coarse SQL bound in this table's native UTC string format (widened by
    # two days to tolerate legacy offset/naive rows) prunes session history;
    # the exact overlap check below still decides membership in Python.
    start_bound = (
        start_at.astimezone(timezone.utc) - timedelta(days=2)
    ).isoformat(timespec="seconds")
    end_bound = (
        end_at.astimezone(timezone.utc) + timedelta(days=2)
    ).isoformat(timespec="seconds")

    with auto_connection(conn) as (active_conn, _):
        rows = active_conn.execute(
            """
            SELECT agent_sessions.session_id, agent_sessions.agent_id,
                   agent_sessions.title AS session_title,
                   agent_sessions.created_at, agent_sessions.updated_at,
                   agents.name AS agent_name
            FROM agent_sessions
            INNER JOIN agents ON agents.agent_id = agent_sessions.agent_id
            WHERE COALESCE(agent_sessions.is_ephemeral, 0) = 0
              AND agent_sessions.created_at <= ?
              AND COALESCE(agent_sessions.updated_at, agent_sessions.created_at) >= ?
            ORDER BY agent_sessions.created_at ASC
            """,
            (end_bound, start_bound),
        ).fetchall()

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
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"],
                "session_title": row["session_title"],
                "started_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
        if limit is not None and len(sessions) >= limit:
            break
    return sessions


_SESSION_SEARCH_LIMIT = 100


_SESSION_SEARCH_SNIPPET_RADIUS = 72


def _escape_like_query(query: str) -> str:
    """Escape user input so LIKE remains a literal substring search."""
    return query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _make_search_snippet(content: str, query: str) -> str:
    """Return a compact, whitespace-normalized excerpt around a matching term."""
    normalized = " ".join(content.split())
    if not normalized:
        return ""

    match_at = normalized.casefold().find(query.casefold())
    if match_at < 0:
        return normalized[: _SESSION_SEARCH_SNIPPET_RADIUS * 2].rstrip() + (
            "…" if len(normalized) > _SESSION_SEARCH_SNIPPET_RADIUS * 2 else ""
        )

    start = max(0, match_at - _SESSION_SEARCH_SNIPPET_RADIUS)
    end = min(len(normalized), match_at + len(query) + _SESSION_SEARCH_SNIPPET_RADIUS)
    prefix = "…" if start else ""
    suffix = "…" if end < len(normalized) else ""
    return f"{prefix}{normalized[start:end]}{suffix}"


def search_messages(
    query: str,
    conn: Optional[sqlite3.Connection] = None,
    limit: int = _SESSION_SEARCH_LIMIT,
) -> list[dict[str, Any]]:
    """Search persisted conversation messages across every agent.

    The current personal-use scale does not warrant an FTS table.  Keep the
    query literal (rather than treating '%' and '_' as wildcards) so the UI
    behaves like a normal substring search.
    """
    clean_query = (query or "").strip()
    if not clean_query:
        raise ValueError("Search query must not be empty.")

    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            """
            SELECT
                agents.agent_id,
                agents.name AS agent_name,
                agent_sessions.session_id,
                agent_sessions.title AS session_title,
                agent_sessions.updated_at AS session_updated_at,
                agent_messages.message_id,
                agent_messages.role,
                agent_messages.content,
                agent_messages.created_at
            FROM agent_messages
            INNER JOIN agent_sessions
                ON agent_sessions.session_id = agent_messages.session_id
            INNER JOIN agents ON agents.agent_id = agent_sessions.agent_id
            WHERE agent_messages.content LIKE ? ESCAPE '\\'
              AND COALESCE(agent_sessions.is_ephemeral, 0) = 0
            ORDER BY agent_sessions.updated_at DESC, agent_messages.sequence DESC
            LIMIT ?;
            """,
            (f"%{_escape_like_query(clean_query)}%", limit),
        )
        return [
            {
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"],
                "session_id": row["session_id"],
                "session_title": row["session_title"],
                "session_updated_at": row["session_updated_at"],
                "message_id": row["message_id"],
                "role": row["role"],
                "snippet": _make_search_snippet(row["content"], clean_query),
                "created_at": row["created_at"],
            }
            for row in cursor.fetchall()
        ]


def get_session(session_id: str, conn: Optional[sqlite3.Connection] = None) -> dict[str, Any] | None:
    with auto_connection(conn) as (active_conn, _):
        cursor = active_conn.execute(
            "SELECT * FROM agent_sessions WHERE session_id = ?;", (session_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_session(row)


def update_session_title(
    session_id: str,
    title: str,
    is_user_edit: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Update session title.

    If is_user_edit is False (auto-generation), skip update if title_is_edited is True.
    If is_user_edit is True, update title and set title_is_edited = 1.
    """
    clean_title = title.strip() if title else ""
    if not clean_title:
        raise ValueError("Session title must not be empty.")

    with auto_connection(conn) as (active_conn, is_generated):
        existing = store_facade().get_session(session_id, conn=active_conn)
        if not existing:
            raise FileNotFoundError(f"Session '{session_id}' not found.")

        # Only user-edited titles are protected here; auto-generation (is_user_edit=False)
        # relies on the caller (runtime) to fire only on the first turn.
        if not is_user_edit and existing.get("title_is_edited"):
            # Title was explicitly edited by user; do not overwrite
            return existing

        new_is_edited = 1 if is_user_edit else 0
        now = now_iso()

        def _do_update():
            try:
                active_conn.execute(
                    "UPDATE agent_sessions SET title = ?, title_is_edited = ?, updated_at = ? WHERE session_id = ?;",
                    (clean_title, new_is_edited, now, session_id),
                )
            except sqlite3.OperationalError as e:
                if "no such column: title_is_edited" in str(e):
                    active_conn.execute(
                        "UPDATE agent_sessions SET title = ?, updated_at = ? WHERE session_id = ?;",
                        (clean_title, now, session_id),
                    )
                else:
                    raise

        if is_generated:
            with active_conn:
                _do_update()
        else:
            _do_update()

        return store_facade().get_session(session_id, conn=active_conn)  # type: ignore[return-value]


def update_session(
    session_id: str,
    title: Optional[str] = None,
    pinned_at: Any = _PINNED_AT_UNSET,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    with auto_connection(conn) as (active_conn, is_generated):
        existing = store_facade().get_session(session_id, conn=active_conn)
        if not existing:
            raise FileNotFoundError(f"Session '{session_id}' not found.")

        is_title_edited = title is not None
        clean_title = title.strip() if title is not None else existing["title"]
        if not clean_title:
            raise ValueError("Session title must not be empty.")

        title_is_edited_val = 1 if (is_title_edited or existing.get("title_is_edited")) else 0

        if pinned_at is _PINNED_AT_UNSET:
            clean_pinned_at = existing.get("pinned_at")
        else:
            clean_pinned_at = pinned_at

        now = now_iso()

        def _do_update():
            sql_parts = ["title = ?", "title_is_edited = ?", "pinned_at = ?", "updated_at = ?"]
            params: list[Any] = [clean_title, title_is_edited_val, clean_pinned_at, now, session_id]
            optional_cols = {"title_is_edited": title_is_edited_val, "pinned_at": clean_pinned_at}

            while True:
                try:
                    active_conn.execute(
                        f"UPDATE agent_sessions SET {', '.join(sql_parts)} WHERE session_id = ?;",
                        tuple(params),
                    )
                    break
                except sqlite3.OperationalError as e:
                    msg = str(e)
                    dropped = False
                    for col in list(optional_cols.keys()):
                        if f"no such column: {col}" in msg:
                            val_to_remove = optional_cols[col]
                            sql_parts = [p for p in sql_parts if not p.startswith(f"{col} = ?")]
                            # Remove the matching parameter value from params
                            new_params = []
                            removed = False
                            for p in params:
                                if not removed and p is val_to_remove:
                                    removed = True
                                else:
                                    new_params.append(p)
                            params = new_params
                            del optional_cols[col]
                            dropped = True
                    if not dropped:
                        raise

        if is_generated:
            with active_conn:
                _do_update()
        else:
            _do_update()

        return store_facade().get_session(session_id, conn=active_conn)  # type: ignore[return-value]


def delete_session(session_id: str, conn: Optional[sqlite3.Connection] = None) -> bool:
    with auto_connection(conn) as (active_conn, is_generated):
        active = store_facade().get_active_run_for_session(session_id, conn=active_conn)
        if active is not None:
            raise ValueError(
                f"Session '{session_id}' has an active run "
                f"('{active['run_id']}' status={active['status']}); cancel it first."
            )

        def _do_delete() -> tuple[bool, list[str]]:
            # Generated media has no FK to the session; delete its rows in the
            # same transaction and unlink the files only after commit.
            removed = media_store.delete_generated_media_for_parent(
                "session", session_id, conn=active_conn
            )
            cursor = active_conn.execute(
                "DELETE FROM agent_sessions WHERE session_id = ?;", (session_id,)
            )
            return cursor.rowcount > 0, removed

        from obsidian_ai_hub.media import store as media_store

        if is_generated:
            with active_conn:
                deleted, removed = _do_delete()
            media_store.unlink_media_paths(removed)
            return deleted
        # Caller owns the transaction; media files are left for the caller (or
        # the deferred orphan sweeper) because a rollback must not lose them.
        deleted, _removed = _do_delete()
        return deleted


def purge_empty_chat_sessions(
    before_jst_date: date | None = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Delete stale, untouched Web-chat sessions and return the removed count.

    A session qualifies only when it was created before the supplied JST date,
    still has the initial title, and has neither messages nor runs.  The final
    DELETE repeats every predicate so a user turn that has already committed
    when the DELETE re-checks wins by making the session ineligible; a turn
    landing in the opposite window fails in start_user_run (FK error) and must
    be retried.

    When a caller supplies ``conn``, it owns the surrounding transaction and
    therefore also owns post-commit media-file cleanup. The normal maintenance
    path opens its own connection and unlinks affected media only after commit.
    With a caller-owned connection, media rows are deleted in the same
    transaction but the files are left to the caller (or the deferred orphan
    sweeper) because a rollback must not lose them -- the same contract as
    :func:`delete_session`.
    """
    target_date = before_jst_date or datetime.now(ZoneInfo("Asia/Tokyo")).date()
    cutoff_utc = datetime.combine(
        target_date, time.min, tzinfo=ZoneInfo("Asia/Tokyo")
    ).astimezone(timezone.utc).isoformat()

    with auto_connection(conn) as (active_conn, is_generated):
        candidate_rows = active_conn.execute(
            """
            SELECT session_id
            FROM agent_sessions
            WHERE source = 'chat' AND title = ? AND created_at < ?
            """,
            (EMPTY_CHAT_SESSION_TITLE, cutoff_utc),
        ).fetchall()
        if not candidate_rows:
            return 0

        from obsidian_ai_hub.media import store as media_store

        removed_paths: list[str] = []

        def _purge() -> int:
            removed_count = 0
            for row in candidate_rows:
                session_id = row["session_id"]
                cursor = active_conn.execute(
                    """
                    DELETE FROM agent_sessions
                    WHERE session_id = ?
                      AND source = 'chat'
                      AND title = ?
                      AND created_at < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM agent_messages
                          WHERE agent_messages.session_id = agent_sessions.session_id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM agent_runs
                          WHERE agent_runs.session_id = agent_sessions.session_id
                      )
                    """,
                    (session_id, EMPTY_CHAT_SESSION_TITLE, cutoff_utc),
                )
                if cursor.rowcount <= 0:
                    continue
                removed_count += 1
                removed_paths.extend(
                    media_store.delete_generated_media_for_parent(
                        "session", session_id, conn=active_conn
                    )
                )
            return removed_count

        if is_generated:
            with active_conn:
                removed_count = _purge()
            media_store.unlink_media_paths(removed_paths)
            return removed_count

        return _purge()


def purge_ephemeral_sessions(
    ttl_hours: int = EPHEMERAL_SESSION_TTL_HOURS,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Delete idle ephemeral (temporary) sessions and return the removed count.

    Any ephemeral session whose ``updated_at`` is older than ``ttl_hours`` is
    removed regardless of messages or runs; FK cascades delete the messages,
    runs, and run events. The final DELETE repeats every predicate so a user
    turn that races this maintenance task wins by making the session ineligible
    (its ``updated_at`` moves past the cutoff).

    When a caller supplies ``conn``, it owns the surrounding transaction and
    therefore also owns post-commit media-file cleanup, mirroring
    :func:`delete_session`. The normal maintenance path opens its own
    connection and unlinks affected media only after commit.
    """
    cutoff_utc = (datetime.now(timezone.utc) - timedelta(hours=ttl_hours)).isoformat()

    with auto_connection(conn) as (active_conn, is_generated):
        if not _has_column(active_conn, "agent_sessions", "is_ephemeral"):
            return 0
        candidate_rows = active_conn.execute(
            """
            SELECT session_id
            FROM agent_sessions
            WHERE is_ephemeral = 1 AND updated_at < ?
            """,
            (cutoff_utc,),
        ).fetchall()
        if not candidate_rows:
            return 0

        from obsidian_ai_hub.media import store as media_store

        removed_paths: list[str] = []

        def _purge() -> int:
            removed_count = 0
            for row in candidate_rows:
                session_id = row["session_id"]
                cursor = active_conn.execute(
                    """
                    DELETE FROM agent_sessions
                    WHERE session_id = ?
                      AND is_ephemeral = 1
                      AND updated_at < ?
                    """,
                    (session_id, cutoff_utc),
                )
                if cursor.rowcount <= 0:
                    continue
                removed_count += 1
                removed_paths.extend(
                    media_store.delete_generated_media_for_parent(
                        "session", session_id, conn=active_conn
                    )
                )
            return removed_count

        if is_generated:
            with active_conn:
                removed_count = _purge()
            media_store.unlink_media_paths(removed_paths)
            return removed_count

        return _purge()
