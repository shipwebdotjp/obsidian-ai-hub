"""Shared Tavily Web Extract client/URL/tool-wrapper contracts."""

from __future__ import annotations

import json

import pytest

from obsidian_ai_hub.handler import web_extract as web_extract_handler
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web_extract import (
    WebExtractError,
    extract_web_pages,
    normalize_web_url,
)
from obsidian_ai_hub.web_extract import client as web_extract_client


def test_normalize_web_url_canonicalizes_safe_http_urls():
    assert (
        normalize_web_url("HTTPS://Example.COM:443/a/b?x=1#frag")
        == "https://example.com/a/b?x=1"
    )
    assert normalize_web_url("http://example.com") == "http://example.com/"
    assert (
        normalize_web_url("http://example.com:8080/p")
        == "http://example.com:8080/p"
    )


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "https://user:pass@example.com/",
        "http://localhost:8000/",
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://%6cocalhost/",
        "http://localhost%2e/",
        "http://example.com%00/",
        "http://localhost\\/",
        "http://127.0.0.1\\foo/",
        "http://localhost。/",
        "http://127。0。0。1/",
        "http://１２７．０．０．１/",
        "http://[::1]/",
        "http://[::1",
        "http://192.168.1.10/",
        "https://example.com/a/../b",
        "https://example.com/bad path",
        "https://example.com/\x00",
        "https://example.com/" + "a" * 3000,
    ],
)
def test_normalize_web_url_rejects_unsafe_or_invalid_urls(url):
    with pytest.raises(ValueError):
        normalize_web_url(url)


def _fake_tavily_client(calls):
    class FakeClient:
        def invoke(self, payload):
            calls.append(payload)
            return {
                "results": [
                    {
                        "url": "https://example.com/a",
                        "raw_content": "extracted page body",
                    }
                ],
                "failed_results": [
                    {"url": "https://example.com/b", "error": "blocked"}
                ],
                "response_time": 0.42,
                "usage": {"credits": 1},
            }

    return FakeClient()


def test_extract_web_pages_returns_typed_results(monkeypatch):
    monkeypatch.setattr(config, "TAVILY_API_KEY", "test-key")
    calls = []
    tool_kwargs = {}

    def fake_factory(**kwargs):
        tool_kwargs.update(kwargs)
        return _fake_tavily_client(calls)

    monkeypatch.setattr(web_extract_client, "_get_web_extract_tool", fake_factory)

    result = extract_web_pages(
        ["https://example.com/a", "https://example.com/b"],
        extract_depth="basic",
        include_images=False,
    )

    assert calls == [
        {"urls": ["https://example.com/a", "https://example.com/b"]}
    ]
    assert tool_kwargs == {
        "extract_depth": "basic",
        "include_images": False,
    }
    assert len(result.results) == 1
    assert result.results[0].url == "https://example.com/a"
    assert result.results[0].raw_content == "extracted page body"
    assert result.failed_results[0].error == "blocked"
    assert result.usage == {"credits": 1}
    assert result.response_time == 0.42


def test_extract_web_pages_reports_configuration_and_input_errors(monkeypatch):
    monkeypatch.setattr(config, "TAVILY_API_KEY", None)
    with pytest.raises(WebExtractError) as excinfo:
        extract_web_pages(["https://example.com/a"])
    assert excinfo.value.code == "provider_not_configured"

    monkeypatch.setattr(config, "TAVILY_API_KEY", "test-key")
    monkeypatch.setattr(
        config,
        "ensure_external_allowed",
        lambda _context: (_ for _ in ()).throw(RuntimeError("blocked in test")),
    )
    with pytest.raises(WebExtractError) as excinfo:
        extract_web_pages(["https://example.com/a"])
    assert excinfo.value.code == "external_access_blocked"

    monkeypatch.setattr(config, "ensure_external_allowed", lambda _context: None)
    for bad in (
        [],
        ["https://example.com/" + str(i) for i in range(21)],
        ["ftp://example.com/a"],
        ["https://user:pass@example.com/"],
    ):
        with pytest.raises(WebExtractError) as excinfo:
            extract_web_pages(bad)
        assert excinfo.value.code == "invalid_urls"


def test_agent_web_extract_tool_uses_shared_typed_function(monkeypatch):
    from obsidian_ai_hub.web_extract import WebExtractPage, WebExtractResult

    captured = {}

    def fake_extract(urls, **kwargs):
        captured["urls"] = urls
        captured["kwargs"] = kwargs
        return WebExtractResult(
            results=(
                WebExtractPage(
                    url="https://example.com/a", raw_content="page body"
                ),
            ),
            failed_results=(),
            raw_payload={
                "results": [
                    {
                        "url": "https://example.com/a",
                        "raw_content": "page body",
                    }
                ],
                "failed_results": [],
            },
        )

    monkeypatch.setattr(web_extract_handler, "extract_web_pages", fake_extract)
    payload = json.loads(
        web_extract_handler.web_extract.invoke(
            {"urls": ["https://example.com/a"]}
        )
    )
    assert captured["urls"] == ["https://example.com/a"]
    assert payload["results"][0]["raw_content"] == "page body"

    def failing_extract(urls, **kwargs):
        raise WebExtractError("web_extract_unavailable", "boom")

    monkeypatch.setattr(web_extract_handler, "extract_web_pages", failing_extract)
    error_payload = json.loads(
        web_extract_handler.web_extract.invoke(
            {"urls": ["https://example.com/a"]}
        )
    )
    assert "boom" in error_payload["error"]
