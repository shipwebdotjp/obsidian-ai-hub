"""User-content ingest for Notebook sources.

Pasted text is an immutable snapshot supplied by the user, not a fetchable
remote document. Its identity is the SHA-256 of the exact UTF-8 payload so the
same pasted material reuses one Source across Notebooks and repeated retries
do not create duplicate representations or rotate passage ids.

The ingest pipeline is shared contract for future user-content providers
(uploaded files, etc.): validate input, write immutable bytes to the
application-owned content store, create the Source and ready ``full_text``
representation, index passages, and only then link the Source into the
Notebook. A failure before the membership is not left as a half-added
Notebook source; a retry reuses the content-addressed file and representation.
"""

from __future__ import annotations

import hashlib
import re
import threading

from . import content_store, passages
from .providers.registry import PASTED_TEXT_PROVIDER_KIND, capabilities_for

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

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CONTEXT_POLICIES = frozenset({"manual", "retrievable"})


def _default_title(text: str) -> str:
    for line in text.splitlines():
        candidate = line.strip()
        if candidate:
            return candidate[:MAX_DEFAULT_TITLE_CHARS]
    return ""


def ingest_pasted_text(
    notebook_id: str,
    text: str,
    *,
    title: str | None = None,
    context_policy: str = "manual",
) -> dict:
    """Store pasted text as a ready full-text Source in *notebook_id*.

    Raises ``ValueError`` for malformed, empty, binary-looking, or oversized
    input before any file or database row is written. The Source and ready
    representation are idempotent on content hash; a sequential retry returns
    the existing rows without re-indexing passages.
    """
    from importlib import import_module

    if not isinstance(notebook_id, str) or not notebook_id.strip():
        raise ValueError("notebook_id must be a non-empty string")
    notebook_id = notebook_id.strip()
    capabilities = capabilities_for(PASTED_TEXT_PROVIDER_KIND)
    if capabilities is None or not capabilities.supports_ingest:
        raise RuntimeError("pasted_text ingest capability is not registered")
    if context_policy not in _CONTEXT_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(_CONTEXT_POLICIES)}"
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
    if title is not None and not isinstance(title, str):
        raise ValueError("title must be a string")
    display_title = (title or "").strip()
    if len(display_title) > MAX_TITLE_CHARS:
        raise ValueError(
            f"title is {len(display_title)} chars; limit is {MAX_TITLE_CHARS}"
        )
    if not display_title:
        display_title = _default_title(text)

    content_hash = hashlib.sha256(payload).hexdigest()
    stored = content_store.put_bytes(payload, suggest_name="pasted-text.txt")
    if stored["content_hash"] != content_hash:
        raise RuntimeError("content store returned an unexpected SHA-256 digest")

    store = import_module(".store", __package__)

    with _INGEST_LOCK:
        source = store.add_source(
            PASTED_TEXT_PROVIDER_KIND,
            content_hash,
            normalized_url=None,
            title=display_title or None,
            language=None,
            metadata={"origin": PASTED_TEXT_PROVIDER_KIND},
        )
        representation, _created = store.find_or_add_ready_representation(
            source["source_id"],
            "full_text",
            content_hash=content_hash,
            content_path=stored["content_path"],
            provider_metadata={
                "origin": PASTED_TEXT_PROVIDER_KIND,
                "content_bytes": len(payload),
            },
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
