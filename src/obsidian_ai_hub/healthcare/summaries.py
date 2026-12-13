"""Period summaries over healthcare.sqlite3 (month / quarter / year).

The model never sees raw HealthKit rows: the input is a deterministic aggregate
(per-metric distribution, missing days, workouts) built here. Parents
(quarter/year) consume their children's stored summaries instead of re-reading
raw data, so a missing child blocks the parent until the next run.

Privacy: the aggregate excludes ``Me`` (birth date), ``HKDevice``, ECG
waveforms and raw records.
"""

from __future__ import annotations

import json
import logging
import statistics
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from obsidian_ai_hub.healthcare import periods, store
from obsidian_ai_hub.healthcare.metrics import CURATED_METRICS, daily_values_for_metric
from obsidian_ai_hub.utils import config, llm_client, prompt

logger = logging.getLogger(__name__)

SUMMARY_SCHEMA_VERSION = 1
# A retry covers an invalid JSON response. Truncation (the usual cause) is
# deterministic at a fixed budget, so each retry doubles max_tokens up to a cap.
# A period that still fails stays unwritten and is retried by the next run.
SUMMARY_ATTEMPTS = 2
SUMMARY_MAX_TOKENS_CAP = 8192


class SummaryError(RuntimeError):
    """A summary could not be produced (bad model output, empty result)."""


class MissingChildSummary(SummaryError):
    """A parent period is not generated before its children exist."""


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def _subtract_months(day: date, months: int) -> date:
    year = day.year - (months // 12)
    month = day.month - (months % 12)
    if month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1)


def _metric_stats(daily: dict[str, float], period_days: int, aggregation: str) -> dict:
    values = sorted(daily.values())
    if not values:
        return {
            "days_with_data": 0,
            "days_missing": period_days,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "total": None,
        }
    return {
        "days_with_data": len(values),
        "days_missing": max(0, period_days - len(values)),
        "mean": _round(statistics.fmean(values)),
        "median": _round(statistics.median(values)),
        "min": _round(values[0]),
        "max": _round(values[-1]),
        # A total is only meaningful when the daily value is itself a sum.
        "total": _round(sum(values)) if aggregation == "sum" else None,
    }


def _workouts(conn, start: date, end: date) -> list[dict]:
    rows = conn.execute(
        """
        SELECT activity_type,
               COUNT(*) AS sessions,
               COALESCE(SUM(
                   CASE duration_unit
                       WHEN 's' THEN duration / 60.0
                       WHEN 'hr' THEN duration * 60.0
                       ELSE duration
                   END
               ), 0) AS duration_minutes
        FROM health_workouts
        WHERE start_date >= ? AND start_date < ?
        GROUP BY activity_type
        ORDER BY sessions DESC, activity_type ASC
        """,
        (start.isoformat(), (end + timedelta(days=1)).isoformat()),
    ).fetchall()
    return [
        {
            "activity_type": row["activity_type"],
            "sessions": int(row["sessions"] or 0),
            "duration_minutes": round(float(row["duration_minutes"] or 0.0)),
        }
        for row in rows
    ]


def build_month_input(conn, start: date, end: date) -> dict:
    """Deterministic aggregate for one calendar month."""
    period_days = (end - start).days + 1
    metrics = []
    for mdef in CURATED_METRICS:
        daily = daily_values_for_metric(conn, mdef, start.isoformat(), end.isoformat())
        stats = _metric_stats(daily, period_days, mdef["aggregation"])
        metrics.append(
            {
                "key": mdef["key"],
                "label": mdef["label"],
                "unit": mdef["unit"],
                "aggregation": mdef["aggregation"],
                **stats,
            }
        )

    return {
        "period": {
            "type": "month",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": period_days,
        },
        "metrics": metrics,
        "workouts": _workouts(conn, start, end),
        "flags": {
            "days_in_period": period_days,
            "metrics_without_data": [m["key"] for m in metrics if m["days_with_data"] == 0],
            "max_missing_days": max((m["days_missing"] for m in metrics), default=period_days),
        },
    }


