"""Ingest the line-bridge SQLite database into the AI Hub conversation store.

Design notes
------------
* A message key is a hash of ``room_key``, side, sender, normalised body,
``sent_at`` and the per-export occurrence counter. It deliberately does not use
the auto-increment ``messages.id`` of line-bridge, because a room export is
replaced on every run.
* ``deleted_at`` is only set when a message disappears from *inside* the
coverage range (``first_ts``/``last_ts``) of a newer export. A message that
simply falls out of a narrower export is left untouched.
* Deletion is reversible: when a message reappears its flags are cleared.
* Only rooms that line-bridge exported as text are reliable enough for
candidate extraction. OCR-sourced rows are ingested with
``source_kind='ocr'`` and never used as extraction evidence.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

ALLOWED_MESSAGE_KINDS = {
    "text",
    "image",
    "video",
    "audio",
    "sticker",
    "album",
    "call",
    "file",
    "link",
    "other",
}


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_body(body: Optional[str]) -> str:
    return re.sub(r"\s+", "", body or "")


def normalize_sender_name(sender: Optional[str]) -> Optional[str]:
    """Normalize a sender display name consistently with Python ``strip``."""
    if sender is None:
        return None
    text = str(sender).strip()
    return text or None


def make_message_key(
    room_key: str,
    side: Optional[str],
    sender: Optional[str],
    body: Optional[str],
    sent_at: Optional[str],
    occurrence: int = 0,
) -> str:
    raw = "\x1f".join(
        [
            room_key or "",
            side or "",
            sender or "",
            normalize_body(body),
            sent_at or "",
            str(occurrence),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def make_export_id(room_key: str, sha256: str) -> str:
    digest = hashlib.sha256(f"{room_key}\x1f{sha256}".encode("utf-8")).hexdigest()
    return f"lex_{digest[:16]}"


def make_import_run_id() -> str:
    return f"lrun_{uuid.uuid4().hex[:16]}"


def source_connection(path: Optional[Path] = None) -> sqlite3.Connection:
    db_path = Path(path or config.LINE_BRIDGE_DB_PATH)
    if not db_path.exists():
        raise ValueError(
            f"line-bridge の DB が見つかりません: {db_path}。"
            "config.config.yml の line.bridge_db_path を確認してください。"
        )
    conn = sqlite3.connect(
        f"file:{db_path}?mode=ro", uri=True, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    return conn


def _source_kind(row: sqlite3.Row) -> str:
    return "ocr" if row["run_id"] is not None or row["snapshot_id"] is not None else "export"


def _safe_kind(value: Optional[str]) -> str:
    kind = (value or "").strip().lower()
    return kind if kind in ALLOWED_MESSAGE_KINDS else "other"


def _coverage_bounds(first_ts: Optional[str], last_ts: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not first_ts or not last_ts:
        return None, None
    return first_ts, last_ts


def sync_from_bridge(
    *,
    path: Optional[Path] = None,
    room_keys: Optional[Iterable[str]] = None,
    full: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Copy rooms, exports and messages from line-bridge.

    ``full=True`` re-imports rooms even when the export hash is unchanged.
    """
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    started_at = now_iso()
    run_id = make_import_run_id()
    wanted = set(room_keys or [])

    stats = {
        "run_id": run_id,
        "rooms_imported": 0,
        "rooms_skipped": 0,
        "messages_added": 0,
        "messages_restored": 0,
        "messages_tombstoned": 0,
    }

    try:
        src = source_connection(path)
    except Exception:
        if close_conn:
            conn.close()
        raise

    try:
        conn.execute(
            "INSERT INTO line_import_runs (run_id, started_at, source_db) VALUES (?, ?, ?)",
            (run_id, started_at, str(Path(path or config.LINE_BRIDGE_DB_PATH))),
        )
        conn.commit()

        room_rows = src.execute(
            """
            SELECT r.id AS source_room_id, r.stable_key AS room_key, r.display_name,
                   r.kind AS room_kind,
                   e.sha256, e.exported_at, e.message_count, e.first_ts, e.last_ts,
                   e.header
            FROM rooms r
            LEFT JOIN room_exports e ON e.room_id = r.id
            ORDER BY r.id
            """
        ).fetchall()

        for room in room_rows:
            room_key = room["room_key"]
            if not room_key:
                continue
            if wanted and room_key not in wanted:
                continue

            export_sha = room["sha256"]
            existing_export = None
            if export_sha:
                existing_export = conn.execute(
                    "SELECT export_id FROM line_exports WHERE room_key = ? AND sha256 = ?",
                    (room_key, export_sha),
                ).fetchone()
            if existing_export is not None and not full:
                stats["rooms_skipped"] += 1
                continue

            coverage_start, coverage_end = _coverage_bounds(
                room["first_ts"], room["last_ts"]
            )

            messages = src.execute(
                """
                SELECT id, side, sender, body, kind, ts, ts_precision,
                       order_key, occurrence, run_id, snapshot_id
                FROM messages
                WHERE room_id = ?
                ORDER BY order_key, id
                """,
                (room["source_room_id"],),
            ).fetchall()

            export_id = (
                make_export_id(room_key, export_sha) if export_sha else None
            )
            _upsert_room(
                conn,
                room_key=room_key,
                display_name=room["display_name"] or room_key,
                kind=room["room_kind"],
                coverage_start=coverage_start,
                coverage_end=coverage_end,
            )

            if export_id is not None:
                _upsert_export(
                    conn,
                    export_id=export_id,
                    room_key=room_key,
                    sha256=export_sha,
                    exported_at=room["exported_at"] or started_at,
                    message_count=room["message_count"] or len(messages),
                    coverage_start=coverage_start,
                    coverage_end=coverage_end,
                    header=room["header"],
                )

            new_keys: set[str] = set()
            with conn:
                for m in messages:
                    sent_at = m["ts"]
                    key = make_message_key(
                        room_key,
                        m["side"],
                        m["sender"],
                        m["body"],
                        sent_at,
                        int(m["occurrence"] or 0),
                    )
                    new_keys.add(key)
                    action = _upsert_message(
                        conn,
                        message_key=key,
                        room_key=room_key,
                        row=m,
                        export_id=export_id,
                        source_kind=_source_kind(m),
                    )
                    if action == "added":
                        stats["messages_added"] += 1
                    elif action == "restored":
                        stats["messages_restored"] += 1

                tombstoned = _tombstone_missing(
                    conn,
                    room_key=room_key,
                    export_id=export_id,
                    coverage_start=coverage_start,
                    coverage_end=coverage_end,
                    present_keys=new_keys,
                )
                stats["messages_tombstoned"] += tombstoned

            stats["rooms_imported"] += 1

        conn.execute(
            """
            UPDATE line_import_runs
            SET finished_at = ?, rooms_imported = ?, messages_added = ?,
                messages_restored = ?, messages_tombstoned = ?
            WHERE run_id = ?
            """,
            (
                now_iso(),
                stats["rooms_imported"],
                stats["messages_added"],
                stats["messages_restored"],
                stats["messages_tombstoned"],
                run_id,
            ),
        )
        conn.commit()
        return stats
    finally:
        src.close()
        if close_conn:
            conn.close()


