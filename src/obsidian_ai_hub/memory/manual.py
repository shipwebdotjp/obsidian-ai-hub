from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.memory.models import (
    ALLOWED_INJECTION_MODES,
    ALLOWED_REVIEW_POLICIES,
    INJECTION_MODE_DEFAULT,
    MEMORY_COLUMNS,
    REVIEW_POLICY_DEFAULT,
    _validate_date_str,
    deserialize_memory,
    generate_memory_id,
    get_current_timestamp,
    normalize_content,
    normalize_memory_key,
    normalize_review_policy,
    normalize_stability,
    serialize_memory,
    validate_injection_mode_for_memory,
)
from obsidian_ai_hub.memory.projection import project_approved_memories
from obsidian_ai_hub.memory.store import (
    _attach_people_to_memories,
    get_memory,
    get_memory_events,
    log_memory_event,
    set_memory_people,
)
from obsidian_ai_hub.retrieval import memory_adapter as _retrieval_sync
from obsidian_ai_hub.utils.topics import normalize_topics

logger = logging.getLogger(__name__)

ALLOWED_KINDS = frozenset(
    {
        "preference",
        "decision_policy",
        "fact",
        "commitment",
        "pattern",
        "episode",
    }
)
ALLOWED_SCOPES = frozenset({"user", "person"})
JST = timezone(timedelta(hours=9))


class DuplicateMemoryError(Exception):
    """Raised when an active memory has the same normalized content."""

    def __init__(self, existing_memory_id: str, existing_status: str):
        super().__init__("同一内容の記憶が既に存在します")
        self.existing_memory_id = existing_memory_id
        self.existing_status = existing_status


class SourceNotExpiredError(Exception):
    """Raised when a successor source exists but is not expired."""

    def __init__(self, source_memory_id: str, status: str):
        super().__init__(
            f"後継元の記憶は expired ではありません (current status: {status})"
        )
        self.source_memory_id = source_memory_id
        self.status = status


class AlreadySupersededError(Exception):
    """Raised when a successor already exists for a superseded source."""

    def __init__(self, source_memory_id: str, successor_memory_id: Optional[str]):
        super().__init__("後継元の記憶は既に置換済みです")
        self.source_memory_id = source_memory_id
        self.successor_memory_id = successor_memory_id


