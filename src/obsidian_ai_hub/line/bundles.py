"""Build room/period conversation bundles.

A bundle is the unit the LLM reads. It is identified deterministically by
``(room, period)`` and carries a content hash plus a hash of the confirmed
people in the room. Candidate and memory extraction already target every
confirmed person in the room, so one bundle is shared by all of them.

A re-export that does not change the conversation is not reprocessed. A changed
range, or a changed set of confirmed people, makes the bundle stale so that it
is extracted once for the whole room.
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
    first: dt.date,
    last: dt.date,
    period_months: int,
    *,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
) -> list[tuple[dt.date, dt.date]]:
    """Return period windows, optionally bounded and stopping before an open period.

    ``since`` starts the first window at that month, so callers can begin a new
    period grid without reprocessing earlier history. ``until`` is inclusive and
    drops later windows. ``closed_before`` is exclusive: a window is kept only
    when its last day is strictly before that date.
    """
    if period_months < 1:
        raise ValueError("period_months must be >= 1")
    windows: list[tuple[dt.date, dt.date]] = []
    start_from = _month_start(since) if since is not None else _month_start(first)
    cursor = start_from
    while cursor <= last:
        window_end = _month_end(_add_months(cursor, period_months - 1))
        if until is not None and window_end > until:
            break
        if closed_before is not None and window_end >= closed_before:
            break
        windows.append((cursor, window_end))
        cursor = _add_months(cursor, period_months)
    return windows


def make_room_bundle_id(room_key: str, period_start: str, period_end: str) -> str:
    raw = f"{room_key}\x1f{period_start}\x1f{period_end}"
    return f"lrb_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


def make_content_hash(message_keys: Iterable[str]) -> str:
    payload = "\n".join(message_keys)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def make_person_set_hash(person_ids: Iterable[str]) -> str:
    payload = "\n".join(sorted(set(person_ids)))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def make_stage_key(content_hash: str, person_set_hash: str) -> str:
    raw = f"{content_hash}\x1f{person_set_hash}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _confirmed_people_map(
    room_key: str, conn: sqlite3.Connection
) -> dict[str, str]:
    from obsidian_ai_hub.line.identity import confirmed_people_in_room

    return {
        person["person_id"]: person["display_name"]
        for person in confirmed_people_in_room(room_key, conn=conn)
    }


def _build_room_bundles(
    *,
    room_keys: Iterable[str],
    period_months: int = 1,
    rebuild: bool = False,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    allowed_rooms = sorted(set(room_keys))
    created = updated = unchanged = 0
    bundles: list[dict[str, Any]] = []

    for room_key in allowed_rooms:
        people = _confirmed_people_map(room_key, conn)
        if not people:
            continue
        person_ids = sorted(people)
        person_set_hash = make_person_set_hash(person_ids)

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

        for start, end in _windows(
            min(dates),
            max(dates),
            period_months,
            closed_before=closed_before,
            since=since,
            until=until,
        ):
            start_str, end_str = start.isoformat(), end.isoformat()
            keys = [
                r["message_key"]
                for r in rows
                if start_str <= (r["sent_at"] or "")[:10] <= end_str
            ]
            if not keys:
                continue

            content_hash = make_content_hash(keys)
            stage_key = make_stage_key(content_hash, person_set_hash)
            bundle_id = make_room_bundle_id(room_key, start_str, end_str)
            covered_start = room["coverage_start"] if room else None
            covered_end = room["coverage_end"] if room else None
            if covered_start:
                covered_start = max(covered_start, start_str)
            if covered_end:
                covered_end = min(covered_end, end_str)

            existing = conn.execute(
                """
                SELECT content_hash, person_set_hash, stage_key, status,
                       candidates_hash, memories_hash
                FROM line_room_bundles WHERE bundle_id = ?
                """,
                (bundle_id,),
            ).fetchone()
            timestamp = now_iso()
            with conn:
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO line_room_bundles (
                            bundle_id, room_key, period_start, period_end,
                            content_hash, person_set_hash, stage_key,
                            message_count, covered_start, covered_end, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                        """,
                        (
                            bundle_id,
                            room_key,
                            start_str,
                            end_str,
                            content_hash,
                            person_set_hash,
                            stage_key,
                            len(keys),
                            covered_start,
                            covered_end,
                            timestamp,
                            timestamp,
                        ),
                    )
                    created += 1
                else:
                    if rebuild:
                        status = "pending"
                        updated += 1
                        conn.execute(
                            "UPDATE line_room_bundles SET candidates_hash = NULL, "
                            "memories_hash = NULL WHERE bundle_id = ?",
                            (bundle_id,),
                        )
                    elif existing["stage_key"] != stage_key:
                        status = (
                            "stale"
                            if (
                                existing["candidates_hash"]
                                or existing["memories_hash"]
                            )
                            else "pending"
                        )
                        updated += 1
                    elif existing["status"] == "incomplete":
                        status = "pending"
                        updated += 1
                    elif (
                        existing["candidates_hash"] == stage_key
                        and existing["memories_hash"] == stage_key
                    ):
                        status = "processed"
                        unchanged += 1
                    else:
                        status = "pending"
                        unchanged += 1

                    conn.execute(
                        """
                        UPDATE line_room_bundles
                        SET content_hash = ?, person_set_hash = ?, stage_key = ?,
                            message_count = ?, covered_start = ?, covered_end = ?,
                            status = ?, updated_at = ?
                        WHERE bundle_id = ?
                        """,
                        (
                            content_hash,
                            person_set_hash,
                            stage_key,
                            len(keys),
                            covered_start,
                            covered_end,
                            status,
                            timestamp,
                            bundle_id,
                        ),
                    )

                conn.execute(
                    "DELETE FROM line_room_bundle_messages WHERE bundle_id = ?",
                    (bundle_id,),
                )
                for position, key in enumerate(keys):
                    conn.execute(
                        """
                        INSERT INTO line_room_bundle_messages
                            (bundle_id, message_key, position)
                        VALUES (?, ?, ?)
                        """,
                        (bundle_id, key, position),
                    )

                conn.execute(
                    "DELETE FROM line_room_bundle_people WHERE bundle_id = ?",
                    (bundle_id,),
                )
                for person_id in person_ids:
                    conn.execute(
                        """
                        INSERT INTO line_room_bundle_people
                            (bundle_id, person_id, display_name)
                        VALUES (?, ?, ?)
                        """,
                        (bundle_id, person_id, people[person_id]),
                    )

            bundles.append(
                {
                    "bundle_id": bundle_id,
                    "room_key": room_key,
                    "period_start": start_str,
                    "period_end": end_str,
                    "message_count": len(keys),
                    "content_hash": content_hash,
                    "person_ids": person_ids,
                    "person_set_hash": person_set_hash,
                    "stage_key": stage_key,
                }
            )

    return {
        "rooms": len(allowed_rooms),
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "bundles": bundles,
    }


