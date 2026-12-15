"""Full-text fetch job ledger and worker for Notebook sources (Phase 5).

The fetch contract in :mod:`obsidian_ai_hub.notebooks.representations` owns the
representation state machine and the single-active-fetch uniqueness guard.
This module adds the small, explicit job ledger (``notebook_fetch_jobs``) and
the two entry points around it:

``enqueue_fetch(source_id, *, actor='human')``
    Validate the stored Source, create one ``pending`` full-text representation
    plus one ``queued`` job atomically, and return the job. Calling it while a
    ``pending`` / ``fetching`` representation exists is idempotent and returns
    the existing active job instead of creating another fetch.

``run_fetch(job_id, *, loader)``
    Claim the queued job and its pending representation as a single winner,
    call the injected ``loader(source: SourceCandidate) -> bytes``, validate
    the returned body (size cap, text sanity, canonical key, SHA-256), write it
    to the application-owned content store, and publish the representation as
    ``ready``. A failure records ``failed`` on the new representation/job and
    leaves any older ``ready`` version searchable.

No network I/O happens here. The loader is always supplied by the caller; in
production it is the provider's ``fetch_full_text`` (which itself only calls
an injected loader in this phase). Passage splitting is Phase 5b work: this
module stores the full body as a single representation and never writes
``source_passages`` or the FTS table.

Callers (Web/Agent services) are responsible for Notebook archive and
membership checks before enqueueing; this module validates only the Source,
the provider kind, and the job/representation state.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import content_store, ids, representations
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.notebooks.providers.registry import (
    VECTORSEARCH_PROVIDER_KIND,
    WEB_EXTRACT_PROVIDER_KIND,
    provider_supports_fetch,
)
from obsidian_ai_hub.notebooks.vectorsearch_source import normalize_canonical_key
from obsidian_ai_hub.web_extract import normalize_web_url

#: Hard upper bound for a stored full-text body (5 MiB).
MAX_FETCH_BYTES = 5 * 1024 * 1024

JOB_STATUS_QUEUED = "queued"
JOB_STATUS_RUNNING = "running"
JOB_STATUS_DONE = "done"
JOB_STATUS_FAILED = "failed"
ACTIVE_JOB_STATUSES = frozenset({JOB_STATUS_QUEUED, JOB_STATUS_RUNNING})

ALLOWED_URL_SCHEMES = frozenset({"http", "https"})

#: Control characters that make a fetched body look like binary data rather
#: than text (tab/LF/CR are the only allowed C0 controls).
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_JOB_COLUMNS = (
    "job_id",
    "source_id",
    "status",
    "error",
    "created_at",
    "updated_at",
)
_JOB_SELECT = ", ".join(_JOB_COLUMNS)

_SOURCE_COLUMNS = (
    "source_id",
    "provider_kind",
    "canonical_key",
    "normalized_url",
    "title",
    "language",
    "metadata_json",
)
_SOURCE_SELECT = ", ".join(_SOURCE_COLUMNS)


class FetchValidationError(ValueError):
    """A fetch payload/source failed a pre-persist validation rule."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class FetchedDocument:
    """Optional loader result that carries the provider identity explicitly.

    A plain ``bytes`` loader result is accepted as-is. Returning this wrapper
    (or a ``{"canonical_key": ..., "content": ...}`` mapping) lets a loader
    declare which canonical key the body belongs to; the worker rejects a
    mismatch before anything is written.
    """

    canonical_key: str
    content: bytes | str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _new_job_id() -> str:
    return f"ftch_{secrets.token_hex(16)}"


def _row_to_dict(row: Any, columns: tuple[str, ...]) -> dict | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip(columns, row))


def _parse_metadata(raw: Any) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@contextmanager
def _connection(
    conn: sqlite3.Connection | None,
) -> Iterator[tuple[sqlite3.Connection, bool]]:
    """Yield ``(connection, owned)``; serialize owned writes immediately."""
    if conn is not None:
        yield conn, False
        return
    owned = get_db_connection()
    try:
        owned.execute("BEGIN IMMEDIATE")
        yield owned, True
        owned.commit()
    except BaseException:
        owned.rollback()
        raise
    finally:
        owned.close()


