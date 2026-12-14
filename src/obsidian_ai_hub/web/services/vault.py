import json
import logging
from pathlib import Path

from obsidian_ai_hub.handler import obsidian_vault_retriever
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.vault_files import (
    TODO_OPERATION_ADD,
    TODO_OPERATION_TOGGLE,
    ActorKind,
    VaultRevisionMismatch,
    _BOUNDED_TODO_OPERATIONS,
    check_ai_read_access,
    check_ai_write_access,
    read_vault_file,
    resolve_vault_dir as _resolve_vault_dir,
    resolve_vault_file_path as _resolve_vault_file_path,
    save_vault_file,
)

__all__ = [
    "TODO_OPERATION_ADD",
    "TODO_OPERATION_TOGGLE",
    "ActorKind",
    "VaultRevisionMismatch",
    "check_ai_read_access",
    "check_ai_write_access",
    "list_vaults",
    "search_vault",
    "get_vault_file",
    "validate_vault_file_ref",
    "list_vault_files",
    "write_vault_file",
    "write_todo_note",
    "save_vault_file_content",
    "current_vault_file_revision",
]

logger = logging.getLogger(__name__)


# --- Vault Search services ---

# NOTE: serialization is provided by the dedicated single-worker executor in
# obsidian_vault_retriever (required by md-hybrid-search's single-thread
# SQLite connection), so no lock is needed here.


def list_vaults() -> dict:
    """List registered Vaults (id, display name, primary flag)."""
    if config.VAULT_REGISTRY is None:
        raise ValueError(
            f"Vault Registry is unavailable: {config.REGISTRY_ERROR or 'unknown error'}"
        )
    primary_id = config.VAULT_REGISTRY.get_primary().vault_id
    items = [
        {
            "vault_id": v.vault_id,
            "display_name": v.display_name,
            "is_primary": v.vault_id == primary_id,
        }
        for v in sorted(
            config.VAULT_REGISTRY.list_vaults(), key=lambda v: v.vault_id
        )
    ]
    return {"items": items, "total": len(items)}


def _resolve_vault_descriptor(vault_id: str | None = None):
    return config.resolve_vault_descriptor(vault_id)


def search_vault(
    q: str,
    k: int = 10,
    mode: str = "hybrid",
    vault_ids: list[str] | tuple[str, ...] | None = None,
    actor: ActorKind = "human",
) -> dict:
    """Search Vault indexes, defaulting to all registered Vaults.

    Results carry ``metadata.vault_id`` / ``vault_name`` so callers never mix
    Vaults ambiguously. Per-Vault failures degrade to empty results for that
    Vault unless every Vault fails, in which case the first error is raised.
    AI actors skip Vaults whose ``ai_access`` is ``none``.
    """
    if config.VAULT_REGISTRY is None:
        raise ValueError(
            f"Vault Registry is unavailable: {config.REGISTRY_ERROR or 'unknown error'}"
        )
    targets = (
        config.resolve_vault_ids(list(vault_ids) if vault_ids is not None else None)
        if vault_ids is not None
        else config.resolve_vault_ids(None)
    )
    merged: list[dict] = []
    errors: list[str] = []
    searched = 0
    failed = 0
    for vid in targets:
        try:
            check_ai_read_access(vid, actor)
        except PermissionError as exc:
            errors.append(f"{vid}: {exc}")
            continue
        searched += 1
        try:
            result_json = obsidian_vault_retriever.search_single_vault(
                query=q, k=k, search_mode=mode, vault_id=vid
            )
        except Exception as exc:  # noqa: BLE001 - degrade per-vault
            logger.warning("vault search failed for vault '%s': %s", vid, exc)
            errors.append(f"{vid}: {exc}")
            failed += 1
            continue
        try:
            results = json.loads(result_json)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse vault search JSON output: %s", e)
            errors.append(f"{vid}: invalid JSON")
            failed += 1
            continue
        if isinstance(results, dict) and "error" in results:
            errors.append(f"{vid}: {results['error']}")
            failed += 1
            continue
        try:
            descriptor = config.VAULT_REGISTRY.get(vid)
            vault_name = descriptor.display_name
        except KeyError:
            vault_name = vid
        for hit in results:
            if not isinstance(hit, dict):
                continue
            if not isinstance(hit.get("metadata"), dict):
                hit["metadata"] = {}
            hit["metadata"].setdefault("vault_id", vid)
            hit["metadata"].setdefault("vault_name", vault_name)
            merged.append(hit)
    if not merged and errors and (failed > 0 or searched == 0):
        # Surface why when nothing usable came back: every searchable Vault
        # failed, or every Vault was denied. Mere denials alongside
        # successful (empty) searches degrade to an empty result.
        raise ValueError("; ".join(errors))
    merged.sort(key=lambda h: h.get("score", 0), reverse=True)
    return {"items": merged[:k], "total": len(merged[:k])}


