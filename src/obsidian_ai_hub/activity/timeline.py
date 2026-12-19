"""Deterministic timeline accounting and activity segment construction.

This module is the only place segment boundaries and time percentages are
computed. It layers, in order: 10-second sampler intervals (duration-weighted),
content/state split points from screen evidence and presence samples, and
sustained-context grouping (micro switches are absorbed into their parent
segment as evidence rather than becoming segments of their own). LLM output
never reaches this layer.
"""

from __future__ import annotations

import bisect
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity import pilot_analysis
from obsidian_ai_hub.activity.evidence import load_evidence_records
from obsidian_ai_hub.activity.presence import presence_intervals
from obsidian_ai_hub.activity.segment_store import (
    SEGMENTER_VERSION,
    compute_evidence_hash,
    generate_segment_id,
)
from obsidian_ai_hub.activity.camera_store import (
    load_camera_fact_records,
    load_presence_records,
)

logger = logging.getLogger(__name__)
JST = ZoneInfo("Asia/Tokyo")

DEFAULT_MAX_GAP_SECONDS = pilot_analysis.DEFAULT_MAX_GAP_SECONDS
DEFAULT_MAX_SEGMENT_SECONDS = 3600.0
DEFAULT_MIN_CONTEXT_RUN_SECONDS = 60.0
HARD_EVIDENCE_TRIGGERS = {"initial", "context_change", "idle_return"}


@dataclass(frozen=True)
class SegmentDraft:
    segment_id: str
    activity_date: str
    start_at: datetime
    end_at: datetime
    primary_app_name: str | None
    primary_window_title: str | None
    primary_label: str | None
    time_stats: dict[str, Any]
    evidence: dict[str, Any]
    evidence_hash: str
    segmenter_version: int = SEGMENTER_VERSION

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end_at - self.start_at).total_seconds())

    def to_store_kwargs(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "activity_date": self.activity_date,
            "start_at": self.start_at.isoformat(timespec="seconds"),
            "end_at": self.end_at.isoformat(timespec="seconds"),
            "primary_app_name": self.primary_app_name,
            "primary_window_title": self.primary_window_title,
            "primary_label": self.primary_label,
            "time_stats": self.time_stats,
            "evidence": self.evidence,
            "evidence_hash": self.evidence_hash,
            "segmenter_version": self.segmenter_version,
        }


@dataclass
class _SubInterval:
    start: datetime
    end: datetime
    state: str
    app_name: str | None
    window_title: str | None
    sample: pilot_analysis.Sample | None = None
    gap_truncated: bool = False
    evidence_ids: list[str] = field(default_factory=list)

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())

    @property
    def label(self) -> str:
        return pilot_analysis.classify_activity_label(self.app_name, self.window_title)

    @property
    def context_key(self) -> tuple[str | None, str | None, str]:
        return (self.app_name, self.window_title, self.label)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def _iso(value: datetime) -> str:
    return value.astimezone(JST).isoformat(timespec="seconds")


def _round(value: float) -> float:
    return round(float(value), 2)


def _percent(part: float, total: float) -> float:
    return round(100.0 * part / total, 2) if total > 0 else 0.0


def _hamming_hex(a: Any, b: Any) -> int | None:
    if not isinstance(a, str) or not isinstance(b, str):
        return None
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return None


def _evidence_cut_times(records: Sequence[dict[str, Any]]) -> set[datetime]:
    """Evidence timestamps that mark a content/state change worth a cut."""
    cuts: set[datetime] = set()
    previous: dict[str, Any] | None = None
    for record in records:
        captured = _parse_dt(record.get("captured_at"))
        if captured is None:
            continue
        trigger = str(record.get("trigger") or "")
        changed = trigger in HARD_EVIDENCE_TRIGGERS
        if previous is not None:
            if (record.get("app_name"), record.get("window_title")) != (
                previous.get("app_name"),
                previous.get("window_title"),
            ):
                changed = True
            distance = _hamming_hex(record.get("image_hash"), previous.get("image_hash"))
            if distance is not None and distance > 10:
                changed = True
        if changed:
            cuts.add(captured)
        previous = record
    return cuts


