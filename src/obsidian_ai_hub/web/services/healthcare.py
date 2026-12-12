"""Healthcare overview service — on-the-fly aggregation over healthcare.sqlite3.

Phase 2 adds Category types (sleep/stand) with duration/count derived from
start_date/end_date/value_text.
"""

from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta, timezone

from obsidian_ai_hub.healthcare import import_watchdog as watchdog
from obsidian_ai_hub.healthcare import periods
from obsidian_ai_hub.healthcare import queries as hc_queries
from obsidian_ai_hub.healthcare import store as hc_store
from obsidian_ai_hub.healthcare.store import get_healthcare_db_connection
from obsidian_ai_hub.utils import config

from obsidian_ai_hub.healthcare.metrics import (
    CURATED_METRICS,
    SLEEP_ALLOWED_VALUES,
    daily_values_for_metric,
)

# Backwards-compatible aliases: the sleeps/stand rules live in healthcare.metrics.
_SLEEP_ALLOWED_VALUES = SLEEP_ALLOWED_VALUES


def _validate_date_str(s: object) -> date:
    if not isinstance(s, str):
        raise ValueError("Invalid date format. Use YYYY-MM-DD")
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ValueError("Invalid date format. Use YYYY-MM-DD")


def _bucket_key_for_date(d: date, granularity: str) -> str:
    if granularity == "day":
        return d.strftime("%Y-%m-%d")
    if granularity == "week":
        iso_yr, iso_wk, _ = d.isocalendar()
        return f"{iso_yr}-W{iso_wk:02d}"
    return d.strftime("%Y-%m")


