"""Containment and atomic-write checks shared by on-disk artifact stores.

Every store that accepts a relative path (generated media, TTS cache,
application-owned content store) resolves it through
:func:`resolve_contained_path` so the same rejection rules apply: absolute
paths, ``..`` components, NUL bytes, and any resolve result that escapes the
root (including symlink escapes). :func:`write_contained_bytes` combines that
check with an atomic replace so a failed write never leaves a partial file.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def resolve_contained_path(
    root: Path,
    relative_path: str,
    *,
    outside_message: str = "Path is outside the output directory",
) -> Path:
    """Return the resolved target for *relative_path* under *root*.

    The root itself is refused (the path must point at a file). Raises
    ``ValueError``; nothing is written on failure.
    """
    if not isinstance(relative_path, str) or relative_path.strip() == "":
        raise ValueError("relative_path must be a non-empty string")
    if "\x00" in relative_path:
        raise ValueError("relative_path must not contain NUL bytes")
    p = Path(relative_path)
    if p.is_absolute():
        raise ValueError("Absolute paths are not allowed")
    if ".." in p.parts:
        raise ValueError("Path traversal components (..) are not allowed")
    try:
        resolved = (root / p).resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Unable to resolve path: {exc}") from exc
    try:
        resolved.relative_to(root)
    except ValueError:
        raise ValueError(outside_message) from None
    if resolved == root:
        raise ValueError("Path must point to a file, not the output directory root")
    return resolved


def write_contained_bytes(
    root: Path,
    relative_path: str,
    data: bytes,
    *,
    outside_message: str = "Path is outside the output directory",
) -> Path:
    """Atomically write *data* to *relative_path* under *root*.

    Containment is checked before anything is created and re-checked after the
    parent directory exists, so a swapped parent symlink cannot redirect the
    write. The bytes go to a temporary file in the target directory and are
    replaced into place; on failure the temporary file is removed and any
    existing target is left untouched. Returns the resolved target.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes")
    root = Path(root).expanduser().resolve(strict=False)
    target = resolve_contained_path(
        root, relative_path, outside_message=outside_message
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target = resolve_contained_path(
        root, relative_path, outside_message=outside_message
    )

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(target.parent),
            prefix=".oaihub-content-",
            suffix=".part",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(bytes(data))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    except OSError as exc:
        raise OSError(f"Failed to write content file: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                # Cleanup must not mask the write error that got us here.
                pass
    return target
