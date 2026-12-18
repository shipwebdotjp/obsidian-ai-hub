from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_validation.facts import (
    FACT_LABEL_SCHEMA_VERSION,
    FACT_PROMPT_VERSION,
    build_fact_call_inputs,
    build_fact_label_template,
    build_fact_questions,
    fact_label_progress,
    fact_prediction_path,
    load_fact_labels,
    load_fact_prediction_records,
    normalize_and_validate_facts,
    normalize_fact_answers,
    render_fact_label_page_html,
    render_facts_report,
    render_targeted_facts_report,
    run_fact_extraction,
    save_facts,
    summarize_fact_predictions,
    summarize_targeted_predictions,
)
from obsidian_ai_hub.activity.camera_validation.systemone import validate_answers

JST = timezone(timedelta(hours=9))


class FakeClock:
    def __init__(self, start: datetime):
        self.value = start

    def now(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value = self.value + timedelta(seconds=seconds)


def write_jpeg(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 240), (120, 120, 120)).save(path, "JPEG")
    return path


def make_frames(date: str = "2026-12-17"):
    times = ["21:45", "23:02", "23:30"]
    frames = []
    for index, clock in enumerate(times):
        frame_id = f"{date}T{clock}"
        image = f"frames/{date}/{frame_id}.jpg"
        frames.append(
            {
                "frame_id": frame_id,
                "captured_at": f"{date}T{clock}:00+09:00",
                "camera_ok": True,
                "camera_image": image,
                "screen_locked": False,
                "app_name": "Safari" if index % 2 == 0 else "Code",
                "window_title": "Home / X" if index % 2 == 0 else "main.py",
                "ocr_text": "",
                "clipboard_text": "",
                "low_sharpness": index == 0,
                "dim": index == 1,
                "low_contrast": index == 2,
            }
        )
    return frames


def _run_with_frames(
    tmp_path: Path, frames, *, write_images: bool = True, name: str = "run"
) -> Path:
    run_dir = tmp_path / name
    metadata_dir = run_dir / "metadata"
    metadata_dir.mkdir(parents=True)
    (metadata_dir / "frames.jsonl").write_text(
        "\n".join(json.dumps(frame) for frame in frames) + "\n"
    )
    if write_images:
        for frame in frames:
            write_jpeg(run_dir / frame["camera_image"])
    return run_dir


def valid_answers(overrides: dict[str, str] | None = None):
    choices = {
        "person_present": "present",
        "use_smartphone": "in_use",
        "use_tablet": "not_visible",
        "use_tableware": "not_visible",
        "use_book_paper": "not_visible",
        "head_direction": "hand",
        "observed_action": "holding_device",
        "image_quality": "good",
        "primary_evidence": "person_and_hands",
    }
    choices.update(overrides or {})
    questions = build_fact_questions()
    answers = {}
    for question_id, question in questions.items():
        chosen = choices[question_id]
        probabilities = {
            criterion: (1.0 if criterion == chosen else 0.0)
            for criterion in question["criteria"]
        }
        answers[question_id] = {
            "type": "choice",
            "choice": chosen,
            "probabilities": probabilities,
            "confidence": 0.9,
        }
    return answers


def test_fact_questions_and_answer_normalization():
    questions = build_fact_questions()
    answers = valid_answers(
        {"person_present": "absent", "use_smartphone": "placed_only"}
    )
    assert validate_answers(answers, questions) == []
    facts = normalize_fact_answers(answers)
    assert facts["person_present"] == "absent"
    assert facts["object_use"]["smartphone"] == "placed_only"
    assert facts["object_use"]["tablet"] == "not_visible"
    assert facts["in_use_objects"] == []
    assert facts["placed_only_objects"] == ["smartphone"]
    assert "activity" not in facts and "category" not in facts

    v1_questions = build_fact_questions("facts-v1")
    assert "hand_smartphone" in v1_questions
    assert "use_smartphone" in questions


