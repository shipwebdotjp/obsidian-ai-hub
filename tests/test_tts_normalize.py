from obsidian_ai_hub.tts.normalize import (
    CODE_OMITTED,
    NORM_VERSION,
    TABLE_OMITTED,
    TRUNCATION_NOTICE,
    normalize_for_speech,
)


def test_removes_markdown_markers_but_keeps_words():
    text = normalize_for_speech("## 見出し\n\n**重要**な点と *補足*、`message_id` を確認する。")
    assert "#" not in text
    assert "**" not in text
    assert "`" not in text
    assert "重要" in text
    assert "補足" in text
    assert "message_id" in text


def test_code_fence_and_table_are_replaced_with_notice():
    body = (
        "設定を変えます。\n\n"
        "```python\nprint('hi')\n```\n\n"
        "| 項目 | 値 |\n| --- | --- |\n| a | b |\n\n"
        "以上です。"
    )
    text = normalize_for_speech(body)
    assert "print" not in text
    assert "|" not in text
    assert CODE_OMITTED in text
    assert TABLE_OMITTED in text
    assert "以上です" in text


def test_links_keep_text_and_drop_urls():
    text = normalize_for_speech("[ドキュメント](https://example.com/a) と https://example.com/b を参照。")
    assert "ドキュメント" in text
    assert "https://" not in text
    assert "example.com" not in text


def test_bare_url_does_not_swallow_japanese_text():
    text = normalize_for_speech("詳細は https://example.com/a?b=1 を参照してください。")
    assert "参照してください" in text
    assert "example.com" not in text

    glued = normalize_for_speech("こちらhttps://example.com/bを参照。")
    assert "こちら" in glued
    assert "を参照" in glued
    assert "example.com" not in glued


def test_sentences_are_split_into_lines():
    text = normalize_for_speech("一つ目です。二つ目です！三つ目ですか？")
    assert text.split("\n") == ["一つ目です。", "二つ目です！", "三つ目ですか？"]


def test_empty_input_and_code_only_message_are_empty():
    assert normalize_for_speech("") == ""
    # Only an omission notice remains, so there is nothing to read aloud.
    assert normalize_for_speech("```\nprint('x')\n```") == ""


def test_code_block_inside_prose_keeps_notice():
    text = normalize_for_speech("実装例です。\n\n```python\nprint('x')\n```")
    assert CODE_OMITTED in text
    assert "実装例です。" in text


def test_long_text_is_truncated_with_notice():
    body = "あ" * 100 + "。" * 10
    text = normalize_for_speech(body, max_chars=50)
    assert text.endswith(TRUNCATION_NOTICE)
    assert len(text) < len(body)


def test_norm_version_is_stable_string():
    assert NORM_VERSION == "v1"
