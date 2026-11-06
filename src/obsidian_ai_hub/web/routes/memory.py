import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from obsidian_ai_hub.memory.models import DedupReassessmentRequiredError
from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/memories", response_model=schemas.MemoryDetail, status_code=201
)
def create_memory(
    body: schemas.MemoryCreateRequest, _=Depends(require_bearer_token)
):
    try:
        return service.create_memory(body.model_dump(exclude_unset=False))
    except service.DuplicateMemoryError as e:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_memory",
                "message": str(e),
                "existing_memory_id": e.existing_memory_id,
                "existing_status": e.existing_status,
            },
        )
    except service.SourceNotExpiredError as e:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "source_not_expired",
                "message": str(e),
                "source_memory_id": e.source_memory_id,
                "source_status": e.status,
            },
        )
    except service.AlreadySupersededError as e:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "already_superseded",
                "message": str(e),
                "source_memory_id": e.source_memory_id,
                "successor_memory_id": e.successor_memory_id,
            },
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/memories", response_model=schemas.MemoryListResponse)
def list_memories(
    status_filter: Optional[str] = Query(None, alias="status"),
    kind: Optional[str] = None,
    topic: Optional[str] = None,
    q: Optional[str] = None,
    person_id: Optional[str] = None,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _=Depends(require_bearer_token),
):
    if status_filter and status_filter not in schemas.ALLOWED_STATUS:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of {sorted(schemas.ALLOWED_STATUS)}",
        )
    page = service.list_memories(
        status=status_filter,
        kind=kind,
        topic=topic,
        q=q,
        person_id=person_id,
        limit=limit,
        offset=offset,
    )
    return schemas.MemoryListResponse(items=page["items"], total=page["total"])


@router.get("/memories/{memory_id}", response_model=schemas.MemoryDetail)
def get_memory(memory_id: str, _=Depends(require_bearer_token)):
    m = service.get_memory(memory_id)
    if m is None:
        raise HTTPException(status_code=404, detail="memory not found")
    events = service.get_events(memory_id)
    detail = dict(m)
    detail["events"] = events
    return detail


@router.post("/memories/{memory_id}/review", response_model=schemas.ReviewResponse)
def review_memory(
    memory_id: str, body: schemas.ReviewRequest, _=Depends(require_bearer_token)
):
    try:
        result = service.review_memory(memory_id, body.action, body.new_content)
    except LookupError:
        raise HTTPException(status_code=404, detail="memory not found")
    except ValueError as e:
        logger.warning("review validation error for %s: %s", memory_id, e)
        raise HTTPException(status_code=400, detail="invalid review request")
    return {"memory": result}


@router.post("/memories/{memory_id}/edit", response_model=schemas.UpdateResponse)
def edit_memory(
    memory_id: str, body: schemas.EditRequest, _=Depends(require_bearer_token)
):
    payload = body.model_dump(exclude_none=True)
    if not payload:
        raise HTTPException(status_code=400, detail="no editable fields provided")
    try:
        result = service.update_memory(memory_id, payload)
    except ValueError as e:
        logger.warning("edit validation error for %s: %s", memory_id, e)
        raise HTTPException(status_code=400, detail="invalid edit request")
    if not result.get("found"):
        raise HTTPException(status_code=404, detail="memory not found")
    return result


@router.post("/memories/batch-review", response_model=schemas.BatchReviewResponse)
def batch_review(
    body: schemas.BatchReviewRequest, _=Depends(require_bearer_token)
):
    if not body.memory_ids:
        raise HTTPException(status_code=400, detail="memory_ids must not be empty")
    try:
        return service.batch_review(body.memory_ids, body.action)
    except ValueError as e:
        logger.warning("batch review validation error: %s", e)
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/memories/{memory_id}/reassess", response_model=schemas.MemoryDetail)
def reassess_memory(memory_id: str, _=Depends(require_bearer_token)):
    try:
        return service.reassess_candidate_memory(memory_id)
    except service.ReassessConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/memories/{memory_id}/renew", response_model=schemas.MemoryDetail)
def renew_memory(
    memory_id: str,
    body: schemas.RenewRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.renew_memory(memory_id, body.model_dump(exclude_unset=True))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/memories/{candidate_id}/resolve", response_model=schemas.ResolveResponse)
def resolve_memory(
    candidate_id: str,
    body: schemas.ResolveRequest,
    _=Depends(require_bearer_token),
):
    try:
        cand, target = service.resolve_memory(
            candidate_id,
            body.action,
            body.target_memory_id,
            integrated_content=body.integrated_content,
            switch_date=body.switch_date,
        )
        return {"candidate": cand, "target": target}
    except DedupReassessmentRequiredError as e:
        logger.warning("dedup reassessment required for candidate %s: %s", candidate_id, e)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "dedup_reassessment_required",
                "message": str(e),
            },
        )
    except ValueError as e:
        logger.warning("resolve validation error for %s: %s", candidate_id, e)
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/memories/{memory_id}", response_model=schemas.DeleteResponse)
def delete_memory(memory_id: str, _=Depends(require_bearer_token)):
    result = service.delete_memory(memory_id)
    if not result.get("found"):
        raise HTTPException(status_code=404, detail="memory not found")
    return result


@router.post("/memories/batch-delete", response_model=schemas.BatchDeleteResponse)
def batch_delete(
    body: schemas.BatchDeleteRequest, _=Depends(require_bearer_token)
):
    return service.batch_delete(body.memory_ids)


@router.get("/memory-options", response_model=schemas.MemoryOptionsResponse)
def get_memory_options(_=Depends(require_bearer_token)):
    return service.get_memory_options()


@router.post(
    "/copilot-profile/render", response_model=schemas.RenderCopilotProfileResponse
)
def render_copilot_profile(_=Depends(require_bearer_token)):
    try:
        updated_files = service.render_copilot_profile()
        return {"updated_files": updated_files}
    except Exception as e:
        logger.exception("Failed to render copilot profile from API")
        raise HTTPException(
            status_code=500, detail=f"Failed to render copilot profile: {str(e)}"
        ) from e
