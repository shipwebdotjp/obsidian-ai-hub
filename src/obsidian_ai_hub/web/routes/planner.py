from datetime import date
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from obsidian_ai_hub.planner.categories import CategoryConflict
from obsidian_ai_hub.planner.time_entries import PlannerTimeEntryConflict
from obsidian_ai_hub.planner.time_plans import PlannerPlanConflict
from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token

router = APIRouter()

logger = logging.getLogger(__name__)

MAX_TIMELINE_RANGE_DAYS = 90


@router.get("/planner/timeline", response_model=schemas.PlannerTimelineResponse)
def get_planner_timeline(
    start: date = Query(..., description="Range start (YYYY-MM-DD)"),
    end: date = Query(..., description="Range end (YYYY-MM-DD)"),
    _=Depends(require_bearer_token),
):
    if start > end:
        raise HTTPException(status_code=400, detail="start must be <= end")
    if (end - start).days > MAX_TIMELINE_RANGE_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"range must be <= {MAX_TIMELINE_RANGE_DAYS} days",
        )
    return service.get_planner_timeline(start, end)


@router.get(
    "/categories",
    response_model=schemas.PlannerCategoryListResponse,
)
def list_planner_categories(
    include_archived: bool = Query(True),
    _=Depends(require_bearer_token),
):
    return service.list_planner_categories(include_archived=include_archived)


