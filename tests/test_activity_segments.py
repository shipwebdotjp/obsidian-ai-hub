from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from obsidian_ai_hub import memory
from obsidian_ai_hub.activity import evidence as evidence_module
from obsidian_ai_hub.activity import interpretation, segment_store, timeline
from obsidian_ai_hub.activity.pilot_analysis import Sample
from obsidian_ai_hub.activity.presence import PresenceTracker, run_presence_cycle
from obsidian_ai_hub.activity.sampler import build_sample, visible_window_summaries

JST = timezone(timedelta(hours=9))
DAY = date(2026, 11, 20)
BASE = datetime(2026, 11, 20, 9, 0, tzinfo=JST)


def _sample(minute: int, *, title: str = "main.py", app: str = "Code") -> Sample:
    return Sample(
        sampled_at=BASE + timedelta(minutes=minute),
        app_name=app,
        window_title=title,
        window_id=7,
        idle_seconds=1.0,
        is_locked=False,
        input_event_count=1000 + minute * 10,
        visible_windows=(
            {"app_name": app, "window_title": title, "window_id": 7},
        ),
        input_counts={"key": 100 + minute * 3, "mouse_moved": 200 + minute},
    )


def test_visible_window_summaries_keep_z_order_of_significant_windows():
    windows = [
        {"owner_name": "Code", "window_title": "main.py", "window_id": 1, "owner_pid": 10, "layer": 0, "alpha": 1.0, "bounds": {"Width": 1200, "Height": 800}},
        {"owner_name": "Safari", "window_title": "Docs", "window_id": 2, "owner_pid": 11, "layer": 0, "alpha": 1.0, "bounds": {"Width": 1000, "Height": 700}},
        {"owner_name": "LINE", "window_title": "", "window_id": 3, "owner_pid": 12, "layer": 0, "alpha": 1.0, "bounds": {"Width": 10, "Height": 10}},
    ]
    summaries = visible_window_summaries(windows)
    assert [item["app_name"] for item in summaries] == ["Code", "Safari"]
    sample = build_sample(
        sampled_at=BASE,
        app_name="Code",
        window_title="main.py",
        window_id=1,
        window_bounds={"Width": 1200, "Height": 800},
        owner_pid=10,
        idle_seconds=1.0,
        is_locked=False,
        input_event_count=5,
        screen_count=1,
        visible_windows=summaries,
        input_counts={"key": 3},
    )
    assert sample["visible_windows"][1]["window_title"] == "Docs"
    assert sample["input_counts"] == {"key": 3}


def test_presence_tracker_holds_present_then_confirms_absent():
    tracker = PresenceTracker(present_hold_seconds=60, absent_confirm_seconds=60, min_confidence=0.5)
    assert tracker.update(BASE, detected=True, confidence=0.9) == "present"
    # One missed frame inside the hold window stays present.
    assert tracker.update(BASE + timedelta(seconds=30), detected=False, confidence=0.0) == "present"
    # Low-confidence detections do not count as presence.
    assert tracker.update(BASE + timedelta(seconds=45), detected=True, confidence=0.2) == "present"
    # After hold + absent-confirm elapsed, absence is confirmed.
    assert tracker.update(BASE + timedelta(seconds=95), detected=False, confidence=0.0) == "absent"


class _FakeStream:
    width = 640
    height = 360

    def latest_frame(self):
        return b"\x00" * (640 * 360 * 3), BASE, 0.0

    def frame_age_seconds(self):
        return 0.0


def test_presence_cycle_locked_screen_is_not_absent():
    tracker = PresenceTracker()
    record = run_presence_cycle(
        stream=_FakeStream(),
        tracker=tracker,
        now=BASE,
        is_locked_fn=lambda: True,
        detector_fn=lambda *_args: (True, 0.9),
    )
    assert record["status"] == "capture_skipped"
    assert record["presence"] == "unknown"
    assert record["detected"] is None


