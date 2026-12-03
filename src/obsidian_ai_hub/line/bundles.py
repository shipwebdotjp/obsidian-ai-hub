"""Build person/room/period conversation bundles.

A bundle is the unit the LLM reads. It is identified deterministically by
``(person, room, period)`` and carries a content hash, so a re-export that does
not change the conversation is not reprocessed, while a changed range becomes
``stale`` and is picked up again.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import sqlite3
from typing import Any, Iterable, Optional

from obsidian_ai_hub.database import get_db_connection

logger = logging.getLogger(__name__)


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _connection(conn: Optional[sqlite3.Connection]) -> tuple[sqlite3.Connection, bool]:
    if conn is not None:
        return conn, False
    return get_db_connection(), True


def _parse_date(value: Optional[str]) -> Optional[dt.date]:
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


def _month_start(value: dt.date) -> dt.date:
    return value.replace(day=1)


def _add_months(value: dt.date, months: int) -> dt.date:
    total = value.year * 12 + (value.month - 1) + months
    year, month = divmod(total, 12)
    return dt.date(year, month + 1, 1)


def _month_end(value: dt.date) -> dt.date:
    return _add_months(_month_start(value), 1) - dt.timedelta(days=1)


def _windows(
    first: dt.date, last: dt.date, period_months: int
) -> list[tuple[dt.date, dt.date]]:
    if period_months < 1:
        raise ValueError("period_months must be >= 1")
    windows: list[tuple[dt.date, dt.date]] = []
    cursor = _month_start(first)
    while cursor <= last:
        window_end = _month_end(_add_months(cursor, period_months - 1))
        windows.append((cursor, window_end))
        cursor = _add_months(cursor, period_months)
    return windows


def make_bundle_id(
    person_id: str, room_key: str, period_start: str, period_end: str
) -> str:
    raw = f"{person_id}\x1f{room_key}\x1f{period_start}\x1f{period_end}"
    return f"lb_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


def make_content_hash(message_keys: Iterable[str]) -> str:
    payload = "\n".join(message_keys)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def build_bundles(
    *,
    person_id: str,
    period_months: int = 6,
    room_keys: Optional[Iterable[str]] = None,
    rebuild: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Create or refresh bundles for one person.

    Only confirmed identity rooms are used. Messages must come from a text
    export (``source_kind='export'``) so sender and timestamp are reliable.
    """
    from obsidian_ai_hub.line.identity import confirmed_identities

    conn, close_conn = _connection(conn)
    try:
        identities = confirmed_identities(person_id, conn=conn)
        if not identities:
            return {
                "person_id": person_id,
                "rooms": 0,
                "created": 0,
                "updated": 0,
                "unchanged": 0,
                "bundles": [],
            }

        allowed_rooms = {i["room_key"] for i in identities}
        if room_keys:
            allowed_rooms &= set(room_keys)

        created = updated = unchanged = 0
        bundles: list[dict[str, Any]] = []

        for room_key in sorted(allowed_rooms):
            rows = conn.execute(
                """
                SELECT message_key, sent_at
                FROM line_messages
                WHERE room_key = ?
                  AND deleted_at IS NULL
                  AND source_kind = 'export'
                  AND sent_at IS NOT NULL
                ORDER BY sent_at, order_key
                """,
                (room_key,),
            ).fetchall()
            if not rows:
                continue

            dates = [d for d in (_parse_date(r["sent_at"]) for r in rows) if d]
            if not dates:
                continue

            room = conn.execute(
                "SELECT coverage_start, coverage_end FROM line_rooms WHERE room_key = ?",
                (room_key,),
            ).fetchone()

            for start, end in _windows(min(dates), max(dates), period_months):
                start_str, end_str = start.isoformat(), end.isoformat()
                keys = [
                    r["message_key"]
                    for r in rows
                    if start_str <= (r["sent_at"] or "")[:10] <= end_str
                ]
                if not keys:
                    continue

                content_hash = make_content_hash(keys)
                bundle_id = make_bundle_id(
                    person_id, room_key, start_str, end_str
                )
                covered_start = room["coverage_start"] if room else None
                covered_end = room["coverage_end"] if room else None
                if covered_start:
                    covered_start = max(covered_start, start_str)
                if covered_end:
                    covered_end = min(covered_end, end_str)

                existing = conn.execute(
                    "SELECT content_hash, status, candidates_hash, memories_hash "
                    "FROM line_bundles WHERE bundle_id = ?",
                    (bundle_id,),
                ).fetchone()
                timestamp = now_iso()
                with conn:
                    if existing is None:
                        conn.execute(
                            """
                            INSERT INTO line_bundles (
                                bundle_id, person_id, room_key, period_start,
                                period_end, content_hash, message_count,
                                covered_start, covered_end, status,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                            """,
                            (
                                bundle_id,
                                person_id,
                                room_key,
                                start_str,
                                end_str,
                                content_hash,
                                len(keys),
                                covered_start,
                                covered_end,
                                timestamp,
                                timestamp,
                            ),
                        )
                        created += 1
                    else:
                        status = existing["status"]
                        if rebuild:
                            status = "pending"
                            updated += 1
                            conn.execute(
                                "UPDATE line_bundles SET candidates_hash = NULL, "
                                "memories_hash = NULL WHERE bundle_id = ?",
                                (bundle_id,),
                            )
                        elif existing["content_hash"] != content_hash:
                            status = (
                                "stale"
                                if (existing["candidates_hash"] or existing["memories_hash"])
                                else "pending"
                            )
                            updated += 1
                        elif status == "incomplete":
                            status = "pending"
                            updated += 1
                        else:
                            unchanged += 1
                        conn.execute(
                            """
                            UPDATE line_bundles
                            SET content_hash = ?, message_count = ?,
                                covered_start = ?, covered_end = ?,
                                status = ?, updated_at = ?
                            WHERE bundle_id = ?
                            """,
                            (
                                content_hash,
                                len(keys),
                                covered_start,
                                covered_end,
                                status,
                                timestamp,
                                bundle_id,
                            ),
                        )

                    conn.execute(
                        "DELETE FROM line_bundle_messages WHERE bundle_id = ?",
                        (bundle_id,),
                    )
                    for position, key in enumerate(keys):
                        conn.execute(
                            """
                            INSERT INTO line_bundle_messages
                                (bundle_id, message_key, position)
                            VALUES (?, ?, ?)
                            """,
                            (bundle_id, key, position),
                        )

                bundles.append(
                    {
                        "bundle_id": bundle_id,
                        "person_id": person_id,
                        "room_key": room_key,
                        "period_start": start_str,
                        "period_end": end_str,
                        "message_count": len(keys),
                        "content_hash": content_hash,
                    }
                )

        return {
            "person_id": person_id,
            "rooms": len(allowed_rooms),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "bundles": bundles,
        }
    finally:
        if close_conn:
            conn.close()


