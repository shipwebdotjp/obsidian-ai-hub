"""Expand the regularly_*_events config rules across a display range.

The config file (config.yml: regularly_weekday_events / regularly_date_events)
is the single source of truth for recurring events. Rules are expanded
computationally for the requested range; recurring items are read-only and can
never be edited, rejected, or promoted to Apple.

Each occurrence carries a stable ``rule_id`` and ``source_ref`` so the Planner
can materialize past occurrences into time records and hide skipped ones
without changing history when a rule's time is edited.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

CAT_TASK = 1
CAT_EVENT = 2
WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"]
DEFAULT_TZ = ZoneInfo("Asia/Tokyo")
RULE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def get_weekday_rule_dates(
    target_date: date, weekdays: List[int], nth: List[int]
) -> List[date]:
    """Return dates within the month of target_date that match weekday numbers
    and nth occurrences (0=Sunday..6=Saturday, nth 1-based).
    """
    year = target_date.year
    month = target_date.month
    results: List[date] = []

    for weekday in weekdays:
        days_in_month: List[date] = []
        for d in range(1, 32):
            try:
                dt = date(year, month, d)
            except ValueError:
                break
            if dt.weekday() == (weekday - 1 if weekday != 0 else 6):
                days_in_month.append(dt)

        for idx, dd in enumerate(days_in_month, start=1):
            if idx in nth:
                results.append(dd)

    return results


def get_monthday_rule_dates(target_day: date, dates: List[int]) -> List[date]:
    """Return concrete date objects in the same year/month as target_day for the
    provided day numbers (0 = last day of month). Invalid dates are skipped.
    """
    results: List[date] = []
    year = target_day.year
    month = target_day.month
    for d in dates:
        if d == 0:
            if month == 12:
                next_month_first = date(year + 1, 1, 1)
            else:
                next_month_first = date(year, month + 1, 1)
            results.append(next_month_first - timedelta(days=1))
            continue
        try:
            results.append(date(year, month, d))
        except ValueError:
            pass
    return results


def is_date_in_list(target: date, days: List[date]) -> bool:
    return any(
        d.year == target.year and d.month == target.month and d.day == target.day
        for d in days
    )


def _matches_weekday_rule(target_day: date, rule: list) -> bool:
    nth = rule[0]
    days_string = rule[1]
    day_offset = rule[2]
    days_number = [WEEKDAYS.index(w) for w in days_string]
    target = target_day - timedelta(days=day_offset)
    target_dates = get_weekday_rule_dates(target, days_number, nth)
    return is_date_in_list(target, target_dates)


def _matches_date_rule(target_day: date, rule: list) -> bool:
    day_numbers = rule[0]
    day_offset = rule[1]
    target = target_day - timedelta(days=day_offset)
    target_dates = get_monthday_rule_dates(target, day_numbers)
    return is_date_in_list(target, target_dates)


def _parse_time_str(value: Any) -> Optional[time]:
    """Parse HH:MM or HH:MM:SS into time object, or None for empty/invalid."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            dt = datetime.strptime(s, fmt)
            return time(dt.hour, dt.minute, dt.second)
        except ValueError:
            continue
    logger.warning("Invalid recurring time format '%s', expected HH:MM", value)
    return None


def _build_recurring_times(
    current: date, start_raw: Any, end_raw: Any
) -> tuple[Optional[str], Optional[str], bool]:
    """Return (start_iso, end_iso, all_day) for a recurring item on `current`.

    - start_raw / end_raw: rule start/end time strings (may be missing)
    - all_day = True when start time is None
    - ISO strings are in Asia/Tokyo (e.g. 2026-08-20T10:00:00+09:00)
    """
    start_t = _parse_time_str(start_raw)
    if start_t is None:
        return None, None, True
    end_t = _parse_time_str(end_raw)
    # If end is invalid but raw was provided, drop it and keep start only
    start_dt = datetime.combine(current, start_t).replace(tzinfo=DEFAULT_TZ)
    start_iso = start_dt.isoformat()
    if end_t is None:
        return start_iso, None, False
    end_dt = datetime.combine(current, end_t).replace(tzinfo=DEFAULT_TZ)
    # Keep end even if earlier than start (e.g. overnight is not expected for recurring);
    # caller can decide to display as-is. Do not swap.
    return start_iso, end_dt.isoformat(), False