def _compact_child(row: dict) -> dict:
    """Reduce a stored child summary to what the parent prompt needs."""
    try:
        highlights = json.loads(row.get("highlights_json") or "[]")
    except (TypeError, ValueError):
        highlights = []
    metrics = []
    try:
        child_input = json.loads(row.get("input_json") or "{}")
    except (TypeError, ValueError):
        child_input = {}
    for metric in child_input.get("metrics", [])[: len(CURATED_METRICS)]:
        metrics.append(
            {
                "key": metric.get("key"),
                "label": metric.get("label"),
                "unit": metric.get("unit"),
                "mean": metric.get("mean"),
                "total": metric.get("total"),
                "days_with_data": metric.get("days_with_data"),
            }
        )
    return {
        "period_key": row.get("period_key"),
        "narrative": row.get("narrative"),
        "highlights": highlights,
        "metrics": metrics,
    }


def _rollup_child_metrics(compact_children: list[dict]) -> list[dict]:
    """Combine child metric summaries so a year keeps quantitative context.

    ``mean`` is the mean of the child means, ``total`` the sum of the child
    totals (only for sum-aggregated metrics), and ``days_with_data`` adds up.
    """
    rolled: dict[str, dict] = {}
    for child in compact_children:
        for metric in child.get("metrics", []):
            key = metric.get("key")
            if not key:
                continue
            entry = rolled.setdefault(
                key,
                {
                    "key": key,
                    "label": metric.get("label"),
                    "unit": metric.get("unit"),
                    "days_with_data": 0,
                    "total": 0.0,
                    "has_total": False,
                    "means": [],
                },
            )
            entry["days_with_data"] += int(metric.get("days_with_data") or 0)
            if metric.get("mean") is not None:
                entry["means"].append(float(metric["mean"]))
            if metric.get("total") is not None:
                entry["total"] += float(metric["total"])
                entry["has_total"] = True

    out = []
    for entry in rolled.values():
        means = entry.pop("means")
        has_total = entry.pop("has_total")
        total = entry.pop("total")
        entry["mean"] = _round(statistics.fmean(means)) if means else None
        entry["total"] = _round(total) if has_total else None
        out.append(entry)
    return out


def build_parent_input(period_type: str, key: str, children: list[dict]) -> dict:
    start, end = periods.period_bounds(period_type, key)
    compact = [_compact_child(child) for child in children]
    return {
        "period": {
            "type": period_type,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": (end - start).days + 1,
        },
        "metrics": _rollup_child_metrics(compact),
        "children": compact,
        "flags": {"children": [child.get("period_key") for child in children]},
    }


