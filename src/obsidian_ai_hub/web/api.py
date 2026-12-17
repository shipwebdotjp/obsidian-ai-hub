from fastapi import APIRouter

from obsidian_ai_hub.web.routes import (
    agents,
    coach,
    coding,
    daily_interviews,
    dashboard,
    execution_logs,
    healthcare,
    hitl,
    line,
    line_identities,
    media,
    memory,
    news,
    notebooks,
    notifications,
    people,
    person_properties,
    planner,
    projects,
    recurring_events,
    research,
    scheduler_jobs,
    stt,
    task_agent,
    todo,
    trends,
    tts,
    vault,
)
from obsidian_ai_hub.workflow import routes as workflow_routes

router = APIRouter(prefix="/api/v1")

router.include_router(coach.router)
router.include_router(agents.router)
router.include_router(notifications.router)
router.include_router(coding.router)
router.include_router(line.router)
router.include_router(line_identities.router)
router.include_router(memory.router)
router.include_router(research.router)
router.include_router(news.router)
router.include_router(notebooks.router)
router.include_router(trends.router)
router.include_router(media.router)
router.include_router(tts.router)
router.include_router(stt.router)
router.include_router(vault.router)
router.include_router(dashboard.router)
router.include_router(projects.router)
router.include_router(recurring_events.router)
router.include_router(person_properties.router)
router.include_router(people.router)
router.include_router(scheduler_jobs.router)
router.include_router(execution_logs.router)
router.include_router(task_agent.router)
router.include_router(hitl.router)
router.include_router(daily_interviews.router)
router.include_router(planner.router)
router.include_router(todo.router)
router.include_router(healthcare.router)
router.include_router(workflow_routes.router)
