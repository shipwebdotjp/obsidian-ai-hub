from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from obsidian_ai_hub.daily_interview import service as daily_interview_service
from obsidian_ai_hub.web import schemas, service
from obsidian_ai_hub.web.routes.deps import require_bearer_token

router = APIRouter()


class TodayDailyInterviewResponse(BaseModel):
    run: Optional[schemas.HitlRunDetail] = None


@router.get("/daily-interviews/today", response_model=TodayDailyInterviewResponse)
def get_today_daily_interview(_=Depends(require_bearer_token)):
    run = daily_interview_service.get_today_run()
    if run is None:
        return {"run": None}
    return {"run": service.get_hitl_run_detail(run["run_id"])}