def get_healthcare_overview(
    start_date_str: str,
    end_date_str: str,
) -> dict:
    """Return overview timeseries for all curated metrics.

    Raises ValueError on invalid input; caller maps to HTTP 400.
    """
    start_date = _validate_date_str(start_date_str)
    end_date = _validate_date_str(end_date_str)

    if start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date")

    duration = (end_date - start_date).days + 1
    if duration > 3660:
        raise ValueError("Date range exceeds maximum limit of 10 years (3660 days)")

    # Granularity mirrors dashboard but with healthcare-typical threshold:
    # daily is most natural for wellness. Keep daily up to 60 days,
    # weekly up to ~1 year, monthly beyond.
    if duration <= 60:
        granularity: str = "day"
    elif duration <= 366:
        granularity = "week"
    else:
        granularity = "month"

    # Build bucket definitions (continuous, gap-filled) for the chosen granularity.
    buckets_by_key: dict[str, dict] = {}
    date_list: list[date] = []
    curr = start_date
    while curr <= end_date:
        date_list.append(curr)
        curr += timedelta(days=1)

    for d in date_list:
        d_str = d.strftime("%Y-%m-%d")
        if granularity == "day":
            b_key = d_str
            b_start = d_str
            b_end = d_str
            b_label = d.strftime("%m/%d")
        elif granularity == "week":
            iso_yr, iso_wk, _ = d.isocalendar()
            b_key = f"{iso_yr}-W{iso_wk:02d}"
            mon = d - timedelta(days=d.weekday())
            sun = mon + timedelta(days=6)
            # Clamp to the requested window so partial weeks aren't mislabeled
            # (boundaries are week-aligned for full middle weeks).
            b_start = max(mon, start_date).strftime("%Y-%m-%d")
            b_end = min(sun, end_date).strftime("%Y-%m-%d")
            b_label = f"W{iso_wk:02d}"
        else:  # month
            b_key = _bucket_key_for_date(d, granularity)
            _, last_day = calendar.monthrange(d.year, d.month)
            b_start = f"{b_key}-01"
            b_end = f"{b_key}-{last_day:02d}"
            b_label = d.strftime("%Y/%m")

        if b_key not in buckets_by_key:
            buckets_by_key[b_key] = {
                "key": b_key,
                "display_label": b_label,
                "start_date": b_start,
                "end_date": b_end,
            }

    sorted_keys = sorted(buckets_by_key.keys())
    # Pre-create empty bucket templates per metric after query, but share keys.

    conn = get_healthcare_db_connection()
    try:
        # Single grouped query for Quantity metrics to avoid N+1 scans.
        quantity_types = [m["type"] for m in CURATED_METRICS if "category" not in m]
        daily_by_type = hc_queries.get_daily_aggregates_multi(
            conn,
            types=quantity_types,
            start_date=start_date_str,
            end_date=end_date_str,
        )
        metrics_out: list[dict] = []
        for mdef in CURATED_METRICS:
            type_ = mdef["type"]
            aggregation = mdef["aggregation"]
            if mdef.get("category") == "sleep_duration":
                daily_hours = hc_queries.get_daily_category_durations(
                    conn,
                    type_=type_,
                    start_date=start_date_str,
                    end_date=end_date_str,
                    allowed_values=_SLEEP_ALLOWED_VALUES,
                )
                daily = {
                    day: {"sum": hrs, "count": 1, "avg": hrs, "min": hrs, "max": hrs}
                    for day, hrs in daily_hours.items()
                }
            elif mdef.get("category") == "stand_count":
                daily_counts = hc_queries.get_daily_stand_counts(
                    conn, start_date=start_date_str, end_date=end_date_str
                )
                daily = {
                    day: {"sum": float(cnt), "count": 1, "avg": float(cnt), "min": float(cnt), "max": float(cnt)}
                    for day, cnt in daily_counts.items()
                }
            else:
                daily = daily_by_type.get(type_, {})
            # Accumulate per bucket: need sum/count/min/max per bucket to allow
            # both sum and avg rollups.
            accum: dict[str, dict] = {}
            for k in sorted_keys:
                accum[k] = {"sum": 0.0, "count": 0, "min": None, "max": None}

            for day_str, agg in daily.items():
                # Map day to its bucket key.
                try:
                    day_d = date.fromisoformat(day_str)
                except ValueError:
                    continue
                b_key = _bucket_key_for_date(day_d, granularity)

                if b_key not in accum:
                    # Day outside computed bucket_keys shouldn't happen (we built
                    # buckets for entire range), but skip defensively.
                    continue
                bucket_acc = accum[b_key]
                # agg holds avg/min/max/sum/count for this single day's records.
                # For bucket rollup, combine daily sum/count, min of mins, max of maxs.
                bucket_acc["sum"] += agg["sum"] if agg["sum"] is not None else 0.0
                bucket_acc["count"] += agg["count"]
                if agg["min"] is not None:
                    if bucket_acc["min"] is None or agg["min"] < bucket_acc["min"]:
                        bucket_acc["min"] = agg["min"]
                if agg["max"] is not None:
                    if bucket_acc["max"] is None or agg["max"] > bucket_acc["max"]:
                        bucket_acc["max"] = agg["max"]

            # Build final bucket list in sorted order.
            buckets: list[dict] = []
            for k in sorted_keys:
                meta = buckets_by_key[k]
                a = accum[k]
                cnt = a["count"]
                if cnt == 0:
                    buckets.append(
                        {
                            "key": meta["key"],
                            "display_label": meta["display_label"],
                            "start_date": meta["start_date"],
                            "end_date": meta["end_date"],
                            "value": None,
                            "avg": None,
                            "min": None,
                            "max": None,
                            "sum": None,
                            "count": 0,
                        }
                    )
                else:
                    avg_val = a["sum"] / cnt if cnt else None
                    if aggregation == "sum":
                        primary = a["sum"]
                    else:  # avg
                        primary = avg_val
                    buckets.append(
                        {
                            "key": meta["key"],
                            "display_label": meta["display_label"],
                            "start_date": meta["start_date"],
                            "end_date": meta["end_date"],
                            "value": primary,
                            "avg": avg_val,
                            "min": a["min"],
                            "max": a["max"],
                            "sum": a["sum"],
                            "count": cnt,
                        }
                    )

            # latest / previous / delta
            latest_value = None
            previous_value = None
            delta_pct = None
            # walk backwards to find latest non-null
            latest_idx = -1
            for idx in range(len(buckets) - 1, -1, -1):
                if buckets[idx]["value"] is not None:
                    latest_idx = idx
                    latest_value = buckets[idx]["value"]
                    break
            if latest_idx != -1:
                for idx in range(latest_idx - 1, -1, -1):
                    if buckets[idx]["value"] is not None:
                        previous_value = buckets[idx]["value"]
                        break
                if (
                    latest_value is not None
                    and previous_value is not None
                    and previous_value != 0
                ):
                    delta_pct = round(
                        ((latest_value - previous_value) / abs(previous_value)) * 100, 1
                    )

            metrics_out.append(
                {
                    "key": mdef["key"],
                    "label": mdef["label"],
                    "type": mdef["type"],
                    "unit": mdef["unit"],
                    "aggregation": mdef["aggregation"],
                    "latest_value": latest_value,
                    "previous_value": previous_value,
                    "delta_pct": delta_pct,
                    "buckets": buckets,
                }
            )

        return {
            "start_date": start_date_str,
            "end_date": end_date_str,
            "granularity": granularity,
            "metrics": metrics_out,
        }
    finally:
        conn.close()


