"""Application-owned content store isolation (plan Phase 0 item 6).

The content-store root is application data, never a Vault path. These tests
pin per-test isolation under ``tmp_path`` and the shared containment + atomic
write helper that later Source Representation stores will reuse.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.utils.contained_path import write_contained_bytes


def test_content_store_root_is_isolated_under_tmp_path(tmp_path):
    root = Path(app_config.CONTENT_STORE_ROOT)

    assert root.resolve().is_relative_to(tmp_path.resolve())

    target = write_contained_bytes(root, "ab/cd/deadbeef.bin", b"payload")

    assert target.is_relative_to(tmp_path.resolve())
    assert target.read_bytes() == b"payload"
    # The temporary writer leaves no part file behind.
    assert list(root.rglob("*.part")) == []


@pytest.mark.parametrize(
    "relative_path",
    ["../escape.bin", "a/../../escape.bin", "/tmp/escape.bin", ""],
)
def test_content_store_rejects_traversal(tmp_path, relative_path):
    root = tmp_path / "content-store"

    with pytest.raises(ValueError):
        write_contained_bytes(root, relative_path, b"payload")

    assert not (tmp_path / "escape.bin").exists()


def test_content_store_rejects_symlink_escape(tmp_path):
    root = tmp_path / "content-store"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="outside"):
        write_contained_bytes(root, "link/escape.bin", b"payload")

    assert not (outside / "escape.bin").exists()