def _normalize_tags(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise ValueError("tags must be a list of strings")
    seen: set[str] = set()
    tags: list[str] = []
    for value in raw:
        tag = value.strip()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        tags.append(tag)
        if len(tags) >= 10:
            break
    return tags


def _normalize_person_ids(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(pid, str) for pid in raw):
        raise ValueError("person_ids must be a list of person_id strings")
    seen: dict[str, None] = {}
    for pid in raw:
        value = pid.strip()
        if value:
            seen[value] = None
    return list(seen.keys())


def _fetch_source(cursor, source_memory_id: str) -> dict:
    cursor.execute(
        "SELECT * FROM memories WHERE memory_id = ?", (source_memory_id,)
    )
    row = cursor.fetchone()
    if row is None:
        raise LookupError(f"Memory not found: {source_memory_id}")
    return deserialize_memory(dict(row))


def _find_successor(cursor, source_memory_id: str) -> Optional[str]:
    cursor.execute(
        "SELECT memory_id FROM memories "
        "WHERE supersedes = ? AND status = 'approved' "
        "ORDER BY created_at DESC LIMIT 1",
        (source_memory_id,),
    )
    row = cursor.fetchone()
    return row["memory_id"] if row is not None else None


def _find_duplicate(
    cursor,
    *,
    content: str,
    scope: str,
    person_ids: list[str],
    exclude_memory_id: Optional[str] = None,
) -> Optional[dict]:
    target = normalize_content(content)
    if not target:
        return None

    cursor.execute(
        "SELECT * FROM memories WHERE status IN ('approved', 'candidate')"
    )
    rows = [deserialize_memory(dict(row)) for row in cursor.fetchall()]
    _attach_people_to_memories(cursor, rows)
    wanted_people = set(person_ids)

    for memory in rows:
        if memory.get("memory_id") == exclude_memory_id:
            continue
        if (memory.get("scope") or "user") != scope:
            continue
        if normalize_content(memory.get("content") or "") != target:
            continue
        if scope == "person":
            existing_people = {
                p.get("person_id")
                for p in (memory.get("people") or [])
                if isinstance(p, dict) and p.get("person_id")
            }
            if not (existing_people & wanted_people):
                continue
        return memory
    return None


def _find_key_warning(
    cursor,
    *,
    memory_key: str,
    scope: str,
    exclude_memory_id: Optional[str] = None,
) -> Optional[str]:
    if not memory_key:
        return None
    cursor.execute(
        "SELECT memory_id FROM memories "
        "WHERE status IN ('approved', 'candidate') "
        "AND scope = ? AND memory_key = ? "
        "AND memory_id != ? "
        "ORDER BY updated_at DESC LIMIT 1",
        (scope, memory_key, exclude_memory_id or ""),
    )
    row = cursor.fetchone()
    return row["memory_id"] if row is not None else None


def _validate_people(cursor, person_ids: list[str], scope: str) -> None:
    if scope == "person" and not person_ids:
        raise ValueError("Person memory must be associated with at least one person")
    if not person_ids:
        return
    placeholders = ", ".join("?" for _ in person_ids)
    cursor.execute(
        f"SELECT person_id FROM people WHERE person_id IN ({placeholders})",
        tuple(person_ids),
    )
    found = {row["person_id"] for row in cursor.fetchall()}
    missing = [pid for pid in person_ids if pid not in found]
    if missing:
        raise ValueError(f"Unknown person_id(s): {missing}")


def _build_memory(payload: dict) -> dict:
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    timestamp = get_current_timestamp()

    content = (payload.get("content") or "").strip()
    if not content:
        raise ValueError("content must be non-empty")

    kind = payload.get("kind")
    if kind not in ALLOWED_KINDS:
        raise ValueError(
            f"kind must be one of {sorted(ALLOWED_KINDS)}; got {kind!r}"
        )

    scope = payload.get("scope") or "user"
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"scope must be one of {sorted(ALLOWED_SCOPES)}")

    person_ids = _normalize_person_ids(payload.get("person_ids"))
    topics = normalize_topics(payload.get("topics") or [])
    tags = _normalize_tags(payload.get("tags"))
    memory_key = normalize_memory_key(payload.get("memory_key"))

    evidence = payload.get("evidence") or {}
    if not isinstance(evidence, dict):
        raise ValueError("evidence must be an object")
    quote = evidence.get("quote")
    observed_at = evidence.get("observed_at")
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("evidence.quote is required")
    if not isinstance(observed_at, str) or not observed_at.strip():
        raise ValueError("evidence.observed_at is required")
    observed_at = _validate_date_str(observed_at, "evidence.observed_at")
    if observed_at > today:
        raise ValueError("evidence.observed_at must not be in the future")

    raw_review_policy = payload.get("review_policy")
    if (
        raw_review_policy is not None
        and raw_review_policy not in ALLOWED_REVIEW_POLICIES
    ):
        raise ValueError(
            "review_policy must be one of "
            f"{sorted(ALLOWED_REVIEW_POLICIES)}; got {raw_review_policy!r}"
        )
    review_policy = normalize_review_policy(
        raw_review_policy, default=REVIEW_POLICY_DEFAULT
    )
    stability = normalize_stability(
        payload.get("stability"),
        default="stable" if review_policy == "permanent" else "tentative",
    )
    injection_mode = payload.get("injection_mode") or INJECTION_MODE_DEFAULT
    if injection_mode not in ALLOWED_INJECTION_MODES:
        raise ValueError(
            f"injection_mode must be one of {sorted(ALLOWED_INJECTION_MODES)}"
        )
    validate_injection_mode_for_memory(
        injection_mode, scope=scope, status="approved"
    )

    valid_from = _validate_date_str(
        payload.get("valid_from") or today, "valid_from"
    )

    valid_until = payload.get("valid_until")
    review_due_at = payload.get("review_due_at")
    if isinstance(valid_until, str) and not valid_until.strip():
        valid_until = None
    if isinstance(review_due_at, str) and not review_due_at.strip():
        review_due_at = None
    if valid_until is not None:
        valid_until = _validate_date_str(valid_until, "valid_until")
    if review_due_at is not None:
        review_due_at = _validate_date_str(review_due_at, "review_due_at")

    if review_policy == "permanent":
        if valid_until is not None or review_due_at is not None:
            raise ValueError(
                "permanent memories must not have valid_until or review_due_at"
            )
    else:
        if valid_until is not None and valid_until <= today:
            raise ValueError("valid_until must be in the future")
        if review_due_at is None:
            default_base = now
            valid_from_dt = datetime.strptime(valid_from, "%Y-%m-%d").replace(
                tzinfo=JST
            )
            if valid_from_dt > default_base:
                default_base = valid_from_dt
            review_due_at = (default_base + timedelta(days=180)).strftime(
                "%Y-%m-%d"
            )
        elif review_due_at <= today:
            raise ValueError("review_due_at must be in the future")

    if valid_until is not None and valid_from > valid_until:
        raise ValueError("valid_from must be on or before valid_until")
    if review_due_at is not None and valid_from > review_due_at:
        raise ValueError("valid_from must be on or before review_due_at")

    memory_id = generate_memory_id(today)
    evidence_path = evidence.get("path") or f"manual://{memory_id}"

    provenance = {
        "extraction_method": "manual",
        "created_via": "web",
    }

    memory = {
        "schema_version": 1,
        "memory_id": memory_id,
        "status": "approved",
        "kind": kind,
        "memory_key": memory_key,
        "content": content,
        "topics": topics,
        "tags": tags,
        "evidence": [
            {
                "path": evidence_path,
                "quote": quote.strip(),
                "observed_at": observed_at,
            }
        ],
        "valid_from": valid_from,
        "valid_until": valid_until,
        "review_due_at": review_due_at,
        "review_policy": review_policy,
        "stability": stability,
        "sensitivity": payload.get("sensitivity") or "personal",
        "extraction_confidence": 1.0,
        "supersedes": None,
        "contradicts": [],
        "provenance": provenance,
        "created_at": timestamp,
        "updated_at": timestamp,
        "reviewed_by": "user",
        "reviewed_at": timestamp,
        "dedup_suggestions": None,
        "dedup_assessment": None,
        "scope": scope,
        "injection_mode": injection_mode,
    }
    return {
        "memory": memory,
        "person_ids": person_ids,
        "observed_at": observed_at,
        "review_policy": review_policy,
        "valid_from": valid_from,
    }


