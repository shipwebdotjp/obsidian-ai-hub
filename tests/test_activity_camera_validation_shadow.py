from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from obsidian_ai_hub.activity import pilot_analysis
from obsidian_ai_hub.activity.camera_validation.facts import (
    build_fact_label_template,
    save_facts,
)
from obsidian_ai_hub.activity.camera_validation.shadow_recommendation import (
    build_pc_context,
    classify_change,
    generate_shadow_recommendations,
    nearest_screen_observation,
)

JST = timezone(timedelta(hours=9))


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 17, hour, minute, second, tzinfo=JST)


def _prediction_record(frame_id: str, facts: dict) -> dict:
    return {
        "key": f"{frame_id}:ollama:d3:4b:facts-v2",
        "attempt": 1,
        "prompt_version": "facts-v2",
        "model": "ollama:d3:4b",
        "frame_id": frame_id,
        "requested_at": _at(23, 0).isoformat(),
        "ok": True,
        "valid": True,
        "facts": facts,
    }


def _make_shadow_fixture(tmp_path: Path):
    run_dir = tmp_path / "phase1"
    metadata = run_dir / "metadata"
    metadata.mkdir(parents=True)
    frames = [
        {
            "frame_id": "2026-12-17T21:47",
            "captured_at": _at(21, 47).isoformat(),
            "camera_ok": True,
            "camera_image": "frames/2026-12-17/2026-12-17T21:47.jpg",
            "source": "natural",
        },
        {
            "frame_id": "2026-12-17T21:52",
            "captured_at": _at(21, 52).isoformat(),
            "camera_ok": True,
            "camera_image": "frames/2026-12-17/2026-12-17T21:52.jpg",
            "source": "natural",
        },
        {
            "frame_id": "2026-12-17T21:57",
            "captured_at": _at(21, 57).isoformat(),
            "camera_ok": True,
            "camera_image": "frames/2026-12-17/2026-12-17T21:57.jpg",
            "source": "natural",
        },
    ]
    (metadata / "frames.jsonl").write_text(
        "\n".join(json.dumps(frame) for frame in frames) + "\n"
    )
    facts_doc = build_fact_label_template(frames, "2026-12-17")
    facts_doc["frames"][0].update(
        {
            "person_present": "absent",
            "head_direction": "unknown",
            "hand_objects": [],
            "image_quality": "good",
        }
    )
    facts_doc["frames"][1].update(
        {
            "person_present": "present",
            "head_direction": "hand",
            "hand_objects": ["smartphone"],
            "image_quality": "good",
        }
    )
    facts_doc["frames"][2].update(
        {
            "person_present": "present",
            "head_direction": "pc",
            "hand_objects": [],
            "image_quality": "good",
        }
    )
    save_facts(run_dir, "2026-12-17", facts_doc, frames=frames)
    predictions = run_dir / "fact_predictions"
    predictions.mkdir(parents=True)
    (predictions / "ollama_d3_4b.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    _prediction_record(
                        "2026-12-17T21:47",
                        {
                            "person_present": "absent",
                            "head_direction": "unknown",
                            "object_use": {
                                "smartphone": "placed_only",
                                "tablet": "placed_only",
                                "tableware": "placed_only",
                                "book_paper": "placed_only",
                            },
                            "in_use_objects": [],
                            "image_quality": "good",
                        },
                    )
                ),
                json.dumps(
                    _prediction_record(
                        "2026-12-17T21:52",
                        {
                            "person_present": "present",
                            "head_direction": "hand",
                            "object_use": {
                                "smartphone": "in_use",
                                "tablet": "placed_only",
                                "tableware": "placed_only",
                                "book_paper": "placed_only",
                            },
                            "in_use_objects": ["smartphone"],
                            "image_quality": "good",
                        },
                    )
                ),
                # Prediction for another frame must not leak into selected frames.
                json.dumps(
                    _prediction_record(
                        "2026-12-17T22:02",
                        {
                            "person_present": "absent",
                            "head_direction": "unknown",
                            "object_use": {},
                            "in_use_objects": [],
                        },
                    )
                ),
            ]
        )
        + "\n"
    )
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    start = _at(21, 46, 50)
    for index in range(38):
        moment = start + timedelta(seconds=10 * index)
        samples.append(
            {
                "sampled_at": moment.isoformat(),
                "app_name": "Safari",
                "window_title": "YouTube - video",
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
            _at(21, 45, 37).isoformat(),
            "YouTube",
            "要約動画 - YouTube",
            "インプット・読書",
            None,
            "YouTubeで書籍要約動画を視聴している。",
            "",
        ),
    )
    conn.commit()
    conn.close()
    return run_dir, pilot_dir, db_path


def test_classify_change_maps_presence_and_reference_cases():
    assert (
        classify_change(
            screen_has_activity=True,
            camera_presence="absent",
            reference_presence="absent",
            in_use_objects=[],
        )
        == "prevents_misassertion"
    )
    assert (
        classify_change(
            screen_has_activity=True,
            camera_presence="unknown",
            reference_presence="present",
            in_use_objects=[],
        )
        == "useful_info_loss"
    )
    assert (
        classify_change(
            screen_has_activity=True,
            camera_presence="absent",
            reference_presence="present",
            in_use_objects=[],
        )
        == "new_misrecognition"
    )
    assert (
        classify_change(
            screen_has_activity=True,
            camera_presence="present",
            reference_presence="present",
            in_use_objects=["smartphone"],
        )
        == "adds_off_pc_activity"
    )
    assert (
        classify_change(
            screen_has_activity=True,
            camera_presence="present",
            reference_presence="present",
            in_use_objects=[],
        )
        == "no_change"
    )
    assert (
        classify_change(
            screen_has_activity=False,
            camera_presence="absent",
            reference_presence="absent",
            in_use_objects=[],
        )
        == "no_screen_activity"
    )


