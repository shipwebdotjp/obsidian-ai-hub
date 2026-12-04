"""Web routes for reviewing LINE sender identities."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token

router = APIRouter()


def _status_or_404(identity_id: str, next_status: str):
    try:
        return service.set_line_identity_status(identity_id, next_status)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        ) from e


@router.get("/line-identities", response_model=schemas.LineIdentityListResponse)
def list_line_identities(
    identity_status: Optional[schemas.LineIdentityStatus] = Query(None, alias="status"),
    person_id: Optional[str] = Query(None),
    _=Depends(require_bearer_token),
):
    try:
        return {
            "identities": service.list_line_identities(
                status=identity_status, person_id=person_id
            )
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        ) from e


@router.post(
    "/line-identities/suggestions",
    response_model=schemas.LineIdentitySuggestionResponse,
)
def suggest_line_identities(_=Depends(require_bearer_token)):
    return {"created": service.suggest_line_identities()}


@router.post("/line-identities", response_model=schemas.LineIdentity)
def create_line_identity(
    body: schemas.LineIdentityCreateRequest,
    _=Depends(require_bearer_token),
):
    try:
        return service.create_manual_identity(
            person_id=body.person_id,
            room_key=body.room_key,
            sender_name=body.sender_name,
            note=body.note,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        ) from e


@router.post(
    "/line-identities/{identity_id}/confirm", response_model=schemas.LineIdentity
)
def confirm_line_identity(identity_id: str, _=Depends(require_bearer_token)):
    return _status_or_404(identity_id, "confirmed")


@router.post(
    "/line-identities/{identity_id}/ignore", response_model=schemas.LineIdentity
)
def ignore_line_identity(identity_id: str, _=Depends(require_bearer_token)):
    return _status_or_404(identity_id, "ignored")


@router.post(
    "/line-identities/{identity_id}/reopen", response_model=schemas.LineIdentity
)
def reopen_line_identity(identity_id: str, _=Depends(require_bearer_token)):
    return _status_or_404(identity_id, "unresolved")


@router.get("/line-rooms", response_model=schemas.LineRoomListResponse)
def list_line_rooms(_=Depends(require_bearer_token)):
    return {"rooms": service.list_line_rooms()}


@router.get(
    "/line-rooms/senders", response_model=schemas.LineRoomSenderListResponse
)
def list_line_room_senders(
    room_key: str = Query(...),
    _=Depends(require_bearer_token),
):
    try:
        return {"senders": service.list_line_room_senders(room_key)}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