def _predecessor_until(valid_from: str) -> str:
    return (
        datetime.strptime(valid_from, "%Y-%m-%d") - timedelta(days=1)
    ).strftime("%Y-%m-%d")


def create_memory(payload: dict) -> dict:
    """Create an explicitly approved memory, optionally as a successor.

    The DB rows, events, people links and retrieval catalog are written in one
    ``BEGIN IMMEDIATE`` transaction. Chroma is prepared before the DB writes
    and restored on failure, matching the retrieval adapter contract.
    """
    built = _build_memory(payload)
    memory = built["memory"]
    person_ids = built["person_ids"]
    memory_id = memory["memory_id"]
    source_memory_id = payload.get("supersedes_memory_id")
    if source_memory_id is not None and not isinstance(source_memory_id, str):
        raise ValueError("supersedes_memory_id must be a string")

    conn = get_db_connection()
    prepared: dict[str, dict] | None = None
    old_snapshots: dict[str, dict | None] = {memory_id: None}
    try:
        cursor = conn.cursor()
        conn.execute("BEGIN IMMEDIATE")
        _validate_people(cursor, person_ids, memory["scope"])

        source: Optional[dict] = None
        if source_memory_id:
            source = _fetch_source(cursor, source_memory_id)
            if source.get("status") == "superseded":
                raise AlreadySupersededError(
                    source_memory_id, _find_successor(cursor, source_memory_id)
                )
            if source.get("status") != "expired":
                raise SourceNotExpiredError(
                    source_memory_id, str(source.get("status"))
                )
            source_scope = source.get("scope") or "user"
            if source_scope != memory["scope"]:
                raise ValueError(
                    "successor scope must match the source memory scope"
                )
            source_valid_from = source.get("valid_from")
            if source_valid_from and built["valid_from"] <= source_valid_from:
                raise ValueError(
                    "valid_from must be strictly after the source valid_from"
                )

            source_after = dict(source)
            source_after["status"] = "superseded"
            source_after["updated_at"] = get_current_timestamp()
            before_until = source.get("valid_until")
            predecessor_until = _predecessor_until(built["valid_from"])
            if before_until is None or before_until > predecessor_until:
                source_after["valid_until"] = predecessor_until
            else:
                source_after["valid_until"] = before_until
            memory["supersedes"] = source_memory_id
            memory["provenance"]["source_memory_id"] = source_memory_id
            old_snapshots[source_memory_id] = source
        else:
            source_after = None
            predecessor_until = None
            before_until = None

        duplicate = _find_duplicate(
            cursor,
            content=memory["content"],
            scope=memory["scope"],
            person_ids=person_ids,
            exclude_memory_id=source_memory_id,
        )
        if duplicate is not None:
            raise DuplicateMemoryError(
                duplicate["memory_id"], str(duplicate.get("status"))
            )

        warnings: list[str] = []
        key_warning = _find_key_warning(
            cursor,
            memory_key=memory["memory_key"],
            scope=memory["scope"],
            exclude_memory_id=source_memory_id,
        )
        if key_warning:
            warnings.append(
                f"同じ memory_key の既存記憶があります: {key_warning}"
            )

        states: dict[str, dict | None] = {memory_id: memory}
        if source_memory_id:
            states[source_memory_id] = None
        try:
            prepared = _retrieval_sync.prepare_many(states)
        except Exception:
            if source_memory_id:
                _retrieval_sync.restore_many(
                    {memory_id: None, source_memory_id: source}
                )
            else:
                _retrieval_sync.restore_many({memory_id: None})
            raise

        try:
            with conn:
                db_row = serialize_memory(memory)
                columns = ", ".join(MEMORY_COLUMNS)
                placeholders = ", ".join("?" for _ in MEMORY_COLUMNS)
                conn.execute(
                    f"INSERT INTO memories ({columns}) VALUES ({placeholders})",
                    tuple(db_row.get(col) for col in MEMORY_COLUMNS),
                )
                log_memory_event(
                    event_type="created",
                    memory_id=memory_id,
                    previous_status=None,
                    new_status="approved",
                    changes=(
                        {"supersedes": source_memory_id}
                        if source_memory_id
                        else None
                    ),
                    reason="手動操作: 明示的なメモリ作成",
                    conn=conn,
                    actor="user",
                )
                set_memory_people(memory_id, person_ids, conn=conn)

                if source_after is not None and source_memory_id:
                    source_row = serialize_memory(source_after)
                    set_clause = ", ".join(
                        f"{col} = ?"
                        for col in MEMORY_COLUMNS
                        if col != "memory_id"
                    )
                    values = [
                        source_row.get(col)
                        for col in MEMORY_COLUMNS
                        if col != "memory_id"
                    ] + [source_memory_id]
                    conn.execute(
                        f"UPDATE memories SET {set_clause} WHERE memory_id = ?",
                        values,
                    )
                    log_memory_event(
                        event_type="superseded",
                        memory_id=source_memory_id,
                        previous_status="expired",
                        new_status="superseded",
                        changes={
                            "superseded_by": memory_id,
                            "valid_until": {
                                "before": before_until,
                                "after": source_after.get("valid_until"),
                            },
                        },
                        reason=f"手動操作: {memory_id} を後継として作成",
                        conn=conn,
                        actor="user",
                    )

                _retrieval_sync.apply_many_catalog_write(conn, prepared)
        except Exception:
            _retrieval_sync.restore_many(old_snapshots)
            raise
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()

    project_approved_memories()
    detail = get_memory(memory_id)
    if detail is None:
        raise LookupError(f"Memory not found after creation: {memory_id}")
    detail["events"] = get_memory_events(memory_id)
    detail["warnings"] = warnings
    return detail
