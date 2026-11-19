import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from obsidian_ai_hub.trends import service
from obsidian_ai_hub.trends.repository import TrendDataSourceError, TrendRepository
from obsidian_ai_hub.web import schemas
from obsidian_ai_hub.web.routes.deps import require_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter()


def get_trend_repository() -> TrendRepository:
    """Read repository dependency; tests override this with a fake reader."""
    return TrendRepository()


def _unavailable(exc: TrendDataSourceError) -> HTTPException:
    logger.warning("trends data source unavailable: %s", exc)
    return HTTPException(status_code=503, detail="trend data source unavailable")


@router.get("/trends/opensource", response_model=schemas.TrendOssListResponse)
def list_trending_opensource(
    _=Depends(require_bearer_token),
    repository: TrendRepository = Depends(get_trend_repository),
    q: Optional[str] = Query(default=None),
    tag: Optional[list[str]] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    try:
        return service.list_opensource(
            repository,
            query=q,
            tags=tag,
            limit=limit,
        )
    except TrendDataSourceError as exc:
        raise _unavailable(exc) from exc


@router.get("/trends/keywords", response_model=schemas.TrendKeywordListResponse)
def list_trending_keywords(
    _=Depends(require_bearer_token),
    repository: TrendRepository = Depends(get_trend_repository),
    q: Optional[str] = Query(default=None),
    recent_days: int = Query(default=7, ge=1, le=30),
    baseline_days: int = Query(default=14, ge=0, le=90),
    min_recent: int = Query(default=3, ge=1, le=100),
    limit: int = Query(default=30, ge=1, le=100),
):
    try:
        return service.list_keywords(
            repository,
            query=q,
            recent_days=recent_days,
            baseline_days=baseline_days,
            min_recent=min_recent,
            limit=limit,
        )
    except TrendDataSourceError as exc:
        raise _unavailable(exc) from exc