def _split_rule_id(rule: list) -> tuple[list, Optional[str], bool]:
    """Split an optional trailing ``{"id": "..."}`` from a recurring rule.

    Returns ``(core_fields, explicit_id, id_valid)``. An invalid explicit ID
    keeps the rule displayable but marks it as not auto-recordable. A missing
    ID is valid and falls back to the identity hash.
    """
    if rule and isinstance(rule[-1], dict):
        meta = rule[-1]
        core = rule[:-1]
        explicit = meta.get("id")
        if explicit is None:
            return core, None, True
        if not isinstance(explicit, str) or not RULE_ID_PATTERN.match(explicit):
            logger.warning("Invalid recurring rule id: %r", explicit)
            return core, None, False
        return core, explicit, True
    return rule, None, True


def _identity_hash(rule_kind: str, fields: list) -> str:
    payload = json.dumps(
        [rule_kind, *fields],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _weekday_rule_identity(rule: list, title: Any, category: Any) -> str:
    return _identity_hash(
        "weekday",
        [rule[0], rule[1], rule[2], title, category],
    )


def _date_rule_identity(rule: list, title: Any, category: Any) -> str:
    return _identity_hash(
        "date",
        [rule[0], rule[1], title, category],
    )


def _prepare_weekday_rules(raw_rules: list[Any]) -> list[dict]:
    """Parse raw weekday rules once and compute stable IDs.

    Explicit IDs must be unique; if the same explicit ID appears more than
    once, every rule using it is displayed but excluded from auto-recording.
    Missing IDs fall back to the identity hash. Time fields are not part of the
    identity.
    """
    prepared: list[dict] = []
    explicit_counts: dict[str, int] = {}
    auto_variants: dict[str, set[str]] = {}
    for raw in raw_rules:
        if not isinstance(raw, (list, tuple)):
            continue
        core, explicit_id, id_valid = _split_rule_id(raw)
        if len(core) < 5:
            continue
        title = core[3]
        category = core[4]
        rule_id = explicit_id or f"auto_{_weekday_rule_identity(core, title, category)}"
        if explicit_id is not None:
            explicit_counts[explicit_id] = explicit_counts.get(explicit_id, 0) + 1
        start_raw = core[5] if len(core) > 5 else None
        end_raw = core[6] if len(core) > 6 else None
        if explicit_id is None:
            auto_variants.setdefault(rule_id, set()).add(
                f"{start_raw}|{end_raw}"
            )
        prepared.append(
            {
                "core": core,
                "explicit_id": explicit_id,
                "id_valid": id_valid,
                "title": title,
                "category": category,
                "rule_id": rule_id,
                "start_raw": start_raw,
                "end_raw": end_raw,
            }
        )

    for item in prepared:
        explicit = item["explicit_id"]
        duplicate = explicit is not None and explicit_counts.get(explicit, 0) > 1
        if duplicate:
            logger.warning(
                "Duplicate recurring rule id %r; disabling auto-record for all matching rules",
                explicit,
            )
        ambiguous_auto = (
            explicit is None
            and len(auto_variants.get(item["rule_id"], set())) > 1
        )
        if ambiguous_auto:
            logger.warning(
                "Ambiguous recurring rule id %r; set an explicit id for rules "
                "with the same shape but different times",
                item["rule_id"],
            )
        item["auto_record"] = (
            item["id_valid"] and not duplicate and not ambiguous_auto
        )
    return prepared


def _prepare_date_rules(raw_rules: list[Any]) -> list[dict]:
    prepared: list[dict] = []
    explicit_counts: dict[str, int] = {}
    auto_variants: dict[str, set[str]] = {}
    for raw in raw_rules:
        if not isinstance(raw, (list, tuple)):
            continue
        core, explicit_id, id_valid = _split_rule_id(raw)
        if len(core) < 4:
            continue
        title = core[2]
        category = core[3]
        rule_id = explicit_id or f"auto_{_date_rule_identity(core, title, category)}"
        if explicit_id is not None:
            explicit_counts[explicit_id] = explicit_counts.get(explicit_id, 0) + 1
        start_raw = core[4] if len(core) > 4 else None
        end_raw = core[5] if len(core) > 5 else None
        if explicit_id is None:
            auto_variants.setdefault(rule_id, set()).add(
                f"{start_raw}|{end_raw}"
            )
        prepared.append(
            {
                "core": core,
                "explicit_id": explicit_id,
                "id_valid": id_valid,
                "title": title,
                "category": category,
                "rule_id": rule_id,
                "start_raw": start_raw,
                "end_raw": end_raw,
            }
        )

    for item in prepared:
        explicit = item["explicit_id"]
        duplicate = explicit is not None and explicit_counts.get(explicit, 0) > 1
        if duplicate:
            logger.warning(
                "Duplicate recurring rule id %r; disabling auto-record for all matching rules",
                explicit,
            )
        ambiguous_auto = (
            explicit is None
            and len(auto_variants.get(item["rule_id"], set())) > 1
        )
        if ambiguous_auto:
            logger.warning(
                "Ambiguous recurring rule id %r; set an explicit id for rules "
                "with the same shape but different times",
                item["rule_id"],
            )
        item["auto_record"] = (
            item["id_valid"] and not duplicate and not ambiguous_auto
        )
    return prepared


def expand_recurring(start_date: date, end_date: date) -> list[dict]:
    """Expand recurring config rules into concrete items for [start, end].

    Each returned dict has: title, date (date object), category (CAT_TASK /
    CAT_EVENT), kind ('task' | 'event'), source='recurring', rule_id,
    source_ref, auto_record, plus start_time/end_time (ISO str or None) and
    all_day (bool).

    Rule formats (time extension at tail, backward compatible):
      regularly_weekday_events: [[nth], [weekdays], offset, title, category,
        start_time?, end_time?, {"id": "stable_id"}?]
      regularly_date_events:    [[dates], offset, title, category,
        start_time?, end_time?, {"id": "stable_id"}?]
    start_time/end_time: "HH:MM" or "HH:MM:SS" or None. Omitted/None => all-day.

    The stable rule ID is the explicit ``id`` when present; otherwise an
    identity hash over the rule shape (weekday/date pattern, offset, title,
    category). Times are excluded so a time edit keeps the same rule and its
    past snapshots.
    """
    if start_date > end_date:
        return []

    items: list[dict] = []
    seen_occurrences: set[str] = set()

    weekday_rules = _prepare_weekday_rules(
        list(config.REGULARLY_WEEKDAY_EVENTS or [])
    )
    date_rules = _prepare_date_rules(list(config.REGULARLY_DATE_EVENTS or []))

    current = start_date
    while current <= end_date:
        for rule in weekday_rules:
            core = rule["core"]
            if not _matches_weekday_rule(current, core):
                continue

            source_ref = f"{rule['rule_id']}:{current.isoformat()}"
            occurrence_key = (
                f"{source_ref}|{rule['title']}|{rule['start_raw']}|{rule['end_raw']}"
            )
            if occurrence_key in seen_occurrences:
                continue
            seen_occurrences.add(occurrence_key)

            start_iso, end_iso, all_day = _build_recurring_times(
                current, rule["start_raw"], rule["end_raw"]
            )
            items.append(
                {
                    "title": rule["title"],
                    "date": current,
                    "category": rule["category"],
                    "kind": "task"
                    if rule["category"] == CAT_TASK
                    else "event",
                    "source": "recurring",
                    "rule_id": rule["rule_id"],
                    "source_ref": source_ref,
                    "auto_record": rule["auto_record"],
                    "start_time": start_iso,
                    "end_time": end_iso,
                    "all_day": all_day,
                }
            )

        for rule in date_rules:
            core = rule["core"]
            if not _matches_date_rule(current, core):
                continue

            source_ref = f"{rule['rule_id']}:{current.isoformat()}"
            occurrence_key = (
                f"{source_ref}|{rule['title']}|{rule['start_raw']}|{rule['end_raw']}"
            )
            if occurrence_key in seen_occurrences:
                continue
            seen_occurrences.add(occurrence_key)

            start_iso, end_iso, all_day = _build_recurring_times(
                current, rule["start_raw"], rule["end_raw"]
            )
            items.append(
                {
                    "title": rule["title"],
                    "date": current,
                    "category": rule["category"],
                    "kind": "task"
                    if rule["category"] == CAT_TASK
                    else "event",
                    "source": "recurring",
                    "rule_id": rule["rule_id"],
                    "source_ref": source_ref,
                    "auto_record": rule["auto_record"],
                    "start_time": start_iso,
                    "end_time": end_iso,
                    "all_day": all_day,
                }
            )

        current += timedelta(days=1)

    return items