def _get_job(conn: sqlite3.Connection, job_id: str) -> dict | None:
    return _row_to_dict(
        conn.execute(
            f"SELECT {_JOB_SELECT} FROM notebook_fetch_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone(),
        _JOB_COLUMNS,
    )


def _get_source_row(conn: sqlite3.Connection, source_id: str) -> dict | None:
    row = conn.execute(
        f"SELECT {_SOURCE_SELECT} FROM sources WHERE source_id = ?",
        (source_id,),
    ).fetchone()
    data = _row_to_dict(row, _SOURCE_COLUMNS)
    if data is None:
        return None
    data["metadata"] = _parse_metadata(data.pop("metadata_json"))
    return data


def _list_active_jobs(conn: sqlite3.Connection, source_id: str) -> list[dict]:
    statuses = sorted(ACTIVE_JOB_STATUSES)
    placeholders = ", ".join("?" for _ in statuses)
    rows = conn.execute(
        f"SELECT {_JOB_SELECT} FROM notebook_fetch_jobs "
        f"WHERE source_id = ? AND status IN ({placeholders}) "
        "ORDER BY created_at DESC, job_id DESC",
        (source_id, *statuses),
    ).fetchall()
    return [_row_to_dict(row, _JOB_COLUMNS) for row in rows]


def _active_representation(conn: sqlite3.Connection, source_id: str) -> dict | None:
    for row in representations.list_representations(conn, source_id):
        if row["fetch_status"] in representations.ACTIVE_FETCH_STATUSES:
            return row
    return None


def get_fetch_job(
    job_id: str, *, conn: sqlite3.Connection | None = None
) -> dict | None:
    """Return a fetch job row by opaque id, or None when it does not exist."""
    if conn is not None:
        return _get_job(conn, job_id)
    owned = get_db_connection()
    try:
        return _get_job(owned, job_id)
    finally:
        owned.close()


def heartbeat_fetch_job(
    job_id: str, *, now: datetime | None = None
) -> bool:
    """Refresh ``updated_at`` for a running fetch job; False if not running.

    Long-running loaders can call this to keep their lease alive so
    :func:`recover_stale_fetches` does not treat the active worker as dead.
    """
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("job_id must be a non-empty string")
    timestamp_dt = now or datetime.now(timezone.utc)
    if timestamp_dt.tzinfo is None:
        timestamp_dt = timestamp_dt.replace(tzinfo=timezone.utc)
    timestamp = timestamp_dt.astimezone(timezone.utc).isoformat(
        timespec="microseconds"
    )
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE notebook_fetch_jobs SET updated_at = ? "
            "WHERE job_id = ? AND status = ?",
            (timestamp, job_id.strip(), JOB_STATUS_RUNNING),
        )
        conn.commit()
        return cursor.rowcount == 1
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def enqueue_fetch(
    source_id: str,
    *,
    actor: str = "human",
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Queue a full-text fetch for *source_id* and return its job row.

    Validation order: Source exists, its provider supports fetch, then the
    representation guard. When a ``pending`` / ``fetching`` representation is
    already present, the active job is returned unchanged (idempotent); the
    database-level partial unique index is the authoritative guard, and owned
    connections use ``BEGIN IMMEDIATE`` so concurrent enqueue calls serialize.
    Notebook archive/membership gates belong to the caller.
    """
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("source_id must be a non-empty string")
    source_id = source_id.strip()
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a non-empty string")

    with _connection(conn) as (active, _owned):
        source = _get_source_row(active, source_id)
        if source is None:
            raise FileNotFoundError(f"source not found: {source_id}")
        provider_kind = source["provider_kind"]
        if not provider_supports_fetch(provider_kind):
            raise FetchValidationError(
                "provider_unsupported",
                f"provider {provider_kind!r} does not support full-text fetch",
            )

        existing_rep = _active_representation(active, source_id)
        if existing_rep is not None:
            active_jobs = _list_active_jobs(active, source_id)
            if not active_jobs:
                raise RuntimeError(
                    f"source {source_id!r} has an active representation "
                    "without an active fetch job"
                )
            return active_jobs[0]

        representation_id = ids.new_representation_id()
        job_id = _new_job_id()
        timestamp = _now_iso()
        representations.create_representation(
            active,
            representation_id=representation_id,
            source_id=source_id,
            kind="full_text",
            status=representations.STATUS_PENDING,
            provider_metadata={
                "canonical_key": source["canonical_key"],
                "requested_by": actor,
            },
            created_at=timestamp,
        )
        active.execute(
            "INSERT INTO notebook_fetch_jobs ("
            "job_id, source_id, status, error, created_at, updated_at"
            ") VALUES (?, ?, ?, NULL, ?, ?)",
            (
                job_id,
                source_id,
                JOB_STATUS_QUEUED,
                timestamp,
                timestamp,
            ),
        )
        job = _get_job(active, job_id)
    if job is None:
        raise RuntimeError("created fetch job vanished")
    return job


def list_queued_fetch_jobs(
    *, limit: int = 10, conn: sqlite3.Connection | None = None
) -> list[dict]:
    """Return queued fetch jobs with their Source provider kind (oldest first)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    owned = conn is None
    active = conn if conn is not None else get_db_connection()
    try:
        rows = active.execute(
            "SELECT j.job_id, j.source_id, s.provider_kind "
            "FROM notebook_fetch_jobs AS j "
            "JOIN sources AS s ON s.source_id = j.source_id "
            "WHERE j.status = ? "
            "ORDER BY j.created_at, j.job_id LIMIT ?",
            (JOB_STATUS_QUEUED, limit),
        ).fetchall()
    finally:
        if owned:
            active.close()
    return [
        {
            "job_id": row["job_id"] if isinstance(row, sqlite3.Row) else row[0],
            "source_id": row["source_id"] if isinstance(row, sqlite3.Row) else row[1],
            "provider_kind": (
                row["provider_kind"] if isinstance(row, sqlite3.Row) else row[2]
            ),
        }
        for row in rows
    ]


def recover_stale_fetches(
    *,
    older_than_seconds: float = 300.0,
    now: datetime | None = None,
) -> int:
    """Fail ``running`` fetch jobs that have not updated within the cutoff.

    A worker process that dies between claiming a job and finalizing it would
    otherwise leave the job ``running`` and the representation ``fetching``,
    which keeps the active-fetch guard closed forever. Callers (startup or a
    periodic maintenance hook) invoke this recovery path; it marks the stale
    job and its active representation ``failed`` and returns the job count so
    a later enqueue can start a fresh version.

    ``older_than_seconds`` is the worker lease: a loader is expected to finish
    within it, or to call :func:`heartbeat_fetch_job` periodically while it
    runs. Recovering a job whose loader is still alive is the caller's lease
    choice, so pass a larger window for known slow providers.
    """
    if (
        isinstance(older_than_seconds, bool)
        or not isinstance(older_than_seconds, (int, float))
        or older_than_seconds < 0
    ):
        raise ValueError("older_than_seconds must be a non-negative number")
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    reference = reference.astimezone(timezone.utc)
    cutoff = (reference - timedelta(seconds=older_than_seconds)).isoformat(
        timespec="microseconds"
    )
    timestamp = reference.isoformat(timespec="microseconds")

    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT job_id, source_id FROM notebook_fetch_jobs "
            "WHERE status = ? AND updated_at < ?",
            (JOB_STATUS_RUNNING, cutoff),
        ).fetchall()
        recovered = 0
        for row in rows:
            active_rep = _active_representation(conn, row["source_id"])
            if (
                active_rep is not None
                and active_rep["fetch_status"]
                in representations.ACTIVE_FETCH_STATUSES
            ):
                representations.mark_failed(
                    conn,
                    active_rep["representation_id"],
                    error_code="fetch_interrupted",
                    error_message="fetch worker stopped before completion",
                    now=timestamp,
                )
            cursor = conn.execute(
                "UPDATE notebook_fetch_jobs SET status = ?, error = ?, "
                "updated_at = ? WHERE job_id = ? AND status = ?",
                (
                    JOB_STATUS_FAILED,
                    "fetch_interrupted: fetch worker stopped before completion",
                    timestamp,
                    row["job_id"],
                    JOB_STATUS_RUNNING,
                ),
            )
            if cursor.rowcount == 1:
                recovered += 1
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return recovered


