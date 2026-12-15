"""User-content ingest for Notebook sources.

Pasted text and uploaded files are immutable snapshots supplied by the user,
not fetchable remote documents. Their identity is content-addressed (SHA-256)
so the same content reuses one Source across Notebooks and repeated retries do
not duplicate representations or rotate passage ids.

The pipeline is shared across user-content providers: validate input, write
immutable bytes to the application-owned content store, create the Source and
ready ``full_text`` representation, index passages, and only then link the
Source into the Notebook. A failure before the membership is not left as a
half-added Notebook source; a retry reuses the content-addressed files and
representation.

Document text extraction for uploaded files lives outside this package in
:mod:`obsidian_ai_hub.documents.extraction`, so future Agent conversation
attachments can use the same dependency set and validation without importing
the Notebook domain.
"""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Any

from obsidian_ai_hub.documents import extract_document

from . import content_store, passages
from .providers.registry import (
    PASTED_TEXT_PROVIDER_KIND,
    UPLOADED_FILE_PROVIDER_KIND,
    capabilities_for,
)

#: Serializes identify/create/index/membership inside one process; SQLite's
#: BEGIN IMMEDIATE in ``find_or_add_ready_representation`` covers the identity
#: transaction across processes.
_INGEST_LOCK = threading.Lock()

#: Hard upper bound for one pasted text payload (1 MiB of UTF-8 bytes).
MAX_PASTED_TEXT_BYTES = 1 * 1024 * 1024
#: Display title cap derived from the first non-empty line when omitted.
MAX_DEFAULT_TITLE_CHARS = 80
#: Explicit title cap so a client cannot store an unbounded display string.
MAX_TITLE_CHARS = 500
#: Display filename cap for uploaded files (metadata only, never a path).
MAX_FILENAME_CHARS = 255

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FILENAME_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTEXT_POLICIES = frozenset({"manual", "retrievable"})


def _default_title(text: str) -> str:
    for line in text.splitlines():
        candidate = line.strip()
        if candidate:
            return candidate[:MAX_DEFAULT_TITLE_CHARS]
    return ""


def _sanitize_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("filename is required")
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base or base in (".", ".."):
        raise ValueError("filename is invalid")
    if _FILENAME_CONTROL_CHARS_RE.search(base):
        raise ValueError("filename contains control characters")
    if len(base) > MAX_FILENAME_CHARS:
        raise ValueError(
            f"filename is {len(base)} chars; limit is {MAX_FILENAME_CHARS}"
        )
    return base


def _validate_ingest_request(
    notebook_id: str,
    *,
    provider_kind: str,
    context_policy: str,
    title: str | None,
) -> tuple[str, str]:
    if not isinstance(notebook_id, str) or not notebook_id.strip():
        raise ValueError("notebook_id must be a non-empty string")
    notebook_id = notebook_id.strip()
    capabilities = capabilities_for(provider_kind)
    if capabilities is None or not capabilities.supports_ingest:
        raise RuntimeError(f"{provider_kind} ingest capability is not registered")
    if context_policy not in _CONTEXT_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(_CONTEXT_POLICIES)}"
        )
    if title is not None and not isinstance(title, str):
        raise ValueError("title must be a string")
    display_title = (title or "").strip()
    if len(display_title) > MAX_TITLE_CHARS:
        raise ValueError(
            f"title is {len(display_title)} chars; limit is {MAX_TITLE_CHARS}"
        )
    return notebook_id, display_title


def _ingest_ready_full_text(
    notebook_id: str,
    *,
    provider_kind: str,
    canonical_key: str,
    title: str | None,
    source_metadata: dict[str, Any],
    content_hash: str,
    content_path: str,
    representation_metadata: dict[str, Any],
    context_policy: str,
) -> dict:
    from importlib import import_module

    store = import_module(".store", __package__)
    with _INGEST_LOCK:
        source = store.add_source(
            provider_kind,
            canonical_key,
            normalized_url=None,
            title=title or None,
            language=None,
            metadata=source_metadata,
        )
        representation, _created = store.find_or_add_ready_representation(
            source["source_id"],
            "full_text",
            content_hash=content_hash,
            content_path=content_path,
            provider_metadata=representation_metadata,
        )
        if passages.count_passages(representation["representation_id"]) == 0:
            passages.index_representation(representation["representation_id"])
        notebook_source = store.add_notebook_source(
            notebook_id,
            source["source_id"],
            context_policy=context_policy,
        )
    return {
        "source": source,
        "representation": representation,
        "notebook_source": notebook_source,
    }