def build_bundles(
    *,
    person_id: str,
    period_months: int = 1,
    room_keys: Optional[Iterable[str]] = None,
    rebuild: bool = False,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Create or refresh the room bundles that involve one person.

    Only rooms with a confirmed identity for ``person_id`` are used. The
    bundle itself is room-scoped, so another person in the same room reuses it.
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

        result = _build_room_bundles(
            room_keys=allowed_rooms,
            period_months=period_months,
            rebuild=rebuild,
            closed_before=closed_before,
            since=since,
            until=until,
            conn=conn,
        )
        return {"person_id": person_id, **result}
    finally:
        if close_conn:
            conn.close()


def build_bundles_for_rooms(
    *,
    room_keys: Iterable[str],
    period_months: int = 1,
    rebuild: bool = False,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Create or refresh room bundles directly, without a person filter."""
    conn, close_conn = _connection(conn)
    try:
        rooms = sorted(set(room_keys))
        result = _build_room_bundles(
            room_keys=rooms,
            period_months=period_months,
            rebuild=rebuild,
            closed_before=closed_before,
            since=since,
            until=until,
            conn=conn,
        )
        return {"room_keys": rooms, **result}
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
            SELECT b.*, r.display_name AS room_display_name
            FROM line_room_bundles b
            JOIN line_rooms r ON r.room_key = b.room_key
            WHERE b.bundle_id = ?
            """,
            (bundle_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"bundle not found: {bundle_id}")
        bundle = dict(row)
        people = conn.execute(
            """
            SELECT person_id, display_name
            FROM line_room_bundle_people
            WHERE bundle_id = ?
            ORDER BY display_name
            """,
            (bundle_id,),
        ).fetchall()
        bundle["person_ids"] = [p["person_id"] for p in people]
        bundle["people"] = [dict(p) for p in people]
        return bundle
    finally:
        if close_conn:
            conn.close()


def update_bundle_people(
    bundle_id: str,
    people: list[dict[str, Any]],
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Refresh the confirmed-person snapshot without rebuilding messages.

    Used when the conversation is unchanged but a person was confirmed or
    removed after the bundle was built. The new stage key makes the bundle
    eligible for one extraction with the current people.
    """
    conn, close_conn = _connection(conn)
    try:
        row = conn.execute(
            "SELECT content_hash, status FROM line_room_bundles WHERE bundle_id = ?",
            (bundle_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"bundle not found: {bundle_id}")
        person_map = {
            person["person_id"]: person["display_name"] for person in people
        }
        person_ids = sorted(person_map)
        person_set_hash = make_person_set_hash(person_ids)
        stage_key = make_stage_key(row["content_hash"], person_set_hash)
        status = "stale" if row["status"] == "processed" else row["status"]
        timestamp = now_iso()
        with conn:
            conn.execute(
                """
                UPDATE line_room_bundles
                SET person_set_hash = ?, stage_key = ?, status = ?, updated_at = ?
                WHERE bundle_id = ?
                """,
                (person_set_hash, stage_key, status, timestamp, bundle_id),
            )
            conn.execute(
                "DELETE FROM line_room_bundle_people WHERE bundle_id = ?",
                (bundle_id,),
            )
            conn.executemany(
                """
                INSERT INTO line_room_bundle_people
                    (bundle_id, person_id, display_name)
                VALUES (?, ?, ?)
                """,
                [
                    (bundle_id, person_id, person_map[person_id])
                    for person_id in person_ids
                ],
            )
        return get_bundle(bundle_id, conn=conn)
    finally:
        if close_conn:
            conn.close()


def pending_bundles(
    *,
    person_id: Optional[str] = None,
    room_key: Optional[str] = None,
    room_keys: Optional[Iterable[str]] = None,
    stage: str = "candidates",
    limit: Optional[int] = None,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    period_months: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> list[dict[str, Any]]:
    """Bundles whose selected stage has not consumed the current stage key."""
    if stage not in ("candidates", "memories"):
        raise ValueError(f"unknown stage: {stage}")
    if period_months is not None and period_months < 1:
        raise ValueError("period_months must be >= 1")
    conn, close_conn = _connection(conn)
    try:
        hash_column = "candidates_hash" if stage == "candidates" else "memories_hash"
        sql = f"""
            SELECT b.*, r.display_name AS room_display_name
            FROM line_room_bundles b
            JOIN line_rooms r ON r.room_key = b.room_key
            WHERE b.status IN ('pending', 'stale')
              AND COALESCE(b.{hash_column}, '') != b.stage_key
        """
        params: list[Any] = []
        if person_id:
            sql += (
                " AND EXISTS (SELECT 1 FROM line_room_bundle_people p "
                "WHERE p.bundle_id = b.bundle_id AND p.person_id = ?)"
            )
            params.append(person_id)
        selected_rooms = sorted(
            ({room_key} if room_key else set()) | set(room_keys or [])
        )
        if (room_keys is not None or room_key) and not selected_rooms:
            return []
        if selected_rooms:
            placeholders = ", ".join("?" for _ in selected_rooms)
            sql += f" AND b.room_key IN ({placeholders})"
            params.extend(selected_rooms)
        if closed_before is not None:
            sql += " AND b.period_end < ?"
            params.append(closed_before.isoformat())
        if since is not None:
            sql += " AND b.period_start >= ?"
            params.append(_month_start(since).isoformat())
        if until is not None:
            sql += " AND b.period_end <= ?"
            params.append(until.isoformat())
        if period_months is not None:
            sql += """
                AND (
                    (CAST(substr(b.period_end, 1, 4) AS INTEGER) * 12
                     + CAST(substr(b.period_end, 6, 2) AS INTEGER))
                    - (CAST(substr(b.period_start, 1, 4) AS INTEGER) * 12
                       + CAST(substr(b.period_start, 6, 2) AS INTEGER))
                    + 1
                ) = ?
            """
            params.append(int(period_months))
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
                UPDATE line_room_bundles
                SET {hash_column} = stage_key,
                    status = CASE
                        WHEN COALESCE({other_column}, '') = stage_key THEN 'processed'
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
                "UPDATE line_room_bundles SET status = 'incomplete', "
                "updated_at = ? WHERE bundle_id = ?",
                (now_iso(), bundle_id),
            )
    finally:
        if close_conn:
            conn.close()
