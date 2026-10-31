"""Containment checks shared by on-disk artifact stores.

Every store that accepts a relative path (generated media, TTS cache) resolves
it through :func:`resolve_contained_path` so the same rejection rules apply:
absolute paths, ``..`` components, NUL bytes, and any resolve result that
escapes the root (including symlink escapes).
"""

from __future__ import annotations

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