def test_evidence_collector_writes_record_without_real_capture(tmp_path):
    def fake_capture(path: Path, display: int = 1, window_id=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake")
        return str(path)

    collector = evidence_module.EvidenceCollector(
        tmp_path / "evidence",
        tmp_path / "shots",
        capture_fn=fake_capture,
        ocr_fn=lambda _path: [("hello world", 0.9), ("x", 0.5), ("hello world", 0.8)],
        clipboard_fn=lambda: "clip text",
        screen_count_fn=lambda: 1,
    )
    record = collector.capture(
        {
            "sampled_at": BASE.isoformat(timespec="seconds"),
            "app_name": "Code",
            "window_title": "main.py",
            "window_id": 7,
            "owner_pid": 10,
            "screen_count": 1,
            "_evidence_trigger": "initial",
        }
    )
    assert record is not None
    assert record["ocr_text"] == "hello world"
    assert record["clipboard_text"] == "clip text"
    saved = (tmp_path / "evidence" / "2026-11-20.jsonl").read_text(encoding="utf-8")
    assert json.loads(saved)["evidence_id"] == record["evidence_id"]
    assert record["screenshot_paths"] and Path(record["screenshot_paths"][0]).exists()


def _timeline_inputs():
    samples = [_sample(minute) for minute in range(21)]
    evidence_records = [
        {
            "evidence_id": "ev-0905",
            "captured_at": (BASE + timedelta(minutes=5)).isoformat(timespec="seconds"),
            "trigger": "context_change",
            "app_name": "Code",
            "window_title": "main.py",
            "screenshot_paths": ["/tmp/shot.png"],
            "ocr_text": "実装作業のコード",
            "image_hash": "0000000000000000",
        }
    ]
    camera_records = [
        {
            "frame_id": "2026-11-20T09:03:00+09:00",
            "captured_at": "2026-11-20T09:03:00+09:00",
            "status": "done",
            "facts": {
                "person_present": "present",
                "object_use": {"smartphone": "in_use"},
            },
        }
    ]
    presence_records = [
        {
            "sampled_at": (BASE + timedelta(minutes=minute - 1)).isoformat(timespec="seconds"),
            "status": "done",
            "presence": "present",
            "detected": True,
            "confidence": 0.9,
        }
        for minute in range(23)
    ]
    return samples, evidence_records, camera_records, presence_records


def test_timeline_absorbs_evidence_into_coarse_block_and_accounts_time():
    samples, evidence_records, camera_records, presence_records = _timeline_inputs()
    drafts = timeline.build_segments_for_date(
        DAY, samples, evidence_records, camera_records, presence_records
    )
    assert len(drafts) == 1
    first = drafts[0]
    assert first.start_at == BASE
    assert first.end_at == BASE + timedelta(minutes=20)
    stats = first.time_stats
    assert stats["state_seconds"]["active_input"] == 1200
    assert stats["engaged_seconds"] == 1200
    assert stats["foreground"][0]["label"] == "Code"
    assert stats["foreground"][0]["percent"] == 100.0
    assert stats["primary_window"]["window_title"] == "main.py"
    assert stats["input_counts"]["key"] == 57  # 19 sampled transitions x 3 keys
    assert stats["presence"]["present_seconds"] > 0
    assert stats["camera"]["in_use_objects"] == ["smartphone"]
    assert first.evidence["evidence_ids"] == ["ev-0905"]


def _insert_pending_segment(conn, segment_id: str, start: datetime) -> dict:
    return segment_store.upsert_segment(
        conn,
        segment_id=segment_id,
        activity_date=start.date().isoformat(),
        start_at=start.isoformat(timespec="seconds"),
        end_at=(start + timedelta(minutes=15)).isoformat(timespec="seconds"),
        primary_app_name="Code",
        primary_window_title="main.py",
        primary_label="Code",
        time_stats={"duration_seconds": 900},
        evidence={"evidence_ids": [], "evidence": []},
    )


def test_interpretation_validates_allowlist_and_marks_failures(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO projects (
                project_id, normalized_name, display_name, domain, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (42, "interp-proj", "Interp Proj", "work", "active", "2026-11-20T09:00:00", "2026-11-20T09:00:00"),
        )
        _insert_pending_segment(conn, "seg_interp_ok", BASE)
        _insert_pending_segment(conn, "seg_interp_bad", BASE + timedelta(hours=2))

        def fake_llm(prompt_text: str) -> str:
            ids = re.findall(r'"segment_id": "(seg_[^"]+)"', prompt_text)
            assert ids
            items = []
            for segment_id in ids:
                if segment_id == "seg_interp_bad":
                    items.append(
                        {
                            "segment_id": segment_id,
                            "summary": "bad category",
                            "status": "known",
                            "confidence": "high",
                            "category_id": "nope",
                            "keywords": [],
                            "project_id": None,
                        }
                    )
                else:
                    items.append(
                        {
                            "segment_id": segment_id,
                            "summary": "実装作業",
                            "status": "known",
                            "confidence": "high",
                            "category_id": "c01",
                            "keywords": ["python"],
                            "project_id": 42,
                            "unknown_reasons": [],
                            "parallel_activities": [],
                            "evidence_refs": ["ev-not-a-real-ref"],
                        }
                    )
            return json.dumps({"segments": items})

        counts = interpretation.run_interpretation(
            DAY,
            DAY,
            conn=conn,
            llm_caller=fake_llm,
            projects=[{"id": 42, "display_name": "Proj", "domain": "work", "keywords": []}],
            build=False,
        )
        assert counts["interpreted"] == 1
        assert counts["failed"] == 1
        assert counts["requests"] == 1

        ok = segment_store.get_segment("seg_interp_ok", conn=conn)
        assert ok["summary"] == "実装作業"
        assert ok["category_id"] == "c01"
        assert ok["project_id"] == 42
        assert ok["interpretation_status"] == "done"

        bad = segment_store.get_segment("seg_interp_bad", conn=conn)
        assert bad["summary"] is None
        assert bad["interpretation_status"] == "failed"
        assert bad["interpretation_attempts"] == 1
    finally:
        conn.close()


def test_run_interpretation_end_to_end_from_observation_files(test_memory_db_path, tmp_path):
    pilot_dir = tmp_path / "pilot"
    evidence_dir = tmp_path / "evidence"
    camera_dir = tmp_path / "camera"
    pilot_dir.mkdir(parents=True)
    evidence_dir.mkdir(parents=True)
    (camera_dir / "presence").mkdir(parents=True)
    samples, evidence_records, camera_records, presence_records = _timeline_inputs()
    (pilot_dir / "2026-11-20.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "sampled_at": sample.sampled_at.isoformat(timespec="seconds"),
                    "app_name": sample.app_name,
                    "window_title": sample.window_title,
                    "idle_seconds": sample.idle_seconds,
                    "is_locked": False,
                    "input_event_count": sample.input_event_count,
                    "input_counts": sample.input_counts,
                    "visible_windows": list(sample.visible_windows),
                }
            )
            + "\n"
            for sample in samples
        ),
        encoding="utf-8",
    )
    (evidence_dir / "2026-11-20.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in evidence_records),
        encoding="utf-8",
    )
    (camera_dir / "2026-11-20.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in camera_records),
        encoding="utf-8",
    )
    (camera_dir / "presence" / "2026-11-20.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in presence_records),
        encoding="utf-8",
    )

    def fake_llm(prompt_text: str) -> str:
        ids = re.findall(r'"segment_id": "(seg_[^"]+)"', prompt_text)
        return json.dumps(
            {
                "segments": [
                    {
                        "segment_id": segment_id,
                        "summary": "実装作業",
                        "status": "known",
                        "confidence": "high",
                        "category_id": "c01",
                        "keywords": ["python"],
                        "project_id": None,
                        "unknown_reasons": [],
                        "parallel_activities": [],
                        "evidence_refs": [],
                    }
                    for segment_id in ids
                ]
            },
            ensure_ascii=False,
        )

    counts = interpretation.run_interpretation(
        DAY,
        DAY,
        pilot_dir=pilot_dir,
        evidence_dir=evidence_dir,
        camera_facts_dir=camera_dir,
        llm_caller=fake_llm,
        projects=[],
    )
    assert counts["built"] == 1
    assert counts["interpreted"] == 1
    assert counts["requests"] == 1
    segments = segment_store.get_segments_by_date(DAY.isoformat())
    assert len(segments) == 1
    assert all(segment["summary"] == "実装作業" for segment in segments)
    assert segments[0]["time_stats"]["presence"]["present_seconds"] > 0