def ingest_pasted_text(
    notebook_id: str,
    text: str,
    *,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Store pasted text as a ready full-text Source in *notebook_id*.

    Raises ``ValueError`` for malformed, empty, binary-looking, or oversized
    input before any file or database row is written. The Source and ready
    representation are idempotent on content hash; a sequential retry returns
    the existing rows without re-indexing passages.
    """
    notebook_id, display_title = _validate_ingest_request(
        notebook_id,
        provider_kind=PASTED_TEXT_PROVIDER_KIND,
        context_policy=context_policy,
        title=title,
    )
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    if _CONTROL_CHARS_RE.search(text):
        raise ValueError("text contains binary control characters")

    payload = text.encode("utf-8")
    if len(payload) > MAX_PASTED_TEXT_BYTES:
        raise ValueError(
            f"text is {len(payload)} bytes; limit is {MAX_PASTED_TEXT_BYTES}"
        )
    if not display_title:
        display_title = _default_title(text)

    content_hash = hashlib.sha256(payload).hexdigest()
    stored = content_store.put_bytes(payload, suggest_name="pasted-text.txt")
    if stored["content_hash"] != content_hash:
        raise RuntimeError("content store returned an unexpected SHA-256 digest")

    return _ingest_ready_full_text(
        notebook_id,
        provider_kind=PASTED_TEXT_PROVIDER_KIND,
        canonical_key=content_hash,
        title=display_title or None,
        source_metadata={"origin": PASTED_TEXT_PROVIDER_KIND},
        content_hash=content_hash,
        content_path=stored["content_path"],
        representation_metadata={
            "origin": PASTED_TEXT_PROVIDER_KIND,
            "content_bytes": len(payload),
        },
        context_policy=context_policy,
    )


def ingest_uploaded_file(
    notebook_id: str,
    data: bytes,
    filename: str,
    *,
    media_type: str | None = None,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Extract and store a user-uploaded TXT/MD/PDF/DOCX file.

    Extraction is validated before anything is written to the content store.
    The original bytes and the extracted UTF-8 full text are both kept in the
    application-owned content store; the file's SHA-256 is the Source identity
    and the extracted text hash identifies its ready ``full_text``
    representation. Extraction errors propagate as
    :class:`obsidian_ai_hub.documents.DocumentExtractionError`.
    """
    notebook_id, clean_title = _validate_ingest_request(
        notebook_id,
        provider_kind=UPLOADED_FILE_PROVIDER_KIND,
        context_policy=context_policy,
        title=title,
    )
    base_name = _sanitize_filename(filename)
    if isinstance(data, str) or not isinstance(data, (bytes, bytearray)):
        raise ValueError("file content must be bytes")
    payload = bytes(data)

    extracted = extract_document(
        payload, filename=base_name, media_type=media_type
    )
    display_title = clean_title or base_name
    file_hash = hashlib.sha256(payload).hexdigest()
    text_payload = extracted.text.encode("utf-8")
    text_hash = hashlib.sha256(text_payload).hexdigest()

    stored_original = content_store.put_bytes(payload, suggest_name=base_name)
    if stored_original["content_hash"] != file_hash:
        raise RuntimeError("content store returned an unexpected SHA-256 digest")
    stored_text = content_store.put_bytes(
        text_payload, suggest_name=f"{file_hash}.txt"
    )
    if stored_text["content_hash"] != text_hash:
        raise RuntimeError("content store returned an unexpected SHA-256 digest")

    declared_media_type = extracted.metadata.get("declared_media_type")
    recorded_media_type = (
        declared_media_type
        if isinstance(declared_media_type, str) and declared_media_type
        else extracted.media_type
    )
    source_metadata = {
        "origin": UPLOADED_FILE_PROVIDER_KIND,
        "original_filename": base_name,
        "original_media_type": recorded_media_type,
        "normalized_media_type": extracted.media_type,
        "original_content_hash": file_hash,
        "original_content_rel_path": stored_original["content_path"],
        "original_size_bytes": len(payload),
        "extracted_format": extracted.format,
    }
    representation_metadata = {
        "origin": UPLOADED_FILE_PROVIDER_KIND,
        "content_bytes": len(text_payload),
        "original_filename": base_name,
        "original_media_type": recorded_media_type,
        "normalized_media_type": extracted.media_type,
        "original_content_hash": file_hash,
        "original_content_rel_path": stored_original["content_path"],
        "extraction": dict(extracted.metadata),
    }
    return _ingest_ready_full_text(
        notebook_id,
        provider_kind=UPLOADED_FILE_PROVIDER_KIND,
        canonical_key=file_hash,
        title=display_title,
        source_metadata=source_metadata,
        content_hash=text_hash,
        content_path=stored_text["content_path"],
        representation_metadata=representation_metadata,
        context_policy=context_policy,
    )