def _upsert_room(
    conn: sqlite3.Connection,
    *,
    room_key: str,
    display_name: str,
    kind: Optional[str],
    coverage_start: Optional[str],
    coverage_end: Optional[str],
) -> None:
    existing = conn.execute(
        "SELECT coverage_start, coverage_end FROM line_rooms WHERE room_key = ?",
        (room_key,),
    ).fetchone()
    start = coverage_start
    end = coverage_end
    if existing is not None:
        start = _min_ts(existing["coverage_start"], coverage_start)
        end = _max_ts(existing["coverage_end"], coverage_end)
    timestamp = now_iso()
    conn.execute(
        """
        INSERT INTO line_rooms (
            room_key, display_name, kind, coverage_start, coverage_end,
            first_seen_at, last_seen_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(room_key) DO UPDATE SET
            display_name = excluded.display_name,
            kind = excluded.kind,
            coverage_start = excluded.coverage_start,
            coverage_end = excluded.coverage_end,
            last_seen_at = excluded.last_seen_at,
            updated_at = excluded.updated_at
        """,
        (
            room_key,
            display_name,
            kind,
            start,
            end,
            timestamp,
            timestamp,
            timestamp,
        ),
    )


def _upsert_export(
    conn: sqlite3.Connection,
    *,
    export_id: str,
    room_key: str,
    sha256: str,
    exported_at: str,
    message_count: int,
    coverage_start: Optional[str],
    coverage_end: Optional[str],
    header: Optional[str],
) -> None:
    conn.execute(
        """
        INSERT INTO line_exports (
            export_id, room_key, sha256, exported_at, message_count,
            coverage_start, coverage_end, header, imported_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(export_id) DO UPDATE SET
            message_count = excluded.message_count,
            coverage_start = excluded.coverage_start,
            coverage_end = excluded.coverage_end,
            header = excluded.header,
            imported_at = excluded.imported_at
        """,
        (
            export_id,
            room_key,
            sha256,
            exported_at,
            message_count,
            coverage_start,
            coverage_end,
            header,
            now_iso(),
        ),
    )