def _validate_url(
    url: Any, allowed_url_prefixes: Iterable[str] | str | None
) -> str:
    if not isinstance(url, str) or not url.strip():
        raise FetchValidationError(
            "url_not_allowed", "source has no normalized URL"
        )
    cleaned = url.strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ALLOWED_URL_SCHEMES:
        raise FetchValidationError(
            "url_not_allowed", f"URL scheme {parsed.scheme!r} is not allowed"
        )
    if not parsed.hostname:
        raise FetchValidationError("url_not_allowed", "URL has no host")
    if parsed.username is not None or parsed.password is not None:
        raise FetchValidationError(
            "url_not_allowed", "URL credentials are not allowed"
        )

    # Decode percent-encoding iteratively and reject dot segments or backslash
    # traversal before any prefix comparison, so a path like
    # ``https://host/base/../secret`` or its encoded form cannot pass a
    # lexical allowlist prefix check.
    decoded_path = parsed.path
    for _ in range(4):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    else:
        raise FetchValidationError(
            "url_not_allowed", "URL path is over-encoded"
        )
    if "\\" in decoded_path or any(
        segment in (".", "..") for segment in decoded_path.split("/")
    ):
        raise FetchValidationError(
            "url_not_allowed", "URL path contains traversal segments"
        )

    decoded_full = cleaned
    for _ in range(4):
        next_full = unquote(decoded_full)
        if next_full == decoded_full:
            break
        decoded_full = next_full
    else:
        raise FetchValidationError(
            "url_not_allowed", "URL is over-encoded"
        )
    if any(
        ord(char) < 32 or ord(char) == 127
        for target in (cleaned, decoded_path, decoded_full)
        for char in target
    ):
        raise FetchValidationError(
            "url_not_allowed", "URL contains control characters"
        )

    if allowed_url_prefixes is None:
        return cleaned

    if isinstance(allowed_url_prefixes, str):
        prefixes: tuple[str, ...] = (allowed_url_prefixes,)
    else:
        prefixes = tuple(allowed_url_prefixes)
    normalized_prefixes: list[str] = []
    for prefix in prefixes:
        if not isinstance(prefix, str) or not prefix.strip():
            raise ValueError("allowlist prefixes must be non-empty strings")
        prefix = prefix.strip().rstrip("/")
        prefix_parsed = urlsplit(prefix)
        if (
            prefix_parsed.scheme.lower() not in ALLOWED_URL_SCHEMES
            or not prefix_parsed.hostname
        ):
            raise ValueError("allowlist prefixes must be absolute http(s) URLs")
        normalized_prefixes.append(prefix)

    if not normalized_prefixes or not any(
        cleaned == prefix or cleaned.startswith(prefix + "/")
        for prefix in normalized_prefixes
    ):
        raise FetchValidationError(
            "url_not_allowed", "source URL is outside the fetch allowlist"
        )
    return cleaned


