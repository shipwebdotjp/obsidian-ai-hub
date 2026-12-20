import calendar
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity import segment_store as activity_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.planner import categories as category_store
from obsidian_ai_hub.summary import store as summary_store
from obsidian_ai_hub.utils import config, reader

JST = ZoneInfo("Asia/Tokyo")


def _missing_summary_targets(
    selected_start: str,
    selected_end: str,
    include_days: bool,
    reference_date: date | None = None,
) -> list[dict]:
    """Return completed, recoverable gaps in dependency order for the displayed range."""
    start = datetime.strptime(selected_start, "%Y-%m-%d").date()
    end = datetime.strptime(selected_end, "%Y-%m-%d").date()
    if reference_date is None:
        reference_date = datetime.now().date()
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT period_key FROM summaries WHERE period_type = 'day'")
        daily_keys = {row[0] for row in cursor.fetchall()}
        cursor.execute("SELECT period_key, period_start, period_end FROM summaries WHERE period_type = 'week'")
        weeks = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT period_key FROM summaries WHERE period_type = 'month'")
        months = {row[0] for row in cursor.fetchall()}
        cursor.execute(
            "SELECT DISTINCT activity_date FROM activity_segments WHERE activity_date >= ? AND activity_date <= ?",
            (selected_start, selected_end),
        )
        activity_dates = {row[0] for row in cursor.fetchall()}
    finally:
        conn.close()

    targets: list[dict] = []
    if include_days:
        current = start
        while current <= end:
            key = current.isoformat()
            has_note = reader.get_daily_note_path(datetime.combine(current, datetime.min.time())).exists()
            date_compact = current.strftime("%Y%m%d")
            has_conversation = config.AI_LOG_PATH.exists() and any(config.AI_LOG_PATH.glob(f"*@{date_compact}*.json"))
            if (
                current < reference_date
                and key not in daily_keys
                and (key in activity_dates or has_note or has_conversation)
            ):
                targets.append({"period_type": "day", "period_key": key, "period_start": key, "period_end": key})
            current += timedelta(days=1)

    # A weekly gap exists only when at least one daily summary exists for that ISO week.
    daily_dates = [datetime.strptime(key, "%Y-%m-%d").date() for key in daily_keys if selected_start <= key <= selected_end]
    week_keys = {week["period_key"] for week in weeks}
    seen_weeks = set()
    for day in daily_dates:
        monday = day - timedelta(days=day.weekday())
        sunday = monday + timedelta(days=6)
        iso_year, iso_week, _ = day.isocalendar()
        key = f"{iso_year}-W{iso_week:02d}"
        if (
            sunday < reference_date
            and key not in week_keys
            and key not in seen_weeks
        ):
            seen_weeks.add(key)
            targets.append({"period_type": "week", "period_key": key, "period_start": monday.isoformat(), "period_end": sunday.isoformat()})

    # A monthly gap exists only when at least one weekly summary overlaps that month.
    candidate_months: set[str] = set()
    for week in weeks:
        if not week.get("period_start") or not week.get("period_end"):
            continue
        week_start = max(datetime.strptime(week["period_start"], "%Y-%m-%d").date(), start)
        week_end = min(datetime.strptime(week["period_end"], "%Y-%m-%d").date(), end)
        current = week_start.replace(day=1)
        while current <= week_end:
            candidate_months.add(current.strftime("%Y-%m"))
            current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    for key in sorted(candidate_months, reverse=True):
        if key in months:
            continue
        year, month = map(int, key.split("-"))
        last = calendar.monthrange(year, month)[1]
        month_end = date(year, month, last)
        if month_end < reference_date:
            targets.append({"period_type": "month", "period_key": key, "period_start": f"{key}-01", "period_end": f"{key}-{last:02d}"})
    return targets


# --- Dashboard services ---


def parse_iso_datetime(iso_str: str) -> datetime:
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt


def _ensure_day_built(day: date, now: datetime | None = None) -> None:
    """Refresh sealed/provisional segments for ``day`` (throttled, no LLM)."""
    try:
        from obsidian_ai_hub.activity.interpretation import ensure_segments_built

        ensure_segments_built(day, now=now)
    except Exception:
        # Dashboard reads must not fail because an on-demand build did.
        pass


def _segment_log_view(segment: dict[str, Any]) -> dict[str, Any]:
    return {
        "activity_id": segment.get("segment_id"),
        "occurred_at": segment.get("start_at"),
        "start_at": segment.get("start_at"),
        "end_at": segment.get("end_at"),
        "duration_seconds": segment.get("duration_seconds"),
        "app_name": segment.get("primary_app_name"),
        "window_title": segment.get("primary_window_title"),
        "summary": segment.get("summary"),
        "category": segment.get("category"),
        "keywords": segment.get("keywords") or [],
        "project_id": segment.get("project_id"),
        "project_name": segment.get("project_name"),
    }


def _aware_jst(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def get_day_activity_times(
    segments: list[dict[str, Any]],
    target_date_str: str,
    now: Optional[datetime] = None,
) -> tuple[float, float]:
    """Return engaged (active+passive) minutes from segment intervals.

    Overlapping segments are unioned (max engaged fraction wins per
    elementary interval) so rows cannot double-count. Segments without any
    state accounting (e.g. seeded segments) count as fully engaged; an
    away/idle-only segment legitimately contributes zero.
    """
    if now is None:
        now = datetime.now()
    now_jst = now.astimezone(JST) if now.tzinfo is not None else now.replace(tzinfo=JST)

    try:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    except ValueError:
        return 0.0, 1440.0

    if target_date > now_jst.date():
        return 0.0, 0.0

    is_today = target_date == now_jst.date()
    day_start = datetime.combine(target_date, datetime.min.time(), tzinfo=JST)

    if is_today:
        day_end = now_jst
        total_seconds = max(0.0, (now_jst - day_start).total_seconds())
    else:
        day_end = day_start + timedelta(days=1)
        total_seconds = 24 * 3600.0

    weighted: list[tuple[datetime, datetime, float]] = []
    for segment in segments:
        start_raw = segment.get("start_at") or segment.get("occurred_at")
        end_raw = segment.get("end_at")
        if not start_raw:
            continue
        start_dt = _aware_jst(start_raw)
        if start_dt is None:
            continue
        end_dt = _aware_jst(end_raw) if end_raw else start_dt + timedelta(minutes=15)
        if end_dt is None:
            continue
        overlap_start = max(start_dt, day_start)
        overlap_end = min(end_dt, day_end)
        if overlap_end <= overlap_start:
            continue
        duration = (end_dt - start_dt).total_seconds()
        stats = segment.get("time_stats") if isinstance(segment.get("time_stats"), dict) else {}
        state_seconds = stats.get("state_seconds") if isinstance(stats.get("state_seconds"), dict) else {}
        engaged = float(state_seconds.get("active_input", 0.0)) + float(
            state_seconds.get("passive_engaged", 0.0)
        )
        has_state_accounting = bool(state_seconds) and duration > 0
        fraction = engaged / duration if has_state_accounting else 1.0
        fraction = min(1.0, max(0.0, fraction))
        weighted.append((overlap_start, overlap_end, fraction))

    total_active_seconds = 0.0
    if weighted:
        points = sorted({point for start, end, _f in weighted for point in (start, end)})
        for left, right in zip(points, points[1:]):
            span = (right - left).total_seconds()
            if span <= 0:
                continue
            midpoint = left + (right - left) / 2
            fraction = max(
                (f for s, e, f in weighted if s <= midpoint < e), default=0.0
            )
            total_active_seconds += span * fraction

    active_minutes = total_active_seconds / 60.0
    inactive_minutes = max(0.0, total_seconds - total_active_seconds) / 60.0
    return round(active_minutes, 2), round(inactive_minutes, 2)


def get_dashboard_home(now: Optional[datetime] = None) -> dict:
    if now is None:
        now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    yesterday_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    # Monthly summaries are generated for the previous month by default, so the
    # home card follows the same target as the weekly (latest) and daily
    # (yesterday) cards instead of an always-missing current month.
    previous_month_str = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    previous_month_summary = summary_store.get_summary_by_period(
        "month", previous_month_str
    )

    # Latest weekly summary
    conn = get_db_connection()
    latest_week_summary = None
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM summaries WHERE period_type = 'week' ORDER BY period_key DESC LIMIT 1"
        )
        row = cursor.fetchone()
        if row:
            latest_week_summary = summary_store.get_summary_by_id(
                row["summary_id"], conn=conn
            )
    finally:
        conn.close()

    # Yesterday's summary
    yesterday_summary = summary_store.get_summary_by_period("day", yesterday_str)

    # Today's activity (segments are built from observations on demand;
    # nightly interpretation fills in summaries later)
    _ensure_day_built(now.date(), now=now)
    today_logs = activity_store.get_segments_by_date(today_str)
    mapped_logs = [_segment_log_view(log) for log in today_logs]

    active_mins, inactive_mins = get_day_activity_times(today_logs, today_str, now)

    return {
        "previous_month_summary": previous_month_summary,
        "latest_week_summary": latest_week_summary,
        "yesterday_summary": yesterday_summary,
        "today_activity": {
            "date": today_str,
            "active_minutes": active_mins,
            "inactive_minutes": inactive_mins,
            "logs": mapped_logs,
        },
    }


