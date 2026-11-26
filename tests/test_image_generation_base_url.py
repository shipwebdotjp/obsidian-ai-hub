"""Tests for the configurable image-generation endpoint.

The endpoint is a credential and external-send boundary: the OpenAI key is
only used for the OpenAI default, custom endpoints use the dedicated
environment-only key, and unsafe URLs are rejected before the provider is
constructed. The OpenAI SDK is faked so the tests stay offline.
"""

import sys
import types

import pytest

from obsidian_ai_hub.media import generation
from obsidian_ai_hub.utils import config as app_config


class _FakeOpenAI:
    last_options: dict | None = None

    def __init__(self, **kwargs) -> None:
        type(self).last_options = kwargs


@pytest.fixture
def fake_openai(monkeypatch: pytest.MonkeyPatch):
    module = types.ModuleType("openai")
    module.OpenAI = _FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", module)
    _FakeOpenAI.last_options = None
    return _FakeOpenAI


def test_default_uses_openai_directly(fake_openai, monkeypatch):
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_BASE_URL", None)
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_API_KEY", "")
    monkeypatch.setattr(app_config, "OPENAI_API_KEY", "sk-openai")

    generation._default_client_factory()

    assert fake_openai.last_options is not None
    assert fake_openai.last_options["api_key"] == "sk-openai"
    assert "base_url" not in fake_openai.last_options


def test_base_url_without_path_gets_v1_and_placeholder_key(fake_openai, monkeypatch):
    monkeypatch.setattr(
        app_config, "IMAGE_GENERATION_BASE_URL", "http://127.0.0.1:57189/"
    )
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_API_KEY", "")

    generation._default_client_factory()

    assert fake_openai.last_options is not None
    assert fake_openai.last_options["base_url"] == "http://127.0.0.1:57189/v1"
    assert fake_openai.last_options["api_key"] == "not-needed"


def test_base_url_with_path_is_kept_and_uses_dedicated_key(fake_openai, monkeypatch):
    monkeypatch.setattr(
        app_config, "IMAGE_GENERATION_BASE_URL", "https://images.example.com/v1/"
    )
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_API_KEY", "sk-custom")
    monkeypatch.setattr(app_config, "OPENAI_API_KEY", "sk-openai")

    generation._default_client_factory()

    assert fake_openai.last_options is not None
    assert fake_openai.last_options["base_url"] == "https://images.example.com/v1"
    # The OpenAI key is never sent to a custom endpoint.
    assert fake_openai.last_options["api_key"] == "sk-custom"


def test_non_loopback_http_is_rejected(fake_openai, monkeypatch):
    monkeypatch.setattr(
        app_config, "IMAGE_GENERATION_BASE_URL", "http://images.example.com/v1"
    )

    with pytest.raises(RuntimeError, match="HTTPS"):
        generation._default_client_factory()

    assert fake_openai.last_options is None


def test_credentials_in_base_url_are_rejected(fake_openai, monkeypatch):
    monkeypatch.setattr(
        app_config,
        "IMAGE_GENERATION_BASE_URL",
        "http://user:secret@127.0.0.1:57189/v1",
    )

    with pytest.raises(RuntimeError, match="credentials"):
        generation._default_client_factory()


def test_query_in_base_url_is_rejected(fake_openai, monkeypatch):
    monkeypatch.setattr(
        app_config,
        "IMAGE_GENERATION_BASE_URL",
        "http://127.0.0.1:57189/v1?token=secret",
    )

    with pytest.raises(RuntimeError, match="query or fragment"):
        generation._default_client_factory()


def test_missing_openai_key_without_custom_endpoint_is_rejected(
    fake_openai, monkeypatch
):
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_BASE_URL", None)
    monkeypatch.setattr(app_config, "OPENAI_API_KEY", None)

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        generation._default_client_factory()