def test_build_and_persist_prunes_superseded_segments(test_memory_db_path, tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir(parents=True)
    pilot_dir.joinpath("2026-11-20.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "sampled_at": (BASE + timedelta(minutes=m)).isoformat(timespec="seconds"),
                    "app_name": "Code",
                    "window_title": "main.py",
                    "idle_seconds": 1,
                    "is_locked": False,
                }
            )
            + "\n"
            for m in range(21)
        ),
        encoding="utf-8",
    )
    conn = memory.get_db_connection()
    try:
        segment_store.upsert_segment(
            conn,
            segment_id="seg_stale_old",
            activity_date=DAY.isoformat(),
            start_at=BASE.isoformat(timespec="seconds"),
            end_at=(BASE + timedelta(minutes=20)).isoformat(timespec="seconds"),
            primary_label="Code",
            time_stats={"duration_seconds": 1200},
            evidence={"evidence_ids": ["ev-old"]},
        )
        counts = interpretation.build_and_persist_segments(
            DAY, DAY, conn=conn, pilot_dir=pilot_dir,
            evidence_dir=tmp_path / "evidence", camera_facts_dir=tmp_path / "camera",
        )
        assert counts["built"] == 1
        assert counts["pruned"] == 1
        assert segment_store.get_segment("seg_stale_old", conn=conn) is None
        segments = segment_store.get_segments_by_date(DAY.isoformat(), conn=conn)
        assert len(segments) == 1
    finally:
        conn.close()


