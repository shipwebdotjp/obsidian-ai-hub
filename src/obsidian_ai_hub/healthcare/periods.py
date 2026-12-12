"""Calendar period math for healthcare summaries.

Periods are calendar based by decision (2026-12-12):
month ``2026-11``, quarter ``2026-Q4``, year ``2026``. A period counts as
complete once its last day is before the run date, so a daily job can simply
fill whatever is still missing instead of guessing cron boundaries.
"""

from __future__ import annotations

import calendar
from datetime import date

PERIOD_TYPES = ("month", "quarter", "year")


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    first_month = 3 * (quarter - 1) + 1
    start = date(year, first_month, 1)
    _, end = _month_bounds(year, first_month + 2)
    return start, end


def _year_bounds(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def period_bounds(period_type: str, key: str) -> tuple[date, date]:
    """Return the inclusive (start, end) dates for a period key."""
    if period_type == "month":
        year, month = key.split("-")
        return _month_bounds(int(year), int(month))
    if period_type == "quarter":
        year, quarter = key.split("-Q")
        return _quarter_bounds(int(year), int(quarter))
    if period_type == "year":
        return _year_bounds(int(key))
    raise ValueError(f"Unsupported period type: {period_type}")


def period_key(period_type: str, day: date) -> str:
    if period_type == "month":
        return day.strftime("%Y-%m")
    if period_type == "quarter":
        return f"{day.year}-Q{(day.month - 1) // 3 + 1}"
    if period_type == "year":
        return str(day.year)
    raise ValueError(f"Unsupported period type: {period_type}")


def period_label(period_type: str, key: str) -> str:
    if period_type == "month":
        year, month = key.split("-")
        return f"{int(year)}年{int(month)}月"
    if period_type == "quarter":
        year, quarter = key.split("-Q")
        return f"{int(year)}年 第{int(quarter)}四半期"
    if period_type == "year":
        return f"{int(key)}年"
    return key


def completed_periods(
    period_type: str,
    *,
    first_day: date,
    as_of: date,
) -> list[dict[str, str]]:
    """Periods of this type that start on/after ``first_day`` and have ended.

    ``as_of`` is exclusive: a period is complete only when its last day is
    strictly before it.
    """
    periods: list[dict[str, str]] = []

    if period_type == "month":
        year, month = first_day.year, first_day.month
        while True:
            start, end = _month_bounds(year, month)
            if end >= as_of:
                break
            periods.append(
                {
                    "period_type": period_type,
                    "period_key": f"{year:04d}-{month:02d}",
                    "period_start": start.isoformat(),
                    "period_end": end.isoformat(),
                }
            )
            month += 1
            if month > 12:
                month = 1
                year += 1
        return periods

    if period_type == "quarter":
        year = first_day.year
        quarter = (first_day.month - 1) // 3 + 1
        while True:
            start, end = _quarter_bounds(year, quarter)
            if end >= as_of:
                break
            periods.append(
                {
                    "period_type": period_type,
                    "period_key": f"{year}-Q{quarter}",
                    "period_start": start.isoformat(),
                    "period_end": end.isoformat(),
                }
            )
            quarter += 1
            if quarter > 4:
                quarter = 1
                year += 1
        return periods

    if period_type == "year":
        year = first_day.year
        while True:
            start, end = _year_bounds(year)
            if end >= as_of:
                break
            periods.append(
                {
                    "period_type": period_type,
                    "period_key": str(year),
                    "period_start": start.isoformat(),
                    "period_end": end.isoformat(),
                }
            )
            year += 1
        return periods

    raise ValueError(f"Unsupported period type: {period_type}")


def child_periods(period_type: str, key: str) -> list[tuple[str, str]]:
    """Return the ``(period_type, period_key)`` children a parent summarizes."""
    if period_type == "quarter":
        year, quarter = key.split("-Q")
        first_month = 3 * (int(quarter) - 1) + 1
        return [
            ("month", f"{year}-{first_month + offset:02d}") for offset in range(3)
        ]
    if period_type == "year":
        return [("quarter", f"{key}-Q{quarter}") for quarter in range(1, 5)]
    raise ValueError(f"{period_type} has no child periods")
