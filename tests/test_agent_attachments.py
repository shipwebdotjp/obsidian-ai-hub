"""Agent attachment normalization limits (shared with documents extraction)."""

from __future__ import annotations

import base64

import pytest

from obsidian_ai_hub.agents import attachments as attachment_mod
from obsidian_ai_hub.documents import DocumentExtractionError


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def test_normalize_rejects_empty_image_and_total_payload(monkeypatch):
    with pytest.raises(ValueError, match="empty"):
        attachment_mod.normalize_attachments(
            [{"name": "empty.png", "mime_type": "image/png", "data": ""}]
        )

    monkeypatch.setattr(attachment_mod, "MAX_AGENT_ATTACHMENT_TOTAL_BYTES", 3)
    with pytest.raises(ValueError, match="total size"):
        attachment_mod.normalize_attachments(
            [{"name": "a.txt", "mime_type": "text/plain", "data": _b64(b"abcd")}]
        )


def test_normalize_truncates_document_text_with_marker(monkeypatch):
    monkeypatch.setattr(attachment_mod, "MAX_AGENT_DOCUMENT_TEXT_CHARS", 20)
    normalized = attachment_mod.normalize_attachments(
        [
            {
                "name": "long.txt",
                "mime_type": "text/plain",
                "data": _b64(b"0123456789abcdefghijklmnopqrstuvwxyz"),
            }
        ]
    )
    text = normalized[0]["text"]
    assert len(text) <= 20
    assert text.endswith(attachment_mod.DOCUMENT_TRUNCATION_SUFFIX)


def test_agent_run_request_body_limit_covers_base64_payload():
    from obsidian_ai_hub.web.app import _request_body_limit

    info = _request_body_limit(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/agent-sessions/asess_1/runs",
        }
    )
    assert info is not None
    limit, detail = info
    assert limit >= ((attachment_mod.MAX_AGENT_ATTACHMENT_TOTAL_BYTES + 2) // 3) * 4
    assert "attachment" in detail
    assert (
        _request_body_limit(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/agent-sessions/asess_1/runs",
            }
        )
        is None
    )


def test_normalize_rejects_combined_document_text_over_cap(monkeypatch):
    monkeypatch.setattr(attachment_mod, "MAX_AGENT_TOTAL_DOCUMENT_TEXT_CHARS", 5)
    with pytest.raises(DocumentExtractionError) as exc_info:
        attachment_mod.normalize_attachments(
            [
                {
                    "name": "a.txt",
                    "mime_type": "text/plain",
                    "data": _b64(b"123456"),
                }
            ]
        )
    assert exc_info.value.code == "text_too_large"
