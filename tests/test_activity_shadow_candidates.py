from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from obsidian_ai_hub.activity.observations import Observation
from obsidian_ai_hub.activity.shadow_candidates import (
    build_camera_support,
    build_candidate_blocks,
    generate_shadow_candidate_report,
    summarize_blocks,
)

JST = timezone(timedelta(hours=9))


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 17, hour, minute, second, tzinfo=JST)


def pc_obs(
    start: datetime,
    end: datetime,
    *,
    state: str = "active_input",
    app_name: str = "Code",
    window_title: str = "a.py",
) -> Observation:
    return Observation(
        source="pc_sampler",
        scope="interval",
        source_id=f"pc:{start.isoformat()}",
        valid_from=start,
        valid_to=end,
        facts={
            "state": state,
            "app_name": app_name,
            "window_title": window_title,
            "label": app_name,
        },
        provenance={"sampler": "activity_pilot"},
    )


def screen_obs(
    moment: datetime,
    *,
    category: str = "開発",
    category_id: str = "c01",
    summary: str = "開発作業",
) -> Observation:
    return Observation(
        source="screen_15m",
        scope="point",
        source_id=f"screen:{moment.isoformat()}",
        observed_at=moment,
        facts={
            "category": category,
            "category_id": category_id,
            "summary": summary,
            "keywords": [],
            "app_name": "Code",
            "window_title": "a.py",
        },
        provenance={"table": "activity_logs"},
    )


