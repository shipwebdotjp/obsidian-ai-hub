"""Application-owned content store for Source representations.

Source text (reference/excerpt/full-text caches) is application data, never a
Vault file. The store keeps immutable bytes under
:data:`obsidian_ai_hub.utils.config.CONTENT_STORE_ROOT` at content-addressed
relative paths::

    <sha256[0:2]>/<sha256[2:4]>/<sha256>

The same bytes therefore map to the same file, so repeated searches that
return the same excerpt do not duplicate content. Writes go through
:func:`obsidian_ai_hub.utils.contained_path.write_contained_bytes`, which
rejects traversal and symlink escapes and replaces the target atomically.

This module performs no database writes. The caller stores ``content_path``
and ``content_hash`` in ``source_representations``; the database row, not the
file, owns the lifecycle.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.utils.contained_path import (
    resolve_contained_path,
    write_contained_bytes,
)


def content_root() -> Path:
    """Return the configured content-store root (application-owned)."""
    return Path(app_config.CONTENT_STORE_ROOT).expanduser().resolve(strict=False)


def content_relative_path(content_hash: str) -> str:
    """Return the content-addressed path for a SHA-256 hex digest."""
    if len(content_hash) != 64 or any(
        char not in "0123456789abcdef" for char in content_hash
    ):
        raise ValueError("content_hash must be a 64-character SHA-256 hex digest")
    return f"{content_hash[0:2]}/{content_hash[2:4]}/{content_hash}"


def put_bytes(
    data: bytes,
    *,
    suggest_name: str | None = None,
) -> dict[str, str | int]:
    """Store *data* and return its content-addressed location.

    ``suggest_name`` is accepted for callers that know the provider file name,
    but it never affects the path: identical bytes always share one file and
    the stored name stays extension-free. Re-putting existing content returns
    the existing path without rewriting it.

    Returns ``{"content_path", "content_hash", "size"}`` where
    ``content_path`` is relative to :func:`content_root`.
    """
    if isinstance(data, str) or not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes")
    payload = bytes(data)
    content_hash = hashlib.sha256(payload).hexdigest()
    relative_path = content_relative_path(content_hash)
    root = content_root()

    target = resolve_contained_path(root, relative_path)
    if not target.is_file():
        write_contained_bytes(root, relative_path, payload)

    return {
        "content_path": relative_path,
        "content_hash": content_hash,
        "size": len(payload),
    }
