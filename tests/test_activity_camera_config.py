from __future__ import annotations

from pathlib import Path

import pytest

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.utils.config import (
    _load_activity_camera_settings,
    parse_activity_camera_config,
)


def test_activity_camera_config_defaults_are_disabled_and_local(tmp_path):
    settings = parse_activity_camera_config(
        None, default_facts_dir=tmp_path / "facts", base_dir=tmp_path
    )
    assert settings.enabled is False
    assert settings.interval_seconds == 300.0
    assert settings.warmup_frames == 2
    assert settings.device.name == "HD Pro Webcam C920"
    assert settings.device.index is None
    assert settings.inference.enabled is True
    assert settings.inference.provider == "ollama"
    assert settings.inference.model == "d3:4b"
    assert settings.inference.allow_external is False
    assert settings.inference.prompt_version == "facts-v2"
    assert settings.inference.timeout_seconds == 180.0
    assert settings.inference.max_attempts == 2
    assert settings.facts_dir == tmp_path / "facts"


def test_activity_camera_config_selects_device_and_provider(tmp_path):
    settings = parse_activity_camera_config(
        {
            "enabled": True,
            "interval_seconds": 600,
            "warmup_frames": 1,
            "device": {"name": "ignored when index set", "index": 2},
            "inference": {
                "enabled": True,
                "provider": "opencode_go",
                "model": "jev-1.14",
                "allow_external": True,
                "timeout_seconds": 30,
                "max_attempts": 1,
            },
            "storage": {"facts_dir": "logs/camera"},
        },
        default_facts_dir=tmp_path / "default",
        base_dir=tmp_path,
    )
    assert settings.enabled is True
    assert settings.interval_seconds == 600.0
    assert settings.warmup_frames == 1
    assert settings.device.index == 2
    assert settings.inference.provider == "opencode_go"
    assert settings.inference.model == "jev-1.14"
    assert settings.inference.allow_external is True
    assert settings.inference.max_attempts == 1
    assert settings.facts_dir == tmp_path / "logs" / "camera"


def test_activity_camera_config_allows_null_name_with_index_and_disabled_inference(tmp_path):
    by_index = parse_activity_camera_config(
        {"device": {"name": None, "index": 1}},
        default_facts_dir=tmp_path / "facts",
        base_dir=tmp_path,
    )
    assert by_index.device.name == "HD Pro Webcam C920"
    assert by_index.device.index == 1

    disabled_inference = parse_activity_camera_config(
        {
            "enabled": True,
            "inference": {
                "enabled": False,
                "provider": "opencode_go",
                "model": None,
                "prompt_version": None,
                "max_attempts": None,
            },
        },
        default_facts_dir=tmp_path / "facts",
        base_dir=tmp_path,
    )
    assert disabled_inference.enabled is True
    assert disabled_inference.inference.enabled is False
    assert disabled_inference.inference.model == ""
    assert disabled_inference.inference.provider == "opencode_go"
    assert disabled_inference.inference.prompt_version == "facts-v2"
    assert disabled_inference.inference.max_attempts == 2

    null_provider = parse_activity_camera_config(
        {"inference": {"provider": None, "model": None}},
        default_facts_dir=tmp_path / "facts",
        base_dir=tmp_path,
    )
    assert null_provider.inference.provider == "ollama"
    assert null_provider.inference.model == "d3:4b"

    blank_facts_dir = parse_activity_camera_config(
        {"storage": {"facts_dir": "   "}},
        default_facts_dir=tmp_path / "facts",
        base_dir=tmp_path,
    )
    assert blank_facts_dir.facts_dir == tmp_path / "facts"


@pytest.mark.parametrize(
    "raw",
    [
        {"enabled": "true"},
        {"interval_seconds": 0},
        {"interval_seconds": float("nan")},
        {"interval_seconds": float("inf")},
        {"warmup_frames": -1},
        {"device": {"name": "", "index": None}},
        {"device": {"index": -1}},
        {"inference": {"provider": "unknown"}},
        {"inference": {"allow_external": "true"}},
        {"inference": {"prompt_version": ""}},
        {"inference": {"timeout_seconds": 0}},
        {"inference": {"max_attempts": 3}},
        {"inference": {"provider": "opencode_go"}},
        {"storage": {"facts_dir": 123}},
    ],
)
def test_activity_camera_config_rejects_invalid_values(tmp_path, raw):
    with pytest.raises(ValueError):
        parse_activity_camera_config(
            raw, default_facts_dir=tmp_path / "facts", base_dir=tmp_path
        )


def test_invalid_activity_camera_section_fails_closed(tmp_path):
    settings, error = _load_activity_camera_settings(
        {"activity_camera": {"enabled": True, "inference": {"provider": "bad"}}}
    )
    assert error is not None and "provider" in error
    assert settings.enabled is False


def test_default_exported_config_is_disabled_in_test_env():
    assert app_config.ACTIVITY_CAMERA_CONFIG.enabled is False
    assert app_config.ACTIVITY_CAMERA_CONFIG_ERROR is None
    assert app_config.ACTIVITY_CAMERA_FACTS_DIR.name == "activity_camera"
