"""Extract long-term memory candidates from LINE conversation bundles.

Scope is decided by ``claim_type``, never by the model:

* ``self_fact`` / ``relational_fact`` / ``environment_fact`` -> ``user``
* ``other_person_fact`` -> ``person``

Evidence rules keep hearsay from becoming self-description: a ``self_fact``
needs at least one ``side='me'`` quote, and a ``relational_fact`` must name the
speaker it is attributing the claim to. Third-party-only claims are kept but
their confidence is capped.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import sqlite3
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line.ingest import load_bundle_messages
from obsidian_ai_hub.line.candidates import format_conversation, line_ref, validate_evidence
from obsidian_ai_hub.line.identity import confirmed_people_in_room
from obsidian_ai_hub.memory.models import (
    MEMORY_COLUMNS,
    generate_memory_id,
    get_current_timestamp,
    normalize_content,
    normalize_stability,
    serialize_memory,
)
from obsidian_ai_hub.memory.store import log_memory_event
from obsidian_ai_hub.utils import config, llm_client, prompt
from obsidian_ai_hub.utils.topics import TOPIC_ENUM, normalize_topics

logger = logging.getLogger(__name__)

PROMPT_PATH = config.BASE_DIR / "config" / "prompts" / "line_memory_extract.md"
ALLOWED_CLAIM_TYPES = {
    "self_fact",
    "relational_fact",
    "environment_fact",
    "other_person_fact",
}
ALLOWED_KINDS = {"fact", "preference", "pattern", "commitment", "episode"}
USER_SCOPE_CLAIMS = {"self_fact", "relational_fact", "environment_fact"}
MAX_CONTENT = 1000
THEM_ONLY_CONFIDENCE_CAP = 0.85


def extract_memories_for_bundle(
    bundle_id: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
    dry_run: bool = False,
    existing_memories: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    try:
        bundle = bundle_store.get_bundle(bundle_id, conn=conn)
        messages = load_bundle_messages(bundle_id, conn=conn)
        if not messages:
            if not dry_run:
                bundle_store.mark_incomplete(bundle_id, conn=conn)
            return {"bundle_id": bundle_id, "created": 0, "skipped": "no_messages"}

        room_people = confirmed_people_in_room(bundle["room_key"], conn=conn)
        confirmed_ids = {p["person_id"] for p in room_people}
        if not confirmed_ids:
            if not dry_run:
                bundle_store.mark_incomplete(bundle_id, conn=conn)
            return {"bundle_id": bundle_id, "created": 0, "skipped": "no_confirmed_people"}
        if bundle_store.make_person_set_hash(
            confirmed_ids
        ) != bundle["person_set_hash"]:
            if dry_run:
                return {
                    "bundle_id": bundle_id,
                    "created": 0,
                    "skipped": "people_changed",
                }
            bundle = bundle_store.update_bundle_people(
                bundle_id, room_people, conn=conn
            )

        messages_by_key = {m["message_key"]: m for m in messages}
        existing = (
            existing_memories
            if existing_memories is not None
            else _load_existing_memories(conn)
        )

        rendered = prompt.render_prompt(
            PROMPT_PATH,
            {
                "CONFIRMED_PEOPLE": json.dumps(room_people, ensure_ascii=False, indent=2),
                "ROOM_NAME": bundle["room_display_name"],
                "PERIOD_START": bundle["period_start"],
                "PERIOD_END": bundle["period_end"],
                "COVERAGE_NOTE": _coverage_note(bundle),
                "EXISTING_MEMORIES": json.dumps(
                    _render_existing(existing), ensure_ascii=False, indent=2
                ),
                "CONVERSATION": format_conversation(messages),
                "TOPIC_CANDIDATES": json.dumps(TOPIC_ENUM, ensure_ascii=False),
            },
        )

        response = llm_client.generate_llm_response(
            provider=config.MEMORY_EXTRACTOR_PROVIDER,
            model=config.MEMORY_EXTRACTOR_MODEL,
            prompt=rendered,
            max_tokens=32000,
            temperature=0.1,
        )
        items = _parse_json_array(response)

        built: list[dict[str, Any]] = []
        seen: list[dict[str, Any]] = []
        for item in items:
            candidate = _build_candidate(
                item,
                bundle=bundle,
                messages_by_key=messages_by_key,
                confirmed_ids=confirmed_ids,
            )
            if candidate is None:
                continue
            if _is_duplicate(candidate, existing) or _is_duplicate(candidate, seen):
                continue
            built.append(candidate)
            seen.append(
                {
                    "scope": candidate["scope"],
                    "content": candidate["content"],
                    "person_ids": [p["person_id"] for p in candidate["people"]],
                }
            )

        if dry_run:
            return {
                "bundle_id": bundle_id,
                "created": len(built),
                "candidates": built,
            }

        if not built:
            bundle_store.mark_memories_processed(bundle_id, conn=conn)
            return {"bundle_id": bundle_id, "created": 0}

        timestamp = get_current_timestamp()
        memory_ids: list[str] = []
        with conn:
            for candidate in built:
                candidate["created_at"] = timestamp
                candidate["updated_at"] = timestamp
                db_row = serialize_memory(candidate)
                columns = ", ".join(MEMORY_COLUMNS)
                placeholders = ", ".join("?" for _ in MEMORY_COLUMNS)
                conn.execute(
                    f"INSERT INTO memories ({columns}) VALUES ({placeholders})",
                    tuple(db_row.get(col) for col in MEMORY_COLUMNS),
                )
                for person in candidate["people"]:
                    conn.execute(
                        """
                        INSERT INTO memory_people (memory_id, person_id, created_at)
                        VALUES (?, ?, ?)
                        """,
                        (candidate["memory_id"], person["person_id"], timestamp),
                    )
                log_memory_event(
                    event_type="created",
                    memory_id=candidate["memory_id"],
                    previous_status=None,
                    new_status="candidate",
                    conn=conn,
                    actor="system",
                )
                memory_ids.append(candidate["memory_id"])

        bundle_store.mark_memories_processed(bundle_id, conn=conn)
        return {
            "bundle_id": bundle_id,
            "created": len(memory_ids),
            "memory_ids": memory_ids,
            "created_items": [
                {
                    "scope": c["scope"],
                    "content": c["content"],
                    "person_ids": [p["person_id"] for p in c["people"]],
                }
                for c in built
            ],
        }
    finally:
        if close_conn:
            conn.close()


def _extract_memories_for_pending(
    pending: list[dict[str, Any]],
    *,
    conn: sqlite3.Connection,
    dry_run: bool,
) -> dict[str, Any]:
    existing = _load_existing_memories(conn)
    results: list[dict[str, Any]] = []
    for bundle in pending:
        result = extract_memories_for_bundle(
            bundle["bundle_id"],
            conn=conn,
            dry_run=dry_run,
            existing_memories=existing,
        )
        results.append(result)
        if not dry_run:
            existing.extend(result.get("created_items") or [])
    created = sum(r.get("created", 0) for r in results)
    if created and not dry_run:
        try:
            from obsidian_ai_hub.memory.consolidation import (
                consolidate_candidate_proposals,
            )

            consolidate_candidate_proposals()
        except Exception:
            logger.exception("Candidate consolidation failed after LINE extraction")
    return {
        "bundles": len(pending),
        "created": created,
        "dry_run": dry_run,
    }


def extract_memories_for_person(
    person_id: str,
    *,
    room_keys: Optional[list[str]] = None,
    limit: Optional[int] = None,
    dry_run: bool = False,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    period_months: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Process every memory-pending bundle for one person, then consolidate once."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        pending = bundle_store.pending_bundles(
            person_id=person_id,
            room_keys=room_keys,
            stage="memories",
            limit=limit,
            closed_before=closed_before,
            since=since,
            until=until,
            period_months=period_months,
            conn=conn,
        )
        result = _extract_memories_for_pending(
            pending, conn=conn, dry_run=dry_run
        )
        return {"person_id": person_id, **result}
    finally:
        if close_conn:
            conn.close()


def extract_memories_for_rooms(
    room_keys: list[str],
    *,
    limit: Optional[int] = None,
    dry_run: bool = False,
    closed_before: Optional[dt.date] = None,
    since: Optional[dt.date] = None,
    until: Optional[dt.date] = None,
    period_months: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> dict[str, Any]:
    """Process every memory-pending room bundle, then consolidate once."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True
    try:
        rooms = sorted(set(room_keys))
        if not rooms:
            return {
                "room_keys": [],
                "bundles": 0,
                "created": 0,
                "dry_run": dry_run,
            }
        pending = bundle_store.pending_bundles(
            room_keys=rooms,
            stage="memories",
            limit=limit,
            closed_before=closed_before,
            since=since,
            until=until,
            period_months=period_months,
            conn=conn,
        )
        result = _extract_memories_for_pending(
            pending, conn=conn, dry_run=dry_run
        )
        return {"room_keys": rooms, **result}
    finally:
        if close_conn:
            conn.close()


