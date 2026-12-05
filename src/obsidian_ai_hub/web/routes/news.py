import logging
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from obsidian_ai_hub.news import service
from obsidian_ai_hub.news.marks import NewsMarkStore
from obsidian_ai_hub.news.repository import NewsDataSourceError, NewsRepository
from obsidian_ai_hub.web import schemas
from obsidian_ai_hub.web.routes.deps import require_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter()


def get_news_repository() -> NewsRepository:
    """Read repository dependency; tests override this with a fake reader."""
    return NewsRepository()


def get_news_mark_store() -> NewsMarkStore:
    """Local mark store dependency; tests may override it."""
    return NewsMarkStore()


@router.get("/news", response_model=schemas.NewsListResponse)
def list_news(
    _=Depends(require_bearer_token),
    repository: NewsRepository = Depends(get_news_repository),
    mark_store: NewsMarkStore = Depends(get_news_mark_store),
    source_id: Optional[list[int]] = Query(default=None),
    category: Optional[list[str]] = Query(default=None),
    tag: Optional[list[str]] = Query(default=None),
    min_score: Optional[int] = Query(default=None, ge=0, le=100),
    from_date: Optional[date] = Query(default=None),
    to_date: Optional[date] = Query(default=None),
    q: Optional[str] = Query(default=None),
    mark: Optional[Literal["any", "selected", "none"]] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(status_code=400, detail="from_date must be <= to_date")
    if source_id is not None and any(value < 1 for value in source_id):
        raise HTTPException(status_code=400, detail="source_id must be >= 1")

    try:
        return service.list_news(
            repository,
            source_ids=source_id,
            categories=category,
            tags=tag,
            min_score=min_score,
            from_date=from_date,
            to_date=to_date,
            query=q,
            marks=mark_store.get_marks(),
            mark_status=mark,
            limit=limit,
            offset=offset,
        )
    except NewsDataSourceError as exc:
        logger.warning("NEWS data source unavailable: %s", exc)
        raise HTTPException(
            status_code=503, detail="news data source unavailable"
        ) from exc


@router.put("/news/{article_id}/mark", response_model=schemas.NewsMark)
def set_news_mark(
    payload: schemas.NewsMarkUpdateRequest,
    article_id: str = Path(..., min_length=1),
    _=Depends(require_bearer_token),
    mark_store: NewsMarkStore = Depends(get_news_mark_store),
):
    """Create or replace the local mark for one external article id."""
    return mark_store.set_mark(article_id, status=payload.status, note=payload.note)


@router.delete("/news/{article_id}/mark", response_model=schemas.NewsMarkDeleteResponse)
def delete_news_mark(
    article_id: str = Path(..., min_length=1),
    _=Depends(require_bearer_token),
    mark_store: NewsMarkStore = Depends(get_news_mark_store),
):
    return schemas.NewsMarkDeleteResponse(deleted=mark_store.delete_mark(article_id))
