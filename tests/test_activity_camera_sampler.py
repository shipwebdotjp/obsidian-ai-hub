from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_sampler import (
    run_camera_sampler,
    run_capture_cycle,
)
from obsidian_ai_hub.activity.camera_store import (
    append_camera_fact_record,
    load_camera_fact_records,
    load_presence_records,
)
from obsidian_ai_hub.activity.camera import CameraDevice, CameraError
from obsidian_ai_hub.activity.camera_facts import (
    FACT_PROMPT_VERSION,
    build_fact_questions,
)
from obsidian_ai_hub.activity.observations import load_camera_observations
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.utils.config import parse_activity_camera_config

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 14, 0, 0, tzinfo=JST)
DEVICE = CameraDevice(index=0, name="HD Pro Webcam C920")


@pytest.fixture(autouse=True)
def screenshot_path(tmp_path, monkeypatch):
    path = tmp_path / "vault" / "screenshots"
    monkeypatch.setattr(app_config, "SCREENSHOT_PATH", path)
    return path


def make_settings(
    tmp_path: Path,
    *,
    enabled: bool = True,
    inference: dict | None = None,
    device: dict | None = None,
    warmup_frames: int = 0,
):
    raw = {
        "enabled": enabled,
        "interval_seconds": 300,
        "warmup_frames": warmup_frames,
        "device": device if device is not None else {"name": "HD Pro Webcam C920"},
        "inference": inference
        if inference is not None
        else {
            "enabled": True,
            "provider": "ollama",
            "model": "d3:4b",
            "base_url": "http://127.0.0.1:11434",
        },
        "storage": {"facts_dir": str(tmp_path / "camera_facts")},
    }
    return parse_activity_camera_config(
        raw, default_facts_dir=tmp_path / "camera_facts", base_dir=tmp_path
    )


def write_jpeg(path: Path, *, partial: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if partial:
        path.write_bytes(b"partial")
        return path
    Image.new("RGB", (640, 480), (120, 140, 160)).save(path, "JPEG")
    return path


def valid_answers(overrides: dict[str, str] | None = None) -> dict:
    choices = {
        "person_present": "present",
        "use_smartphone": "placed_only",
        "use_tablet": "in_use",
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


def fake_camera_fns(*, capture_writes: bool = True, capture_error: Exception | None = None):
    calls = {"list": 0, "select": [], "capture": []}

    def list_cameras():
        calls["list"] += 1
        return [DEVICE]

    def select_camera(devices, *, index=None, query=None):
        calls["select"].append((index, query))
        for device in devices:
            if index is not None and device.index == index:
                return device
        return devices[0]

    def capture(device_index, output_path, *, warmup_frames=0):
        calls["capture"].append((device_index, Path(output_path), warmup_frames))
        if capture_error is not None:
            write_jpeg(Path(output_path), partial=True)
            raise capture_error
        if capture_writes:
            write_jpeg(Path(output_path))
        return Path(output_path)

    return calls, list_cameras, select_camera, capture


def test_disabled_camera_opens_nothing_and_records_nothing(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, enabled=False)
    calls = {"capture_cycle": 0}

    def capture_cycle(settings, *, now):
        calls["capture_cycle"] += 1
        return run_capture_cycle(settings, now=now)

    emitted = run_camera_sampler(
        settings,
        once=True,
        capture_cycle_fn=capture_cycle,
        now_provider=lambda: NOW,
    )
    assert emitted == 0
    assert calls["capture_cycle"] == 0
    assert not (tmp_path / "camera_facts").exists()
    assert not settings.facts_dir.exists()


def test_locked_screen_skips_capture_and_appends_skip_reason(tmp_path):
    settings = make_settings(tmp_path)
    calls, list_cameras, select_camera, capture = fake_camera_fns()

    def cycle(settings, *, now):
        return run_capture_cycle(
            settings,
            now=now,
            is_locked_fn=lambda: True,
            list_cameras_fn=list_cameras,
            select_camera_fn=select_camera,
            capture_frame_fn=capture,
        )

    emitted = run_camera_sampler(
        settings,
        once=True,
        capture_cycle_fn=cycle,
        now_provider=lambda: NOW,
    )
    assert emitted == 1
    assert calls["list"] == 0
    assert calls["capture"] == []
    rows = load_camera_fact_records(settings.facts_dir)
    assert len(rows) == 1
    assert rows[0]["status"] == "capture_skipped"
    assert rows[0]["error"] == "screen_locked"
    assert rows[0]["image_path"] is None
    assert not any((tmp_path / "vault").rglob("*.jpg"))


def test_device_selection_failure_does_not_fall_back_to_another_camera(tmp_path):
    settings = make_settings(tmp_path)
    calls, _list_cameras, _select_camera, capture = fake_camera_fns()

    def list_cameras():
        calls["list"] += 1
        return [CameraDevice(0, "FaceTime HD Camera"), DEVICE]

    def select_camera(devices, *, index=None, query=None):
        calls["select"].append((index, query))
        raise CameraError("matched multiple devices")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
    )
    assert record["status"] == "capture_skipped"
    assert "matched multiple devices" in record["error"]
    assert record["image_path"] is None
    assert calls["capture"] == []
    assert not any((tmp_path / "vault").rglob("*"))


def test_capture_failure_cleans_temporary_frame(tmp_path):
    settings = make_settings(tmp_path)
    calls, list_cameras, select_camera, capture = fake_camera_fns(
        capture_error=CameraError("permission denied")
    )
    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
    )
    assert record["status"] == "capture_skipped"
    assert "permission denied" in record["error"]
    assert record["image_path"] is None
    assert calls["capture"] == [(0, calls["capture"][0][1], 0)]
    assert not any(
        path.is_file() for path in (tmp_path / "vault" / "screenshots").rglob("*")
    )


