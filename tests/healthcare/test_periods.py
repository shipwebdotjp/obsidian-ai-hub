from datetime import date

import pytest

from obsidian_ai_hub.healthcare import periods


def test_period_bounds_month_quarter_year():
    assert periods.period_bounds("month", "2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert periods.period_bounds("quarter", "2026-Q4") == (
        date(2026, 10, 1),
        date(2026, 12, 31),
    )
    assert periods.period_bounds("year", "2026") == (date(2026, 1, 1), date(2026, 12, 31))
    with pytest.raises(ValueError):
        periods.period_bounds("week", "2026-W01")


def test_period_key_and_label():
    assert periods.period_key("month", date(2026, 11, 30)) == "2026-11"
    assert periods.period_key("quarter", date(2026, 8, 5)) == "2026-Q3"
    assert periods.period_key("year", date(2026, 1, 1)) == "2026"
    assert periods.period_label("month", "2026-11") == "2026年11月"
    assert periods.period_label("quarter", "2026-Q4") == "2026年 第4四半期"
    assert periods.period_label("year", "2026") == "2026年"


def test_completed_periods_excludes_running_period():
    months = periods.completed_periods(
        "month", first_day=date(2026, 11, 1), as_of=date(2027, 1, 1)
    )
    assert [p["period_key"] for p in months] == ["2026-11", "2026-12"]

    quarters = periods.completed_periods(
        "quarter", first_day=date(2026, 1, 1), as_of=date(2027, 1, 1)
    )
    assert [p["period_key"] for p in quarters] == [
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
        "2026-Q4",
    ]

    years = periods.completed_periods(
        "year", first_day=date(2024, 1, 1), as_of=date(2027, 1, 1)
    )
    assert [p["period_key"] for p in years] == ["2024", "2025", "2026"]


def test_completed_periods_starts_from_first_day_month():
    months = periods.completed_periods(
        "month", first_day=date(2026, 10, 15), as_of=date(2026, 12, 15)
    )
    # A mid-month first_day still starts at the containing (complete) month.
    assert [p["period_key"] for p in months] == ["2026-10", "2026-11"]


def test_child_periods():
    assert periods.child_periods("quarter", "2026-Q4") == [
        ("month", "2026-10"),
        ("month", "2026-11"),
        ("month", "2026-12"),
    ]
    assert periods.child_periods("year", "2026") == [
        ("quarter", "2026-Q1"),
        ("quarter", "2026-Q2"),
        ("quarter", "2026-Q3"),
        ("quarter", "2026-Q4"),
    ]
    with pytest.raises(ValueError):
        periods.child_periods("month", "2026-11")
