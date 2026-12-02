from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

JST = timezone(timedelta(hours=9))


# --- Execution Log services ---

def _jst_day_bound_utc(value: str, *, end_of_day: bool) -> str:
    """Convert a bare ``YYYY-MM-DD`` filter value to a UTC ISO-8601 boundary.

    Execution log timestamps are stored in UTC, while the filter inputs are JST
    calendar days: ``from`` starts at 00:00 JST and ``to`` ends at 23:59:59.999999
    JST. Values that are already full timestamps are passed through unchanged.
    """
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return value
    boundary = datetime.combine(
        day, time.max if end_of_day else time.min, tzinfo=JST
    )
    return boundary.astimezone(timezone.utc).isoformat()


def list_execution_logs(
    kind: Optional[str] = None,
    status: Optional[str] = None,
    command: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    q: Optional[str] = None,
) -> dict[str, Any]:
    from obsidian_ai_hub.utils import execution_logger

    if from_date:
        from_date = _jst_day_bound_utc(from_date, end_of_day=False)
    if to_date:
        to_date = _jst_day_bound_utc(to_date, end_of_day=True)

    items, total = execution_logger.list_execution_logs(
        kind=kind,
        status=status,
        command=command,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
        q=q,
    )
    return {"items": items, "total": total}


def get_command_run_detail(run_id: str) -> Optional[dict]:
    from obsidian_ai_hub.utils import execution_logger
    return execution_logger.get_command_run_detail(run_id)


def get_llm_call_detail(call_id: str) -> Optional[dict]:
    from obsidian_ai_hub.utils import execution_logger
    return execution_logger.get_llm_call_detail(call_id)