def test_local_inference_saves_image_and_only_adopted_facts(tmp_path):
    settings = make_settings(tmp_path)
    calls, list_cameras, select_camera, capture = fake_camera_fns()
    inference_calls = []

    def fake_ollama(**kwargs):
        inference_calls.append(kwargs)
        return {
            "answers": valid_answers(),
            "usage": {"cost": 0.0},
            "raw_response": "SUPER_SECRET_RAW_RESPONSE",
        }

    def fake_opencode(**kwargs):
        raise AssertionError("opencode_go must not be called")

    def cycle(settings, *, now):
        return run_capture_cycle(
            settings,
            now=now,
            is_locked_fn=lambda: False,
            list_cameras_fn=list_cameras,
            select_camera_fn=select_camera,
            capture_frame_fn=capture,
            ollama_caller=fake_ollama,
            opencode_caller=fake_opencode,
        )

    emitted = run_camera_sampler(
        settings,
        once=True,
        capture_cycle_fn=cycle,
        now_provider=lambda: NOW,
    )
    assert emitted == 1
    image_path = (
        tmp_path
        / "vault"
        / "screenshots"
        / "2026"
        / "12"
        / "18"
        / "camera_2026-12-18_14-00-00.jpg"
    )
    assert image_path.exists()
    assert image_path.read_bytes().startswith(b"\xff\xd8")

    rows = load_camera_fact_records(settings.facts_dir)
    assert len(rows) == 1
    record = rows[0]
    assert record["status"] == "done"
    assert record["frame_id"] == "2026-12-18T14:00:00+09:00"
    assert record["image_path"] == "screenshots/2026/12/18/camera_2026-12-18_14-00-00.jpg"
    assert set(record["facts"]) == {"person_present", "object_use"}
    assert record["facts"]["person_present"] == "present"
    assert record["facts"]["object_use"] == {
        "smartphone": "placed_only",
        "tablet": "in_use",
        "tableware": "not_visible",
        "book_paper": "not_visible",
    }
    assert set(record["provenance"]) == {
        "provider",
        "model",
        "prompt_version",
        "attempt",
        "latency_seconds",
        "usage",
        "list_cost_usd",
    }
    assert record["provenance"]["provider"] == "ollama"
    assert record["provenance"]["model"] == "d3:4b"
    assert record["provenance"]["prompt_version"] == FACT_PROMPT_VERSION
    assert record["provenance"]["attempt"] == 1
    assert record["error"] is None

    serialized = (settings.facts_dir / "2026-12-18.jsonl").read_text()
    assert "SUPER_SECRET_RAW_RESPONSE" not in serialized
    assert "raw_response" not in serialized
    assert "head_direction" not in serialized

    assert len(inference_calls) == 1
    request = inference_calls[0]
    assert request["model"] == "d3:4b"
    assert request["base_url"] == "http://127.0.0.1:11434"
    assert request["images"] and isinstance(request["images"][0], str)
    assert set(request["state"]) == {"captured_at", "camera_note"}
    assert str(tmp_path) not in json.dumps(request["state"])