def _upsert_message(
    conn: sqlite3.Connection,
    *,
    message_key: str,
    room_key: str,
    row: sqlite3.Row,
    export_id: Optional[str],
    source_kind: str,
) -> str:
    timestamp = now_iso()
    existing = conn.execute(
        "SELECT deleted_at FROM line_messages WHERE message_key = ?",
        (message_key,),
    ).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO line_messages (
                message_key, room_key, side, sender_name, body, message_kind,
                source_kind, sent_at, sent_at_precision, order_key,
                first_seen_export_id, last_seen_export_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_key,
                room_key,
                row["side"] or "unknown",
                normalize_sender_name(row["sender"]),
                row["body"] or "",
                _safe_kind(row["kind"]),
                source_kind,
                row["ts"],
                row["ts_precision"],
                row["order_key"],
                export_id,
                export_id,
                timestamp,
                timestamp,
            ),
        )
        return "added"

    restored = existing["deleted_at"] is not None
    conn.execute(
        """
        UPDATE line_messages
        SET body = ?, message_kind = ?, source_kind = ?, sent_at = ?,
            sent_at_precision = ?, order_key = ?, last_seen_export_id = ?,
            deleted_at = NULL, absent_since_export_id = NULL, absence_count = 0,
            updated_at = ?
        WHERE message_key = ?
        """,
        (
            row["body"] or "",
            _safe_kind(row["kind"]),
            source_kind,
            row["ts"],
            row["ts_precision"],
            row["order_key"],
            export_id,
            timestamp,
            message_key,
        ),
    )
    return "restored" if restored else "updated"


def _tombstone_missing(
    conn: sqlite3.Connection,
    *,
    room_key: str,
    export_id: Optional[str],
    coverage_start: Optional[str],
    coverage_end: Optional[str],
    present_keys: set[str],
) -> int:
    """Flag messages that disappeared from inside the new export's range.

    Messages outside the range are ignored: a narrower export is not a
    deletion. Messages without a timestamp are never auto-flagged.
    """
    if export_id is None or not coverage_start or not coverage_end:
        return 0

    rows = conn.execute(
        """
        SELECT message_key, sent_at
        FROM line_messages
        WHERE room_key = ?
          AND deleted_at IS NULL
          AND source_kind = 'export'
          AND sent_at IS NOT NULL
          AND sent_at >= ?
          AND sent_at <= ?
        """,
        (room_key, coverage_start, coverage_end),
    ).fetchall()

    missing = [r["message_key"] for r in rows if r["message_key"] not in present_keys]
    if not missing:
        return 0

    timestamp = now_iso()
    for key in missing:
        conn.execute(
            """
            UPDATE line_messages
            SET deleted_at = ?, absent_since_export_id = ?,
                absence_count = absence_count + 1, updated_at = ?
            WHERE message_key = ? AND deleted_at IS NULL
            """,
            (timestamp, export_id, timestamp, key),
        )
    return len(missing)


def _min_ts(left: Optional[str], right: Optional[str]) -> Optional[str]:
    if left and right:
        return min(left, right)
    return left or right