def get_vault_file(
    relative_path: str,
    vault_id: str | None = None,
    actor: ActorKind = "human",
) -> dict:
    file = read_vault_file(relative_path, vault_id=vault_id, actor=actor)
    return {
        "content": file.raw.decode("utf-8"),
        "relative_path": file.relative_path,
        "vault_id": file.vault_id,
        "vault_name": file.vault_name,
        # Raw-byte revision. This dict is returned by the agent/CLI read
        # paths; the HTTP response schema and the human save endpoint (which
        # sends it back as expected_revision) are wired in Phase 3.
        "revision": file.revision,
    }


def validate_vault_file_ref(
    relative_path: str, vault_id: str | None = None
) -> str:
    """Validate an agent context-reference path without reading its body.

    Returns the normalized vault-relative POSIX path. Raises ``ValueError``
    for unsafe/non-Markdown paths and ``FileNotFoundError`` for missing
    targets, mirroring :func:`get_vault_file` semantics.
    """
    descriptor = _resolve_vault_descriptor(vault_id)
    vault_dir = _resolve_vault_dir(descriptor.vault_id)
    resolved = _resolve_vault_file_path(relative_path, descriptor.vault_id)
    return resolved.relative_to(vault_dir).as_posix()


# --- Vault file listing service (agent @-reference picker) ---
# Hidden/system directories never shown in the Vault file picker.
_HIDDEN_DIR_PREFIXES = (".",)


def _is_listable_markdown(candidate: Path, vault_dir: Path) -> bool:
    """Return True when *candidate* is a listable ``.md`` file in the Vault."""
    try:
        rel = candidate.relative_to(vault_dir)
    except ValueError:
        return False
    # ``rglob`` follows symlinked directories on Python < 3.13, so the
    # resolved parent (not just the leaf) must stay inside the Vault.
    try:
        if not candidate.parent.resolve().is_relative_to(vault_dir):
            return False
    except (OSError, RuntimeError):
        return False
    if any(part.startswith(_HIDDEN_DIR_PREFIXES) for part in rel.parts[:-1]):
        return False
    if candidate.name.startswith("."):
        return False
    if candidate.suffix.lower() != ".md":
        return False
    if candidate.is_symlink():
        # Resolve the link and require the real target to stay in the Vault.
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        try:
            resolved.relative_to(vault_dir)
        except ValueError:
            return False
        return resolved.is_file()
    return candidate.is_file()


def list_vault_files(
    vault_id: str | None = None, actor: ActorKind = "human"
) -> dict:
    """List all ``.md`` files in the Vault for the agent context picker.

    Returns ``{"items": [{"relative_path", "size", "mtime"}], "total"}``
    with vault-relative POSIX paths sorted ascending. Hidden directories
    (``.obsidian``, ``.trash``, ``.git``, …) and symlink escapes are
    excluded. Only paths are returned; note bodies are read on demand.
    """
    descriptor = _resolve_vault_descriptor(vault_id)
    check_ai_read_access(descriptor.vault_id, actor)
    vault_dir = _resolve_vault_dir(descriptor.vault_id)
    if not vault_dir.is_dir():
        raise FileNotFoundError("Vault directory not found")
    items: list[dict] = []
    for candidate in sorted(vault_dir.rglob("*.md")):
        if not _is_listable_markdown(candidate, vault_dir):
            continue
        try:
            stat = candidate.stat()
        except OSError:
            continue
        items.append(
            {
                "vault_id": descriptor.vault_id,
                "relative_path": candidate.relative_to(vault_dir).as_posix(),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            }
        )
    return {"items": items, "total": len(items)}