def camera_obs(
    moment: datetime,
    frame_id: str,
    *,
    person: str = "present",
    object_use: dict | None = None,
) -> Observation:
    return Observation(
        source="camera_facts",
        scope="single_frame",
        source_id=frame_id,
        observed_at=moment,
        facts={
            "person_present": person,
            "object_use": object_use
            or {
                "smartphone": "placed_only",
                "tablet": "placed_only",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
        },
        provenance={
            "model": "ollama:d3:4b",
            "prompt_version": "facts-v2",
            "requested_at": None,
            "image_quality": "good",
            "frame_id": frame_id,
        },
    )


def test_coarse_block_keeps_short_switch_in_detail_not_micro_block():
    pc = [
        pc_obs(_at(10, 0), _at(10, 10), app_name="Code"),
        pc_obs(_at(10, 10), _at(10, 12), app_name="Safari", window_title="Home / X"),
        pc_obs(_at(10, 12), _at(10, 20), app_name="Code"),
    ]
    screen = [
        screen_obs(_at(10, 0)),
        screen_obs(_at(10, 15)),
    ]
    blocks = build_candidate_blocks(
        day=date(2026, 12, 17),
        pc_observations=pc,
        screen_observations=screen,
    )
    assert len(blocks) == 1
    block = blocks[0]
    assert block["primary_activity"]["category"] == "開発"
    assert block["status"] == "known"
    assert block["confidence"] == "high"
    assert block["duration_minutes"] == 35.0
    assert "camera_unused" in block["unknown_reasons"]
    assert block["off_pc_facts"] == []
    assert block["camera_supported_facts"] == []
    assert block["background"] == []
    short_switches = block["detail_layer"]["short_switches"]
    assert len(short_switches) == 1
    assert short_switches[0]["label"] == "X"
    assert short_switches[0]["duration_seconds"] == 120
    assert summarize_blocks(blocks)["under_5min_blocks"] == 0


def test_block_without_screen_annotation_is_unknown():
    pc = [pc_obs(_at(12, 0), _at(12, 10))]
    blocks = build_candidate_blocks(
        day=date(2026, 12, 17),
        pc_observations=pc,
        screen_observations=[],
    )
    assert len(blocks) == 1
    block = blocks[0]
    assert block["primary_activity"]["category"] is None
    assert block["status"] == "unknown"
    assert block["confidence"] == "low"
    assert "no_screen_annotation" in block["unknown_reasons"]
    assert "camera_unused" in block["unknown_reasons"]


def test_camera_support_requires_consecutive_frames_within_gap():
    observations = [
        camera_obs(_at(14, 0), "2026-12-17T14:00", person="present"),
        camera_obs(_at(14, 5), "2026-12-17T14:05", person="present"),
        camera_obs(_at(14, 16), "2026-12-17T14:16", person="present"),
    ]
    default_support = [
        item
        for item in build_camera_support(observations, max_gap_seconds=600)
        if item["attribute"] == "person_present"
    ]
    assert len(default_support) == 1
    assert default_support[0]["value"] == "present"
    assert default_support[0]["frame_ids"] == [
        "2026-12-17T14:00",
        "2026-12-17T14:05",
    ]
    assert default_support[0]["valid_from"] == _at(14, 0).isoformat()
    assert default_support[0]["valid_to"] == _at(14, 5).isoformat()

    wider = [
        item
        for item in build_camera_support(observations, max_gap_seconds=700)
        if item["attribute"] == "person_present"
    ]
    assert len(wider) == 1
    assert wider[0]["frame_count"] == 3
    assert build_camera_support(observations[:1]) == []


def test_camera_facts_attach_and_conflict_with_active_pc_input():
    pc = [pc_obs(_at(14, 0), _at(14, 20))]
    screen = [screen_obs(_at(14, 0)), screen_obs(_at(14, 15))]
    cameras = [
        camera_obs(_at(14, 5), "2026-12-17T14:05", person="present"),
        camera_obs(_at(14, 10), "2026-12-17T14:10", person="present"),
        camera_obs(_at(14, 15), "2026-12-17T14:15", person="absent"),
    ]
    blocks = build_candidate_blocks(
        day=date(2026, 12, 17),
        pc_observations=pc,
        screen_observations=screen,
        camera_observations=cameras,
    )
    assert len(blocks) == 1
    block = blocks[0]
    assert block["status"] == "unknown_conflict"
    assert block["confidence"] == "low"
    assert "observation_conflict" in block["unknown_reasons"]
    assert len(block["off_pc_facts"]) == 3
    assert block["off_pc_facts"][2]["facts"]["person_present"] == "absent"
    assert block["off_pc_facts"][2]["pc_state_at_observation"] == "active_input"
    supported = [
        item
        for item in block["camera_supported_facts"]
        if item["attribute"] == "person_present"
    ]
    assert len(supported) == 1
    assert supported[0]["value"] == "present"
    assert supported[0]["frame_ids"] == [
        "2026-12-17T14:05",
        "2026-12-17T14:10",
    ]


def test_merged_block_count_matches_screen_only_when_camera_added():
    pc = [pc_obs(_at(14, 0), _at(14, 20))]
    screen = [screen_obs(_at(14, 0)), screen_obs(_at(14, 15))]
    screen_only = build_candidate_blocks(
        day=date(2026, 12, 17),
        pc_observations=pc,
        screen_observations=screen,
    )
    merged = build_candidate_blocks(
        day=date(2026, 12, 17),
        pc_observations=pc,
        screen_observations=screen,
        camera_observations=[
            camera_obs(_at(14, 5), "2026-12-17T14:05", person="present")
        ],
    )
    assert len(screen_only) == len(merged) == 1
    assert screen_only[0]["block_id"] == merged[0]["block_id"]
    assert merged[0]["off_pc_facts"]
    assert "camera_unused" not in merged[0]["unknown_reasons"]


def test_generate_shadow_candidate_report_readonly_and_links_shadow(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    for second in range(0, 901, 10):
        moment = _at(10, 0) + timedelta(seconds=second)
        samples.append(
            {
                "sampled_at": moment.isoformat(),
                "app_name": "Code",
                "window_title": "a.py",
                "idle_seconds": 1,
                "is_locked": False,
            }
        )
    (pilot_dir / "2026-12-17.jsonl").write_text(
        "\n".join(json.dumps(sample) for sample in samples) + "\n"
    )
    db_path = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE activity_logs (
            activity_date TEXT, occurred_at TEXT, app_name TEXT,
            window_title TEXT, category TEXT, category_id TEXT,
            summary TEXT, keywords TEXT
        );
        CREATE TABLE categories (
            category_id TEXT, name TEXT, stable_key TEXT,
            is_fallback INTEGER, activity_enabled INTEGER
        );
        CREATE TABLE planner_time_entries (
            entry_id TEXT, entry_date TEXT, start_at TEXT, end_at TEXT,
            title TEXT, category TEXT, category_id TEXT, source TEXT,
            status TEXT, source_ref TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO activity_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "2026-12-17",
            _at(10, 0).isoformat(),
            "Code",
            "a.py",
            "開発",
            None,
            "開発作業",
            "",
        ),
    )
    conn.commit()
    conn.close()
    before = db_path.read_bytes()

    camera_run = tmp_path / "phase1"
    metadata = camera_run / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "frames.jsonl").write_text(
        json.dumps(
            {
                "frame_id": "2026-12-17T10:05",
                "captured_at": _at(10, 5).isoformat(),
                "camera_ok": True,
            }
        )
        + "\n"
    )
    predictions = camera_run / "fact_predictions"
    predictions.mkdir()
    (predictions / "ollama_d3_4b.jsonl").write_text(
        json.dumps(
            {
                "key": "2026-12-17T10:05:ollama:d3:4b:facts-v2",
                "attempt": 1,
                "prompt_version": "facts-v2",
                "model": "ollama:d3:4b",
                "frame_id": "2026-12-17T10:05",
                "ok": True,
                "valid": True,
                "facts": {
                    "person_present": "present",
                    "object_use": {"smartphone": "in_use"},
                    "image_quality": "good",
                },
            }
        )
        + "\n"
    )
    shadow_dir = camera_run / "shadow" / "2026-12-17"
    shadow_dir.mkdir(parents=True)
    (shadow_dir / "shadow_recommendations.json").write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "frame_id": "2026-12-17T10:05",
                        "captured_at": _at(10, 5).isoformat(),
                        "shadow_recommendation": {"status": "present_with_in_use"},
                        "comparison": {"change_type": "adds_off_pc_activity"},
                    }
                ]
            }
        )
    )
    report = generate_shadow_candidate_report(
        day="2026-12-17",
        pilot_dir=pilot_dir,
        db_path=db_path,
        camera_run_dir=camera_run,
        output_dir=tmp_path / "out",
        now=_at(23, 59),
    )
    assert db_path.read_bytes() == before
    assert report["comparison"]["merged"]["block_count"] == 1
    assert report["comparison"]["screen_only"]["block_count"] == 1
    assert report["comparison"]["merged"]["camera_block_count"] == 1
    block = report["blocks_merged"][0]
    links = block["evidence"]["frame_shadow_links"]
    assert len(links) == 1
    assert links[0]["frame_id"] == "2026-12-17T10:05"
    assert Path(report["json_path"]).exists()
    assert Path(report["markdown_path"]).exists()
