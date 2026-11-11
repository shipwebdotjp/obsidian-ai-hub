"""Inter-process exclusion for per-Vault index updates."""

from __future__ import annotations

import pytest

from obsidian_ai_hub import rebuild_valut, sync_valut
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.vault_index_lock import VaultIndexBusy, vault_index_lock


class FakeReport:
    scanned_files = 1
    new_files = 1
    updated_files = 0
    unchanged_files = 0
    deleted_files = 0
    inserted_chunks = 1
    deleted_chunks = 0


def test_lock_is_exclusive_per_vault():
    with vault_index_lock("main"):
        with pytest.raises(VaultIndexBusy, match="main"):
            with vault_index_lock("main"):
                pass  # pragma: no cover - must not be reached
        # Another Vault is a different lock and stays available.
        with vault_index_lock("blog"):
            pass
    # Released when the outer context exits.
    with vault_index_lock("main"):
        pass


def test_lock_file_lives_in_the_vault_index_directory():
    assert config.vault_index_lock_path("main") == (
        config.vault_index_base_dir() / "main" / "index.lock"
    )


def test_sync_skips_a_vault_that_another_process_is_updating(monkeypatch):
    seen: list[str] = []

    def fake_sync_one(vault_id: str):
        seen.append(vault_id)
        if vault_id == "blog":
            raise VaultIndexBusy("blog")
        return FakeReport()

    monkeypatch.setattr(sync_valut, "sync_one_vault", fake_sync_one)
    result = sync_valut.sync_vaults(["main", "blog", "ai"])

    assert seen == ["main", "blog", "ai"]
    assert result["succeeded"] == ["main", "ai"]
    assert result["skipped"] == ["blog"]
    assert result["failed"] == {}


def test_rebuild_fails_a_vault_that_another_process_is_updating(monkeypatch):
    seen: list[str] = []

    def fake_rebuild_one(vault_id: str):
        seen.append(vault_id)
        raise VaultIndexBusy(vault_id)

    monkeypatch.setattr(rebuild_valut, "rebuild_one_vault", fake_rebuild_one)
    with pytest.raises(SystemExit) as excinfo:
        rebuild_valut.rebuild_vaults(["main"])

    assert excinfo.value.code == 1
    assert seen == ["main"]