def _build_source_candidate(
    source: dict,
    *,
    allowed_url_prefixes: Iterable[str] | str | None,
) -> SourceCandidate:
    provider_kind = source["provider_kind"]
    if not provider_supports_fetch(provider_kind):
        raise FetchValidationError(
            "provider_unsupported",
            f"provider {provider_kind!r} does not support full-text fetch",
        )

    canonical_key = source.get("canonical_key")
    if not isinstance(canonical_key, str) or not canonical_key.strip():
        raise FetchValidationError(
            "invalid_canonical_key", "source has no canonical key"
        )
    metadata = source.get("metadata") or {}

    if provider_kind == VECTORSEARCH_PROVIDER_KIND:
        try:
            normalized_key = normalize_canonical_key(canonical_key)
        except ValueError as exc:
            raise FetchValidationError(
                "invalid_canonical_key", str(exc)
            ) from exc
        if normalized_key != canonical_key:
            raise FetchValidationError(
                "canonical_key_mismatch",
                "stored canonical key is not in normalized form",
            )
        if "docid" in metadata:
            try:
                metadata_key = normalize_canonical_key(metadata["docid"])
            except ValueError as exc:
                raise FetchValidationError(
                    "canonical_key_mismatch", "source metadata docid is invalid"
                ) from exc
            if metadata_key != canonical_key:
                raise FetchValidationError(
                    "canonical_key_mismatch",
                    "source metadata docid does not match canonical key",
                )
    elif provider_kind == WEB_EXTRACT_PROVIDER_KIND:
        try:
            normalized_key = normalize_web_url(canonical_key)
        except ValueError as exc:
            raise FetchValidationError(
                "invalid_canonical_key", str(exc)
            ) from exc
        if normalized_key != canonical_key:
            raise FetchValidationError(
                "canonical_key_mismatch",
                "stored web_extract canonical key is not normalized",
            )

    normalized_url = _validate_url(
        source.get("normalized_url"), allowed_url_prefixes
    )
    if provider_kind == WEB_EXTRACT_PROVIDER_KIND:
        try:
            normalized_web_url = normalize_web_url(normalized_url)
        except ValueError as exc:
            raise FetchValidationError("url_not_allowed", str(exc)) from exc
        if normalized_web_url != canonical_key:
            raise FetchValidationError(
                "canonical_key_mismatch",
                "source normalized URL does not match canonical key",
            )
        normalized_url = normalized_web_url
    return SourceCandidate(
        provider_kind=provider_kind,
        canonical_key=canonical_key,
        normalized_url=normalized_url,
        title=source.get("title") or "",
        language=source.get("language"),
        excerpt="",
        position_label="",
        raw_metadata=dict(metadata),
    )