def _max_ts(left: Optional[str], right: Optional[str]) -> Optional[str]:
    if left and right:
        return max(left, right)
    return left or right


def list_rooms(conn: Optional[sqlite3.Connection] = None) -> list[dict[str, Any]]:
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = conn.execute(
            """
            SELECT room_key, display_name, kind, coverage_start, coverage_end,
                   (SELECT COUNT(*) FROM line_messages m
                    WHERE m.room_key = line_rooms.room_key AND m.deleted_at IS NULL) AS message_count
            FROM line_rooms
            ORDER BY display_name
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        if close_conn:
            conn.close()


def load_bundle_messages(
    bundle_id: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = conn.execute(
            """
            SELECT m.message_key, m.room_key, m.side, m.sender_name, m.body,
                   m.message_kind, m.sent_at, m.deleted_at, bm.position
            FROM line_room_bundle_messages bm
            JOIN line_messages m ON m.message_key = bm.message_key
            WHERE bm.bundle_id = ?
              AND m.deleted_at IS NULL
            ORDER BY bm.position
            """,
            (bundle_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        if close_conn:
            conn.close()


def list_room_senders(
    room_key: str, conn: Optional[sqlite3.Connection] = None
) -> list[dict[str, Any]]:
    """Return the distinct ``them`` senders that appear in one room."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = conn.execute(
            """
            SELECT sender_name,
                   COUNT(*) AS message_count,
                   MIN(sent_at) AS first_seen_at,
                   MAX(sent_at) AS last_seen_at
            FROM line_messages
            WHERE room_key = ?
              AND side = 'them'
              AND deleted_at IS NULL
              AND sender_name IS NOT NULL
            GROUP BY sender_name
            """,
            (room_key,),
        ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            name = normalize_sender_name(row["sender_name"])
            if not name:
                continue
            entry = grouped.setdefault(
                name,
                {
                    "sender_name": name,
                    "message_count": 0,
                    "first_seen_at": None,
                    "last_seen_at": None,
                },
            )
            entry["message_count"] += int(row["message_count"] or 0)
            first_seen = row["first_seen_at"]
            last_seen = row["last_seen_at"]
            if first_seen and (
                entry["first_seen_at"] is None or first_seen < entry["first_seen_at"]
            ):
                entry["first_seen_at"] = first_seen
            if last_seen and (
                entry["last_seen_at"] is None or last_seen > entry["last_seen_at"]
            ):
                entry["last_seen_at"] = last_seen
        return [grouped[name] for name in sorted(grouped)]
    finally:
        if close_conn:
            conn.close()


def sender_exists_in_room(
    room_key: str,
    sender_name: str,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Whether a sender name appears as a ``them`` message in the room."""
    target = normalize_sender_name(sender_name)
    if not target:
        return False
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT sender_name
            FROM line_messages
            WHERE room_key = ?
              AND side = 'them'
              AND deleted_at IS NULL
              AND sender_name IS NOT NULL
            """,
            (room_key,),
        ).fetchall()
        return any(
            normalize_sender_name(row["sender_name"]) == target for row in rows
        )
    finally:
        if close_conn:
            conn.close()


def stats_snapshot(conn: Optional[sqlite3.Connection] = None) -> dict[str, Any]:
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        def scalar(sql: str) -> int:
            return int(conn.execute(sql).fetchone()[0])

        return {
            "rooms": scalar("SELECT COUNT(*) FROM line_rooms"),
            "messages": scalar("SELECT COUNT(*) FROM line_messages"),
            "deleted": scalar(
                "SELECT COUNT(*) FROM line_messages WHERE deleted_at IS NOT NULL"
            ),
            "exports": scalar("SELECT COUNT(*) FROM line_exports"),
            "identities_confirmed": scalar(
                "SELECT COUNT(*) FROM line_person_identities WHERE status = 'confirmed'"
            ),
            "bundles": scalar("SELECT COUNT(*) FROM line_room_bundles"),
            "bundles_pending": scalar(
                "SELECT COUNT(*) FROM line_room_bundles "
                "WHERE status IN ('pending', 'stale')"
            ),
        }
    finally:
        if close_conn:
            conn.close()
