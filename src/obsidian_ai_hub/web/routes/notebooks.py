"""API routes for the Notebook workspace (docs/notebook/plan.md Phases 2-5).

Every route requires the bearer token and addresses Notebooks, sources, notes,
and chats only by opaque application id. Display names and URLs are never
resolved to objects. Store ``ValueError`` maps to 400, a missing row to 404,
an archived Notebook to 409, an unconfigured provider search or full-text
fetcher to 503.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as StarletteUploadFile

from obsidian_ai_hub.documents import (
    DocumentExtractionError,
    extraction as document_extraction,
)
from obsidian_ai_hub.web import schemas
from obsidian_ai_hub.web.routes.deps import require_bearer_token
from obsidian_ai_hub.web.services import notebooks as notebook_service

router = APIRouter(dependencies=[Depends(require_bearer_token)])


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, DocumentExtractionError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{exc.code}: {exc.message}",
        ) from exc
    if isinstance(exc, notebook_service.FetchNotConfigured):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if isinstance(exc, notebook_service.VectorsearchNotConfigured):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if isinstance(exc, notebook_service.WebExtractNotConfigured):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if isinstance(exc, notebook_service.NotebookArchived):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, KeyError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    raise exc


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


@router.get("/notebooks", response_model=schemas.NotebookListResponse)
def list_notebooks(status_filter: Optional[str] = Query(None, alias="status")):
    try:
        return notebook_service.list_notebooks(status_filter)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks",
    response_model=schemas.NotebookResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_notebook(body: schemas.NotebookCreateRequest):
    try:
        return notebook_service.create_notebook(
            body.name,
            description=body.description,
            default_vault_id=body.default_vault_id,
            default_note_dir=body.default_note_dir,
        )
    except Exception as exc:
        _raise_http(exc)


@router.get("/notebooks/{notebook_id}", response_model=schemas.NotebookDetailResponse)
def get_notebook(notebook_id: str):
    try:
        return notebook_service.get_notebook_detail(notebook_id)
    except Exception as exc:
        _raise_http(exc)


@router.patch("/notebooks/{notebook_id}", response_model=schemas.NotebookResponse)
def update_notebook(notebook_id: str, body: schemas.NotebookUpdateRequest):
    try:
        fields = body.model_dump(exclude_unset=True)
        return notebook_service.update_notebook(notebook_id, **fields)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/archive", response_model=schemas.NotebookResponse
)
def archive_notebook(notebook_id: str):
    try:
        return notebook_service.archive_notebook(notebook_id)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/unarchive", response_model=schemas.NotebookResponse
)
def unarchive_notebook(notebook_id: str):
    try:
        return notebook_service.unarchive_notebook(notebook_id)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


@router.get(
    "/notebooks/{notebook_id}/sources",
    response_model=schemas.NotebookSourceListResponse,
)
def list_notebook_sources(notebook_id: str):
    try:
        return notebook_service.list_sources(notebook_id)
    except Exception as exc:
        _raise_http(exc)


@router.get(
    "/notebooks/{notebook_id}/sources/{notebook_source_id}/content",
    response_model=schemas.NotebookSourceContentResponse,
)
def get_notebook_source_content(notebook_id: str, notebook_source_id: str):
    try:
        return notebook_service.get_source_content(
            notebook_id, notebook_source_id
        )
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/sources/register",
    response_model=schemas.NotebookSourceRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_notebook_source(
    notebook_id: str, body: schemas.NotebookSourceRegisterRequest
):
    try:
        return notebook_service.register_source(
            notebook_id,
            body.candidate.model_dump(),
            context_policy=body.context_policy,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/sources/pasted-text",
    response_model=schemas.NotebookSourceRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_notebook_pasted_text(
    notebook_id: str, body: schemas.NotebookPastedTextRequest
):
    try:
        return notebook_service.ingest_pasted_text(
            notebook_id,
            body.text,
            title=body.title,
            context_policy=body.context_policy,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/sources/upload",
    response_model=schemas.NotebookSourceRegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_notebook_uploaded_file(notebook_id: str, request: Request):
    try:
        max_file_bytes = document_extraction.MAX_FILE_BYTES
        async with request.form(max_part_size=max_file_bytes) as form:
            upload = form.get("file")
            if not isinstance(upload, StarletteUploadFile):
                raise ValueError("file is required")
            raw_title = form.get("title")
            if raw_title is not None and not isinstance(raw_title, str):
                raise ValueError("title must be text")
            raw_policy = form.get("context_policy")
            if raw_policy is not None and not isinstance(raw_policy, str):
                raise ValueError("context_policy must be text")
            title = raw_title if isinstance(raw_title, str) else None
            context_policy = raw_policy or "retrievable"
            filename = upload.filename or ""
            media_type = upload.content_type
            # The ASGI upload-body middleware bounds the raw request; this cap
            # also protects direct route invocation/tests.
            data = await upload.read(max_file_bytes + 1)
        return await run_in_threadpool(
            lambda: notebook_service.ingest_uploaded_file(
                notebook_id,
                data,
                filename,
                media_type=media_type,
                title=title,
                context_policy=context_policy,
            )
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/sources/web-extract",
    response_model=schemas.NotebookWebExtractSourceResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def add_notebook_web_extract_source(
    notebook_id: str, body: schemas.NotebookWebExtractSourceRequest
):
    try:
        return notebook_service.add_web_extract_source(
            notebook_id,
            body.url,
            title=body.title,
            context_policy=body.context_policy,
        )
    except Exception as exc:
        _raise_http(exc)


@router.patch(
    "/notebooks/{notebook_id}/sources/{notebook_source_id}",
    response_model=schemas.NotebookSourceResponse,
)
def update_notebook_source(
    notebook_id: str,
    notebook_source_id: str,
    body: schemas.NotebookSourcePolicyRequest,
):
    try:
        return notebook_service.update_source_policy(
            notebook_id, notebook_source_id, body.context_policy
        )
    except Exception as exc:
        _raise_http(exc)


@router.delete(
    "/notebooks/{notebook_id}/sources/{notebook_source_id}",
    response_model=schemas.NotebookSourceResponse,
)
def delete_notebook_source(notebook_id: str, notebook_source_id: str):
    try:
        return notebook_service.remove_source(notebook_id, notebook_source_id)
    except Exception as exc:
        _raise_http(exc)


@router.get(
    "/notebooks/{notebook_id}/provider-search",
    response_model=schemas.NotebookSourceCandidateListResponse,
)
def provider_search(
    notebook_id: str,
    q: str = Query(..., min_length=1),
    k: int = Query(10, ge=1, le=50),
):
    try:
        return notebook_service.provider_search(notebook_id, q, k=k)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Brief, pins, and full-text fetch (Phase 5)
# ---------------------------------------------------------------------------


@router.put("/notebooks/{notebook_id}/brief", response_model=schemas.NotebookResponse)
def set_notebook_brief(notebook_id: str, body: schemas.NotebookBriefRequest):
    try:
        return notebook_service.set_brief(notebook_id, body.brief)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/pins",
    response_model=schemas.NotebookPinResponse,
    status_code=status.HTTP_201_CREATED,
)
def pin_notebook_passage(notebook_id: str, body: schemas.NotebookPinRequest):
    try:
        return notebook_service.pin_passage(notebook_id, body.passage_id)
    except Exception as exc:
        _raise_http(exc)


@router.delete(
    "/notebooks/{notebook_id}/pins/{passage_id}",
    response_model=schemas.NotebookPinRemoveResponse,
)
def unpin_notebook_passage(notebook_id: str, passage_id: str):
    try:
        return notebook_service.unpin_passage(notebook_id, passage_id)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/fetch",
    response_model=schemas.NotebookFetchEnqueueResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_notebook_fetch(notebook_id: str, body: schemas.NotebookFetchRequest):
    try:
        return notebook_service.enqueue_fetch(notebook_id, body.source_id)
    except Exception as exc:
        _raise_http(exc)


@router.get(
    "/notebooks/{notebook_id}/fetch/{job_id}",
    response_model=schemas.NotebookFetchJobResponse,
)
def get_notebook_fetch_job(notebook_id: str, job_id: str):
    try:
        return notebook_service.get_fetch_job(notebook_id, job_id)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


@router.get(
    "/notebooks/{notebook_id}/notes", response_model=schemas.NotebookNoteListResponse
)
def list_notebook_notes(notebook_id: str):
    try:
        return notebook_service.list_notes(notebook_id)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/notes",
    response_model=schemas.NotebookNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_notebook_note(notebook_id: str, body: schemas.NotebookNoteCreateRequest):
    try:
        return notebook_service.add_note(
            notebook_id,
            body.vault_id,
            body.relative_path,
            body.display_name,
            body.context_policy,
        )
    except Exception as exc:
        _raise_http(exc)


@router.delete(
    "/notebooks/{notebook_id}/notes/{notebook_note_id}",
    response_model=schemas.NotebookNoteResponse,
)
def delete_notebook_note(notebook_id: str, notebook_note_id: str):
    try:
        return notebook_service.remove_note(notebook_id, notebook_note_id)
    except Exception as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


@router.get(
    "/notebooks/{notebook_id}/chats", response_model=schemas.NotebookChatListResponse
)
def list_notebook_chats(notebook_id: str):
    try:
        return notebook_service.list_chats(notebook_id)
    except Exception as exc:
        _raise_http(exc)


@router.post(
    "/notebooks/{notebook_id}/chats",
    response_model=schemas.NotebookChatResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_notebook_chat(notebook_id: str, body: schemas.NotebookChatCreateRequest):
    try:
        return notebook_service.create_chat(
            notebook_id, body.agent_id, title=body.title
        )
    except Exception as exc:
        _raise_http(exc)