def test_fact_label_template_validation_and_locking(tmp_path):
    frames = make_frames()
    template = build_fact_label_template(frames, "2026-12-17")
    assert len(template["frames"]) == 3
    assert fact_label_progress(template) == {
        "frames_total": 3,
        "frames_complete": 0,
        "frames_incomplete": 3,
    }
    template["frames"][0].update(
        {
            "person_present": "present",
            "head_direction": "hand",
            "hand_objects": ["smartphone", "tablet"],
            "image_quality": "good",
        }
    )
    template["frames"][1].update(
        {
            "person_present": "absent",
            "head_direction": "unknown",
            "hand_objects": [],
            "image_quality": "good",
        }
    )
    normalized = normalize_and_validate_facts(
        template, date="2026-12-17", frames=frames
    )
    assert fact_label_progress(normalized)["frames_complete"] == 2
    assert normalized["frames"][0]["hand_objects"] == ["smartphone", "tablet"]

    bad_unknown = json.loads(json.dumps(template))
    bad_unknown["frames"][0]["hand_objects"] = ["unknown", "smartphone"]
    with pytest.raises(ValueError):
        normalize_and_validate_facts(
            bad_unknown, date="2026-12-17", frames=frames
        )

    bad_value = json.loads(json.dumps(template))
    bad_value["frames"][0]["person_present"] = "sitting"
    with pytest.raises(ValueError):
        normalize_and_validate_facts(
            bad_value, date="2026-12-17", frames=frames
        )

    missing = json.loads(json.dumps(template))
    missing["frames"].pop()
    with pytest.raises(ValueError):
        normalize_and_validate_facts(
            missing, date="2026-12-17", frames=frames
        )

    run_dir = _run_with_frames(tmp_path, frames)
    facts_path, saved, progress = save_facts(
        run_dir, "2026-12-17", template, frames=frames
    )
    assert facts_path == run_dir / "facts" / "2026-12-17.json"
    assert progress["frames_complete"] == 2

    template["frames"][2]["person_present"] = "unknown"
    save_facts(run_dir, "2026-12-17", template, frames=frames)
    saved_again = json.loads(facts_path.read_text())
    assert saved_again["frames"][2]["person_present"] == "unknown"

    predictions_dir = run_dir / "fact_predictions"
    predictions_dir.mkdir(parents=True)
    (predictions_dir / "ollama_d3_4b.jsonl").write_text("{}\n")
    # Unchanged content is still idempotent.
    save_facts(run_dir, "2026-12-17", template, frames=frames)
    template["frames"][2]["person_present"] = "absent"
    with pytest.raises(FileExistsError):
        save_facts(run_dir, "2026-12-17", template, frames=frames)

    # Initial creation is allowed even if predictions already exist.
    other_frames = make_frames("2026-12-18")
    other_run = _run_with_frames(tmp_path / "other", other_frames)
    other_predictions = other_run / "fact_predictions"
    other_predictions.mkdir(parents=True)
    (other_predictions / "ollama_d3_4b.jsonl").write_text("{}\n")
    other_template = build_fact_label_template(other_frames, "2026-12-18")
    other_path, _saved, _progress = save_facts(
        other_run, "2026-12-18", other_template, frames=other_frames
    )
    assert other_path.exists()
    other_template["frames"][0]["person_present"] = "present"
    with pytest.raises(FileExistsError):
        save_facts(other_run, "2026-12-18", other_template, frames=other_frames)