def _normalize_expected_key(provider_kind: str, key: Any) -> str:
    if not isinstance(key, str) or not key.strip():
        raise FetchValidationError(
            "canonical_key_mismatch", "fetched document has no canonical key"
        )
    if provider_kind == VECTORSEARCH_PROVIDER_KIND:
        try:
            return normalize_canonical_key(key)
        except ValueError as exc:
            raise FetchValidationError(
                "canonical_key_mismatch", "fetched canonical key is invalid"
            ) from exc
    if provider_kind == WEB_EXTRACT_PROVIDER_KIND:
        try:
            return normalize_web_url(key)
        except ValueError as exc:
            raise FetchValidationError(
                "canonical_key_mismatch", "fetched canonical key is invalid"
            ) from exc
    return key.strip()


def _coerce_loader_result(
    result: Any, *, provider_kind: str, expected_canonical_key: str
) -> bytes:
    declared_key: Any = None
    raw = result
    if isinstance(result, FetchedDocument):
        declared_key = result.canonical_key
        raw = result.content
    elif isinstance(result, dict) and "canonical_key" in result and "content" in result:
        declared_key = result.get("canonical_key")
        raw = result.get("content")

    if declared_key is not None:
        expected = _normalize_expected_key(provider_kind, expected_canonical_key)
        actual = _normalize_expected_key(provider_kind, declared_key)
        if actual != expected:
            raise FetchValidationError(
                "canonical_key_mismatch",
                "fetched document canonical key does not match source",
            )

    if isinstance(raw, bytearray):
        raw = bytes(raw)
    elif isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not isinstance(raw, bytes):
        raise FetchValidationError(
            "invalid_fetch_result", "loader must return bytes or str"
        )
    return raw