@pytest.mark.parametrize(
    "inference",
    [
        {
            "enabled": False,
            "provider": "ollama",
            "model": "d3:4b",
            "base_url": "http://127.0.0.1:11434",
        },
        {
            "enabled": True,
            "provider": "none",
            "model": "",
        },
    ],
)
def test_inference_disabled_still_saves_image_but_no_facts(tmp_path, inference):
    settings = make_settings(tmp_path, inference=inference)
    _calls, list_cameras, select_camera, capture = fake_camera_fns()

    def forbidden_caller(**kwargs):
        raise AssertionError("inference must not run when skipped")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        ollama_caller=forbidden_caller,
        opencode_caller=forbidden_caller,
    )
    assert record["status"] == "inference_skipped"
    assert record["facts"] is None
    assert record["image_path"] is not None
    saved = tmp_path / "vault" / record["image_path"]
    assert saved.exists()


def test_opencode_requires_explicit_allow_external(tmp_path, monkeypatch):
    settings = make_settings(
        tmp_path,
        inference={
            "enabled": True,
            "provider": "opencode_go",
            "model": "jev-1.14",
            "allow_external": False,
        },
    )
    _calls, list_cameras, select_camera, capture = fake_camera_fns()

    def forbidden_caller(**kwargs):
        raise AssertionError("external provider must not be called")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        opencode_caller=forbidden_caller,
    )
    assert record["status"] == "inference_skipped"
    assert "allow_external" in record["error"]
    assert record["facts"] is None
    assert record["image_path"] is not None


def test_opencode_allowed_sends_only_prepared_image_and_minimal_state(tmp_path):
    settings = make_settings(
        tmp_path,
        inference={
            "enabled": True,
            "provider": "opencode_go",
            "model": "jev-1.14",
            "allow_external": True,
        },
    )
    _calls, list_cameras, select_camera, capture = fake_camera_fns()
    inference_calls = []

    def fake_opencode(**kwargs):
        inference_calls.append(kwargs)
        return {
            "answers": valid_answers(),
            "usage": {"opencode": {"list_cost": 0.002}},
        }

    def forbidden_ollama(**kwargs):
        raise AssertionError("ollama must not be called")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        ollama_caller=forbidden_ollama,
        opencode_caller=fake_opencode,
    )
    assert record["status"] == "done"
    assert record["provenance"]["provider"] == "opencode_go"
    assert record["provenance"]["model"] == "jev-1.14"
    assert record["provenance"]["list_cost_usd"] == 0.002
    assert len(inference_calls) == 1
    request = inference_calls[0]
    assert request["model"] == "jev-1.14"
    assert isinstance(request["state"], list) and len(request["state"]) == 2
    text_context, reference = request["state"]
    assert set(text_context) == {"captured_at", "camera_note"}
    assert str(tmp_path) not in json.dumps(request["state"])
    assert len(request["assets"]) == 1
    assert reference in request["assets"]
    asset = request["assets"][reference]
    assert asset["type"] == "image"
    assert asset["format"] == "jpg"
    assert asset["data_base64"]


def test_opencode_blocked_by_runtime_external_guard_does_not_send(tmp_path, monkeypatch):
    settings = make_settings(
        tmp_path,
        inference={
            "enabled": True,
            "provider": "opencode_go",
            "model": "jev-1.14",
            "allow_external": True,
        },
    )
    _calls, list_cameras, select_camera, capture = fake_camera_fns()

    def blocked(context=""):
        raise RuntimeError("External access blocked in test mode")

    monkeypatch.setattr(app_config, "ensure_external_allowed", blocked)

    def forbidden_caller(**kwargs):
        raise AssertionError("external provider must not be called")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        opencode_caller=forbidden_caller,
    )
    assert record["status"] == "inference_skipped"
    assert "External access blocked" in record["error"]
    assert record["facts"] is None


