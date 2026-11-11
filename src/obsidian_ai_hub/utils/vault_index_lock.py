"""Inter-process exclusion for one Vault's index files.

``--sync-vault`` runs hourly while a ``--rebuild-vault`` may still be running
for the same Vault. Both write the SQLite store, the Chroma collection and the
identity sidecar, so they must not overlap. The lock is non-blocking: callers
decide whether contention means "skip this round" (sync) or "fail" (rebuild).

The lock is an ``flock`` on a per-Vault file in the index directory. The OS
releases it when the process exits, so a crashed run never leaves a stale
lock behind. Vaults do not share a lock: different Vaults still update in
parallel.
"""

from __future__ import annotations

import fcntl
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)


class VaultIndexBusy(RuntimeError):
    """Another process is updating this Vault's index."""

    def __init__(self, vault_id: str) -> None:
        super().__init__(
            f"Vault '{vault_id}' index update is already running in another process"
        )
        self.vault_id = vault_id


@contextmanager
def vault_index_lock(vault_id: str) -> Iterator[None]:
    """Hold an exclusive, non-blocking lock for one Vault's index update.

    Raises :class:`VaultIndexBusy` when another process holds it. The lock
    covers building the index and every write done under it, so callers must
    keep the whole update inside this context.
    """
    path = config.vault_index_lock_path(vault_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VaultIndexBusy(vault_id) from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        # Closing the descriptor also releases the lock if unlock was skipped.
        os.close(fd)