def _validate_payload(payload: bytes, *, max_bytes: int) -> bytes:
    if len(payload) > max_bytes:
        raise FetchValidationError(
            "content_too_large",
            f"content is {len(payload)} bytes; limit is {max_bytes}",
        )
    if not payload:
        raise FetchValidationError("empty_content", "fetched content is empty")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FetchValidationError(
            "invalid_text_encoding", "fetched content is not valid UTF-8"
        ) from exc
    if _CONTROL_CHARS_RE.search(text):
        raise FetchValidationError(
            "invalid_content_type",
            "fetched content looks like binary data, not text",
        )
    if not text.strip():
        raise FetchValidationError(
            "empty_content", "fetched content has no text body"
        )
    return payload


def _fail_job_in_transaction(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    representation_id: str | None,
    code: str,
    message: str,
    now: str,
) -> None:
    if representation_id is not None:
        row = representations.get_representation(conn, representation_id)
        if (
            row is not None
            and row["fetch_status"] in representations.ACTIVE_FETCH_STATUSES
        ):
            representations.mark_failed(
                conn,
                representation_id,
                error_code=code,
                error_message=message,
                now=now,
            )
    conn.execute(
        "UPDATE notebook_fetch_jobs SET status = ?, error = ?, updated_at = ? "
        "WHERE job_id = ? AND status = ?",
        (
            JOB_STATUS_FAILED,
            f"{code}: {message}",
            now,
            job_id,
            JOB_STATUS_RUNNING,
        ),
    )