def test_inference_retries_once_then_succeeds(tmp_path):
    settings = make_settings(tmp_path)
    _calls, list_cameras, select_camera, capture = fake_camera_fns()
    attempts = []

    def flaky_ollama(**kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            return {"answers": {"person_present": {"type": "choice"}}}
        return {"answers": valid_answers()}

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        ollama_caller=flaky_ollama,
    )
    assert record["status"] == "done"
    assert record["provenance"]["attempt"] == 2
    assert len(attempts) == 2


def test_inference_failure_stops_after_two_attempts_without_raw_response(tmp_path):
    settings = make_settings(tmp_path)
    _calls, list_cameras, select_camera, capture = fake_camera_fns()
    attempts = []

    def failing_ollama(**kwargs):
        attempts.append(1)
        raise RuntimeError("temporary network error")

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        ollama_caller=failing_ollama,
    )
    assert record["status"] == "failed"
    assert record["facts"] is None
    assert record["provenance"]["attempt"] == 2
    assert record["error"] == "model_request_failed:RuntimeError"
    assert len(attempts) == 2
    assert "raw_response" not in record
    # The image remains locally available even when inference failed.
    assert (tmp_path / "vault" / record["image_path"]).exists()


def test_inference_failure_does_not_persist_model_proposed_values(tmp_path):
    settings = make_settings(tmp_path)
    _calls, list_cameras, select_camera, capture = fake_camera_fns()

    def bad_ollama(**kwargs):
        answers = valid_answers()
        answers["person_present"]["choice"] = "SUPER_SECRET_MODEL_VALUE"
        return {"answers": answers, "raw_response": "RAW_SECRET_BODY"}

    record = run_capture_cycle(
        settings,
        now=NOW,
        is_locked_fn=lambda: False,
        list_cameras_fn=list_cameras,
        select_camera_fn=select_camera,
        capture_frame_fn=capture,
        ollama_caller=bad_ollama,
    )
    assert record["status"] == "failed"
    assert record["error"] == "invalid_model_response:ValueError"
    serialized = json.dumps(record, ensure_ascii=False)
    assert "SUPER_SECRET_MODEL_VALUE" not in serialized
    assert "RAW_SECRET_BODY" not in serialized


def test_daily_fact_store_skips_malformed_lines_and_date_filters(tmp_path):
    facts_dir = tmp_path / "facts"
    append_camera_fact_record(
        facts_dir,
        "2026-12-18",
        {"frame_id": "a", "status": "done", "facts": {"person_present": "present"}},
    )
    path = facts_dir / "2026-12-18.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
        handle.write(json.dumps({"frame_id": "b", "status": "failed"}) + "\n")
    append_camera_fact_record(
        facts_dir,
        "2026-12-17",
        {"frame_id": "old", "status": "done"},
    )
    all_rows = load_camera_fact_records(facts_dir)
    assert [row["frame_id"] for row in all_rows if row.get("frame_id")] == [
        "old",
        "a",
        "b",
    ]
    filtered = load_camera_fact_records(
        facts_dir,
        start_date=NOW.date(),
        end_date=NOW.date(),
    )
    assert [row["frame_id"] for row in filtered] == ["a", "b"]