def test_day_activity_times_unions_overlaps_and_zero_engaged():
    from obsidian_ai_hub.web.services.dashboard import get_day_activity_times

    segments = [
        {
            "start_at": "2026-11-20T09:00:00+09:00",
            "end_at": "2026-11-20T10:00:00+09:00",
            "time_stats": {"state_seconds": {"active_input": 3600}},
        },
        {
            "start_at": "2026-11-20T09:30:00+09:00",
            "end_at": "2026-11-20T10:30:00+09:00",
            "time_stats": {"state_seconds": {"active_input": 3600}},
        },
        {
            "start_at": "2026-11-20T12:00:00+09:00",
            "end_at": "2026-11-20T13:00:00+09:00",
            "time_stats": {"state_seconds": {"away": 3600}},
        },
    ]
    active, inactive = get_day_activity_times(
        segments, "2026-11-20", now=datetime(2026, 11, 20, 18, 0, tzinfo=JST)
    )
    # Union of the two active segments is 90 minutes; the away segment adds 0.
    # The day window ends at the mocked "now" (18:00), so inactive is 1080-90.
    assert active == 90.0
    assert inactive == 990.0


def test_timeline_merges_micro_switch_but_splits_sustained_context():
    samples = []
    moment = BASE
    for index in range(40):
        app = "Code" if index < 20 else "Safari"
        title = "main.py" if index < 20 else "Docs"
        samples.append(
            Sample(
                sampled_at=moment + timedelta(minutes=index),
                app_name=app,
                window_title=title,
                window_id=1 if app == "Code" else 2,
                idle_seconds=1.0,
                is_locked=False,
                input_event_count=1000 + index * 10,
            )
        )
    drafts = timeline.build_segments_for_date(DAY, samples, [], [], [])
    assert len(drafts) == 2
    assert drafts[0].primary_label == "Code"
    assert drafts[1].primary_label == "Safari"
    assert drafts[0].duration_seconds >= 900
    assert drafts[1].duration_seconds >= 900


