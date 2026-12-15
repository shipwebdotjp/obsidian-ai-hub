"""Source representation lifecycle contract (Phase 0).

Full-text fetch is asynchronous, so a Source owns several immutable
representations (``reference``, ``excerpt``, ``full_text``) instead of one
mutable body. A re-fetch inserts a new version; it never overwrites a row and
never un-publishes the current one before the replacement is ready.

State machine, per representation::

    pending ──> fetching ──> ready
       │            │
       └────────────┴──────> failed
    ready ──> superseded        (a newer version of the same kind became ready)

``reference`` and ``excerpt`` representations are created directly as
``ready`` because they come from the search response. Only ``full_text``
starts at ``pending``.

At most one representation per source may be ``pending`` or ``fetching``.
The partial unique index in :data:`SCHEMA_SQL` is the database-level guard, so
two workers cannot start the same fetch even if they race; ``claim_for_fetch``
then makes the pending -> fetching transition single-winner.

``mark_ready`` supersedes older ready versions of the same representation
kind only after the new row is ready, which keeps the previous full text
searchable during the whole fetch and on failure.

Progress API (``GET /api/v1/notebooks/sources/{source_id}/representations``
shape)::

    {
      "source_id": "src_...",
      "state": "ready" | "pending" | "fetching" | "failed" | "superseded"
               | "none",
      "in_progress": false,
      "ready_representation_id": "rep_...",
      "latest_representation": {...} | null,
      "representations": [{...}, ...]        # newest first
    }

Each representation item carries ``representation_id``,
``representation_kind``, ``fetch_status``, ``content_hash``,
``content_rel_path``, ``fetched_at``, ``created_at``, ``updated_at``, and an
``error`` object (``code``/``message``) or None. Paths are application-owned
relative paths; no absolute provider or filesystem path is exposed.

This module is the contract, not the Phase 5 fetcher: it performs no network
I/O and reads no content store.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

STATUS_PENDING = "pending"
STATUS_FETCHING = "fetching"
STATUS_READY = "ready"
STATUS_FAILED = "failed"
STATUS_SUPERSEDED = "superseded"

REPRESENTATION_STATUSES = frozenset(
    {
        STATUS_PENDING,
        STATUS_FETCHING,
        STATUS_READY,
        STATUS_FAILED,
        STATUS_SUPERSEDED,
    }
)

REPRESENTATION_KINDS = frozenset({"reference", "excerpt", "full_text"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    STATUS_PENDING: frozenset({STATUS_FETCHING, STATUS_FAILED}),
    STATUS_FETCHING: frozenset({STATUS_READY, STATUS_FAILED}),
    STATUS_READY: frozenset({STATUS_SUPERSEDED}),
    STATUS_FAILED: frozenset(),
    STATUS_SUPERSEDED: frozenset(),
}

ACTIVE_FETCH_STATUSES = frozenset({STATUS_PENDING, STATUS_FETCHING})

#: Migration reference for the Phase 1 schema. Phase 1 owns the real
#: migration; this copy fixes the Phase 0 contract (columns, checks, and the
#: single-active-fetch uniqueness rule) and is what the contract test runs.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS source_representations (
    representation_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    representation_kind TEXT NOT NULL
        CHECK (representation_kind IN ('reference', 'excerpt', 'full_text')),
    fetch_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (fetch_status IN (
            'pending', 'fetching', 'ready', 'failed', 'superseded'
        )),
    content_hash TEXT,
    content_rel_path TEXT,
    provider_metadata TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_source_representations_active_fetch
    ON source_representations (source_id)
    WHERE fetch_status IN ('pending', 'fetching');

CREATE INDEX IF NOT EXISTS ix_source_representations_source
    ON source_representations (source_id, created_at);
"""


