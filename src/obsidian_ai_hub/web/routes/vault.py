import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status

from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token
from obsidian_ai_hub.web.services import vault as vault_service

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/vaults", response_model=schemas.VaultListResponse)
def list_vaults(
    _=Depends(require_bearer_token),
):
    try:
        return service.list_vaults()
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/vault-search", response_model=schemas.VaultSearchResponse)
def vault_search(
    q: str = Query(..., min_length=1),
    k: int = Query(10, ge=1, le=50),
    mode: str = Query("hybrid"),
    vault: list[str] | None = Query(None),
    _=Depends(require_bearer_token),
):
    if mode not in schemas.ALLOWED_VAULT_SEARCH_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"mode must be one of {sorted(schemas.ALLOWED_VAULT_SEARCH_MODES)}",
        )
    try:
        return service.search_vault(q=q, k=k, mode=mode, vault_ids=vault)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        logger.warning("vault search error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/vault-file", response_model=schemas.VaultFileResponse)
def get_vault_file(
    path: str = Query(..., min_length=1),
    vault: str | None = Query(None),
    _=Depends(require_bearer_token),
):
    try:
        return service.get_vault_file(path, vault_id=vault)
    except FileNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/vault-files", response_model=schemas.VaultFilesResponse)
def list_vault_files(
    vault: str | None = Query(None),
    _=Depends(require_bearer_token),
):
    try:
        return service.list_vault_files(vault_id=vault)
    except FileNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post(
    "/vault-files",
    response_model=schemas.VaultFileWriteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_vault_file(
    body: schemas.VaultFileCreateRequest,
    _=Depends(require_bearer_token),
):
    """Create a new empty (or prefilled) Vault Markdown note as a human.

    Phase 2 seam only: ``overwrite=false`` and ``actor='human'`` are fixed, so
    an existing file is never replaced and AI actors cannot use this route.
    The returned ``revision`` is what the Phase 3 editor will send back as
    ``expected_revision``.
    """
    if Path(body.relative_path).suffix.lower() != ".md":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only Markdown (.md) files are allowed",
        )
    try:
        return vault_service.write_vault_file(
            body.relative_path,
            body.content,
            overwrite=False,
            vault_id=body.vault_id,
            actor="human",
        )
    except FileExistsError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
