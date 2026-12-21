"""Deterministic timeline accounting and coarse activity segment construction.

Segments are produced by penalized optimal partitioning over 1-minute
observation bins. The block cost is the duration-weighted conditional entropy
of foreground context (app/site/window label) and observation state, plus a
fixed complexity penalty per block; minimizing total cost yields broad blocks
that follow sustained context changes while absorbing micro-switches and
screen-evidence events as material inside the block. Time accounting and
boundaries are deterministic; LLM output never reaches this layer.
"""

from __future__ import annotations

import math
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
DEFAULT_MIN_SEGMENT_SECONDS = 300.0
DEFAULT_SEGMENT_PENALTY_SECONDS = 1200.0
DEFAULT_STATE_ENTROPY_WEIGHT = 0.5
DEFAULT_AWAY_EPISODE_BREAK_SECONDS = 300.0
MIN_ENGAGED_SECONDS_FOR_SEGMENT = 60.0
BIN_SECONDS = 60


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

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())

    @property
    def label(self) -> str:
        return pilot_analysis.classify_activity_label(self.app_name, self.window_title)

    @property
    def context_key(self) -> tuple[str | None, str | None, str]:
        return (self.app_name, self.window_title, self.label)


@dataclass
class _Bin:
    labels: Counter[str] = field(default_factory=Counter)
    states: Counter[str] = field(default_factory=Counter)
    observed_seconds: float = 0.0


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


def _entropy(counter: Counter[str]) -> float:
    total = sum(counter.values())
    if total <= 0:
        return 0.0
    value = 0.0
    for amount in counter.values():
        if amount > 0:
            probability = amount / total
            value -= probability * math.log2(probability)
    return value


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


def _episodes(
    intervals: Sequence[pilot_analysis.Interval],
    *,
    away_break_seconds: float,
) -> list[list[pilot_analysis.Interval]]:
    episodes: list[list[pilot_analysis.Interval]] = []
    current: list[pilot_analysis.Interval] = []
    last_end: datetime | None = None
    away_run_seconds = 0.0
    in_long_away = False
    for interval in intervals:
        if interval.end <= interval.start:
            continue
        duration = (interval.end - interval.start).total_seconds()
        if interval.state == "away":
            if in_long_away:
                continue
            # A locked/away stretch arrives as contiguous short intervals
            # (heartbeat <=120s), so accumulate consecutive away time — but
            # never across an observation gap (sleep/truncated sampling).
            if current and last_end is not None and (
                interval.start - last_end
            ).total_seconds() > 1.0:
                episodes.append(current)
                current = []
                last_end = None
                away_run_seconds = 0.0
            away_run_seconds += duration
            if away_run_seconds < away_break_seconds:
                current.append(interval)
                last_end = interval.end
                continue
            while current and current[-1].state == "away":
                current.pop()
            if current:
                episodes.append(current)
            current = []
            last_end = None
            away_run_seconds = 0.0
            in_long_away = True
            continue
        away_run_seconds = 0.0
        in_long_away = False
        if current and last_end is not None and (
            interval.start - last_end
        ).total_seconds() > 1.0:
            episodes.append(current)
            current = []
        current.append(interval)
        last_end = interval.end
    if current:
        episodes.append(current)
    return episodes