@router.post(
    "/categories",
    response_model=schemas.PlannerCategory,
    status_code=status.HTTP_201_CREATED,
)
def create_planner_category(
    body: schemas.PlannerCategoryCreateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.create_planner_category(body.model_dump())
    except CategoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/categories/reorder",
    response_model=schemas.PlannerCategoryListResponse,
)
def reorder_planner_categories(
    body: schemas.PlannerCategoryReorderRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.reorder_planner_categories(body.model_dump())
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch(
    "/categories/{category_id}",
    response_model=schemas.PlannerCategory,
)
def update_planner_category(
    category_id: str,
    body: schemas.PlannerCategoryUpdateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.update_planner_category(
            category_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except CategoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/categories/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_planner_category(
    category_id: str,
    _=Depends(require_bearer_token),
):
    try:
        service.delete_planner_category(category_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except CategoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/time-entries",
    response_model=schemas.PlannerTimeEntryMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_planner_time_entry(
    body: schemas.PlannerTimeEntryCreateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.create_planner_time_entry(body.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/planner/apple-events/confirm",
    response_model=schemas.PlannerTimeEntryMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
def confirm_planner_apple_event(
    body: schemas.PlannerAppleEventConfirmRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.confirm_planner_apple_event(body.model_dump())
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch(
    "/planner/time-entries/{entry_id}",
    response_model=schemas.PlannerTimeEntryMutationResponse,
)
def update_planner_time_entry(
    entry_id: str,
    body: schemas.PlannerTimeEntryUpdateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.update_planner_time_entry(
            entry_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/planner/time-entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_planner_time_entry(
    entry_id: str,
    _=Depends(require_bearer_token),
):
    try:
        service.delete_planner_time_entry(entry_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/time-entries/skip", response_model=schemas.PlannerTimeEntry
)
def skip_planner_time_entry(
    body: schemas.PlannerTimeEntrySkipRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.skip_planner_time_entry(body.model_dump())
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/planner/time-entries/{entry_id}/restore",
    response_model=schemas.PlannerTimeEntryRestoreResponse,
)
def restore_planner_time_entry(
    entry_id: str,
    _=Depends(require_bearer_token),
):
    try:
        return service.restore_planner_time_entry(entry_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post(
    "/planner/activity-candidates/{candidate_id}/confirm",
    response_model=schemas.PlannerTimeEntryMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
def confirm_planner_activity_candidate(
    candidate_id: str,
    body: schemas.PlannerActivityCandidateConfirmRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.confirm_planner_activity_candidate(
            candidate_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/planner/activity-candidates/{candidate_id}/dismiss",
    response_model=schemas.PlannerTimeEntry,
)
def dismiss_planner_activity_candidate(
    candidate_id: str,
    _=Depends(require_bearer_token),
):
    try:
        return service.dismiss_planner_activity_candidate(candidate_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerTimeEntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get(
    "/planner/time-templates",
    response_model=schemas.PlannerTimeTemplateListResponse,
)
def list_planner_time_templates(
    include_archived: bool = Query(False),
    _=Depends(require_bearer_token),
):
    return service.list_planner_time_templates(include_archived=include_archived)


@router.post(
    "/planner/time-templates",
    response_model=schemas.PlannerTimeTemplate,
    status_code=status.HTTP_201_CREATED,
)
def create_planner_time_template(
    body: schemas.PlannerTimeTemplateCreateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.create_planner_time_template(
            body.model_dump(exclude_unset=True)
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch(
    "/planner/time-templates/{template_id}",
    response_model=schemas.PlannerTimeTemplate,
)
def update_planner_time_template(
    template_id: str,
    body: schemas.PlannerTimeTemplateUpdateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.update_planner_time_template(
            template_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/planner/time-templates/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_planner_time_template(
    template_id: str,
    _=Depends(require_bearer_token),
):
    try:
        service.delete_planner_time_template(template_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/time-plans",
    response_model=schemas.PlannerTimePlan,
    status_code=status.HTTP_201_CREATED,
)
def create_planner_time_plan(
    body: schemas.PlannerTimePlanCreateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.create_planner_time_plan(body.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch(
    "/planner/time-plans/{plan_id}",
    response_model=schemas.PlannerTimePlan,
)
def update_planner_time_plan(
    plan_id: str,
    body: schemas.PlannerTimePlanUpdateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.update_planner_time_plan(
            plan_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (PlannerPlanConflict, PlannerTimeEntryConflict) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/planner/time-plans/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_planner_time_plan(
    plan_id: str,
    _=Depends(require_bearer_token),
):
    try:
        service.delete_planner_time_plan(plan_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerPlanConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/time-plans/{plan_id}/confirm",
    response_model=schemas.PlannerTimePlanConfirmResponse,
)
def confirm_planner_time_plan(
    plan_id: str,
    body: schemas.PlannerTimePlanConfirmRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.confirm_planner_time_plan(
            plan_id, body.model_dump(exclude_unset=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (PlannerPlanConflict, PlannerTimeEntryConflict) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/planner/time-plans/{plan_id}/skip",
    response_model=schemas.PlannerTimePlan,
)
def skip_planner_time_plan(
    plan_id: str,
    _=Depends(require_bearer_token),
):
    try:
        return service.skip_planner_time_plan(plan_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PlannerPlanConflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/planner/proposals", response_model=schemas.PlannerProposalListResponse)
def list_planner_proposals(
    status: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _=Depends(require_bearer_token),
):
    try:
        items, total = service.list_planner_proposals(
            status=status, kind=kind, limit=limit, offset=offset
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"items": items, "total": total}


@router.get("/planner/proposals/{proposal_id}", response_model=schemas.PlannerProposal)
def get_planner_proposal(proposal_id: str, _=Depends(require_bearer_token)):
    proposal = service.get_planner_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    return proposal


@router.patch(
    "/planner/proposals/{proposal_id}", response_model=schemas.PlannerProposal
)
def update_planner_proposal(
    proposal_id: str,
    body: schemas.PlannerProposalUpdateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.update_planner_proposal(
            proposal_id, body.model_dump(exclude_none=True)
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/planner/proposals/{proposal_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_planner_proposal(proposal_id: str, _=Depends(require_bearer_token)):
    try:
        service.delete_planner_proposal(proposal_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/proposals/{proposal_id}/reject", response_model=schemas.PlannerProposal
)
def reject_planner_proposal(
    proposal_id: str,
    _body: Optional[schemas.PlannerRejectRequest] = None,
    _=Depends(require_bearer_token),
):
    try:
        return service.reject_planner_proposal(
            proposal_id,
            _body.reason if _body else None,
            _body.comment if _body else None,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post(
    "/planner/proposals/{proposal_id}/promote", response_model=schemas.PlannerProposal
)
def promote_planner_proposal(proposal_id: str, _=Depends(require_bearer_token)):
    try:
        return service.promote_planner_proposal(proposal_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/planner/generate", response_model=schemas.PlannerGenerateResponse)
def generate_planner_proposals(_=Depends(require_bearer_token)):
    try:
        proposals = service.generate_planner_proposals()
    except Exception:
        logger.exception("Planner proposal generation failed")
        raise HTTPException(status_code=500, detail="Proposal generation failed")
    return {"generated": len(proposals), "proposals": proposals}