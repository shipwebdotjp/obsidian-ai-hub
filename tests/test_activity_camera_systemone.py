from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from PIL import Image

from obsidian_ai_hub.activity.camera_systemone import (
    SystemOneError,
    build_image_asset,
    call_ollama_systemone,
    call_systemone,
    ollama_systemone_url,
    prepare_image_for_systemone,
    validate_answers,
)


def write_jpeg(path: Path, size: tuple[int, int] = (320, 240), color=(128, 128, 128)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG")
    return path


@pytest.mark.parametrize(
    ("source_size", "expect_min_side"),
    [((3000, 1500), 280), ((200, 150), 280)],
)
def test_prepare_image_for_systemone_resizes_and_strips_metadata(
    tmp_path, source_size, expect_min_side
):
    source = tmp_path / "source.jpg"
    Image.new("RGB", source_size, (100, 120, 140)).save(
        source, "JPEG", exif=b"Exif\x00\x00dummy"
    )
    output = tmp_path / "prepared.jpg"
    prepare_image_for_systemone(source, output)
    with Image.open(output) as image:
        width, height = image.size
        assert max(width, height) <= 1568
        assert min(width, height) >= expect_min_side
        assert width * height <= 1568 * 1568
        assert image.format == "JPEG"
        assert len(image.getexif()) == 0


class FakeResponse:
    def __init__(self, status_code: int, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def test_call_systemone_sends_image_assets_and_decision_headers(tmp_path):
    image = write_jpeg(tmp_path / "frame.jpg")
    reference, asset = build_image_asset(image)
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return FakeResponse(
            200,
            {
                "model": "jev-1.14",
                "answers": {"ok": {"type": "noul", "noul": 0.9}},
                "usage": {"input_tokens": 10},
            },
        )

    body = call_systemone(
        model="jev-1.14",
        state={"camera_image": reference},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        assets={reference: asset},
        api_key="secret-key",
        http_post=fake_post,
    )
    assert body["answers"]["ok"]["noul"] == 0.9
    url, headers, payload, timeout = calls[0]
    assert url == "https://opencode.ai/inference/go/systemone/v1/systemone"
    assert headers["Authorization"] == "Bearer secret-key"
    assert headers["User-Agent"] == "obsidian-ai-hub/1.0"
    assert headers["TypeSafe-Danger-Zone-Images"] == "true"
    assert payload["assets"][reference]["data_base64"] == base64.b64encode(
        image.read_bytes()
    ).decode("ascii")


def test_call_systemone_text_only_has_no_image_header_or_assets():
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((headers, json))
        return FakeResponse(
            200,
            {"model": "m", "answers": {"ok": {"type": "noul", "noul": 0.1}}},
        )

    call_systemone(
        model="m",
        state={"screen": {}},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        api_key="key",
        http_post=fake_post,
    )
    headers, payload = calls[0]
    assert "TypeSafe-Danger-Zone-Images" not in headers
    assert "assets" not in payload


def test_call_ollama_systemone_sends_images_to_local_endpoint():
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json))
        return FakeResponse(
            200,
            {
                "model": "d3:4b",
                "answers": {"ok": {"type": "noul", "noul": 0.8}},
                "usage": {"input_tokens": 20, "output_tokens": 0},
            },
        )

    assert (
        ollama_systemone_url("http://localhost:11434/")
        == "http://localhost:11434/v1/systemone"
    )
    assert (
        ollama_systemone_url("http://localhost:11434/v1")
        == "http://localhost:11434/v1/systemone"
    )
    with pytest.raises(SystemOneError):
        ollama_systemone_url("   ")
    with pytest.raises(SystemOneError):
        ollama_systemone_url("http://example.com:11434")

    body = call_ollama_systemone(
        model="d3:4b",
        state={"screen": {}},
        questions={"ok": {"type": "noul", "instructions": "?"}},
        images=["base64-jpeg"],
        base_url="http://localhost:11434",
        http_post=fake_post,
    )
    assert body["answers"]["ok"]["noul"] == 0.8
    url, headers, payload = calls[0]
    assert url == "http://localhost:11434/v1/systemone"
    assert "Authorization" not in headers
    assert headers["User-Agent"] == "obsidian-ai-hub/1.0"
    assert payload["images"] == ["base64-jpeg"]
    assert payload["model"] == "d3:4b"