def test_observations_read_daily_camera_facts_with_allowlist(tmp_path):
    facts_dir = tmp_path / "camera_facts"
    rows = [
        {
            "frame_id": "2026-12-18T14:00:00+09:00",
            "captured_at": "2026-12-18T14:00:00+09:00",
            "image_path": "screenshots/2026/12/18/camera_2026-12-18_14-00-00.jpg",
            "status": "done",
            "facts": {
                "person_present": "present",
                "object_use": {
                    "smartphone": "placed_only",
                    "tablet": "in_use",
                    "tableware": "not_visible",
                    "book_paper": "not_visible",
                    "unexpected_object": "in_use",
                },
                "head_direction": "hand",
                "category": "開発",
            },
            "provenance": {
                "provider": "ollama",
                "model": "d3:4b",
                "prompt_version": "facts-v2",
                "attempt": 1,
                "latency_seconds": 12.3,
                "usage": {},
                "list_cost_usd": None,
            },
            "error": None,
        },
        {
            "frame_id": "2026-12-18T14:05:00+09:00",
            "captured_at": "2026-12-18T14:05:00+09:00",
            "image_path": "screenshots/2026/12/18/camera_2026-12-18_14-05-00.jpg",
            "status": "failed",
            "facts": None,
            "provenance": {"provider": "ollama", "model": "d3:4b", "prompt_version": "facts-v2"},
            "error": "timeout",
        },
        {
            "frame_id": "2026-12-18T14:10:00+09:00",
            "captured_at": "2026-12-18T14:10:00+09:00",
            "image_path": None,
            "status": "capture_skipped",
            "facts": None,
            "provenance": {"provider": "ollama", "model": "d3:4b", "prompt_version": "facts-v2"},
            "error": "screen_locked",
        },
    ]
    for row in rows:
        append_camera_fact_record(facts_dir, "2026-12-18", row)
    (facts_dir / "2026-12-18.jsonl").write_text(
        (facts_dir / "2026-12-18.jsonl").read_text() + "{bad json\n"
    )

    observations = load_camera_observations(facts_dir)
    assert len(observations) == 1
    obs = observations[0]
    assert obs.source == "camera_facts"
    assert obs.scope == "single_frame"
    assert obs.source_id == "2026-12-18T14:00:00+09:00"
    assert obs.observed_at == NOW
    assert set(obs.facts) == {"person_present", "object_use"}
    assert "head_direction" not in obs.facts
    assert "unexpected_object" not in obs.facts["object_use"]
    assert obs.facts["object_use"]["tablet"] == "in_use"
    assert obs.provenance["model"] == "ollama:d3:4b"
    assert obs.provenance["provider"] == "ollama"
    assert obs.provenance["prompt_version"] == "facts-v2"

    person_only = load_camera_observations(
        facts_dir, allowed_attributes=("person_present",)
    )
    assert set(person_only[0].facts) == {"person_present"}
    assert load_camera_observations(facts_dir, allowed_attributes=()) == []
    assert (
        load_camera_observations(
            facts_dir,
            start_date=datetime(2026, 12, 19, tzinfo=JST).date(),
        )
        == []
    )
    with pytest.raises(ValueError):
        load_camera_observations(facts_dir, allowed_attributes=("head_direction",))


def test_run_camera_sampler_interleaves_presence_and_facts(tmp_path):
    settings = make_settings(tmp_path)
    clock = {"now": NOW}

    def now_provider():
        return clock["now"]

    def sleep_fn(seconds: float) -> None:
        clock["now"] = clock["now"] + timedelta(seconds=seconds)

    def presence_cycle(settings, *, now):
        return {
            "sampled_at": now.isoformat(timespec="seconds"),
            "status": "done",
            "presence": "present",
            "detected": True,
            "confidence": 0.9,
            "source": "local_vision",
            "error": None,
        }

    def capture_cycle(settings, *, now):
        return {
            "frame_id": now.isoformat(timespec="seconds"),
            "captured_at": now.isoformat(timespec="seconds"),
            "image_path": None,
            "status": "done",
            "facts": {"person_present": "present", "object_use": {}},
            "provenance": {},
            "error": None,
        }

    emitted = run_camera_sampler(
        settings,
        duration_seconds=65,
        capture_cycle_fn=capture_cycle,
        presence_cycle_fn=presence_cycle,
        presence_interval_seconds=30,
        now_provider=now_provider,
        sleep=sleep_fn,
    )

    presence_rows = load_presence_records(settings.facts_dir)
    assert len(presence_rows) == 3
    assert all(row["presence"] == "present" for row in presence_rows)
    fact_rows = load_camera_fact_records(settings.facts_dir)
    assert len(fact_rows) == 1
    assert emitted == 4
