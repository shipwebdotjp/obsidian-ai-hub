from typing import Optional

from obsidian_ai_hub import memory
from obsidian_ai_hub.memory.manual import (  # noqa: F401 - re-exported for routes
    AlreadySupersededError,
    DuplicateMemoryError,
    SourceNotExpiredError,
)
from obsidian_ai_hub.web import schemas


def create_memory(payload: dict) -> dict:
    return memory.create_memory(payload)


def list_memories(
    status: Optional[str] = None,
    kind: Optional[str] = None,
    topic: Optional[str] = None,
    q: Optional[str] = None,
    person_id: Optional[str] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> dict:
    rows = memory.load_all_memories()
    out = []
    for r in rows:
        if status and r.get("status") != status:
            continue
        if kind and r.get("kind") != kind:
            continue
        if topic and topic not in (r.get("topics") or []):
            continue
        if person_id:
            p_ids = [p.get("person_id") for p in (r.get("people") or []) if isinstance(p, dict)]
            if person_id not in p_ids:
                continue
        if q:
            target = (r.get("content") or "") + " " + " ".join(r.get("tags") or [])
            if q.lower() not in target.lower():
                continue
        out.append(r)

    out.sort(
        key=lambda r: (r.get("created_at") or "", r.get("memory_id") or ""),
        reverse=True,
    )
    total = len(out)
    if offset > 0:
        out = out[offset:]
    if limit is not None:
        out = out[:limit]
    return {"items": out, "total": total}


def get_memory(memory_id: str) -> Optional[dict]:
    return memory.get_memory(memory_id)


def get_events(memory_id: str) -> list[dict]:
    return memory.get_memory_events(memory_id)


REVIEW_ACTIONS = schemas.ALLOWED_ACTIONS | {"edit"}


def review_memory(
    memory_id: str, action: str, new_content: Optional[str] = None
) -> dict:
    if action not in REVIEW_ACTIONS:
        raise ValueError("action must be approve/reject/edit")
    if action == "edit" and not (new_content and new_content.strip()):
        raise ValueError("new_content is required for edit action")

    if action == "edit":
        payload = {"content": new_content}
        result = memory.update_memory_fields(memory_id, payload)
        if not result["found"]:
            raise LookupError(memory_id)
        return result["memory"]
    ok = memory.review_memory(memory_id, action, new_content)
    if not ok:
        raise LookupError(memory_id)
    return get_memory(memory_id)


def update_memory(memory_id: str, fields: dict) -> dict:
    return memory.update_memory_fields(memory_id, fields)


def batch_review(memory_ids: list[str], action: str) -> dict:
    if action not in schemas.ALLOWED_ACTIONS:
        raise ValueError("action must be approve/reject")
    return memory.batch_review_memories(memory_ids, action)


def resolve_memory(
    candidate_id: str,
    action: str,
    target_memory_id: str,
    integrated_content: Optional[str] = None,
    switch_date: Optional[str] = None,
) -> tuple[dict, Optional[dict]]:
    return memory.resolve_memory(
        candidate_id,
        action,
        target_memory_id,
        integrated_content=integrated_content,
        switch_date=switch_date,
    )


def delete_memory(memory_id: str) -> dict:
    return memory.delete_memory(memory_id)


def batch_delete(memory_ids: list[str]) -> dict:
    return memory.batch_delete_memories(memory_ids)


def get_memory_options() -> dict:
    from obsidian_ai_hub.utils.topics import TOPIC_ENUM

    kinds_order = [
        "preference",
        "decision_policy",
        "fact",
        "commitment",
        "pattern",
        "episode",
    ]
    kinds = [k for k in kinds_order if k in schemas.ALLOWED_KINDS]
    for k in sorted(list(schemas.ALLOWED_KINDS)):
        if k not in kinds_order:
            kinds.append(k)
    return {"kinds": kinds, "topics": list(TOPIC_ENUM)}


def render_copilot_profile() -> list[str]:
    return memory.render_copilot_profile()


def reassess_candidate_memory(memory_id: str) -> dict:
    return memory.reassess_candidate_memory(memory_id)


def renew_memory(memory_id: str, payload: dict) -> dict:
    return memory.renew_memory(memory_id, payload)
