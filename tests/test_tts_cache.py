import os

import pytest

from obsidian_ai_hub.tts import cache


def _key(text: str = "本文", version: str = "v1") -> str:
    return cache.cache_key(
        norm_version=version,
        engine="kokoro",
        voice="jf_alpha",
        speed=1.0,
        text=text,
    )


def test_key_changes_with_text_voice_and_norm_version():
    base = _key()
    assert _key("別の本文") != base
    assert _key(version="v2") != base
    other_voice = cache.cache_key(
        norm_version="v1", engine="kokoro", voice="jm_kumo", speed=1.0, text="本文"
    )
    assert other_voice != base


def test_key_changes_with_synthesis_settings():
    base = _key()
    variants = [
        dict(model="mlx-community/Kokoro-82M-bf16", lang_code="j"),
        dict(model="other/model", lang_code="j"),
        dict(model="mlx-community/Kokoro-82M-bf16", lang_code="a"),
        dict(model="mlx-community/Kokoro-82M-bf16", lang_code="j", ref_text="参照"),
    ]
    keys = {
        cache.cache_key(
            norm_version="v1",
            engine="kokoro",
            voice="jf_alpha",
            speed=1.0,
            text="本文",
            **variant,
        )
        for variant in variants
    }
    assert base not in keys
    assert len(keys) == len(variants)


def test_key_changes_with_segment_version():
    base = _key()
    other = cache.cache_key(
        norm_version="v1",
        segment_version="v2",
        engine="kokoro",
        voice="jf_alpha",
        speed=1.0,
        text="本文",
    )
    assert other != base


def test_key_ignores_generation_speed_formatting():
    a = cache.cache_key(
        norm_version="v1", engine="kokoro", voice="jf_alpha", speed=1, text="x"
    )
    b = cache.cache_key(
        norm_version="v1", engine="kokoro", voice="jf_alpha", speed=1.0, text="x"
    )
    assert a == b


def test_writer_without_commit_leaves_nothing(tmp_path):
    key = _key()
    with cache.CacheWriter(tmp_path, key) as handle:
        handle.write(b"audio")
    assert cache.lookup(tmp_path, key) is None
    assert [item for item in tmp_path.rglob("*") if item.is_file()] == []


def test_writer_commit_creates_file_and_lookup_touches_it(tmp_path):
    key = _key()
    writer = cache.CacheWriter(tmp_path, key)
    with writer as handle:
        handle.write(b"audio-bytes")
        writer.commit()
    path = cache.lookup(tmp_path, key)
    assert path is not None
    assert path.read_bytes() == b"audio-bytes"


def test_writer_abort_leaves_nothing(tmp_path):
    key = _key()
    writer = cache.CacheWriter(tmp_path, key)
    with writer as handle:
        handle.write(b"partial")
        writer.abort()
    assert cache.lookup(tmp_path, key) is None
    assert [item for item in tmp_path.rglob("*") if item.is_file()] == []


def test_cache_path_rejects_escape(tmp_path):
    with pytest.raises(ValueError):
        cache.cache_path(tmp_path, "../evil")


def test_enforce_limit_evicts_oldest_first(tmp_path):
    keys = []
    for index in range(3):
        key = _key(f"text-{index}")
        writer = cache.CacheWriter(tmp_path, key)
        with writer as handle:
            handle.write(b"x" * 100)
            writer.commit()
        path = cache.lookup(tmp_path, key)
        assert path is not None
        # Pin deterministic ages instead of relying on filesystem granularity.
        os.utime(path, (1_000 + index, 1_000 + index))
        keys.append(key)

    deleted = cache.enforce_limit(tmp_path, 200, ratio=0.5)
    assert deleted == 2
    assert cache.lookup(tmp_path, keys[2]) is not None
    assert cache.lookup(tmp_path, keys[0]) is None
    assert cache.lookup(tmp_path, keys[1]) is None


def test_sweep_stale_parts_removes_only_abandoned_temp_files(tmp_path):
    fresh = tmp_path / "ab" / ".fresh.part"
    stale = tmp_path / "ab" / ".stale.part"
    fresh.parent.mkdir(parents=True)
    fresh.write_bytes(b"x")
    stale.write_bytes(b"x")
    os.utime(stale, (1_000, 1_000))

    removed = cache.sweep_stale_parts(tmp_path, max_age_seconds=3600)

    assert removed == 1
    assert fresh.exists()
    assert not stale.exists()


def test_empty_cache_file_is_treated_as_miss_and_removed(tmp_path):
    key = _key()
    path = cache.cache_path(tmp_path, key)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")

    assert cache.lookup(tmp_path, key) is None
    assert not path.exists()
