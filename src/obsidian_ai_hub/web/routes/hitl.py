from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from obsidian_ai_hub.hitl.service import HitlRunConflict
from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token
from obsidian_ai_hub.web.services.hitl import complete_hitl_run as complete_hitl_run_service

router = APIRouter()


@router.get("/hitl/runs", response_model=schemas.HitlRunListResponse)
def list_hitl_runs(
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    display_type: Optional[str] = Query(None),
    exclude_display_type: Optional[str] = Query(None),
    _=Depends(require_bearer_token),
):
    items, total = service.list_hitl_runs(
        status=status,
        limit=limit,
        offset=offset,
        display_type=display_type,
        exclude_display_type=exclude_display_type,
    )
    return {"items": items, "total": total}


@router.get("/hitl/runs/{run_id}", response_model=schemas.HitlRunDetail)
def get_hitl_run(run_id: str, _=Depends(require_bearer_token)):
    detail = service.get_hitl_run_detail(run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return detail


@router.post("/hitl/runs/{run_id}/questions/{question_key}/answer")
def submit_hitl_answer(
    run_id: str,
    question_key: str,
    body: schemas.SubmitAnswerRequest,
    _=Depends(require_bearer_token),
):
    try:
        answer_payload = {"value": body.answer, "comment": body.comment}
        service.submit_hitl_answer(run_id, question_key, answer_payload)
        return {"success": True}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/hitl/runs/{run_id}/answers/batch")
def submit_hitl_answers(
    run_id: str,
    body: schemas.HitlBatchAnswersRequest,
    _=Depends(require_bearer_token),
):
    try:
        service.submit_hitl_answers(
            run_id, [answer.model_dump() for answer in body.answers]
        )
        return {"success": True}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/hitl/runs/{run_id}/cancel")
def cancel_hitl_run(run_id: str, _=Depends(require_bearer_token)):
    try:
        service.cancel_hitl_run(run_id)
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post(
    "/hitl/runs/{run_id}/complete",
    response_model=schemas.HitlCompleteRunResponse,
)
def complete_hitl_run(
    run_id: str,
    body: schemas.HitlCompleteRunRequest,
    _=Depends(require_bearer_token),
):
    try:
        complete_hitl_run_service(
            run_id, [answer.model_dump() for answer in body.answers]
        )
        return {"success": True, "status": "ready_to_resume"}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HitlRunConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