def test_build_pc_context_and_nearest_screen_observation():
    intervals = [
        pilot_analysis.Interval(
            start=_at(21, 40),
            end=_at(21, 50),
            state="active_input",
            app_name="Safari",
            window_title="Home / X",
        ),
        pilot_analysis.Interval(
            start=_at(21, 50),
            end=_at(21, 55),
            state="passive_engaged",
            app_name="YouTube",
            window_title="video",
        ),
    ]
    context = build_pc_context(intervals, _at(21, 47), window_minutes=5)
    assert context["state_at_frame"] == "active_input"
    assert context["app_name_at_frame"] == "Safari"
    assert context["state_seconds"]["active_input"] == 8 * 60
    assert context["state_seconds"]["passive_engaged"] == 2 * 60
    assert context["top_foreground"][0]["label"] == "X"
    rows = [
        {
            "occurred_at": _at(21, 45, 37).isoformat(),
            "app_name": "YouTube",
            "category": "インプット・読書",
            "summary": "動画視聴",
        },
        {
            "occurred_at": _at(22, 30).isoformat(),
            "app_name": "Code",
            "category": "開発",
            "summary": "遠い",
        },
    ]
    observation = nearest_screen_observation(rows, _at(21, 47), max_minutes=10)
    assert observation is not None
    assert observation["category"] == "インプット・読書"
    assert observation["distance_minutes"] == 1.38
    assert nearest_screen_observation(rows, _at(21, 0), max_minutes=10) is None


def test_generate_shadow_recommendations_read_only_and_outputs(tmp_path):
    run_dir, pilot_dir, db_path = _make_shadow_fixture(tmp_path)
    before = db_path.read_bytes()

    report = generate_shadow_recommendations(
        run_dir=run_dir,
        day="2026-12-17",
        pilot_dir=pilot_dir,
        db_path=db_path,
        frame_ids=["2026-12-17T21:47", "2026-12-17T21:52", "2026-12-17T21:57"],
        now=_at(23, 59),
    )

    assert db_path.read_bytes() == before
    assert report["summary"]["total_frames"] == 3
    entries = {entry["frame_id"]: entry for entry in report["entries"]}
    absent_entry = entries["2026-12-17T21:47"]
    assert absent_entry["camera"]["person_present"] == "absent"
    assert absent_entry["shadow_recommendation"]["status"] == "unknown_conflict"
    assert absent_entry["comparison"]["change_type"] == "prevents_misassertion"
    assert absent_entry["current_candidate"]["category"] == "インプット・読書"
    assert absent_entry["pc"]["state_at_frame"] == "active_input"
    assert "在席を確認できない" in absent_entry["shadow_recommendation"]["text"]
    assert "観測が競合" in absent_entry["shadow_recommendation"]["text"]
    assert any("単発フレーム" in note for note in absent_entry["shadow_recommendation"]["unknowns"])
    assert any("競合" in note for note in absent_entry["shadow_recommendation"]["unknowns"])

    use_entry = entries["2026-12-17T21:52"]
    assert use_entry["camera"]["in_use_objects"] == ["smartphone"]
    assert use_entry["comparison"]["change_type"] == "adds_off_pc_activity"

    missing_entry = entries["2026-12-17T21:57"]
    assert missing_entry["camera"]["person_present"] is None
    assert missing_entry["shadow_recommendation"]["status"] == "unknown_no_camera"
    assert missing_entry["comparison"]["change_type"] == "useful_info_loss"
    assert any("facts-v2予測がない" in note for note in missing_entry["shadow_recommendation"]["unknowns"])

    json_path = Path(report["json_path"])
    markdown_path = Path(report["markdown_path"])
    assert json_path.exists() and markdown_path.exists()
    assert json_path.parent == run_dir / "shadow" / "2026-12-17"
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "シャドー推薦レポート" in markdown
    assert "prevents_misassertion" in markdown
    assert "2/3 フレーム" in markdown
    assert "本番の `activity_logs`・プランナー・既存APIは書き換えていません" in markdown


def test_generate_shadow_recommendations_rejects_other_date_frame(tmp_path):
    run_dir, pilot_dir, db_path = _make_shadow_fixture(tmp_path)
    frames_path = run_dir / "metadata" / "frames.jsonl"
    frames_path.write_text(
        frames_path.read_text()
        + json.dumps(
            {
                "frame_id": "2026-12-18T10:00",
                "captured_at": "2026-12-18T10:00:00+09:00",
                "camera_ok": True,
            }
        )
        + "\n"
    )
    import pytest

    with pytest.raises(ValueError):
        generate_shadow_recommendations(
            run_dir=run_dir,
            day="2026-12-17",
            pilot_dir=pilot_dir,
            db_path=db_path,
            frame_ids=["2026-12-18T10:00"],
        )


def test_cli_shadow_recommendations(tmp_path):
    import obsidian_ai_hub.activity.camera_validation.cli as cli

    run_dir, pilot_dir, db_path = _make_shadow_fixture(tmp_path)
    rc = cli.main(
        [
            "shadow-recommendations",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
            "--pilot-dir",
            str(pilot_dir),
            "--db",
            str(db_path),
        ]
    )
    assert rc == 0
    assert (run_dir / "shadow" / "2026-12-17" / "shadow_recommendations.md").exists()
    assert (run_dir / "shadow" / "2026-12-17" / "shadow_recommendations.json").exists()