def _build_candidate(
    item: Any,
    *,
    bundle: dict[str, Any],
    messages_by_key: dict[str, dict[str, Any]],
    confirmed_ids: set[str],
) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None

    claim_type = str(item.get("claim_type") or "").strip()
    if claim_type not in ALLOWED_CLAIM_TYPES:
        return None

    kind = str(item.get("kind") or "").strip()
    if kind not in ALLOWED_KINDS:
        kind = "fact"

    content = str(item.get("content") or "").strip()
    if not content or len(content) > MAX_CONTENT:
        return None

    evidence = validate_evidence(item.get("evidence"), messages_by_key)
    if not evidence:
        return None

    me_evidence = [e for e in evidence if e.get("side") == "me"]
    them_evidence = [e for e in evidence if e.get("side") == "them"]

    if claim_type == "self_fact" and not me_evidence:
        return None
    if claim_type == "relational_fact":
        if not them_evidence:
            return None
        if not any(
            _normalize(e.get("sender_name")) and _normalize(e.get("sender_name")) in _normalize(content)
            for e in them_evidence
        ):
            return None
    if kind == "pattern":
        dates = {str(e.get("sent_at") or "")[:10] for e in evidence}
        if len({d for d in dates if d}) < 2:
            return None

    requested_people = [
        p
        for p in (item.get("person_ids") or [])
        if isinstance(p, str) and p in confirmed_ids
    ]
    scope = "person" if claim_type == "other_person_fact" else "user"
    if scope == "person":
        if not requested_people:
            # Never attach a third-party fact to the conversation partner just
            # because the model omitted or invented the person id.
            return None
        people = [{"person_id": p, "display_name": ""} for p in dict.fromkeys(requested_people)]
    else:
        people = [
            {"person_id": p, "display_name": ""}
            for p in dict.fromkeys(requested_people)
        ]

    confidence = _confidence(item.get("extraction_confidence"))
    if not me_evidence and claim_type in USER_SCOPE_CLAIMS:
        confidence = min(confidence, THEM_ONLY_CONFIDENCE_CAP)

    observed_dates = sorted(
        {str(e.get("sent_at") or "")[:10] for e in evidence if e.get("sent_at")}
    )
    valid_from = str(item.get("valid_from") or (observed_dates[0] if observed_dates else bundle["period_start"]))[:10]

    memory_key = _memory_key(item.get("memory_key"), kind, content)
    timestamp = get_current_timestamp()

    return {
        "schema_version": 1,
        "memory_id": generate_memory_id(
            observed_dates[0] if observed_dates else bundle["period_start"]
        ),
        "status": "candidate",
        "scope": scope,
        "kind": kind,
        "memory_key": memory_key,
        "content": content,
        "topics": normalize_topics(item.get("topics", [])),
        "tags": [
            str(t) for t in (item.get("tags") or []) if isinstance(t, str)
        ][:10],
        "evidence": [
            {
                "path": line_ref(bundle["room_key"], e["message_key"]),
                "quote": e["quote"],
                "observed_at": str(e.get("sent_at") or "")[:10],
            }
            for e in evidence
        ],
        "valid_from": valid_from,
        "valid_until": item.get("valid_until"),
        "review_due_at": None,
        "review_policy": "scheduled",
        "injection_mode": "relevant",
        "stability": normalize_stability(item.get("stability"), default="tentative"),
        "sensitivity": str(item.get("sensitivity") or "personal"),
        "extraction_confidence": confidence,
        "supersedes": None,
        "contradicts": [],
        "provenance": {
            "extraction_method": "line_bundle",
            "prompt_version": "line-memory-extract-v1",
            "model": f"{config.MEMORY_EXTRACTOR_PROVIDER}:{config.MEMORY_EXTRACTOR_MODEL}",
            "bundle_id": bundle["bundle_id"],
            "room_key": bundle["room_key"],
            "period_start": bundle["period_start"],
            "period_end": bundle["period_end"],
            "claim_type": claim_type,
            "has_self_evidence": bool(me_evidence),
        },
        "created_at": timestamp,
        "updated_at": timestamp,
        "reviewed_by": None,
        "reviewed_at": None,
        "dedup_suggestions": None,
        "dedup_assessment": None,
        "people": people,
    }


