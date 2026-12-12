"""Long-term memory candidates proposed by agents outside the Hub.

The Hub's own agents propose memories from a Run (``trusted_ctx`` with
agent/session/run/message IDs). An external coding agent has none of those, so
it gets its own provenance shape instead of a fabricated Run.

Candidates created here are still ``candidate``: they stay invisible to search
until a human approves them through the existing HITL review flow.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.memory.agent_tools import ALLOWED_KINDS, insert_memory_candidate
from obsidian_ai_hub.memory.models import generate_memory_id, get_current_timestamp
from obsidian_ai_hub.utils.topics import normalize_keywords, normalize_topics

JST = ZoneInfo("Asia/Tokyo")

_ID_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def _today(now: Optional[datetime] = None) -> str:
    current = now or datetime.now(JST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=JST)
    return current.astimezone(JST).date().isoformat()


def create_external_memory_candidate(
    *,
    content: str,
    kind: str,
    client: str,
    session_id: Optional[str] = None,
    topics: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    rationale: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Create a memory candidate on behalf of an external agent."""
    if not content or not content.strip():
        raise ValueError("content must be a non-empty string")
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"kind must be one of {sorted(ALLOWED_KINDS)}; got {kind!r}")
    if not client or not client.strip():
        raise ValueError("client must be a non-empty string")
    if not _ID_PATTERN.fullmatch(client.strip()):
        raise ValueError("client contains unsupported characters")
    if session_id is not None:
        session_id = session_id.strip() or None
        if session_id is not None and not _ID_PATTERN.fullmatch(session_id):
            raise ValueError("session_id contains unsupported characters")

    today = _today(now)
    path = f"external://{client.strip()}"
    if session_id:
        path = f"{path}/sessions/{session_id}"

    evidence = [{"path": path, "quote": "", "observed_at": today}]
    provenance: Dict[str, Any] = {
        "extraction_method": "external_agent",
        "prompt_version": "external-propose-v1",
        "client": client.strip(),
    }
    if session_id:
        provenance["session_id"] = session_id
    if rationale and rationale.strip():
        provenance["rationale"] = rationale.strip()[:1000]

    timestamp = get_current_timestamp()
    candidate: Dict[str, Any] = {
        "schema_version": 1,
        "memory_id": generate_memory_id(today),
        "status": "candidate",
        "kind": kind,
        "memory_key": "",
        "content": content.strip(),
        "topics": normalize_topics(topics or []),
        "tags": normalize_keywords(tags),
        "evidence": evidence,
        "valid_from": today,
        "valid_until": None,
        "review_due_at": None,
        "stability": "tentative",
        "sensitivity": "personal",
        "extraction_confidence": 0.9,
        "supersedes": None,
        "contradicts": [],
        "provenance": provenance,
        "created_at": timestamp,
        "updated_at": timestamp,
        "reviewed_by": None,
        "reviewed_at": None,
        "dedup_suggestions": None,
        "dedup_assessment": None,
    }

    result = insert_memory_candidate(candidate, actor="external")
    if "error" in result:
        return {
            "status": "duplicate",
            "memory_id": result.get("existing_memory_id"),
            "existing_status": result.get("existing_status"),
            "message": result["error"],
        }
    return {
        "status": "created",
        "memory_id": result["memory_id"],
        "message": result["message"],
    }
