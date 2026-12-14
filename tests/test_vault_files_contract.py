"""Shared Vault file read/write contract (Notebook plan Phase 0 item 2).

Covers ``obsidian_ai_hub.utils.vault_files``: reads return the stored raw
bytes plus a SHA-256 ``revision``; saves are atomic and accept an
``expected_revision`` compare-and-swap; newlines and a UTF-8 BOM are never
normalized; the existing containment, symlink, Markdown-only, overwrite-claim,
and AI actor rules still hold.
"""

import hashlib
from pathlib import Path

import pytest

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.utils import vault_files
from obsidian_ai_hub.web.services import vault as vault_service


def _vault(vault_id: str = "blog") -> Path:
    return app_config.VAULT_REGISTRY.get(vault_id).path


def _write_raw(relative_path: str, data: bytes) -> Path:
    target = _vault() / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def _no_tmp_leftovers() -> None:
    assert list(_vault().rglob(".oaihub-tmp-*.part")) == []


def test_read_returns_raw_bytes_and_sha256_revision():
    raw = "line1\r\nline2".encode("utf-8")
    _write_raw("raw.md", raw)

    got = vault_files.read_vault_file("raw.md", vault_id="blog")

    assert got.raw == raw
    assert got.revision == hashlib.sha256(raw).hexdigest()
    assert got.vault_id == "blog"
    assert got.relative_path == "raw.md"


def test_save_preserves_crlf_byte_identically():
    content = "first\r\nsecond\r\nthird"
    result = vault_files.save_vault_file(
        relative_path="crlf.md", content=content, vault_id="blog"
    )
    raw = (_vault() / "crlf.md").read_bytes()

    assert raw == content.encode("utf-8")
    assert b"\r\n" in raw
    assert raw.count(b"\r\n") == 2
    assert result["revision"] == hashlib.sha256(raw).hexdigest()

    got = vault_files.read_vault_file("crlf.md", vault_id="blog")
    assert got.raw == raw
    assert got.raw.decode("utf-8") == content
    assert got.revision == result["revision"]


def test_save_preserves_bom_byte_identically():
    content = "\ufeff# 見出し\r\n本文"
    result = vault_files.save_vault_file(
        relative_path="bom.md", content=content, vault_id="blog"
    )
    raw = (_vault() / "bom.md").read_bytes()

    assert raw == content.encode("utf-8")
    assert raw.startswith(b"\xef\xbb\xbf")
    assert result["revision"] == hashlib.sha256(raw).hexdigest()

    got = vault_files.read_vault_file("bom.md", vault_id="blog")
    assert got.raw == raw
    # The Web/Agent wrapper decodes but must not strip the BOM.
    web = vault_service.get_vault_file("bom.md", vault_id="blog")
    assert web["content"] == content
    assert web["revision"] == hashlib.sha256(raw).hexdigest()


def test_byte_round_trip_is_identical_for_mixed_content():
    raw = b"\xef\xbb\xbf# t\r\n\r\nbody without trailing newline"
    _write_raw("mixed.md", raw)

    got = vault_files.read_vault_file("mixed.md", vault_id="blog")
    vault_files.save_vault_file(
        relative_path="mixed-copy.md",
        content=got.raw,
        vault_id="blog",
    )

    assert (_vault() / "mixed-copy.md").read_bytes() == raw


def test_revision_mismatch_writes_nothing():
    first = vault_files.save_vault_file(
        relative_path="cas.md", content="v1", vault_id="blog"
    )
    target = _vault() / "cas.md"
    # A concurrent editor changes the file after we read its revision.
    target.write_bytes(b"concurrent edit")

    with pytest.raises(vault_files.VaultRevisionMismatch):
        vault_files.save_vault_file(
            relative_path="cas.md",
            content="v2",
            vault_id="blog",
            expected_revision=first["revision"],
        )

    assert target.read_bytes() == b"concurrent edit"
    _no_tmp_leftovers()


def test_revision_match_replaces_file():
    first = vault_files.save_vault_file(
        relative_path="cas-ok.md", content="v1", vault_id="blog"
    )

    second = vault_files.save_vault_file(
        relative_path="cas-ok.md",
        content="v2",
        vault_id="blog",
        expected_revision=first["revision"],
    )

    assert second["overwritten"] is True
    assert second["revision"] != first["revision"]
    assert (_vault() / "cas-ok.md").read_bytes() == b"v2"
    _no_tmp_leftovers()


def test_expected_revision_on_missing_file_does_not_create():
    target = _vault() / "missing.md"
    empty_revision = hashlib.sha256(b"").hexdigest()

    with pytest.raises(vault_files.VaultRevisionMismatch):
        vault_files.save_vault_file(
            relative_path="missing.md",
            content="new",
            vault_id="blog",
            expected_revision=empty_revision,
        )

    assert not target.exists()


def test_revision_mismatch_creates_no_parent_directories():
    empty_revision = hashlib.sha256(b"").hexdigest()

    with pytest.raises(vault_files.VaultRevisionMismatch):
        vault_files.save_vault_file(
            relative_path="newdir/note.md",
            content="new",
            vault_id="blog",
            expected_revision=empty_revision,
        )

    assert not (_vault() / "newdir").exists()


def test_vault_root_path_rejected_with_vault_wording():
    with pytest.raises(ValueError, match="Vault root"):
        vault_files.save_vault_file(
            relative_path=".", content="x", vault_id="blog"
        )

    assert list(_vault().iterdir()) == []


def test_overwrite_false_still_claims_exclusively():
    vault_files.save_vault_file(
        relative_path="keep.md", content="original", vault_id="blog"
    )

    with pytest.raises(FileExistsError):
        vault_files.save_vault_file(
            relative_path="keep.md", content="changed", vault_id="blog"
        )

    assert (_vault() / "keep.md").read_bytes() == b"original"


def test_symlink_escape_rejected_on_save_and_read(tmp_path: Path):
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (_vault() / "escape").symlink_to(outside_dir, target_is_directory=True)

    with pytest.raises(ValueError):
        vault_files.save_vault_file(
            relative_path="escape/note.md", content="evil", vault_id="blog"
        )
    assert not (outside_dir / "note.md").exists()

    (outside_dir / "secret.md").write_bytes(b"secret")
    (_vault() / "secret-link.md").symlink_to(outside_dir / "secret.md")
    with pytest.raises(ValueError):
        vault_files.read_vault_file("secret-link.md", vault_id="blog")


def test_read_rejects_non_markdown():
    _write_raw("note.txt", b"plain")

    with pytest.raises(ValueError):
        vault_files.read_vault_file("note.txt", vault_id="blog")


def test_shared_actor_gate_rejects_generic_ai_write_to_main():
    with pytest.raises(PermissionError):
        vault_files.save_vault_file(
            relative_path="agent-note.md",
            content="x",
            vault_id="main",
            actor="agent",
        )

    assert not (_vault("main") / "agent-note.md").exists()