def test_interpretation_batches_segments_into_single_request(test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        segments = [
            _insert_pending_segment(conn, f"seg_batch_{i:02d}", BASE + timedelta(minutes=i * 30))
            for i in range(10)
        ]
        calls: list[str] = []

        def fake_llm(prompt_text: str) -> str:
            calls.append(prompt_text)
            ids = re.findall(r'"segment_id": "(seg_[^"]+)"', prompt_text)
            return json.dumps(
                {
                    "segments": [
                        {
                            "segment_id": segment_id,
                            "summary": "実装作業",
                            "status": "known",
                            "confidence": "high",
                            "category_id": "c01",
                            "keywords": [],
                            "project_id": None,
                            "unknown_reasons": [],
                            "parallel_activities": [],
                            "evidence_refs": [],
                        }
                        for segment_id in ids
                    ]
                }
            )

        counts = interpretation.run_interpretation(
            DAY,
            DAY,
            conn=conn,
            llm_caller=fake_llm,
            projects=[],
            build=False,
        )
        assert len(segments) == 10
        assert len(calls) == 2
        assert counts["requests"] == 2
        assert counts["interpreted"] == 10
        assert counts["failed"] == 0
        done = [
            segment_store.get_segment(f"seg_batch_{i:02d}", conn=conn)
            for i in range(10)
        ]
        assert all(item["interpretation_status"] == "done" for item in done)
    finally:
        conn.close()


def test_timeline_breaks_episode_across_accumulated_away_intervals():
    samples = []
    for minute in range(11):
        samples.append(
            Sample(
                sampled_at=BASE + timedelta(minutes=minute),
                app_name="Code",
                window_title="main.py",
                window_id=1,
                idle_seconds=1.0,
                is_locked=False,
                input_event_count=1000 + minute,
            )
        )
    locked_start = BASE + timedelta(minutes=10, seconds=30)
    for index in range(21):
        samples.append(
            Sample(
                sampled_at=locked_start + timedelta(seconds=30 * index),
                app_name="loginwindow",
                window_title="loginwindow",
                window_id=1,
                idle_seconds=None,
                is_locked=True,
                input_event_count=2000 + index,
            )
        )
    second_active_start = locked_start + timedelta(seconds=30 * 21)
    for minute in range(11):
        samples.append(
            Sample(
                sampled_at=second_active_start + timedelta(minutes=minute),
                app_name="Code",
                window_title="main.py",
                window_id=1,
                idle_seconds=1.0,
                is_locked=False,
                input_event_count=3000 + minute,
            )
        )
    drafts = timeline.build_segments_for_date(DAY, samples, [], [], [])
    assert len(drafts) == 2
    assert drafts[0].end_at <= locked_start
    assert drafts[1].start_at >= second_active_start


def test_timeline_does_not_glue_away_across_observation_gap():
    samples = [
        Sample(
            sampled_at=BASE + timedelta(minutes=minute),
            app_name="Code",
            window_title="main.py",
            window_id=1,
            idle_seconds=1.0,
            is_locked=False,
            input_event_count=1000 + minute,
        )
        for minute in range(3)
    ]
    locked_start = BASE + timedelta(minutes=50)
    for index in range(3):
        samples.append(
            Sample(
                sampled_at=locked_start + timedelta(seconds=30 * index),
                app_name="loginwindow",
                window_title="loginwindow",
                window_id=1,
                idle_seconds=None,
                is_locked=True,
                input_event_count=2000 + index,
            )
        )
    drafts = timeline.build_segments_for_date(DAY, samples, [], [], [])
    assert drafts
    # The active interval is capped at the 120s gap limit; nothing spans the
    # 48-minute unobserved gap to the 09:50 locked sample.
    assert all(draft.end_at <= BASE + timedelta(minutes=10) for draft in drafts)


def _write_pilot_samples(pilot_dir: Path, samples: list[Sample]) -> None:
    pilot_dir.mkdir(parents=True, exist_ok=True)
    (pilot_dir / f"{DAY.isoformat()}.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "sampled_at": sample.sampled_at.isoformat(timespec="seconds"),
                    "app_name": sample.app_name,
                    "window_title": sample.window_title,
                    "window_id": sample.window_id,
                    "idle_seconds": sample.idle_seconds,
                    "is_locked": sample.is_locked,
                    "input_event_count": sample.input_event_count,
                    "input_counts": sample.input_counts,
                    "visible_windows": list(sample.visible_windows),
                }
            )
            + "\n"
            for sample in samples
        ),
        encoding="utf-8",
    )