# --- Vault file write service (thin wrapper) ---
# The write contract, its operation-scenario table, and the atomic replace live
# in obsidian_ai_hub.utils.vault_files so Web, Agent, and Notebook callers share
# one implementation.


def write_vault_file(
    relative_path: str,
    content: str,
    overwrite: bool = False,
    vault_id: str | None = None,
    actor: ActorKind = "human",
) -> dict:
    """Write UTF-8 text to a Vault-relative file atomically.

    Delegates to :func:`obsidian_ai_hub.utils.vault_files.save_vault_file`;
    Web callers keep the text-only signature and ``overwrite`` semantics.
    """
    return _write_vault_file(
        relative_path,
        content,
        overwrite=overwrite,
        vault_id=vault_id,
        actor=actor,
    )


def write_todo_note(
    content: str, operation: str, actor: ActorKind = "human"
) -> dict:
    """Write the configured ToDo note through the bounded AI path.

    The target comes from config, not from the caller, and ``operation`` must
    be one of the ToDo service's bounded operations (add/toggle). This is the
    only route to the ``main`` exemption; the generic ``write_vault_file``
    cannot grant it, so whole-file replacement stays refused.
    """
    if operation not in _BOUNDED_TODO_OPERATIONS:
        raise ValueError(f"Unsupported bounded ToDo operation: {operation}")
    vault_id = str(getattr(config, "TODO_VAULT_ID", "main") or "main")
    relative_path = str(getattr(config, "TODO_NOTE_PATH", "moc/ToDo.md"))
    return _write_vault_file(
        relative_path,
        content,
        overwrite=True,
        vault_id=vault_id,
        actor=actor,
        bounded_operation=operation,
    )


def _write_vault_file(
    relative_path: str,
    content: str,
    overwrite: bool = False,
    vault_id: str | None = None,
    actor: ActorKind = "human",
    bounded_operation: str | None = None,
) -> dict:
    """Write UTF-8 text to a Vault-relative file atomically.

    Creates missing parent directories inside the Vault. Existing files are
    only replaced when ``overwrite`` is explicitly ``True``; otherwise a
    ``FileExistsError`` is raised and the existing file is left untouched.
    ``vault_id`` defaults to the primary Vault. AI actors are gated by
    ``ai_access`` immediately before the side effect; ``main`` is refused
    for generic AI writes.
    """
    if not isinstance(content, str):
        raise TypeError("content must be a string")
    return save_vault_file(
        relative_path=relative_path,
        content=content,
        overwrite=overwrite,
        vault_id=vault_id,
        actor=actor,
        bounded_operation=bounded_operation,
    )


# --- Human editor revision save (Phase 3) ---
# The compare-and-swap itself lives in utils.vault_files; these wrappers only
# fix the human path (actor='human', overwrite=True) and read the current
# revision for the conflict response.


def save_vault_file_content(
    path: str,
    content: str,
    expected_revision: str,
    vault_id: str | None = None,
) -> dict:
    """Save a human edit when the stored bytes still match *expected_revision*.

    Raises :class:`VaultRevisionMismatch` without writing when the file is
    missing or was changed after the client read it.
    """
    return save_vault_file(
        relative_path=path,
        content=content,
        vault_id=vault_id,
        expected_revision=expected_revision,
        overwrite=True,
        actor="human",
    )


def current_vault_file_revision(
    path: str, vault_id: str | None = None
) -> str | None:
    """Return the stored raw-byte revision, or ``None`` when the file is gone.

    Read-only lookup used only to fill the conflict response (client reload
    hint); it never writes.
    """
    try:
        return read_vault_file(path, vault_id=vault_id).revision
    except FileNotFoundError:
        return None
