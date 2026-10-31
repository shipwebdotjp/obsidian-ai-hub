"""Content-addressed cache for synthesized speech.

Operation-scenario contract (see ``docs/development-quality-playbook.md``):

| 段階 | 入力と正本 | 識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 照会 | 正規化テキスト + provider/endpoint/model/voice | ``sha256`` キー | 既存ファイル | 応答 | 読めなければ削除して miss | なし |
| 書込み | 完成した音声 | 同上 | ``<root>/<xx>/<key>.mp3`` | 次回の照会 | 完成しなければ何も残らない | アプリ外ファイル書込み |
| 上限超過 | 総バイト数 | mtime | 古い順に削除 | — | 削除失敗はログのみ | アプリ外ファイル削除 |

The key includes ``NORM_VERSION`` and ``SEGMENT_VERSION`` so changing the
normalization or the segment boundary rules retires old audio instead of
silently serving speech for different text. Every entry is one segment, shared
by progressive playback and message playback. It also
includes the provider, endpoint, model, voice and provider-specific settings:
the same ``model``/``voice`` names at different services are different voices.
The API key is intentionally not part of the key.

Only complete responses are written: a stopped or disconnected playback leaves
no file, which is why replaying always regenerates.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import BinaryIO, Optional

from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.contained_path import resolve_contained_path

logger = logging.getLogger(__name__)

CACHE_SUFFIX = ".mp3"
PART_SUFFIX = ".part"
# An in-flight writer keeps its temp file for seconds; anything older is debris
# from a killed process and is removed by the next sweep.
STALE_PART_SECONDS = 3600


class TtsCacheUnavailable(RuntimeError):
    """Raised when the cache directory cannot be prepared."""


def cache_root() -> Path:
    raw = getattr(config, "TTS_CACHE_DIR", None)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        raise TtsCacheUnavailable("TTS cache directory is not configured (tts.cache_dir)")
    return Path(raw).expanduser().resolve(strict=False)


def cache_key(
    *,
    norm_version: str,
    segment_version: str = "",
    engine: str,
    model: str = "",
    voice: str,
    provider: str = "",
    endpoint: str = "",
    lang_code: str = "",
    ref_text: str = "",
    settings: str = "",
    speed: float,
    text: str,
) -> str:
    """Hash everything that changes the synthesized audio for the same text.

    Provider, endpoint, model, language, reference text and provider-specific
    settings are part of the identity: changing any of them must not keep
    serving audio produced by the previous settings. Secrets must never be
    passed here.
    """
    payload = "\x1f".join(
        [
            norm_version,
            segment_version,
            provider,
            engine,
            endpoint,
            model,
            voice,
            lang_code,
            ref_text,
            settings,
            f"{speed:.2f}",
            text,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_path(root: Path, key: str) -> Path:
    relative = f"{key[:2]}/{key}{CACHE_SUFFIX}"
    return resolve_contained_path(
        root, relative, outside_message="Cache path is outside the cache directory"
    )


def lookup(root: Path, key: str) -> Optional[Path]:
    """Return the cached file for *key* and mark it as recently used."""
    try:
        path = cache_path(root, key)
    except ValueError:
        logger.warning("Rejected TTS cache path for key %s", key)
        return None
    try:
        if not path.is_file():
            return None
        if path.stat().st_size == 0:
            # A truncated write (or an external truncation) must not be served
            # as an empty response; drop it and synthesize again.
            try:
                path.unlink()
            except OSError:
                logger.debug("Failed to remove empty TTS cache file %s", path, exc_info=True)
            return None
    except OSError:
        return None
    try:
        os.utime(path)
    except OSError:
        # A failed touch only skews LRU ordering; the audio is still usable.
        logger.debug("Failed to touch TTS cache file %s", path, exc_info=True)
    return path


class CacheWriter:
    """Write one synthesized response atomically.

    Use as a context manager and call :meth:`commit` once the audio is complete.
    Leaving the block without committing (exception, client disconnect) removes
    the partial file.
    """

    def __init__(self, root: Path, key: str) -> None:
        self._root = root
        self._key = key
        self._target = cache_path(root, key)
        self._tmp_path: Optional[Path] = None
        self._file: Optional[BinaryIO] = None
        self._committed = False

    def __enter__(self) -> BinaryIO:
        self._target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self._key}.", suffix=".part", dir=self._target.parent
        )
        self._tmp_path = Path(tmp_name)
        self._file = os.fdopen(fd, "wb")
        return self._file

    def commit(self) -> None:
        assert self._file is not None and self._tmp_path is not None
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()
        self._file = None
        os.replace(self._tmp_path, self._target)
        self._tmp_path = None
        self._committed = True

    def abort(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                logger.debug("Failed to close TTS cache temp file", exc_info=True)
            self._file = None
        if self._tmp_path is not None:
            try:
                self._tmp_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("Failed to remove TTS cache temp file %s", self._tmp_path)
            self._tmp_path = None

    def __exit__(self, exc_type, exc, tb) -> bool:
        if not self._committed:
            self.abort()
        return False


def total_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for path in root.rglob(f"*{CACHE_SUFFIX}"):
        try:
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def sweep_stale_parts(root: Path, *, max_age_seconds: int = STALE_PART_SECONDS) -> int:
    """Remove abandoned ``.part`` temp files left by a killed writer.

    Active writes are recent, so the age guard keeps the sweep from deleting a
    file another request is still filling.
    """
    if not root.exists():
        return 0
    cutoff = time.time() - max_age_seconds
    removed = 0
    for path in root.rglob(f"*{PART_SUFFIX}"):
        try:
            if not path.is_file() or path.is_symlink():
                continue
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            removed += 1
        except OSError:
            logger.warning("Failed to remove stale TTS temp file %s", path, exc_info=True)
    return removed


def enforce_limit(root: Path, max_bytes: int, *, ratio: float = 0.9) -> int:
    """Delete least-recently-used entries until the cache fits *max_bytes*.

    Returns the number of deleted files. Deletion failures are logged and do
    not fail the request that triggered the sweep.
    """
    sweep_stale_parts(root)
    if max_bytes <= 0:
        return 0
    entries: list[tuple[float, int, Path]] = []
    total = 0
    for path in root.rglob(f"*{CACHE_SUFFIX}"):
        try:
            if not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, stat.st_size, path))
        total += stat.st_size
    if total <= max_bytes:
        return 0

    target = int(max_bytes * ratio)
    deleted = 0
    for _mtime, size, path in sorted(entries, key=lambda item: item[0]):
        if total <= target:
            break
        try:
            path.unlink()
        except OSError:
            logger.warning("Failed to evict TTS cache file %s", path, exc_info=True)
            continue
        total -= size
        deleted += 1
    if deleted:
        logger.info("Evicted %d TTS cache files (%d bytes remaining)", deleted, total)
    return deleted
