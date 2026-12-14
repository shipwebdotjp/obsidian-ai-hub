"""Vault Markdown file access shared by the Web, Agent, and Notebook layers.

Contract (docs/notebook/plan.md Phase 0 item 2):

- :func:`read_vault_file` returns the file's raw bytes exactly as stored plus
  a ``revision`` (SHA-256 hex digest of those bytes). Newlines and a UTF-8 BOM
  are never normalized; callers decode or re-encode as needed.
- :func:`save_vault_file` accepts ``{vault_id, relative_path, content,
  expected_revision}`` and replaces the file atomically (temporary file +
  ``os.replace``). With ``expected_revision`` the save is a compare-and-swap:
  the stored raw bytes must hash to that revision or nothing is written.
- Path containment, symlink rejection, the Markdown-only read rule, the
  ``overwrite=false`` create claim, and the human/AI actor gates keep the
  behavior that previously lived in the Web service.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from obsidian_ai_hub.utils import config

# Trusted execution actors. Human-operated paths (Web UI, CLI, Obsidian,
# Finder) and fixed-target internal flows are never restricted by AI access.
# LLM-driven paths (normal Agent, Task Agent, Workflow) are gated immediately
# before the side effect; the LLM's free text or client-supplied labels never
# decide the actor.
ActorKind = str

_HUMAN_ACTORS = frozenset({"human", "internal"})
_AI_ACTORS = frozenset({"agent", "task", "workflow"})


TODO_OPERATION_ADD = "todo_add"
TODO_OPERATION_TOGGLE = "todo_toggle"
_BOUNDED_TODO_OPERATIONS = frozenset({TODO_OPERATION_ADD, TODO_OPERATION_TOGGLE})


def _bounded_todo_target(
    vault_id: str, relative_path: str | None, operation: str | None
) -> bool:
    """True for a bounded ToDo write (the only AI write path inside ``main``).

    The exemption requires all three: an operation only the ToDo service
    emits (add/toggle), the resolved config target, and the matching Vault.
    The generic ``vault_write_file`` tool cannot opt in, so whole-file
    replacement of the note stays refused and deletion/move remain unexposed.
    """
    if operation not in _BOUNDED_TODO_OPERATIONS or not relative_path:
        return False
    todo_vault_id = getattr(config, "TODO_VAULT_ID", None)
    todo_path = getattr(config, "TODO_NOTE_PATH", None)
    if not todo_vault_id or not todo_path:
        return False
    if vault_id != str(todo_vault_id):
        return False
    return Path(relative_path).as_posix() == Path(str(todo_path)).as_posix()


class VaultRevisionMismatch(ValueError):
    """Raised when ``expected_revision`` does not match the stored bytes.

    A ``ValueError`` subclass so existing callers that already treat invalid
    Vault input as ``ValueError`` keep working while a dedicated type lets the
    human save endpoint (Phase 3) map it to a conflict response.
    """


def sha256_revision(data: bytes) -> str:
    """Return the revision label for *data* (SHA-256 hex digest)."""
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class VaultFileContent:
    """A Vault file read as raw bytes with its revision."""

    vault_id: str
    vault_name: str
    relative_path: str
    raw: bytes
    revision: str


def check_ai_read_access(vault_id: str, actor: ActorKind = "human") -> None:
    """Raise PermissionError when an AI actor may not search/read *vault_id*."""
    if actor in _HUMAN_ACTORS:
        return
    if actor not in _AI_ACTORS:
        raise ValueError(f"Unknown actor: {actor}")
    descriptor = config.resolve_vault_descriptor(vault_id)
    if descriptor.ai_access == "none":
        raise PermissionError(
            f"AI access to vault '{descriptor.vault_id}' is not allowed"
        )


def check_ai_write_access(
    vault_id: str,
    actor: ActorKind = "human",
    relative_path: str | None = None,
    bounded_operation: str | None = None,
) -> None:
    """Raise when an AI actor may not write *vault_id* (side-effect gate).

    Generic Agent/Task/Workflow writes to ``main`` are refused, even when
    ``main`` would otherwise allow writes: only fixed-target internal flows
    (actor ``internal``) and the bounded ToDo add/toggle path may write the
    primary Vault. That exemption requires ``ai_access: write``, an exact
    match with the configured ``todo.path``, and a ``bounded_operation`` the
    ToDo service alone supplies; a path match by itself is not enough.
    """
    if actor in _HUMAN_ACTORS:
        return
    if actor not in _AI_ACTORS:
        raise ValueError(f"Unknown actor: {actor}")
    descriptor = config.resolve_vault_descriptor(vault_id)
    if descriptor.ai_access != "write":
        raise PermissionError(
            f"AI write to vault '{descriptor.vault_id}' is not allowed "
            f"(ai_access={descriptor.ai_access!r})"
        )
    if descriptor.vault_id == "main" and not _bounded_todo_target(
        descriptor.vault_id, relative_path, bounded_operation
    ):
        raise PermissionError(
            "Generic AI writes to the 'main' vault are not allowed"
        )


def resolve_vault_dir(vault_id: str | None = None) -> Path:
    # NOTE: module-level ``config`` import (not a function-local one) keeps
    # this module on the same config object the test sandbox patches, even
    # when another test module replaces sys.modules["...utils.config"].
    # The Registry is the sole entry point; VAULT_PATH is only a legacy
    # fallback when the registry is unavailable (startup failure path).
    if config.VAULT_REGISTRY is not None:
        return config.resolve_vault_descriptor(vault_id).path.resolve(strict=False)
    raw = getattr(config, "VAULT_PATH", None)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        raise ValueError("Vault path is not configured (VAULT_PATH is empty)")
    return Path(raw).expanduser().resolve(strict=False)


def resolve_vault_file_path(
    relative_path: str, vault_id: str | None = None
) -> Path:
    """Validate *relative_path* and return the resolved file path in the Vault.

    Shares the single path-safety rule used by both the reader and the
    context-reference validation: no absolute paths, no ``..`` components,
    ``.md`` only, resolved target must stay inside the resolved Vault root
    and be a regular file. Raises ``ValueError`` / ``FileNotFoundError``
    with the same messages as :func:`read_vault_file`.
    """
    vault_dir = resolve_vault_dir(vault_id)

    p = Path(relative_path)
    if p.is_absolute():
        raise ValueError("Absolute paths are not allowed")

    if ".." in p.parts:
        raise ValueError("Path traversal components (..) are not allowed")

    if p.suffix.lower() != ".md":
        raise ValueError("Only Markdown (.md) files are allowed")

    # Resolve resolved path (to handle symlinks properly)
    try:
        resolved_path = (vault_dir / p).resolve(strict=True)
    except FileNotFoundError:
        # Check traversal on non-existing path
        resolved_path = (vault_dir / p).resolve(strict=False)
        try:
            resolved_path.relative_to(vault_dir)
        except ValueError:
            raise ValueError("Path is outside the Vault")
        raise FileNotFoundError("File not found")

    # Verify containment for existing file
    try:
        resolved_path.relative_to(vault_dir)
    except ValueError:
        raise ValueError("Path is outside the Vault")

    if not resolved_path.is_file():
        raise FileNotFoundError("File is not a file")
    return resolved_path


def read_vault_file(
    relative_path: str,
    vault_id: str | None = None,
    actor: ActorKind = "human",
) -> VaultFileContent:
    """Read a Vault Markdown file as raw bytes, preserving CRLF/BOM exactly."""
    descriptor = config.resolve_vault_descriptor(vault_id)
    check_ai_read_access(descriptor.vault_id, actor)
    resolved_path = resolve_vault_file_path(relative_path, descriptor.vault_id)

    raw = resolved_path.read_bytes()

    return VaultFileContent(
        vault_id=descriptor.vault_id,
        vault_name=descriptor.display_name,
        relative_path=relative_path,
        raw=raw,
        revision=sha256_revision(raw),
    )


# --- Vault file write ---
#
# Operation-scenario contract (see docs/development-quality-playbook.md):
#
# | 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
# | --- | --- | --- | --- | --- | --- | --- |
# | 入力検証 | `relative_path`/`content`/`expected_revision`/`overwrite` | `relative_path` (Vault相対・正規化POSIX) | なし (検証失敗は書込まない) | 本モジュール | 不正・Vault外・型不一致は例外で停止 | なし |
# | 上書き判定 | 既存有無 (`lexists` + 解決先存在) と `overwrite`/`expected_revision` | `overwritten: bool` / `revision` | overwrite偽時は空ファイルの原子クレーム (`O_CREAT\|O_EXCL\|O_NOFOLLOW`) | 本モジュール | 既存あり・overwrite偽は `FileExistsError`、revision不一致は `VaultRevisionMismatch` で停止 | なし (クレーム自体は空ファイル作成) |
# | 実行 | 検証済み正規化パス + 生バイト列 | `relative_path` / `bytes_written` / `revision` | Vault内ファイル (一時ファイル+`os.replace`で原子置換) | Vault購読者・次回vault index | I/O失敗は `OSError` で停止 (部分書込みを残さない) | Vaultファイルの新規作成・上書き |
# | 再実行 | 同一入力の再実行 | `relative_path` / `revision` | 同一ファイル | 呼出し者 | overwrite偽なら2回目は競合停止、真なら冪等な置換 (at-least-once) | 同左 (自動ロールバックなし) |
#
# 正本と識別子の分離: 表示用ラベルを使わず、Vault相対パスの正規化文字列だけを
# 識別子にする。`overwrite` の既定は `False` であり、上書きには明示的な
# `overwrite=true` を要する (既存の書込み規約は存在しないため)。
#
# revision契約: 読み出しは生バイトのSHA-256を`revision`として返し、保存時は
# `expected_revision`と現在の生バイトのハッシュを照合する。改行・BOMは読み書き
# とも正規化しない。照合から`os.replace`までに他者が書いた場合は検出できない
# (単一ユーザのローカル利用を前提としたbest-effortなcompare-and-swap)。
#
# 保証範囲: `os.replace` は置換先シンボリックリンクを辿らないため、既存リンク
# 自体が置換されリンク先は変更されない。`overwrite=false` の競合判定は原子
# クレームでTOCTOUを閉じる (クラッシュ時は空ファイルが残り、再実行は競合停止
# する安全側)。検証〜`mkdir` 間の祖先シンボリックリンク差替えは、単一ユーザの
# ローカル利用を前提に best-effort (検証前後で containment を再確認) とし、
# 能動的なローカル攻撃者への完全防止は保証しない。


def _resolve_contained_target(vault_dir: Path, relative_path: str) -> tuple[Path, Path]:
    """Validate *relative_path* and return ``(candidate, resolved)``.

    ``candidate`` is the lexical Vault-joined path, ``resolved`` is the
    symlink-resolved absolute target. Both are guaranteed to stay inside
    ``vault_dir``; otherwise ``ValueError`` is raised and nothing is written.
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
    candidate = vault_dir / p
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Unable to resolve path inside the Vault: {exc}") from exc
    try:
        resolved.relative_to(vault_dir)
    except ValueError:
        raise ValueError("Path is outside the Vault") from None
    if resolved == vault_dir:
        raise ValueError(
            "Path must point to a file inside the Vault, not the Vault root"
        )
    return candidate, resolved