class InvalidRepresentationTransition(ValueError):
    """The requested status change is not allowed by the state machine."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def validate_transition(current: str, target: str) -> None:
    """Raise :class:`InvalidRepresentationTransition` when not allowed."""
    if target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise InvalidRepresentationTransition(
            f"cannot move representation from {current!r} to {target!r}"
        )


def _parse_metadata(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


_COLUMNS = (
    "representation_id",
    "source_id",
    "representation_kind",
    "fetch_status",
    "content_hash",
    "content_rel_path",
    "provider_metadata",
    "fetched_at",
    "error_code",
    "error_message",
    "created_at",
    "updated_at",
)
_SELECT = ", ".join(_COLUMNS)


def _row_to_dict(row) -> dict | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        data = dict(row)
    else:
        # Plain connections (no row_factory) return tuples; zip by SELECT
        # order so callers are not forced to configure the connection.
        data = dict(zip(_COLUMNS, row))
    data["provider_metadata"] = _parse_metadata(data.get("provider_metadata"))
    return data


def get_representation(
    conn: sqlite3.Connection, representation_id: str
) -> dict | None:
    """Return one representation row, or None when it does not exist."""
    row = conn.execute(
        f"SELECT {_SELECT} FROM source_representations "
        "WHERE representation_id = ?",
        (representation_id,),
    ).fetchone()
    return _row_to_dict(row)


def list_representations(
    conn: sqlite3.Connection, source_id: str
) -> list[dict]:
    """Return every representation of a source, newest first."""
    rows = conn.execute(
        f"SELECT {_SELECT} FROM source_representations WHERE source_id = ? "
        "ORDER BY created_at DESC, representation_id DESC",
        (source_id,),
    ).fetchall()
    return [_row_to_dict(row) for row in rows]


def ready_representation(
    conn: sqlite3.Connection, source_id: str, *, kind: str | None = None
) -> dict | None:
    """Return the ready representation search should use.

    Without ``kind``, a ready ``full_text`` wins over a newer excerpt, because
    excerpts are only a fallback until the body is fetched.
    """
    if kind is None:
        row = conn.execute(
            f"SELECT {_SELECT} FROM source_representations "
            "WHERE source_id = ? AND fetch_status = ? "
            "ORDER BY (representation_kind = 'full_text') DESC, "
            "created_at DESC, representation_id DESC LIMIT 1",
            (source_id, STATUS_READY),
        ).fetchone()
    else:
        row = conn.execute(
            f"SELECT {_SELECT} FROM source_representations "
            "WHERE source_id = ? AND fetch_status = ? "
            "AND representation_kind = ? "
            "ORDER BY created_at DESC, representation_id DESC LIMIT 1",
            (source_id, STATUS_READY, kind),
        ).fetchone()
    return _row_to_dict(row)


def find_ready_representation_by_hash(
    conn: sqlite3.Connection,
    source_id: str,
    *,
    kind: str,
    content_hash: str,
) -> dict | None:
    """Return a ready representation with an exact content hash, if any."""
    row = conn.execute(
        f"SELECT {_SELECT} FROM source_representations "
        "WHERE source_id = ? AND representation_kind = ? "
        "AND content_hash = ? AND fetch_status = ? "
        "ORDER BY created_at DESC, representation_id DESC LIMIT 1",
        (source_id, kind, content_hash, STATUS_READY),
    ).fetchone()
    return _row_to_dict(row)


def create_representation(
    conn: sqlite3.Connection,
    *,
    representation_id: str,
    source_id: str,
    kind: str,
    status: str = STATUS_PENDING,
    content_hash: str | None = None,
    content_rel_path: str | None = None,
    provider_metadata: dict | None = None,
    fetched_at: str | None = None,
    created_at: str | None = None,
) -> str:
    """Insert a new immutable representation version.

    Raises :class:`sqlite3.IntegrityError` when the source already has a
    pending or fetching representation (simultaneous-fetch uniqueness).
    """
    if kind not in REPRESENTATION_KINDS:
        raise ValueError(f"unknown representation kind: {kind!r}")
    if status not in REPRESENTATION_STATUSES:
        raise ValueError(f"unknown representation status: {status!r}")
    if status in ACTIVE_FETCH_STATUSES and kind != "full_text":
        raise ValueError("only full_text representations may be fetched")

    now = created_at or _now_iso()
    conn.execute(
        "INSERT INTO source_representations ("
        "representation_id, source_id, representation_kind, fetch_status, "
        "content_hash, content_rel_path, provider_metadata, fetched_at, "
        "created_at, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            representation_id,
            source_id,
            kind,
            status,
            content_hash,
            content_rel_path,
            json.dumps(provider_metadata or {}, ensure_ascii=False, sort_keys=True),
            fetched_at,
            now,
            now,
        ),
    )
    return representation_id


def claim_for_fetch(
    conn: sqlite3.Connection, representation_id: str, *, now: str | None = None
) -> bool:
    """Move ``pending`` to ``fetching``; False when already claimed.

    The conditional UPDATE makes this the single-winner step for workers that
    race on the same queued representation. False means another worker
    already owns the fetch; a row that is no longer pending (failed or
    superseded in the meantime) raises
    :class:`InvalidRepresentationTransition`.
    """
    row = get_representation(conn, representation_id)
    if row is None:
        raise KeyError(representation_id)
    if row["fetch_status"] == STATUS_FETCHING:
        return False
    validate_transition(row["fetch_status"], STATUS_FETCHING)
    cursor = conn.execute(
        "UPDATE source_representations SET fetch_status = ?, updated_at = ? "
        "WHERE representation_id = ? AND fetch_status = ?",
        (STATUS_FETCHING, now or _now_iso(), representation_id, STATUS_PENDING),
    )
    if cursor.rowcount == 1:
        return True
    # Lost a race: re-read to distinguish "someone else is fetching" from
    # "the row left pending before we could claim it".
    current = get_representation(conn, representation_id)
    if current is not None and current["fetch_status"] == STATUS_FETCHING:
        return False
    raise InvalidRepresentationTransition(
        f"representation {representation_id!r} is no longer pending"
    )


def mark_ready(
    conn: sqlite3.Connection,
    representation_id: str,
    *,
    content_hash: str,
    content_rel_path: str,
    fetched_at: str | None = None,
    now: str | None = None,
) -> None:
    """Publish a fetched representation and supersede its older version.

    The row becomes ``ready`` first; only then are older ready rows of the
    same kind superseded. A failure before this point leaves the previous
    ready version untouched and searchable.
    """
    row = get_representation(conn, representation_id)
    if row is None:
        raise KeyError(representation_id)
    validate_transition(row["fetch_status"], STATUS_READY)
    timestamp = now or _now_iso()
    cursor = conn.execute(
        "UPDATE source_representations SET fetch_status = ?, content_hash = ?, "
        "content_rel_path = ?, fetched_at = ?, error_code = NULL, "
        "error_message = NULL, updated_at = ? "
        "WHERE representation_id = ? AND fetch_status = ?",
        (
            STATUS_READY,
            content_hash,
            content_rel_path,
            fetched_at or timestamp,
            timestamp,
            representation_id,
            STATUS_FETCHING,
        ),
    )
    if cursor.rowcount != 1:
        raise InvalidRepresentationTransition(
            f"representation {representation_id!r} is no longer fetching"
        )
    # Demote only versions that sort older than the one just published, so a
    # late worker cannot unpublish a newer ready version.
    conn.execute(
        "UPDATE source_representations SET fetch_status = ?, updated_at = ? "
        "WHERE source_id = ? AND representation_kind = ? "
        "AND representation_id != ? AND fetch_status = ? "
        "AND (created_at < ? OR (created_at = ? AND representation_id < ?))",
        (
            STATUS_SUPERSEDED,
            timestamp,
            row["source_id"],
            row["representation_kind"],
            representation_id,
            STATUS_READY,
            row["created_at"],
            row["created_at"],
            representation_id,
        ),
    )


def mark_failed(
    conn: sqlite3.Connection,
    representation_id: str,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
    now: str | None = None,
) -> None:
    """Record a fetch failure without touching older ready versions."""
    row = get_representation(conn, representation_id)
    if row is None:
        raise KeyError(representation_id)
    validate_transition(row["fetch_status"], STATUS_FAILED)
    cursor = conn.execute(
        "UPDATE source_representations SET fetch_status = ?, error_code = ?, "
        "error_message = ?, updated_at = ? "
        "WHERE representation_id = ? AND fetch_status IN (?, ?)",
        (
            STATUS_FAILED,
            error_code,
            error_message,
            now or _now_iso(),
            representation_id,
            STATUS_PENDING,
            STATUS_FETCHING,
        ),
    )
    if cursor.rowcount != 1:
        raise InvalidRepresentationTransition(
            f"representation {representation_id!r} is no longer active"
        )


def _public_representation(row: dict) -> dict:
    error = None
    if row.get("error_code") or row.get("error_message"):
        error = {
            "code": row.get("error_code"),
            "message": row.get("error_message"),
        }
    return {
        "representation_id": row["representation_id"],
        "representation_kind": row["representation_kind"],
        "fetch_status": row["fetch_status"],
        "content_hash": row.get("content_hash"),
        "content_rel_path": row.get("content_rel_path"),
        "fetched_at": row.get("fetched_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "error": error,
    }


def build_progress(conn: sqlite3.Connection, source_id: str) -> dict:
    """Build the source representation progress payload (see module doc)."""
    rows = list_representations(conn, source_id)
    active = next(
        (r for r in rows if r["fetch_status"] in ACTIVE_FETCH_STATUSES), None
    )
    ready = next(
        (
            r
            for r in rows
            if r["fetch_status"] == STATUS_READY
            and r["representation_kind"] == "full_text"
        ),
        None,
    ) or next((r for r in rows if r["fetch_status"] == STATUS_READY), None)
    latest = rows[0] if rows else None

    if active is not None:
        state = active["fetch_status"]
    elif latest is not None:
        state = latest["fetch_status"]
    else:
        state = "none"

    return {
        "source_id": source_id,
        "state": state,
        "in_progress": active is not None,
        "ready_representation_id": (
            ready["representation_id"] if ready is not None else None
        ),
        "latest_representation": (
            _public_representation(latest) if latest is not None else None
        ),
        "representations": [_public_representation(r) for r in rows],
    }