def _episode_bins(
    episode: Sequence[pilot_analysis.Interval],
    day_start: datetime,
) -> tuple[int, int, dict[int, _Bin]]:
    bins: dict[int, _Bin] = {}
    first_minute: int | None = None
    last_minute: int | None = None
    for interval in episode:
        relative = (interval.start - day_start).total_seconds()
        minute = max(0, min(1439, int(relative // BIN_SECONDS)))
        first_minute = minute if first_minute is None else min(first_minute, minute)
        last_minute = minute if last_minute is None else max(last_minute, minute)
        bin_obj = bins.setdefault(minute, _Bin())
        duration = interval.duration_seconds
        bin_obj.observed_seconds += duration
        bin_obj.states[interval.state] += duration
        if interval.state != "away" and interval.app_name:
            bin_obj.labels[
                pilot_analysis.classify_activity_label(
                    interval.app_name, interval.window_title
                )
            ] += duration
    assert first_minute is not None and last_minute is not None
    return first_minute, last_minute, bins


def _partition_episode(
    *,
    bins: dict[int, _Bin],
    first_minute: int,
    last_minute: int,
    min_seconds: float,
    max_seconds: float,
    penalty_seconds: float,
    state_entropy_weight: float,
) -> list[tuple[int, int]]:
    """Return block ranges as inclusive bin indices via penalized DP."""
    n = last_minute - first_minute + 1
    if n <= 0:
        return []
    span_seconds = n * BIN_SECONDS
    if span_seconds < min_seconds:
        return [(first_minute, last_minute)]

    max_bins = max(1, int(max_seconds // BIN_SECONDS))
    min_bins = max(1, math.ceil(min_seconds / BIN_SECONDS))
    inf = float("inf")
    dp = [inf] * (n + 1)
    previous = [-1] * (n + 1)
    dp[0] = 0.0
    for start in range(n):
        if dp[start] == inf:
            continue
        labels: Counter[str] = Counter()
        states: Counter[str] = Counter()
        observed = 0.0
        upper = min(n, start + max_bins)
        for end in range(start + 1, upper + 1):
            bin_obj = bins.get(first_minute + end - 1)
            if bin_obj is not None:
                labels.update(bin_obj.labels)
                states.update(bin_obj.states)
                observed += bin_obj.observed_seconds
            span = (end - start) * BIN_SECONDS
            if span < min_seconds or observed <= 0:
                continue
            cost = observed * (
                _entropy(labels) + state_entropy_weight * _entropy(states)
            ) + penalty_seconds
            candidate = dp[start] + cost
            if candidate < dp[end]:
                dp[end] = candidate
                previous[end] = start

    if dp[n] == inf:
        # No valid partition under strict min/max (e.g. a tiny trailing
        # fragment): fall back to a greedy partition with the same bounds.
        ranges: list[tuple[int, int]] = []
        cursor = 0
        while cursor < n:
            remaining = n - cursor
            size = min(max_bins, remaining)
            if remaining > size and remaining - size < min_bins:
                size = max(min_bins, remaining - min_bins)
            ranges.append((first_minute + cursor, first_minute + cursor + size - 1))
            cursor += size
        return ranges

    ranges: list[tuple[int, int]] = []
    end = n
    while end > 0:
        start = previous[end]
        if start < 0:
            return [(first_minute, last_minute)]
        ranges.append((first_minute + start, first_minute + end - 1))
        end = start
    ranges.reverse()
    return ranges


def _subtract_sealed_ranges(
    intervals: Sequence[pilot_analysis.Interval],
    sealed_ranges: Sequence[tuple[datetime, datetime]],
) -> list[pilot_analysis.Interval]:
    """Exclude observations covered by sealed segments.

    Sealed boundaries come from earlier interval boundaries, so overlap is
    normally whole-interval; any partially overlapping interval is dropped
    rather than split so the originating sampler ``sample`` association (keyed
    by interval start time) is never lost.
    """
    ranges = [
        (start, end)
        for start, end in sealed_ranges
        if isinstance(start, datetime)
        and isinstance(end, datetime)
        and end > start
    ]
    if not ranges:
        return list(intervals)
    result: list[pilot_analysis.Interval] = []
    for interval in intervals:
        if any(
            interval.start < range_end and range_start < interval.end
            for range_start, range_end in ranges
        ):
            continue
        result.append(interval)
    return result


def _segment_draft(
    day: date,
    group: list[_SubInterval],
    *,
    evidence_records: Sequence[dict[str, Any]],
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
    for record in evidence_records:
        captured = _parse_dt(record.get("captured_at"))
        evidence_id = record.get("evidence_id")
        if captured is None or not (start <= captured < end) or not evidence_id:
            continue
        if str(evidence_id) in evidence_ids:
            continue
        evidence_ids.append(str(evidence_id))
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
        "engaged_seconds": _round(
            state_seconds.get("active_input", 0.0)
            + state_seconds.get("passive_engaged", 0.0)
        ),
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
    min_segment_seconds: float = DEFAULT_MIN_SEGMENT_SECONDS,
    penalty_seconds: float = DEFAULT_SEGMENT_PENALTY_SECONDS,
    state_entropy_weight: float = DEFAULT_STATE_ENTROPY_WEIGHT,
    away_episode_break_seconds: float = DEFAULT_AWAY_EPISODE_BREAK_SECONDS,
    sealed_ranges: Sequence[tuple[datetime, datetime]] = (),
) -> list[SegmentDraft]:
    """Build deterministic coarse segment drafts for one JST day.

    ``sealed_ranges`` are already-committed fixed segments: observations in
    them are removed before segmentation so only the unsealed suffix is
    partitioned.
    """
    day_start = datetime.combine(day, time.min, tzinfo=JST)
    day_end = day_start + timedelta(days=1)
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
    clipped = _subtract_sealed_ranges(clipped, sealed_ranges)
    if not clipped:
        return []

    samples_by_time = {sample.sampled_at: sample for sample in day_samples}
    presence_spans = presence_intervals(list(presence_records))
    drafts: list[SegmentDraft] = []
    for episode in _episodes(
        clipped, away_break_seconds=away_episode_break_seconds
    ):
        total_engaged = sum(
            interval.duration_seconds
            for interval in episode
            if interval.state in ("active_input", "passive_engaged")
        )
        if total_engaged < MIN_ENGAGED_SECONDS_FOR_SEGMENT:
            continue
        first_minute, last_minute, bins = _episode_bins(episode, day_start)
        ranges = _partition_episode(
            bins=bins,
            first_minute=first_minute,
            last_minute=last_minute,
            min_seconds=min_segment_seconds,
            max_seconds=max_segment_seconds,
            penalty_seconds=penalty_seconds,
            state_entropy_weight=state_entropy_weight,
        )
        for range_start, range_end in ranges:
            group_intervals = [
                interval
                for interval in episode
                if range_start
                <= max(
                    0,
                    min(
                        1439,
                        int((interval.start - day_start).total_seconds() // BIN_SECONDS),
                    ),
                )
                <= range_end
            ]
            if not group_intervals:
                continue
            group_engaged = sum(
                interval.duration_seconds
                for interval in group_intervals
                if interval.state in ("active_input", "passive_engaged")
            )
            if group_engaged < MIN_ENGAGED_SECONDS_FOR_SEGMENT:
                continue
            group: list[_SubInterval] = []
            for interval in group_intervals:
                sample = samples_by_time.get(interval.start)
                group.append(
                    _SubInterval(
                        start=interval.start,
                        end=interval.end,
                        state=interval.state,
                        app_name=interval.app_name,
                        window_title=interval.window_title,
                        sample=sample,
                    )
                )
            drafts.append(
                _segment_draft(
                    day,
                    group,
                    evidence_records=evidence_records,
                    presence_spans=presence_spans,
                    camera_records=camera_records,
                )
            )
    return drafts


def load_observations_for_range(
    start_date: date,
    end_date: date,
    *,
    pilot_dir: Path,
    evidence_dir: Path,
    camera_facts_dir: Path,
) -> tuple[
    list[pilot_analysis.Sample],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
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
    return samples, evidence_records, camera_records, presence_records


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
    samples, evidence_records, camera_records, presence_records = (
        load_observations_for_range(
            start_date,
            end_date,
            pilot_dir=pilot_dir,
            evidence_dir=evidence_dir,
            camera_facts_dir=camera_facts_dir,
        )
    )
    drafts: list[SegmentDraft] = []
    day = start_date
    while day <= end_date:
        drafts.extend(
            build_segments_for_date(day, samples, evidence_records, camera_records, presence_records)
        )
        day += timedelta(days=1)
    return drafts