def get_healthcare_correlation(
    metric_x_key: str,
    metric_y_key: str,
    start_date_str: str,
    end_date_str: str,
) -> dict:
    """Return daily paired values and Pearson correlation for two metrics.

    Always uses daily granularity regardless of range length so the scatter
    has maximal points. Raises ValueError on invalid input.
    """
    # Validate metric keys
    by_key = {m["key"]: m for m in CURATED_METRICS}
    if metric_x_key not in by_key:
        raise ValueError(f"Unknown metric_x: {metric_x_key}")
    if metric_y_key not in by_key:
        raise ValueError(f"Unknown metric_y: {metric_y_key}")

    start_date = _validate_date_str(start_date_str)
    end_date = _validate_date_str(end_date_str)
    if start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date")
    duration = (end_date - start_date).days + 1
    if duration > 3660:
        raise ValueError("Date range exceeds maximum limit of 10 years (3660 days)")

    mx = by_key[metric_x_key]
    my = by_key[metric_y_key]

    conn = get_healthcare_db_connection()
    try:
        x_map = daily_values_for_metric(conn, mx, start_date_str, end_date_str)
        y_map = daily_values_for_metric(conn, my, start_date_str, end_date_str)

        common_days = sorted(set(x_map.keys()) & set(y_map.keys()))
        points = [{"date": d, "x": x_map[d], "y": y_map[d]} for d in common_days]

        n = len(points)
        pearson_r: float | None = None
        slope: float | None = None
        intercept: float | None = None

        if n >= 2:
            xs = [p["x"] for p in points]
            ys = [p["y"] for p in points]
            mean_x = sum(xs) / n
            mean_y = sum(ys) / n
            num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
            den_x = sum((x - mean_x) ** 2 for x in xs)
            den_y = sum((y - mean_y) ** 2 for y in ys)
            # Pearson
            den = (den_x * den_y) ** 0.5
            if den != 0:
                pearson_r = num / den
                # Clamp to [-1,1] for floating errors
                if pearson_r > 1:
                    pearson_r = 1.0
                elif pearson_r < -1:
                    pearson_r = -1.0
            # Regression y = slope*x + intercept
            if den_x != 0:
                slope = num / den_x
                intercept = mean_y - slope * mean_x

        return {
            "metric_x": metric_x_key,
            "metric_y": metric_y_key,
            "x_label": mx["label"],
            "y_label": my["label"],
            "x_unit": mx["unit"],
            "y_unit": my["unit"],
            "x_type": mx["type"],
            "y_type": my["type"],
            "start_date": start_date_str,
            "end_date": end_date_str,
            "granularity": "day",
            "n": n,
            "pearson_r": pearson_r,
            "regression_slope": slope,
            "regression_intercept": intercept,
            "points": points,
        }
    finally:
        conn.close()


def get_import_status() -> dict:
    """Return import freshness shared by the healthcare screen and the watchdog.

    ``is_stale`` is derived from the watchdog's own ``evaluate`` so the card
    cannot disagree with the reminder (including the no-import grace window).
    """
    stale_after_days = config.HEALTHCARE_IMPORT_STALE_DAYS
    last = hc_store.get_last_successful_import()
    finished = hc_store.parse_healthcare_timestamp(last["finished_at"]) if last else None
    stale = (
        watchdog.evaluate(
            datetime.now(timezone.utc),
            last,
            watchdog.load_state(),
            stale_after_days=stale_after_days,
        )
        is not None
    )

    conn = get_healthcare_db_connection()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS total, MAX(start_date) AS latest FROM health_records"
        ).fetchone()
        record_count = int(row["total"] or 0)
        latest_raw = str(row["latest"] or "")
    finally:
        conn.close()

    latest_record_date = latest_raw[:10] or None
    if finished is None:
        return {
            "last_import_id": None,
            "last_finished_at": None,
            "last_export_date": None,
            "days_since": None,
            "latest_record_date": latest_record_date,
            "record_count": record_count,
            "stale_after_days": stale_after_days,
            "is_stale": stale,
        }

    days_since = max(
        0, (datetime.now(timezone.utc) - finished.astimezone(timezone.utc)).days
    )
    return {
        "last_import_id": last["import_id"],
        "last_finished_at": finished.isoformat(),
        "last_export_date": last.get("export_date"),
        "days_since": days_since,
        "latest_record_date": latest_record_date,
        "record_count": record_count,
        "stale_after_days": stale_after_days,
        "is_stale": stale,
    }


def _summary_payload(row: dict) -> dict:
    def _load(value: object, fallback):
        try:
            parsed = json.loads(str(value or ""))
        except (TypeError, ValueError):
            return fallback
        return parsed if isinstance(parsed, type(fallback)) else fallback

    return {
        "summary_id": row["summary_id"],
        "period_type": row["period_type"],
        "period_key": row["period_key"],
        "period_label": periods.period_label(row["period_type"], row["period_key"]),
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "generated_at": row["generated_at"],
        "provider": row["provider"],
        "model": row["model"],
        "narrative": row["narrative"],
        "highlights": [str(item) for item in _load(row.get("highlights_json"), [])],
        "flags": _load(row.get("flags_json"), {}),
    }


def list_health_summaries(limit: int = 24) -> list[dict]:
    rows = hc_store.list_health_summaries(limit=limit)
    return [_summary_payload(row) for row in rows]


def get_health_summary(period_type: str, period_key: str) -> dict | None:
    row = hc_store.get_health_summary(period_type, period_key)
    return _summary_payload(row) if row is not None else None
