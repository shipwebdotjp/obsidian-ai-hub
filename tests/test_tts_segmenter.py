"""Segment boundaries are the unit of caching and progressive playback."""

from obsidian_ai_hub.tts.normalize import (
    MAX_SEGMENT_CHARS,
    SEGMENT_VERSION,
    normalize_for_speech,
    split_segments,
)


def test_segments_are_normalized_sentence_lines():
    normalized = normalize_for_speech("## 見出し\n\n一文目です。二文目です。")

    assert split_segments(normalized) == ["見出し。", "一文目です。", "二文目です。"]


def test_long_text_is_split_at_the_segment_limit():
    normalized = normalize_for_speech("あ" * 500)
    segments = split_segments(normalized)

    assert len(segments) == 3
    assert all(len(segment) <= MAX_SEGMENT_CHARS for segment in segments)
    assert "".join(segments) == "あ" * 500


def test_empty_normalized_text_has_no_segments():
    assert split_segments("") == []
    assert split_segments("\n \n") == []


def test_segment_version_is_part_of_the_contract():
    assert SEGMENT_VERSION == "v1"