def get_bundle(
    bundle_id: str, conn: Optional[sqlite3.Connection] = None
) -> dict[str, Any]:
    conn, close_conn = _connection(conn)
    try:
        row = conn.execute(
            """
            SELECT b.*, r.display_name AS room_display_name,
                   p.display_name AS person_display_name
            FROM line_bundles b
            JOIN line_rooms r ON r.room_key = b.room_key
            JOIN people p ON p.person_id = b.person_id
            WHERE b.bundle_id = ?
            """,
            (bundle_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"bundle not found: {bundle_id}")
        return dict(row)
    finally:
        if close_conn:
            conn.close()


def pending_bundles(
    *,
    person_id: Optional[str] = None,
    stage: str = "candidates",
    limit: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    """Bundles whose selected stage has not consumed the current content hash."""
    if stage not in ("candidates", "memories"):
        raise ValueError(f"unknown stage: {stage}")
    conn, close_conn = _connection(conn)
    try:
        hash_column = "candidates_hash" if stage == "candidates" else "memories_hash"
        sql = f"""
            SELECT b.*, r.display_name AS room_display_name,
                   p.display_name AS person_display_name
            FROM line_bundles b
            JOIN line_rooms r ON r.room_key = b.room_key
            JOIN people p ON p.person_id = b.person_id
            WHERE b.status IN ('pending', 'stale')
              AND COALESCE(b.{hash_column}, '') != b.content_hash
        """
        params: list[Any] = []
        if person_id:
            sql += " AND b.person_id = ?"
            params.append(person_id)
        sql += " ORDER BY b.period_start, b.room_key"
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        if close_conn:
            conn.close()


def _mark_stage_processed(
    bundle_id: str,
    stage: str,
    *,
    run_id: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    if stage not in ("candidates", "memories"):
        raise ValueError(f"unknown stage: {stage}")
    hash_column = "candidates_hash" if stage == "candidates" else "memories_hash"
    other_column = "memories_hash" if stage == "candidates" else "candidates_hash"
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        with conn:
            conn.execute(
                f"""
                UPDATE line_bundles
                SET {hash_column} = content_hash,
                    status = CASE
                        WHEN COALESCE({other_column}, '') = content_hash THEN 'processed'
                        ELSE 'pending'
                    END,
                    processed_at = ?,
                    last_run_id = COALESCE(?, last_run_id),
                    updated_at = ?
                WHERE bundle_id = ?
                """,
                (now_iso(), run_id, now_iso(), bundle_id),
            )
    finally:
        if close_conn:
            conn.close()


def mark_candidates_processed(
    bundle_id: str,
    *,
    run_id: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    _mark_stage_processed(bundle_id, "candidates", run_id=run_id, conn=conn)


def mark_memories_processed(
    bundle_id: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    _mark_stage_processed(bundle_id, "memories", conn=conn)


def mark_incomplete(
    bundle_id: str, *, conn: Optional[sqlite3.Connection] = None
) -> None:
    conn, close_conn = _connection(conn)
    try:
        with conn:
            conn.execute(
                "UPDATE line_bundles SET status = 'incomplete', updated_at = ? WHERE bundle_id = ?",
                (now_iso(), bundle_id),
            )
    finally:
        if close_conn:
            conn.close()
