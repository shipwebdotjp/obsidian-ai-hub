from fastapi import APIRouter, Depends, HTTPException

from obsidian_ai_hub.todo.markdown import (
    TodoConflictError,
    TodoNotFoundError,
    TodoStructureError,
)
from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token
from obsidian_ai_hub.web.services.todo import TodoRevisionConflict

router = APIRouter()


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, TodoRevisionConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, TodoConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, TodoNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, TodoStructureError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise exc


@router.get("/todo", response_model=schemas.TodoView)
def get_todo(_=Depends(require_bearer_token)):
    try:
        return service.get_todo()
    except Exception as exc:
        _raise_http(exc)


@router.post("/todo/items", response_model=schemas.TodoView, status_code=201)
def add_todo_item(body: schemas.TodoAddRequest, _=Depends(require_bearer_token)):
    try:
        return service.add_todo_item(
            body.section_ordinal, body.text, body.file_revision
        )
    except Exception as exc:
        _raise_http(exc)


@router.patch("/todo/items/{item_id}", response_model=schemas.TodoView)
def edit_todo_item(
    item_id: str, body: schemas.TodoEditRequest, _=Depends(require_bearer_token)
):
    try:
        return service.edit_todo_item(
            item_id, body.expected_text, body.text, body.file_revision
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/todo/items/{item_id}/toggle", response_model=schemas.TodoView)
def toggle_todo_item(
    item_id: str, body: schemas.TodoToggleRequest, _=Depends(require_bearer_token)
):
    try:
        return service.toggle_todo_item(
            item_id, body.expected_text, body.checked, body.file_revision
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/todo/items/{item_id}/move", response_model=schemas.TodoView)
def move_todo_item(
    item_id: str, body: schemas.TodoMoveRequest, _=Depends(require_bearer_token)
):
    try:
        return service.move_todo_item(
            item_id,
            body.expected_text,
            body.target_section_ordinal,
            body.file_revision,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/todo/items/{item_id}/delete", response_model=schemas.TodoView)
def delete_todo_item(
    item_id: str, body: schemas.TodoDeleteRequest, _=Depends(require_bearer_token)
):
    try:
        return service.delete_todo_item(
            item_id, body.expected_text, body.file_revision
        )
    except Exception as exc:
        _raise_http(exc)