def test_render_fact_label_page_shows_one_frame_and_no_predictions(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    template = build_fact_label_template(frames, "2026-12-17")
    page_dir = run_dir / "facts"
    page_dir.mkdir()
    html = render_fact_label_page_html(
        run_label="phase1",
        date="2026-12-17",
        frames=frames,
        initial_labels=template,
        page_dir=page_dir,
        run_dir=run_dir,
    )
    match = re.search(
        r'<script id="bootstrap" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None
    embedded = json.loads(match.group(1).replace("<\\/", "</"))
    assert len(embedded["frames"]) == 3
    assert set(embedded["frames"][0]) == {"frame_id", "captured_at", "image"}
    assert embedded["frames"][0]["image"] == (
        "../frames/2026-12-17/2026-12-17T21:45.jpg"
    )
    assert "predictions" not in html
    assert "activity" not in embedded
    assert "画像から読み取れる事実だけ" in html


def test_run_fact_extraction_local_only_retries_and_does_not_overwrite(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    calls = []

    def fake_ollama(model, state, questions, images, timeout_seconds):
        calls.append((model, state, len(images or []), timeout_seconds))
        return {
            "model": "d3:4b",
            "answers": valid_answers(),
            "usage": {"input_tokens": 100},
        }

    def forbidden_remote(**kwargs):
        raise AssertionError("remote caller must not be used for local models")

    records = run_fact_extraction(
        run_dir,
        frame_ids=[frames[0]["frame_id"]],
        models=("ollama:d3:4b",),
        ollama_caller=fake_ollama,
        opencode_caller=forbidden_remote,
        now_provider=clock.now,
    )
    assert len(records) == 1
    assert records[0]["ok"] and records[0]["valid"]
    assert records[0]["facts"]["person_present"] == "present"
    assert records[0]["prompt_version"] == FACT_PROMPT_VERSION
    assert records[0]["raw_response"]["answers"]
    assert calls[0][2] == 1

    # Re-running does not overwrite or add another successful attempt.
    records_again = run_fact_extraction(
        run_dir,
        frame_ids=[frames[0]["frame_id"]],
        models=("ollama:d3:4b",),
        ollama_caller=fake_ollama,
        opencode_caller=forbidden_remote,
        now_provider=clock.now,
    )
    assert records_again == []
    assert len(load_fact_prediction_records(run_dir)) == 1

    # Invalid first response is recorded, then one retry succeeds.
    attempts = {"count": 0}

    def flaky_ollama(**kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return {"model": "d3:4b", "answers": {"person_present": {"choice": "x"}}}
        return {"model": "d3:4b", "answers": valid_answers()}

    retry_records = run_fact_extraction(
        run_dir,
        frame_ids=[frames[1]["frame_id"]],
        models=("ollama:d3:4b",),
        ollama_caller=flaky_ollama,
        opencode_caller=forbidden_remote,
        now_provider=clock.now,
    )
    assert [record["attempt"] for record in retry_records] == [1, 2]
    assert retry_records[0]["ok"] is True
    assert retry_records[0]["valid"] is False
    assert retry_records[0]["validation_errors"]
    assert retry_records[1]["valid"] is True


def test_run_fact_extraction_rejects_remote_without_consent_and_limits_frames(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    with pytest.raises(ValueError):
        run_fact_extraction(
            run_dir,
            models=("jev-1.14",),
            max_frames=1,
        )

    many_frames = []
    for minute in range(12):
        frame_id = f"2026-12-17T10:{minute:02d}"
        image = f"frames/2026-12-17/{frame_id}.jpg"
        many_frames.append(
            {
                "frame_id": frame_id,
                "captured_at": f"{frame_id}:00+09:00",
                "camera_ok": True,
                "camera_image": image,
            }
        )
    run_dir_many = _run_with_frames(tmp_path / "many", many_frames, write_images=False)
    with pytest.raises(ValueError):
        run_fact_extraction(
            run_dir_many,
            models=("jev-1.14",),
            allow_remote=True,
        )


def test_load_fact_labels_skips_unusable_files(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    template = build_fact_label_template(frames, "2026-12-17")
    template["frames"][0].update(
        {
            "person_present": "present",
            "head_direction": "hand",
            "hand_objects": ["smartphone"],
            "image_quality": "good",
        }
    )
    save_facts(run_dir, "2026-12-17", template, frames=frames)
    (run_dir / "facts" / "2026-12-18.json").write_text("{not json")
    (run_dir / "facts" / "2026-12-19.json").write_text(
        json.dumps({"schema_version": 1, "date": "2026-12-19", "frames": "bad"})
    )
    labels = load_fact_labels(run_dir, frames=frames)
    assert set(labels) == {frame["frame_id"] for frame in frames}
    assert labels[frames[0]["frame_id"]]["person_present"] == "present"


def test_summarize_fact_predictions_and_report(tmp_path):
    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames)
    template = build_fact_label_template(frames, "2026-12-17")
    template["frames"][0].update(
        {
            "person_present": "present",
            "head_direction": "hand",
            "hand_objects": ["smartphone"],
            "image_quality": "good",
        }
    )
    template["frames"][1].update(
        {
            "person_present": "present",
            "head_direction": "pc",
            "hand_objects": ["unknown"],
            "image_quality": "dark",
        }
    )
    template["frames"][2].update(
        {
            "person_present": "absent",
            "head_direction": "unknown",
            "hand_objects": [],
            "image_quality": "out_of_frame",
        }
    )
    save_facts(run_dir, "2026-12-17", template, frames=frames)

    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    responses = [
        valid_answers({"use_tablet": "placed_only"}),  # tablet false positive
        valid_answers(
            {
                "person_present": "present",
                "head_direction": "pc",
                "use_tablet": "placed_only",
                "use_smartphone": "not_visible",
                "image_quality": "dark",
            }
        ),
        valid_answers(
            {
                "person_present": "absent",
                "head_direction": "unknown",
                "use_smartphone": "not_visible",
                "use_tablet": "not_visible",
                "use_tableware": "not_visible",
                "use_book_paper": "not_visible",
                "image_quality": "out_of_frame",
            }
        ),
    ]
    remaining = list(responses)

    def fake_ollama(**kwargs):
        return {"model": "d3:4b", "answers": remaining.pop(0), "usage": {"input_tokens": 10}}

    run_fact_extraction(
        run_dir,
        models=("ollama:d3:4b",),
        ollama_caller=fake_ollama,
        now_provider=clock.now,
    )
    summary = summarize_fact_predictions(run_dir)
    model_summary = summary["models"]["ollama:d3:4b"]
    assert summary["labeled_frames"] == 3
    assert summary["labeled_frames_complete"] == 3
    assert model_summary["successful_frames"] == 3
    metrics = model_summary["attributes"]
    assert metrics["evaluated_frames"] == 3
    assert metrics["person_present"]["total"] == 3
    assert metrics["person_present"]["exact_match"] == 3
    assert metrics["hand_objects"]["smartphone"]["total"] == 3
    assert metrics["hand_objects"]["smartphone"]["human_yes"] == 1
    assert metrics["hand_objects"]["smartphone"]["human_no"] == 1
    assert metrics["hand_objects"]["smartphone"]["human_unknown"] == 1
    assert metrics["hand_objects"]["tablet"]["false_positive"] == 1
    assert metrics["hand_objects"]["tablet"]["human_no"] == 2
    assert model_summary["quality_strata"]["low_sharpness"]["true"]["frame_count"] == 1
    assert model_summary["quality_strata"]["dim"]["true"]["frame_count"] == 1

    report_path = render_facts_report(run_dir)
    assert report_path == run_dir / "facts_report.md"
    markdown = report_path.read_text(encoding="utf-8")
    assert "カメラ事実認識レポート" in markdown
    assert "端末・食器の誤検出合計" in markdown
    assert "件数が少ない属性" in markdown
    assert "低シャープネス" not in markdown or "low_sharpness" in markdown


def test_cli_fact_label_page_import_and_report_roundtrip(tmp_path):
    import obsidian_ai_hub.activity.camera_validation.cli as cli

    frames = make_frames()
    run_dir = _run_with_frames(tmp_path, frames, name="phase1")
    rc = cli.main(
        [
            "fact-label-page",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
        ]
    )
    assert rc == 0
    page_path = run_dir / "facts" / "2026-12-17.review.html"
    assert page_path.exists()

    document = build_fact_label_template(frames, "2026-12-17")
    document["frames"][0].update(
        {
            "person_present": "present",
            "head_direction": "hand",
            "hand_objects": ["smartphone"],
            "image_quality": "good",
        }
    )
    import_path = tmp_path / "facts-2026-12-17.json"
    import_path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    rc = cli.main(
        [
            "import-facts",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
            "--file",
            str(import_path),
        ]
    )
    assert rc == 0
    assert (run_dir / "facts" / "2026-12-17.json").exists()

    rc = cli.main(
        [
            "facts-report",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
        ]
    )
    assert rc == 0
    assert (run_dir / "facts_report.md").exists()

    rc = cli.main(
        [
            "extract-facts",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--models",
            "jev-1.14",
            "--max-frames",
            "1",
        ]
    )
    assert rc == 1
    assert not fact_prediction_path(run_dir, "jev-1.14").exists()


def _write_targeted_run(tmp_path: Path):
    frames = []
    for frame_id, scenario_id, expected in [
        (
            "2026-12-18T10:00",
            "pc_desk_idle",
            {
                "person_present": "present",
                "head_direction": "pc",
                "object_use": {
                    "smartphone": "placed_only",
                    "tablet": "placed_only",
                    "tableware": "placed_only",
                    "book_paper": "placed_only",
                },
            },
        ),
        (
            "2026-12-18T10:01",
            "smartphone_use",
            {
                "person_present": "present",
                "head_direction": "hand",
                "object_use": {
                    "smartphone": "in_use",
                    "tablet": "placed_only",
                    "tableware": "placed_only",
                    "book_paper": "placed_only",
                },
            },
        ),
    ]:
        image = f"frames/2026-12-18/{frame_id}.jpg"
        frames.append(
            {
                "frame_id": frame_id,
                "captured_at": f"{frame_id}:00+09:00",
                "camera_ok": True,
                "camera_image": image,
                "source": "targeted",
                "scenario_id": scenario_id,
                "expected_facts": expected,
            }
        )
    run_dir = tmp_path / "phase2_targeted"
    metadata = run_dir / "metadata"
    metadata.mkdir(parents=True)
    for frame in frames:
        write_jpeg(run_dir / frame["camera_image"])
    (metadata / "frames.jsonl").write_text(
        "\n".join(json.dumps(frame) for frame in frames) + "\n"
    )
    return run_dir


def test_summarize_targeted_predictions_and_report(tmp_path):
    run_dir = _write_targeted_run(tmp_path)
    clock = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=JST))
    responses = [
        valid_answers(
            {
                "use_smartphone": "placed_only",
                "use_tablet": "placed_only",
                "use_tableware": "placed_only",
                "use_book_paper": "placed_only",
            }
        ),
        valid_answers(
            {
                "person_present": "present",
                "head_direction": "hand",
                "use_smartphone": "placed_only",
                "use_tablet": "placed_only",
                "use_tableware": "placed_only",
                "use_book_paper": "placed_only",
            }
        ),
    ]
    remaining = list(responses)

    def fake_ollama(**kwargs):
        return {"model": "d3:4b", "answers": remaining.pop(0)}

    run_fact_extraction(
        run_dir,
        models=("ollama:d3:4b",),
        ollama_caller=fake_ollama,
        now_provider=clock.now,
    )
    summary = summarize_targeted_predictions(run_dir)
    assert summary["frames_total"] == 2
    model_summary = summary["models"]["ollama:d3:4b"]
    assert model_summary["evaluated_frames"] == 2
    assert model_summary["person_present"]["exact_match"] == 2
    smartphone = model_summary["object_use"]["smartphone"]
    assert smartphone["expected_in_use"] == 1
    assert smartphone["in_use_detected"] == 0
    assert smartphone["in_use_missed"] == 1
    assert smartphone["in_use_as_placed_only"] == 1
    assert smartphone["placed_only_expected"] == 1
    assert smartphone["placed_only_detected"] == 1
    assert model_summary["object_use"]["tablet"]["placed_only_detected"] == 2

    report_path = render_targeted_facts_report(run_dir)
    assert report_path == run_dir / "targeted_facts_report.md"
    markdown = report_path.read_text(encoding="utf-8")
    assert "追加シーン（段階2-2）" in markdown
    assert "in_use正解" in markdown
    assert "pc_desk_idle" in markdown