def find_selectable_years() -> list[str]:
    conn = get_db_connection()
    years = set()
    try:
        cursor = conn.cursor()
        # From summaries
        cursor.execute("SELECT DISTINCT period_key FROM summaries")
        for row in cursor.fetchall():
            key = row[0]
            if len(key) >= 4 and key[:4].isdigit():
                years.add(key[:4])
        # From activity_segments
        cursor.execute("SELECT DISTINCT activity_date FROM activity_segments")
        for row in cursor.fetchall():
            key = row[0]
            if len(key) >= 4 and key[:4].isdigit():
                years.add(key[:4])
    finally:
        conn.close()

    if not years:
        return [datetime.now().strftime("%Y")]
    return sorted(list(years), reverse=True)


def get_dashboard_browse(
    year: Optional[str] = None,
    month: Optional[str] = None,
) -> dict:
    selectable_years = find_selectable_years()

    if year is None and month is None:
        selected_year = selectable_years[0]
    elif month is not None:
        selected_year = month.split("-")[0]
        if year is not None and year != selected_year:
            raise ValueError("Year and Month do not match")
    else:
        selected_year = year

    # Selection mode
    if month is None:
        # Year-level browse
        selected_start = f"{selected_year}-01-01"
        selected_end = f"{selected_year}-12-31"

        # Month summaries in that year
        months_summaries = summary_store.get_summaries_by_period_range(
            period_type="month",
            start_key=f"{selected_year}-01",
            end_key=f"{selected_year}-12",
            desc=True,
        )

        # Weeks overlapping that year
        overlapping_weeks = summary_store.get_overlapping_week_summaries(
            start_date_str=selected_start,
            end_date_str=selected_end,
        )

        return {
            "selectable_years": selectable_years,
            "selected_year": selected_year,
            "selected_month": None,
            "months": months_summaries,
            "weeks": overlapping_weeks,
            "days": [],
            "missing_summary_targets": _missing_summary_targets(selected_start, selected_end, include_days=False),
        }
    else:
        # Month-level browse
        yr, mn = map(int, month.split("-"))
        _, last_day = calendar.monthrange(yr, mn)
        selected_start = f"{month}-01"
        selected_end = f"{month}-{last_day:02d}"

        # Weeks overlapping that month
        overlapping_weeks = summary_store.get_overlapping_week_summaries(
            start_date_str=selected_start,
            end_date_str=selected_end,
        )

        # Days list with either daily summary or activity logs
        conn = get_db_connection()
        days_data = {}
        try:
            cursor = conn.cursor()
            # Daily summaries in that month
            day_recs = summary_store.get_summaries_by_period_range(
                period_type="day",
                start_key=f"{month}-01",
                end_key=f"{month}-{last_day:02d}",
                desc=True,
                conn=conn,
            )
            for day_rec in day_recs:
                k = day_rec["period_key"]
                days_data[k] = {
                    "date": k,
                    "has_summary": True,
                    "summary_id": day_rec["summary_id"],
                    "summary": day_rec["summary"],
                    "topics": day_rec["topics"] or [],
                }

            # Activity log dates in that month
            cursor.execute(
                "SELECT DISTINCT activity_date FROM activity_segments WHERE activity_date LIKE ? ORDER BY activity_date DESC",
                (f"{month}-%",),
            )
            rows = cursor.fetchall()
            for r in rows:
                k = r[0]
                if k not in days_data:
                    days_data[k] = {
                        "date": k,
                        "has_summary": False,
                        "summary_id": None,
                        "summary": None,
                        "topics": [],
                    }
        finally:
            conn.close()

        sorted_days = [days_data[k] for k in sorted(days_data.keys(), reverse=True)]

        months_summaries = summary_store.get_summaries_by_period_range(
            period_type="month",
            start_key=month,
            end_key=month,
        )

        return {
            "selectable_years": selectable_years,
            "selected_year": selected_year,
            "selected_month": month,
            "months": months_summaries,
            "weeks": overlapping_weeks,
            "days": sorted_days,
            "missing_summary_targets": _missing_summary_targets(selected_start, selected_end, include_days=True),
        }