def test_call_ollama_systemone_reports_http_error():
    def fake_post(url, headers, json, timeout):
        return FakeResponse(404, {"error": "model 'missing' not found"})

    with pytest.raises(SystemOneError) as excinfo:
        call_ollama_systemone(
            model="missing",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            http_post=fake_post,
        )
    assert "HTTP 404" in str(excinfo.value)


def test_call_ollama_systemone_disables_env_proxies_for_default_transport(monkeypatch):
    calls = []

    def fake_httpx_post(url, headers, json, timeout, trust_env):
        calls.append(trust_env)
        return FakeResponse(
            200,
            {
                "model": "d3:4b",
                "answers": {"ok": {"type": "noul", "noul": 0.5}},
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        )

    monkeypatch.setattr(
        "obsidian_ai_hub.activity.camera_systemone.httpx.post",
        fake_httpx_post,
    )
    call_ollama_systemone(
        model="d3:4b",
        state="x",
        questions={"ok": {"type": "noul", "instructions": "?"}},
        base_url="http://127.0.0.1:11434",
    )
    assert calls == [False]


def test_call_ollama_systemone_rejects_non_loopback_before_posting():
    def forbidden_post(*args, **kwargs):
        raise AssertionError("must not POST to non-loopback host")

    with pytest.raises(SystemOneError):
        call_ollama_systemone(
            model="d3:4b",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            base_url="http://192.168.1.10:11434",
            http_post=forbidden_post,
        )


def test_call_systemone_reports_http_error_without_credentials():
    def fake_post(url, headers, json, timeout):
        return FakeResponse(
            400,
            {"type": "error", "error": {"type": "BadRequest", "message": "bad state"}},
        )

    with pytest.raises(SystemOneError) as excinfo:
        call_systemone(
            model="m",
            state="x",
            questions={"ok": {"type": "noul", "instructions": "?"}},
            api_key="secret-key",
            http_post=fake_post,
        )
    assert "HTTP 400" in str(excinfo.value)
    assert "secret-key" not in str(excinfo.value)


def test_validate_answers_enforces_choice_allowlist_and_noul_range():
    questions = {
        "primary_category": {
            "type": "choice",
            "instructions": "?",
            "criteria": {"c01": "A", "unknown": "U"},
        },
        "at_desk": {"type": "noul", "instructions": "?"},
    }
    valid = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.8,
            "probabilities": {"c01": 0.8, "unknown": 0.2},
        },
        "at_desk": {"type": "noul", "noul": 0.7},
    }
    assert validate_answers(valid, questions) == []

    invalid = {
        "primary_category": {
            "type": "choice",
            "choice": "free_text",
            "confidence": 1.2,
            "probabilities": {"c01": 1.0},
        },
        "at_desk": {"type": "noul", "noul": 1.5},
    }
    errors = validate_answers(invalid, questions)
    assert any("choice" in error for error in errors)
    assert any("probability missing" in error for error in errors)
    assert any("confidence" in error for error in errors)
    assert any("noul" in error for error in errors)


def test_validate_answers_rejects_bad_probability_values_and_sums():
    questions = {
        "primary_category": {
            "type": "choice",
            "instructions": "?",
            "criteria": {"c01": "A", "unknown": "U"},
        },
        "at_desk": {"type": "noul", "instructions": "?"},
    }
    bad_values = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.9,
            "probabilities": {"c01": "oops", "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": 0.5},
    }
    errors = validate_answers(bad_values, questions)
    assert any("invalid probability" in error for error in errors)

    bad_sum = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": 0.9,
            "probabilities": {"c01": 0.2, "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": 0.5},
    }
    errors = validate_answers(bad_sum, questions)
    assert any("do not sum to 1" in error for error in errors)

    bad_bool = {
        "primary_category": {
            "type": "choice",
            "choice": "c01",
            "confidence": True,
            "probabilities": {"c01": 0.9, "unknown": 0.1},
        },
        "at_desk": {"type": "noul", "noul": True},
    }
    errors = validate_answers(bad_bool, questions)
    assert any("invalid confidence" in error for error in errors)
    assert any("invalid noul" in error for error in errors)
