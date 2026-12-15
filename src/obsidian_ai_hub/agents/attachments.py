"""Validation and normalization for AI-agent chat attachments.

Images stay inline as base64 multimodal blocks. Documents use the shared
Notebook-independent extractor in :mod:`obsidian_ai_hub.documents.extraction`
and are normalized to extracted UTF-8 text so the runtime can inject the
content into the prompt for every provider (including local text-only ones)
without storing or re-parsing the original bytes on later turns.
"""

from __future__ import annotations

import base64
from typing import Any, Mapping, Sequence

from obsidian_ai_hub.documents import DocumentExtractionError, extract_document

#: Total attachments (images + documents) allowed on one user message.
MAX_AGENT_ATTACHMENTS = 5
#: Raw bytes per image attachment (same historical limit as the Web UI).
MAX_AGENT_IMAGE_BYTES = 8 * 1024 * 1024
#: Aggregate raw bytes across all attachments on one user message.
MAX_AGENT_ATTACHMENT_TOTAL_BYTES = 40 * 1024 * 1024
#: Per-document extracted text cap injected into prompts (excess is truncated).
MAX_AGENT_DOCUMENT_TEXT_CHARS = 100_000
#: Total extracted text cap across documents on one message.
MAX_AGENT_TOTAL_DOCUMENT_TEXT_CHARS = 200_000
#: Total extracted text re-injected from prior history turns.
MAX_AGENT_HISTORY_DOCUMENT_TEXT_CHARS = 100_000
DOCUMENT_TRUNCATION_SUFFIX = "\n…（以下省略）"


def truncate_document_text(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(DOCUMENT_TRUNCATION_SUFFIX):
        return text[:max_chars]
    clipped = text[: max_chars - len(DOCUMENT_TRUNCATION_SUFFIX)].rstrip()
    return clipped + DOCUMENT_TRUNCATION_SUFFIX


def decode_attachment_base64(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("Attachment data is not valid base64.") from exc


def is_image_attachment(attachment: Mapping[str, Any]) -> bool:
    mime_type = str(attachment.get("mime_type") or "").strip().lower()
    data = attachment.get("data")
    return mime_type.startswith("image/") and isinstance(data, str) and bool(data)


def document_attachment_text(attachment: Mapping[str, Any]) -> str | None:
    text = attachment.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    name = str(attachment.get("name") or "").strip() or "添付ファイル"
    return f"[添付ファイル: {name}]\n{text.strip()}"


def normalize_attachments(
    attachments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Validate raw attachment payloads and return normalized records.

    Image records keep ``{name, mime_type, data}`` for backward compatibility
    with existing history and the multimodal runtime path. Document records
    replace the base64 payload with ``format``, ``size`` and extracted ``text``
    using the shared document extraction contract/limits.
    """
    if len(attachments) > MAX_AGENT_ATTACHMENTS:
        raise ValueError(
            f"At most {MAX_AGENT_ATTACHMENTS} files can be attached to one message."
        )

    validated: list[dict[str, Any]] = []
    total_bytes = 0
    total_document_chars = 0
    for idx, item in enumerate(attachments):
        name = str(item.get("name") or "").strip()
        mime_type = str(item.get("mime_type") or "").strip()
        data_b64 = item.get("data")
        if not name:
            raise ValueError(f"Attachment #{idx + 1} must have a name.")
        if not isinstance(data_b64, str):
            raise ValueError(
                f"Attachment #{idx + 1} ({name}) data must be a base64 string."
            )
        raw = decode_attachment_base64(data_b64)
        total_bytes += len(raw)
        if total_bytes > MAX_AGENT_ATTACHMENT_TOTAL_BYTES:
            raise ValueError(
                f"Attachments exceed the total size limit of "
                f"{MAX_AGENT_ATTACHMENT_TOTAL_BYTES // (1024 * 1024)}MB."
            )

        if mime_type.lower().startswith("image/"):
            if not raw:
                raise ValueError(f"Attachment #{idx + 1} ({name}) is empty.")
            if len(raw) > MAX_AGENT_IMAGE_BYTES:
                raise ValueError(
                    f"Attachment #{idx + 1} ({name}) exceeds the "
                    f"{MAX_AGENT_IMAGE_BYTES // (1024 * 1024)}MB limit."
                )
            validated.append(
                {
                    "name": name,
                    "mime_type": mime_type,
                    "data": data_b64,
                }
            )
            continue

        try:
            extracted = extract_document(
                raw,
                filename=name,
                media_type=mime_type or None,
            )
        except DocumentExtractionError as exc:
            raise DocumentExtractionError(
                exc.code,
                f"Attachment #{idx + 1} ({name}): {exc.message}",
            ) from exc
        text = truncate_document_text(
            extracted.text, MAX_AGENT_DOCUMENT_TEXT_CHARS
        )
        total_document_chars += len(text)
        if total_document_chars > MAX_AGENT_TOTAL_DOCUMENT_TEXT_CHARS:
            raise DocumentExtractionError(
                "text_too_large",
                "Attached documents contain too much text "
                f"(limit {MAX_AGENT_TOTAL_DOCUMENT_TEXT_CHARS} characters).",
            )
        base_name = extracted.metadata.get("original_filename") or name
        validated.append(
            {
                "kind": "document",
                "name": str(base_name),
                "mime_type": extracted.media_type,
                "format": extracted.format,
                "size": len(raw),
                "text": text,
            }
        )
    return validated