def test_refresh_seals_fixed_lag_prefix_and_keeps_open_tail_provisional(
    test_memory_db_path, tmp_path
):
    pilot_dir = tmp_path / "pilot"
    evidence_dir = tmp_path / "evidence"
    camera_dir = tmp_path / "camera"
    evidence_dir.mkdir()
    camera_dir.mkdir()
    samples = []
    for minute in range(21):
        samples.append(
            Sample(
                sampled_at=BASE + timedelta(minutes=minute),
                app_name="Code",
                window_title="main.py",
                window_id=7,
                idle_seconds=1.0,
                is_locked=False,
                input_event_count=1000 + minute * 10,
            )
        )
    for minute in range(21, 31):
        samples.append(
            Sample(
                sampled_at=BASE + timedelta(minutes=minute),
                app_name="Safari",
                window_title="Docs",
                window_id=8,
                idle_seconds=1.0,
                is_locked=False,
                input_event_count=1000 + minute * 10,
            )
        )
    _write_pilot_samples(pilot_dir, samples)
    now = BASE + timedelta(minutes=30, seconds=10)
    first = interpretation.refresh_day_segments(
        DAY,
        pilot_dir=pilot_dir,
        evidence_dir=evidence_dir,
        camera_facts_dir=camera_dir,
        now=now,
        seal_lag_seconds=300,
    )
    assert first["built"] >= 2
    assert first["sealed"] >= 1
    assert first["provisional"] >= 1
    conn = memory.get_db_connection()
    try:
        all_rows = conn.execute(
            "SELECT state, interpretation_status FROM activity_segments WHERE activity_date = ?",
            (DAY.isoformat(),),
        ).fetchall()
        sealed = [r for r in all_rows if r["state"] == "sealed"]
        provisional = [r for r in all_rows if r["state"] == "provisional"]
        assert sealed and provisional
        assert all(
            row["state"] == "sealed"
            for row in segment_store.get_segments_by_date(DAY.isoformat(), conn=conn)
        )
        assert all(
            row["state"] == "provisional"
            for row in segment_store.get_provisional_segments(DAY, DAY, conn=conn)
        )
        pending = segment_store.get_pending_segments(DAY, DAY, conn=conn)
        assert len(pending) == len(sealed)
        assert all(row["state"] == "sealed" for row in pending)

        calls: list[str] = []

        def fake_llm(prompt_text: str) -> str:
            calls.append(prompt_text)
            ids = re.findall(r'"segment_id": "(seg_[^"]+)"', prompt_text)
            return json.dumps(
                {
                    "segments": [
                        {
                            "segment_id": segment_id,
                            "summary": "実装作業",
                            "status": "known",
                            "confidence": "high",
                            "category_id": "c01",
                            "keywords": [],
                            "project_id": None,
                            "unknown_reasons": [],
                            "parallel_activities": [],
                            "evidence_refs": [],
                        }
                        for segment_id in ids
                    ]
                }
            )

        counts = interpretation.run_interpretation(
            DAY,
            DAY,
            conn=conn,
            llm_caller=fake_llm,
            projects=[],
            build=False,
        )
        assert len(calls) == 1
        assert counts["interpreted"] == len(sealed)
        assert all(
            row["interpretation_status"] == "pending"
            for row in segment_store.get_provisional_segments(DAY, DAY, conn=conn)
        )
    finally:
        conn.close()



def test_ensure_segments_built_uses_caller_now_for_sealing(
    test_memory_db_path, tmp_path, monkeypatch
):
    from obsidian_ai_hub.utils import config as app_config

    pilot_dir = tmp_path / "pilot"
    evidence_dir = tmp_path / "evidence"
    camera_dir = tmp_path / "camera"
    evidence_dir.mkdir()
    camera_dir.mkdir()
    samples = [
        Sample(
            sampled_at=BASE + timedelta(minutes=minute),
            app_name="Code",
            window_title="main.py",
            window_id=1,
            idle_seconds=1.0,
            is_locked=False,
            input_event_count=1000 + minute,
        )
        for minute in range(21)
    ]
    _write_pilot_samples(pilot_dir, samples)
    monkeypatch.setattr(app_config, "ACTIVITY_PILOT_DIR", pilot_dir)
    monkeypatch.setattr(app_config, "ACTIVITY_EVIDENCE_DIR", evidence_dir)
    monkeypatch.setattr(app_config, "ACTIVITY_CAMERA_FACTS_DIR", camera_dir)
    interpretation._LAST_BUILD_MONOTONIC.clear()
    ok = interpretation.ensure_segments_built(
        DAY, now=BASE + timedelta(minutes=24)
    )
    assert ok is True
    # Latest sample 09:20 minus 300s lag => 09:15; block ending 09:20 stays provisional.
    provisional = segment_store.get_provisional_segments(DAY, DAY)
    assert len(provisional) == 1
    assert segment_store.get_pending_segments(DAY, DAY) == []