def _split_intervals(
    intervals: Sequence[pilot_analysis.Interval],
    split_times: Sequence[datetime],
    samples_by_time: dict[datetime, pilot_analysis.Sample],
) -> list[_SubInterval]:
    times = sorted(set(split_times))
    subs: list[_SubInterval] = []
    for interval in intervals:
        points = [interval.start]
        lo = bisect.bisect_right(times, interval.start)
        hi = bisect.bisect_left(times, interval.end)
        points.extend(times[lo:hi])
        points.append(interval.end)
        sample = samples_by_time.get(interval.start)
        for start, end in zip(points, points[1:]):
            if end <= start:
                continue
            subs.append(
                _SubInterval(
                    start=start,
                    end=end,
                    state=interval.state,
                    app_name=interval.app_name,
                    window_title=interval.window_title,
                    sample=sample,
                    gap_truncated=interval.gap_truncated,
                )
            )
    return subs


def _attach_evidence(
    subs: list[_SubInterval], records: Sequence[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    parsed: list[tuple[datetime, dict[str, Any]]] = []
    for record in records:
        captured = _parse_dt(record.get("captured_at"))
        evidence_id = record.get("evidence_id")
        if captured is None or not evidence_id:
            continue
        by_id[str(evidence_id)] = record
        parsed.append((captured, record))
    starts = [sub.start for sub in subs]
    for captured, record in parsed:
        index = bisect.bisect_right(starts, captured) - 1
        if index >= 0:
            sub = subs[index]
            if sub.start <= captured < sub.end:
                sub.evidence_ids.append(str(record["evidence_id"]))
    return by_id


def _context_runs(subs: Sequence[_SubInterval]) -> list[tuple[int, int, float]]:
    """(start_index, end_index_exclusive, duration) per consecutive context run."""
    runs: list[tuple[int, int, float]] = []
    index = 0
    while index < len(subs):
        end_index = index + 1
        duration = subs[index].duration_seconds
        while end_index < len(subs):
            previous = subs[end_index - 1]
            current = subs[end_index]
            gap = (current.start - previous.end).total_seconds()
            if gap > DEFAULT_MAX_GAP_SECONDS or current.context_key != subs[index].context_key:
                break
            duration += current.duration_seconds
            end_index += 1
        runs.append((index, end_index, duration))
        index = end_index
    return runs


def _overlap_seconds(
    start: datetime, end: datetime, other_start: datetime, other_end: datetime
) -> float:
    low = max(start, other_start)
    high = min(end, other_end)
    return max(0.0, (high - low).total_seconds())


def _input_deltas(samples: Sequence[pilot_analysis.Sample]) -> tuple[dict[str, int], int]:
    by_type: Counter[str] = Counter()
    total_delta = 0
    have_type = False
    for previous, current in zip(samples, samples[1:]):
        if current.input_event_count is not None and previous.input_event_count is not None:
            if current.input_event_count >= previous.input_event_count:
                total_delta += current.input_event_count - previous.input_event_count
        for label in (
            "mouse_moved",
            "left_click",
            "right_click",
            "scroll",
            "key",
        ):
            before = previous.input_counts.get(label)
            after = current.input_counts.get(label)
            if isinstance(before, int) and isinstance(after, int) and after >= before:
                by_type[label] += after - before
                have_type = True
    total = sum(by_type.values()) if have_type else total_delta
    return dict(by_type), int(total)


def _segment_draft(
    day: date,
    group: list[_SubInterval],
    *,
    evidence_by_id: dict[str, dict[str, Any]],
    presence_spans: list[tuple[datetime, datetime, str]],
    camera_records: Sequence[dict[str, Any]],
) -> SegmentDraft:
    start = group[0].start
    end = group[-1].end
    duration = max(0.0, (end - start).total_seconds())
    state_seconds: Counter[str] = Counter()
    foreground: Counter[str] = Counter()
    apps: Counter[str] = Counter()
    windows: Counter[tuple[str | None, str | None]] = Counter()
    visible: Counter[tuple[str | None, str | None]] = Counter()
    observed = 0.0
    for sub in group:
        seconds = sub.duration_seconds
        observed += seconds
        state_seconds[sub.state] += seconds
        foreground[sub.label] += seconds
        apps[sub.app_name or "Unknown"] += seconds
        windows[(sub.app_name, sub.window_title)] += seconds
        if sub.sample is not None:
            for item in sub.sample.visible_windows:
                if isinstance(item, dict):
                    visible[(item.get("app_name"), item.get("window_title"))] += seconds

    primary_key, primary_seconds = max(windows.items(), key=lambda item: item[1])
    primary_app, primary_title = primary_key
    primary_label = pilot_analysis.classify_activity_label(primary_app, primary_title)

    samples: list[pilot_analysis.Sample] = []
    seen_sample_times: set[datetime] = set()
    for sub in group:
        if sub.sample is not None and sub.sample.sampled_at not in seen_sample_times:
            seen_sample_times.add(sub.sample.sampled_at)
            samples.append(sub.sample)
    samples.sort(key=lambda item: item.sampled_at)
    input_by_type, input_total = _input_deltas(samples)

    runs = _context_runs(group)
    switch_count = max(0, len(runs) - 1)
    short_switches: list[dict[str, Any]] = []
    for run_start, run_end, run_duration in runs:
        if run_duration < 300.0:
            first = group[run_start]
            short_switches.append(
                {
                    "label": first.label,
                    "app_name": first.app_name,
                    "window_title": first.window_title,
                    "start_at": _iso(first.start),
                    "end_at": _iso(group[run_end - 1].end),
                    "seconds": _round(run_duration),
                }
            )

    presence_seconds: Counter[str] = Counter()
    for span_start, span_end, presence in presence_spans:
        presence_seconds[presence] += _overlap_seconds(start, end, span_start, span_end)
    present_seconds = presence_seconds.get("present", 0.0)
    absent_seconds = presence_seconds.get("absent", 0.0)
    covered = present_seconds + absent_seconds
    presence_conflict = bool(
        covered > 0
        and (state_seconds.get("active_input", 0.0) + state_seconds.get("passive_engaged", 0.0)) > 0
        and absent_seconds / covered >= 0.5
    )

    camera_in_segment: list[dict[str, Any]] = []
    present_count = 0
    absent_count = 0
    in_use_objects: list[str] = []
    for record in camera_records:
        if record.get("status") != "done":
            continue
        captured = _parse_dt(record.get("captured_at"))
        if captured is None or not (start <= captured < end):
            continue
        facts = record.get("facts") if isinstance(record.get("facts"), dict) else {}
        person = facts.get("person_present")
        if person == "present":
            present_count += 1
        elif person == "absent":
            absent_count += 1
        object_use = facts.get("object_use") if isinstance(facts.get("object_use"), dict) else {}
        for obj, state in object_use.items():
            if state == "in_use" and obj not in in_use_objects:
                in_use_objects.append(str(obj))
        camera_in_segment.append(
            {
                "frame_id": record.get("frame_id"),
                "captured_at": _iso(captured),
                "person_present": person,
                "object_use": object_use,
            }
        )
    camera_conflict = bool(
        absent_count > present_count
        and (state_seconds.get("active_input", 0.0) > 0)
    )

    evidence_ids: list[str] = []
    evidence_entries: list[dict[str, Any]] = []
    screenshot_paths: list[str] = []
    for sub in group:
        for evidence_id in sub.evidence_ids:
            if evidence_id in evidence_ids:
                continue
            evidence_ids.append(evidence_id)
            record = evidence_by_id.get(evidence_id, {})
            paths = record.get("screenshot_paths") or []
            screenshot_paths.extend(str(p) for p in paths)
            evidence_entries.append(
                {
                    "evidence_id": evidence_id,
                    "captured_at": record.get("captured_at"),
                    "trigger": record.get("trigger"),
                    "app_name": record.get("app_name"),
                    "window_title": record.get("window_title"),
                    "screenshot_paths": paths,
                    "ocr_excerpt": str(record.get("ocr_text") or "")[:600],
                    "image_hash": record.get("image_hash"),
                }
            )

    unknown_reasons: list[str] = []
    if not evidence_ids:
        unknown_reasons.append("no_screen_evidence")
    if duration > 0 and observed / duration < 0.5:
        unknown_reasons.append("low_observation_coverage")
    if presence_conflict:
        unknown_reasons.append("presence_conflict")
    if camera_conflict:
        unknown_reasons.append("camera_presence_conflict")
    if state_seconds.get("away", 0.0) >= duration and duration > 0:
        unknown_reasons.append("away")

    time_stats: dict[str, Any] = {
        "duration_seconds": _round(duration),
        "observed_seconds": _round(observed),
        "state_seconds": {key: _round(value) for key, value in sorted(state_seconds.items())},
        "state_percent": {
            key: _percent(value, duration) for key, value in sorted(state_seconds.items())
        },
        "foreground": [
            {"label": label, "seconds": _round(seconds), "percent": _percent(seconds, duration)}
            for label, seconds in foreground.most_common()
        ],
        "apps": [
            {"app_name": app, "seconds": _round(seconds), "percent": _percent(seconds, duration)}
            for app, seconds in apps.most_common()
        ],
        "windows": [
            {
                "app_name": app,
                "window_title": title,
                "label": pilot_analysis.classify_activity_label(app, title),
                "seconds": _round(seconds),
                "percent": _percent(seconds, duration),
            }
            for (app, title), seconds in windows.most_common()
        ],
        "primary_window": {
            "app_name": primary_app,
            "window_title": primary_title,
            "label": primary_label,
            "seconds": _round(primary_seconds),
            "percent": _percent(primary_seconds, duration),
        },
        "visible_windows": [
            {
                "app_name": app,
                "window_title": title,
                "seconds": _round(seconds),
                "percent": _percent(seconds, duration),
            }
            for (app, title), seconds in visible.most_common(5)
        ],
        "input_counts": input_by_type,
        "input_total": int(input_total),
        "input_per_minute": _round(input_total / (duration / 60.0)) if duration > 0 else 0.0,
        "switch_count": switch_count,
        "short_switches": short_switches[:20],
        "presence": {
            "present_seconds": _round(present_seconds),
            "absent_seconds": _round(absent_seconds),
            "unknown_seconds": _round(presence_seconds.get("unknown", 0.0)),
            "coverage_percent": _percent(covered, duration),
            "conflict": presence_conflict,
        },
        "camera": {
            "fact_count": len(camera_in_segment),
            "present_count": present_count,
            "absent_count": absent_count,
            "in_use_objects": in_use_objects,
            "conflict": camera_conflict,
        },
        "unknown_reasons": unknown_reasons,
    }
    evidence: dict[str, Any] = {
        "evidence_ids": evidence_ids,
        "evidence": evidence_entries,
        "camera_facts": camera_in_segment,
        "screenshot_paths": screenshot_paths,
        "unknown_reasons": unknown_reasons,
    }
    segment_id = generate_segment_id(start, end, primary_label, evidence_ids)
    return SegmentDraft(
        segment_id=segment_id,
        activity_date=day.isoformat(),
        start_at=start,
        end_at=end,
        primary_app_name=primary_app,
        primary_window_title=primary_title,
        primary_label=primary_label,
        time_stats=time_stats,
        evidence=evidence,
        evidence_hash=compute_evidence_hash(time_stats, evidence),
    )


def build_segments_for_date(
    day: date,
    samples: Sequence[pilot_analysis.Sample],
    evidence_records: Sequence[dict[str, Any]],
    camera_records: Sequence[dict[str, Any]],
    presence_records: Sequence[dict[str, Any]],
    *,
    max_segment_seconds: float = DEFAULT_MAX_SEGMENT_SECONDS,
    min_context_run_seconds: float = DEFAULT_MIN_CONTEXT_RUN_SECONDS,
) -> list[SegmentDraft]:
    """Build deterministic segment drafts for one JST day from raw observations."""
    day_start = datetime.combine(day, time.min, tzinfo=JST)
    day_end = day_start + timedelta(days=1)
    # Only this day's samples (plus the last one before midnight, whose
    # interval crosses into the day) can contribute intervals here.
    ordered_samples = sorted(samples, key=lambda item: item.sampled_at)
    day_samples: list[pilot_analysis.Sample] = []
    previous_sample: pilot_analysis.Sample | None = None
    for sample in ordered_samples:
        if sample.sampled_at < day_start:
            previous_sample = sample
        elif sample.sampled_at < day_end:
            day_samples.append(sample)
        else:
            break
    if previous_sample is not None:
        day_samples.insert(0, previous_sample)
    intervals = pilot_analysis.build_intervals(day_samples)
    clipped: list[pilot_analysis.Interval] = []
    for interval in intervals:
        start = max(interval.start, day_start)
        end = min(interval.end, day_end)
        if end <= start:
            continue
        clipped.append(replace(interval, start=start, end=end))
    if not clipped:
        return []

    samples_by_time = {sample.sampled_at: sample for sample in day_samples}
    presence_spans = [
        span
        for span in presence_intervals(list(presence_records))
        if span[1] > day_start and span[0] < day_end
    ]
    split_times: list[datetime] = []
    for record in evidence_records:
        captured = _parse_dt(record.get("captured_at"))
        if captured is not None and day_start <= captured < day_end:
            split_times.append(captured)
    for span_start, _span_end, _presence in presence_spans:
        if day_start <= span_start < day_end:
            split_times.append(span_start)

    subs = _split_intervals(clipped, split_times, samples_by_time)
    evidence_by_id = _attach_evidence(subs, evidence_records)
    cut_times = _evidence_cut_times(evidence_records)

    run_start_by_index: dict[int, float] = {}
    for run_start, _run_end, run_duration in _context_runs(subs):
        run_start_by_index[run_start] = run_duration

    groups: list[list[_SubInterval]] = []
    current: list[_SubInterval] = []
    for index, sub in enumerate(subs):
        cut = False
        if current:
            previous = current[-1]
            gap = (sub.start - previous.end).total_seconds()
            away_transition = (previous.state == "away") != (sub.state == "away")
            sustained_context = (
                index in run_start_by_index
                and run_start_by_index[index] >= min_context_run_seconds
                and sub.context_key != previous.context_key
            )
            current_duration = sum(item.duration_seconds for item in current)
            if (
                # gap_truncated marks the interval *before* an over-long
                # following gap, so the cut belongs after it, not before it.
                previous.gap_truncated
                or gap > DEFAULT_MAX_GAP_SECONDS
                or away_transition
                or sub.start in cut_times
                or sustained_context
                or current_duration + sub.duration_seconds > max_segment_seconds
            ):
                cut = True
        if cut:
            groups.append(current)
            current = [sub]
        else:
            current.append(sub)
    if current:
        groups.append(current)

    return [
        _segment_draft(
            day,
            group,
            evidence_by_id=evidence_by_id,
            presence_spans=presence_spans,
            camera_records=camera_records,
        )
        for group in groups
        if group and group[-1].end > group[0].start
    ]


def build_segments_for_range(
    start_date: date,
    end_date: date,
    *,
    pilot_dir: Path,
    evidence_dir: Path,
    camera_facts_dir: Path,
) -> list[SegmentDraft]:
    """Load raw observations around a range and build drafts per JST day."""
    if end_date < start_date:
        return []
    load_start = start_date - timedelta(days=1)
    load_end = end_date + timedelta(days=1)
    samples = pilot_analysis.load_samples(Path(pilot_dir), load_start, load_end)
    evidence_records = load_evidence_records(Path(evidence_dir), load_start, load_end)
    camera_records = load_camera_fact_records(
        Path(camera_facts_dir), start_date=load_start, end_date=load_end
    )
    presence_records = load_presence_records(
        Path(camera_facts_dir), start_date=load_start, end_date=load_end
    )
    drafts: list[SegmentDraft] = []
    day = start_date
    while day <= end_date:
        drafts.extend(
            build_segments_for_date(day, samples, evidence_records, camera_records, presence_records)
        )
        day += timedelta(days=1)
    return drafts