def _parse_model_json(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1])
        else:
            raise SummaryError("LLM response started with a code fence but was truncated")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SummaryError(f"LLM response was not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise SummaryError("LLM response was not a JSON object")
    return data


def _load_children(period_type: str, key: str) -> list[dict]:
    children = []
    for child_type, child_key in periods.child_periods(period_type, key):
        row = store.get_health_summary(child_type, child_key)
        if row is None:
            raise MissingChildSummary(
                f"{child_type} {child_key} is missing; {period_type} {key} waits"
            )
        children.append(row)
    return children


def generate_period_summary(
    period_type: str,
    key: str,
    *,
    dry_run: bool = False,
) -> dict:
    """Generate and persist one summary. With ``dry_run`` only return the input."""
    if period_type not in periods.PERIOD_TYPES:
        raise ValueError(f"Unsupported period type: {period_type}")
    start, end = periods.period_bounds(period_type, key)

    if period_type == "month":
        conn = store.get_healthcare_db_connection()
        try:
            payload = build_month_input(conn, start, end)
        finally:
            conn.close()
    else:
        children = _load_children(period_type, key)
        payload = build_parent_input(period_type, key, children)

    rendered = prompt.render_prompt(
        config.HEALTHCARE_SUMMARY_PROMPT_PATH,
        {
            "PERIOD_TYPE": period_type,
            "PERIOD_LABEL": periods.period_label(period_type, key),
            "PERIOD_START": start.isoformat(),
            "PERIOD_END": end.isoformat(),
            "INPUT_JSON": json.dumps(payload, ensure_ascii=False, indent=2),
        },
    )
    if dry_run:
        return {"period_type": period_type, "period_key": key, "input": payload, "prompt": rendered}

    last_error: SummaryError | None = None
    narrative = ""
    data: dict = {}
    max_tokens = config.HEALTHCARE_SUMMARY_MAX_TOKENS
    for attempt in range(1, SUMMARY_ATTEMPTS + 1):
        try:
            response = llm_client.generate_llm_response(
                provider=config.HEALTHCARE_SUMMARY_PROVIDER,
                model=config.HEALTHCARE_SUMMARY_MODEL,
                prompt=rendered,
                temperature=0.2,
                max_tokens=max_tokens,
            )
            data = _parse_model_json(response)
            narrative = str(data.get("narrative") or "").strip()
            if not narrative:
                raise SummaryError("LLM response had no narrative")
        except Exception as exc:
            # Provider/network errors are recorded per period as well; the run
            # still ends in SummaryError, so the period is retried next time.
            if isinstance(exc, SummaryError):
                last_error = exc
            else:
                last_error = SummaryError(f"{type(exc).__name__}: {exc}")
            logger.warning(
                "healthcare summary attempt %d/%d failed for %s %s: %s",
                attempt,
                SUMMARY_ATTEMPTS,
                period_type,
                key,
                last_error,
            )
            max_tokens = min(SUMMARY_MAX_TOKENS_CAP, max_tokens * 2)
            continue
        break
    if not narrative:
        raise last_error or SummaryError("LLM response had no narrative")

    raw_highlights = data.get("highlights")
    highlights = []
    if isinstance(raw_highlights, list):
        for item in raw_highlights[:8]:
            text = " ".join(str(item or "").split())
            if text:
                highlights.append(text[:200])

    record = {
        "summary_id": f"hsum_{uuid4().hex[:16]}",
        "period_type": period_type,
        "period_key": key,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": config.HEALTHCARE_SUMMARY_PROVIDER,
        "model": config.HEALTHCARE_SUMMARY_MODEL,
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "input_json": json.dumps(payload, ensure_ascii=False),
        "narrative": narrative,
        "highlights_json": json.dumps(highlights, ensure_ascii=False),
        "flags_json": json.dumps(payload.get("flags") or {}, ensure_ascii=False),
    }
    return store.upsert_health_summary(record)


def ensure_summaries(
    *,
    as_of: date | None = None,
    lookback_months: int | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> list[dict]:
    """Fill every completed period that has no summary yet.

    Months are generated before quarters and quarters before years, so a parent
    can always read its children. A failed or missing child only postpones the
    parent; the next run retries.
    """
    as_of = as_of or date.today()
    lookback = (
        lookback_months
        if lookback_months is not None
        else config.HEALTHCARE_SUMMARY_LOOKBACK_MONTHS
    )
    first_day = _subtract_months(as_of.replace(day=1), max(1, lookback))

    generated: list[dict] = []
    failures: list[str] = []
    for period_type in periods.PERIOD_TYPES:
        for period in periods.completed_periods(
            period_type, first_day=first_day, as_of=as_of
        ):
            if not force and store.get_health_summary(
                period["period_type"], period["period_key"]
            ) is not None:
                continue
            try:
                result = generate_period_summary(
                    period["period_type"], period["period_key"], dry_run=dry_run
                )
            except MissingChildSummary as exc:
                # Expected when the lookback window does not cover every child
                # (for example a quarter that starts before the window). The
                # next run retries; raising summary_lookback_months backfills.
                logger.info("healthcare summary postponed: %s", exc)
                continue
            except SummaryError as exc:
                # One bad period must not block the rest of the batch; it stays
                # unwritten and the run reports failure so it is retried.
                logger.error(
                    "healthcare summary failed for %s %s: %s",
                    period["period_type"],
                    period["period_key"],
                    exc,
                )
                failures.append(f"{period['period_type']} {period['period_key']}")
                continue
            generated.append(result)
            logger.info(
                "healthcare summary %s: %s %s",
                "prepared (dry run)" if dry_run else "generated",
                period["period_type"],
                period["period_key"],
            )

    if failures:
        raise SummaryError(
            f"{len(failures)} period(s) failed: " + ", ".join(failures[:5])
        )
    return generated