def _claim_job(
    job_id: str,
) -> tuple[str, dict, dict | None, str | None]:
    """Claim one queued job and its pending representation (single winner).

    Returns ``(state, job, source, representation_id)`` where state is
    ``claimed``, ``noop`` (job already running/done/failed), or ``failed``
    (claimed then failed before any loader ran, e.g. missing representation).
    """
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        job = _get_job(conn, job_id)
        if job is None:
            conn.rollback()
            raise FileNotFoundError(f"fetch job not found: {job_id}")
        if job["status"] != JOB_STATUS_QUEUED:
            conn.rollback()
            return "noop", job, None, None

        now = _now_iso()
        cursor = conn.execute(
            "UPDATE notebook_fetch_jobs SET status = ?, error = NULL, "
            "updated_at = ? WHERE job_id = ? AND status = ?",
            (JOB_STATUS_RUNNING, now, job_id, JOB_STATUS_QUEUED),
        )
        if cursor.rowcount != 1:
            conn.commit()
            current = _get_job(conn, job_id)
            return "noop", current or job, None, None

        active_rep = _active_representation(conn, job["source_id"])
        if active_rep is None:
            _fail_job_in_transaction(
                conn,
                job_id=job_id,
                representation_id=None,
                code="representation_missing",
                message="no active fetch representation for source",
                now=now,
            )
            conn.commit()
            failed = _get_job(conn, job_id)
            return "failed", failed or job, None, None

        representation_id = active_rep["representation_id"]
        claimed = representations.claim_for_fetch(conn, representation_id, now=now)
        if not claimed:
            _fail_job_in_transaction(
                conn,
                job_id=job_id,
                representation_id=None,
                code="fetch_already_claimed",
                message="fetch representation is already owned by another worker",
                now=now,
            )
            conn.commit()
            failed = _get_job(conn, job_id)
            return "failed", failed or job, None, None

        source = _get_source_row(conn, job["source_id"])
        if source is None:
            _fail_job_in_transaction(
                conn,
                job_id=job_id,
                representation_id=representation_id,
                code="source_missing",
                message="source no longer exists",
                now=now,
            )
            conn.commit()
            failed = _get_job(conn, job_id)
            return "failed", failed or job, None, None

        conn.commit()
        running = _get_job(conn, job_id)
        return "claimed", running or job, source, representation_id
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_success(
    job_id: str,
    representation_id: str,
    *,
    content_hash: str,
    content_rel_path: str,
) -> dict:
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = _now_iso()
        representations.mark_ready(
            conn,
            representation_id,
            content_hash=content_hash,
            content_rel_path=content_rel_path,
            fetched_at=now,
            now=now,
        )
        cursor = conn.execute(
            "UPDATE notebook_fetch_jobs SET status = ?, error = NULL, "
            "updated_at = ? WHERE job_id = ? AND status = ?",
            (JOB_STATUS_DONE, now, job_id, JOB_STATUS_RUNNING),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"fetch job {job_id!r} is no longer running")
        job = _get_job(conn, job_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    if job is None:
        raise RuntimeError("completed fetch job vanished")
    return job


def _finish_failure(
    job_id: str,
    representation_id: str,
    *,
    code: str,
    message: str,
) -> dict:
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _fail_job_in_transaction(
            conn,
            job_id=job_id,
            representation_id=representation_id,
            code=code,
            message=message,
            now=_now_iso(),
        )
        job = _get_job(conn, job_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    if job is None:
        raise RuntimeError("failed fetch job vanished")
    return job


def run_fetch(
    job_id: str,
    *,
    loader: Callable[[SourceCandidate], Any],
    allowed_url_prefixes: Iterable[str] | str | None = None,
    max_bytes: int | None = None,
) -> dict:
    """Run one queued fetch job with an injected *loader* and return the job.

    The loader receives a :class:`SourceCandidate` reconstructed exclusively
    from the stored Source row (canonical key, normalized URL, metadata) and
    returns the full-text bytes (``str`` is encoded as UTF-8, or a
    :class:`FetchedDocument` / mapping may carry an explicit canonical key to
    validate). The body is validated for size, UTF-8/text sanity, canonical key
    match, and SHA-256 before being written to the content store and published
    via the representation lifecycle. Expected fetch failures are recorded on
    the representation and job and returned as a failed job; they never
    unpublish an older ready representation.

    The loader is expected to complete within the stale-job lease used by
    :func:`recover_stale_fetches` (default 300 s); a loader that may run longer
    should call :func:`heartbeat_fetch_job` periodically (or recovery should
    be configured with a longer lease).
    """
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("job_id must be a non-empty string")
    job_id = job_id.strip()
    if not callable(loader):
        raise TypeError("loader must be callable")
    cap = MAX_FETCH_BYTES if max_bytes is None else max_bytes
    if isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if cap > MAX_FETCH_BYTES:
        raise ValueError(f"max_bytes must not exceed {MAX_FETCH_BYTES}")

    state, job, source, representation_id = _claim_job(job_id)
    if state != "claimed":
        return job
    assert source is not None and representation_id is not None

    try:
        candidate = _build_source_candidate(
            source, allowed_url_prefixes=allowed_url_prefixes
        )
        raw_result = loader(candidate)
        payload = _coerce_loader_result(
            raw_result,
            provider_kind=candidate.provider_kind,
            expected_canonical_key=candidate.canonical_key,
        )
        _validate_payload(payload, max_bytes=cap)
    except FetchValidationError as exc:
        return _finish_failure(
            job_id,
            representation_id,
            code=exc.code,
            message=exc.message,
        )
    except Exception as exc:  # provider/loader operational failure
        message = str(exc).strip()
        detail = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
        return _finish_failure(
            job_id,
            representation_id,
            code="provider_fetch_failed",
            message=detail,
        )

    try:
        stored = content_store.put_bytes(
            payload, suggest_name=f"{candidate.canonical_key}.txt"
        )
    except Exception as exc:
        message = str(exc).strip()
        detail = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
        return _finish_failure(
            job_id,
            representation_id,
            code="content_store_failed",
            message=detail,
        )

    expected_hash = hashlib.sha256(payload).hexdigest()
    if stored.get("content_hash") != expected_hash:
        return _finish_failure(
            job_id,
            representation_id,
            code="content_store_failed",
            message="content store returned an unexpected SHA-256 digest",
        )

    try:
        return _finish_success(
            job_id,
            representation_id,
            content_hash=stored["content_hash"],
            content_rel_path=stored["content_path"],
        )
    except Exception as exc:  # publish failure must not leave the job running
        message = str(exc).strip()
        detail = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
        try:
            return _finish_failure(
                job_id,
                representation_id,
                code="fetch_publish_failed",
                message=detail,
            )
        except Exception:
            raise exc from None
