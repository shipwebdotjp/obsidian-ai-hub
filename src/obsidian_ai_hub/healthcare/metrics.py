"""Curated healthcare metrics and their per-day values.

Shared by the healthcare screen and the period summaries so both read the same
metric definitions and the same sleep/stand derivation.
"""

from __future__ import annotations

from obsidian_ai_hub.healthcare import queries as hc_queries


# Curated metrics: Phase 1 Quantity + Phase 2 Category (sleep/stand).
# Category metrics are derived from start_date/end_date/value_text durations
# rather than value_numeric.
# Prefer detailed stages only; drop the umbrella Asleep to avoid
# double-counting when both umbrella + stages exist for overlapping intervals.
SLEEP_ALLOWED_VALUES: set[str] = {
    "HKCategoryValueSleepAnalysisAsleepCore",
    "HKCategoryValueSleepAnalysisAsleepDeep",
    "HKCategoryValueSleepAnalysisAsleepREM",
    "HKCategoryValueSleepAnalysisAsleepUnspecified",
}

CURATED_METRICS: list[dict[str, str]] = [
    {
        "key": "steps",
        "label": "歩数",
        "type": "HKQuantityTypeIdentifierStepCount",
        "unit": "count",
        "aggregation": "sum",
    },
    {
        "key": "heart_rate",
        "label": "心拍数",
        "type": "HKQuantityTypeIdentifierHeartRate",
        "unit": "count/min",
        "aggregation": "avg",
    },
    {
        "key": "resting_heart_rate",
        "label": "安静時心拍数",
        "type": "HKQuantityTypeIdentifierRestingHeartRate",
        "unit": "count/min",
        "aggregation": "avg",
    },
    {
        "key": "hrv",
        "label": "心拍変動",
        "type": "HKQuantityTypeIdentifierHeartRateVariabilitySDNN",
        "unit": "ms",
        "aggregation": "avg",
    },
    {
        "key": "active_energy",
        "label": "アクティブエネルギー",
        "type": "HKQuantityTypeIdentifierActiveEnergyBurned",
        "unit": "kcal",
        "aggregation": "sum",
    },
    {
        "key": "basal_energy",
        "label": "基礎代謝エネルギー",
        "type": "HKQuantityTypeIdentifierBasalEnergyBurned",
        "unit": "kcal",
        "aggregation": "sum",
    },
    {
        "key": "distance",
        "label": "歩行+走行距離",
        "type": "HKQuantityTypeIdentifierDistanceWalkingRunning",
        "unit": "km",
        "aggregation": "sum",
    },
    {
        "key": "flights",
        "label": "上った階数",
        "type": "HKQuantityTypeIdentifierFlightsClimbed",
        "unit": "count",
        "aggregation": "sum",
    },
    {
        "key": "exercise_time",
        "label": "エクササイズ時間",
        "type": "HKQuantityTypeIdentifierAppleExerciseTime",
        "unit": "min",
        "aggregation": "sum",
    },
    {
        "key": "sleep",
        "label": "睡眠時間",
        "type": "HKCategoryTypeIdentifierSleepAnalysis",
        "unit": "h",
        "aggregation": "sum",
        "category": "sleep_duration",
    },
    {
        "key": "stand_hours",
        "label": "スタンド時間",
        "type": "HKCategoryTypeIdentifierAppleStandHour",
        "unit": "h",
        "aggregation": "sum",
        "category": "stand_count",
    },
]


def daily_values_for_metric(
    conn,
    mdef: dict[str, str],
    start_date_str: str,
    end_date_str: str,
) -> dict[str, float]:
    """Return the per-day scalar value for one metric (always daily).

    Quantity metrics use ``sum`` when ``aggregation == "sum"`` and ``avg``
    otherwise. Category metrics (sleep/stand) use total hours per day.
    Sparse: days without data are omitted.
    """
    cat = mdef.get("category")
    if cat == "sleep_duration":
        return hc_queries.get_daily_category_durations(
            conn,
            type_=mdef["type"],
            start_date=start_date_str,
            end_date=end_date_str,
            allowed_values=SLEEP_ALLOWED_VALUES,
        )
    if cat == "stand_count":
        daily_counts = hc_queries.get_daily_stand_counts(
            conn, start_date=start_date_str, end_date=end_date_str
        )
        return {day: float(cnt) for day, cnt in daily_counts.items()}
    daily_agg = hc_queries.get_daily_aggregates(
        conn, type_=mdef["type"], start_date=start_date_str, end_date=end_date_str
    )
    out: dict[str, float] = {}
    agg = mdef["aggregation"]
    for day, v in daily_agg.items():
        out[day] = float(v["sum"]) if agg == "sum" else float(v["avg"])
    return out