def save_vault_file(
    *,
    relative_path: str,
    content: str | bytes | bytearray,
    vault_id: str | None = None,
    expected_revision: str | None = None,
    overwrite: bool = False,
    actor: ActorKind = "human",
    bounded_operation: str | None = None,
) -> dict:
    """Save bytes or UTF-8 text to a Vault-relative file atomically.

    ``str`` content is encoded as UTF-8 exactly as given; newlines and a BOM
    are never normalized. Creates missing parent directories inside the Vault.

    Without ``expected_revision`` an existing file is only replaced when
    ``overwrite`` is explicitly ``True``; otherwise ``FileExistsError`` is
    raised and the existing file is left untouched.

    With ``expected_revision`` the save is a compare-and-swap: the stored raw
    bytes must exist and hash to that revision, otherwise
    :class:`VaultRevisionMismatch` is raised and nothing is written.

    ``vault_id`` defaults to the primary Vault. AI actors are gated by
    ``ai_access`` immediately before the side effect; ``main`` is refused for
    generic AI writes.
    """
    if not isinstance(content, (str, bytes, bytearray)):
        raise TypeError("content must be a string or bytes")
    if not isinstance(overwrite, bool):
        raise TypeError("overwrite must be a boolean")
    if expected_revision is not None and not isinstance(expected_revision, str):
        raise TypeError("expected_revision must be a string or None")
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)

    descriptor = config.resolve_vault_descriptor(vault_id)
    check_ai_write_access(
        descriptor.vault_id,
        actor,
        relative_path=relative_path,
        bounded_operation=bounded_operation,
    )
    vault_dir = resolve_vault_dir(descriptor.vault_id)
    try:
        vault_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"Unable to prepare Vault directory: {exc}") from exc
    # Re-resolve after ensuring the root (best-effort against symlink swaps).
    candidate, resolved = _resolve_contained_target(vault_dir, relative_path)

    already_exists = os.path.lexists(candidate) or resolved.exists()
    if already_exists and resolved.is_dir():
        raise IsADirectoryError(f"Path is a directory, not a file: {relative_path}")
    if already_exists and not overwrite and expected_revision is None:
        raise FileExistsError(
            f"File already exists (set overwrite=true to overwrite): {relative_path}"
        )

    if expected_revision is not None:
        if not already_exists:
            raise VaultRevisionMismatch(
                f"Revision mismatch (file does not exist): {relative_path}"
            )
        try:
            current = candidate.read_bytes()
        except FileNotFoundError:
            raise VaultRevisionMismatch(
                f"Revision mismatch (file no longer exists): {relative_path}"
            ) from None
        except OSError as exc:
            raise OSError(f"Failed to read Vault file: {exc}") from exc
        actual_revision = sha256_revision(current)
        if actual_revision != expected_revision:
            raise VaultRevisionMismatch(
                f"Revision mismatch for {relative_path}: "
                f"expected {expected_revision}, found {actual_revision}"
            )

    parent = candidate.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"Unable to create parent directories: {exc}") from exc
    # Final containment check after creating parents (never write outside).
    # The resolved target is re-validated for its side effect only.
    candidate, _ = _resolve_contained_target(vault_dir, relative_path)

    if not overwrite and expected_revision is None:
        # Atomically claim the path (O_CREAT|O_EXCL) so a concurrent creator
        # between the existence check above and the os.replace below cannot
        # be silently overwritten (TOCTOU close). O_NOFOLLOW refuses a
        # symlink swapped in for the final component. The claim is our own
        # empty regular file, which the atomic replace then fills.
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(
                candidate,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow,
            )
        except FileExistsError:
            raise FileExistsError(
                f"File already exists (set overwrite=true to overwrite): {relative_path}"
            ) from None
        except OSError as exc:
            raise OSError(f"Failed to write Vault file: {exc}") from exc
        os.close(fd)

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(parent),
            prefix=".oaihub-tmp-",
            suffix=".part",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, candidate)
        tmp_path = None
    except OSError as exc:
        raise OSError(f"Failed to write Vault file: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    normalized = Path(relative_path).as_posix()
    return {
        "vault_id": descriptor.vault_id,
        "relative_path": normalized,
        "bytes_written": len(data),
        "overwritten": bool(already_exists),
        "revision": sha256_revision(data),
    }