def get_dashboard_day_details(target_date_str: str) -> dict:
    try:
        _ensure_day_built(datetime.strptime(target_date_str, "%Y-%m-%d").date())
    except ValueError:
        pass
    day_summary = summary_store.get_summary_by_period("day", target_date_str)

    logs = activity_store.get_segments_by_date(target_date_str)
    mapped_logs = [_segment_log_view(log) for log in logs]

    active_mins, inactive_mins = get_day_activity_times(logs, target_date_str)

    return {
        "date": target_date_str,
        "summary": day_summary,
        "active_minutes": active_mins,
        "inactive_minutes": inactive_mins,
        "logs": mapped_logs,
    }


def get_dashboard_stats(
    start_date_str: str,
    end_date_str: str,
) -> dict:
    try:
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError("Invalid date format. Use YYYY-MM-DD")

    if start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date")

    now = datetime.now(JST)
    today = now.date()
    if start_date <= today <= end_date:
        _ensure_day_built(today, now=now)

    duration = (end_date - start_date).days + 1

    if duration > 3660:
        raise ValueError("Date range exceeds maximum limit of 10 years (3660 days)")

    if duration <= 45:
        granularity = "day"
    elif duration <= 366:
        granularity = "week"
    else:
        granularity = "month"

    all_day_summaries = summary_store.get_summaries_by_period_range(
        period_type="day",
        start_key=start_date_str,
        end_key=end_date_str,
    )

    topic_freq = {}
    keyword_freq = {}
    for s in all_day_summaries:
        for t in s.get("topics") or []:
            topic_freq[t] = topic_freq.get(t, 0) + 1
        for k in s.get("keywords") or []:
            keyword_freq[k] = keyword_freq.get(k, 0) + 1

    candidate_topics = [
        t for t, _ in sorted(topic_freq.items(), key=lambda x: x[1], reverse=True)[:20]
    ]
    candidate_keywords = [
        k
        for k, _ in sorted(keyword_freq.items(), key=lambda x: x[1], reverse=True)[:20]
    ]

    buckets_by_key = {}

    curr = start_date
    date_list = []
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
            b_start = mon.strftime("%Y-%m-%d")
            b_end = sun.strftime("%Y-%m-%d")
            b_label = f"W{iso_wk:02d}"
        else:  # month
            b_key = d.strftime("%Y-%m")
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
                "active_minutes": 0.0,
                "inactive_minutes": 0.0,
                "daily_summary_count": 0,
                "topic_counts": {},
                "keyword_counts": {},
            }

    conn = get_db_connection()
    logs_by_date = {}
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM activity_segments WHERE activity_date >= ? AND activity_date <= ? ORDER BY start_at ASC",
            (start_date_str, end_date_str),
        )
        for row in cursor.fetchall():
            act = activity_store.deserialize_segment(row)
            d_str = act["activity_date"]
            if d_str not in logs_by_date:
                logs_by_date[d_str] = []
            logs_by_date[d_str].append(act)
    finally:
        conn.close()

    now_dt = datetime.now()
    for d in date_list:
        d_str = d.strftime("%Y-%m-%d")
        day_logs = logs_by_date.get(d_str, [])
        act_mins, inact_mins = get_day_activity_times(day_logs, d_str, now_dt)

        if granularity == "day":
            b_key = d_str
        elif granularity == "week":
            iso_yr, iso_wk, _ = d.isocalendar()
            b_key = f"{iso_yr}-W{iso_wk:02d}"
        else:  # month
            b_key = d.strftime("%Y-%m")

        b = buckets_by_key[b_key]
        b["active_minutes"] = round(b["active_minutes"] + act_mins, 2)
        b["inactive_minutes"] = round(b["inactive_minutes"] + inact_mins, 2)

    for s in all_day_summaries:
        pk = s["period_key"]
        p_dt = datetime.strptime(pk, "%Y-%m-%d").date()
        if granularity == "day":
            b_key = pk
        elif granularity == "week":
            iso_yr, iso_wk, _ = p_dt.isocalendar()
            b_key = f"{iso_yr}-W{iso_wk:02d}"
        else:
            b_key = p_dt.strftime("%Y-%m")

        if b_key in buckets_by_key:
            b = buckets_by_key[b_key]
            b["daily_summary_count"] += 1

            for t in set(s.get("topics") or []):
                b["topic_counts"][t] = b["topic_counts"].get(t, 0) + 1

            for k in set(s.get("keywords") or []):
                b["keyword_counts"][k] = b["keyword_counts"].get(k, 0) + 1

    sorted_buckets = [buckets_by_key[k] for k in sorted(buckets_by_key.keys())]

    hourly_category_buckets = []
    for hour in range(24):
        hourly_category_buckets.append({
            "hour": hour,
            "total_log_count": 0,
            "category_counts": {},
        })

    all_logs_in_range = [
        log for day_logs in logs_by_date.values() for log in day_logs
    ]
    for log in all_logs_in_range:
        occurred_at = log.get("start_at") or log.get("occurred_at")
        if not occurred_at:
            continue
        try:
            log_dt = datetime.fromisoformat(occurred_at)
        except (ValueError, TypeError):
            continue
        hour = log_dt.hour
        category = log.get("category")
        if not category:
            category = "その他"

        bucket = hourly_category_buckets[hour]
        bucket["total_log_count"] += 1
        bucket["category_counts"][category] = (
            bucket["category_counts"].get(category, 0) + 1
        )

    activity_categories = [
        category["name"]
        for category in category_store.list_activity_categories()
    ]
    for bucket in hourly_category_buckets:
        for cat in bucket["category_counts"]:
            if cat not in activity_categories:
                activity_categories.append(cat)

    return {
        "granularity": granularity,
        "buckets": sorted_buckets,
        "candidate_topics": candidate_topics,
        "candidate_keywords": candidate_keywords,
        "activity_categories": activity_categories,
        "hourly_category_buckets": hourly_category_buckets,
    }