def _load_existing_memories(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT m.memory_id, m.scope, m.status, m.content,
               GROUP_CONCAT(mp.person_id) AS people
        FROM memories m
        LEFT JOIN memory_people mp ON mp.memory_id = m.memory_id
        WHERE m.status IN ('approved', 'candidate')
        GROUP BY m.memory_id
        ORDER BY m.updated_at DESC, m.memory_id
        """
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        result.append(
            {
                "memory_id": row["memory_id"],
                "scope": row["scope"] or "user",
                "status": row["status"],
                "content": row["content"] or "",
                "person_ids": (row["people"] or "").split(",") if row["people"] else [],
            }
        )
    return result


def _render_existing(existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "memory_id": m["memory_id"],
            "scope": m["scope"],
            "content": m["content"],
        }
        for m in existing[:40]
    ]


def _is_duplicate(candidate: dict[str, Any], existing: list[dict[str, Any]]) -> bool:
    target = normalize_content(candidate["content"])
    if not target:
        return True
    candidate_people = {p["person_id"] for p in candidate["people"]}
    for memory in existing:
        if memory["scope"] != candidate["scope"]:
            continue
        if normalize_content(memory["content"]) != target:
            continue
        if candidate["scope"] == "person" and not (candidate_people & set(memory["person_ids"])):
            continue
        return True
    return False


def _memory_key(raw: Any, kind: str, content: str) -> str:
    if isinstance(raw, str) and raw.strip():
        key = re.sub(r"[^a-z0-9-]+", "-", raw.strip().lower()).strip("-")
        if key:
            return key[:64]
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:8]
    return f"line-{kind}-{digest}"


def _confidence(raw: Any) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.85
    return max(0.0, min(1.0, value))


def _normalize(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _coverage_note(bundle: dict[str, Any]) -> str:
    start = bundle.get("covered_start") or "不明"
    end = bundle.get("covered_end") or "不明"
    return (
        f"この部屋のエクスポートが実際に覆っている範囲は {start} 〜 {end} です。"
        "範囲外の期間について『発言が無かった』と解釈しないでください。"
    )


def _parse_json_array(response: str) -> list[dict[str, Any]]:
    cleaned = response.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1])
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.error("Failed to decode LINE memory JSON: %s", exc)
        raise ValueError(f"Invalid JSON response from LINE memory extraction: {exc}") from exc
    if not isinstance(data, list):
        raise ValueError("LINE memory extraction must return a JSON array")
    return [item for item in data if isinstance(item, dict)]
