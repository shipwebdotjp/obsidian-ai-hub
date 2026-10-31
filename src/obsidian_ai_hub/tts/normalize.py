"""Markdown → text that reads well aloud.

The TTS engine reads what it is given, literally. Markdown syntax, code fences,
tables and bare URLs therefore have to be removed before synthesis, otherwise
the voice spells out punctuation and file paths.

One rule is load-bearing: the result is split **at sentence boundaries into
separate lines**. Kokoro segments its input with ``split_pattern=r"\\n+"``, so
line-per-sentence makes the engine emit audio as soon as a sentence is ready
instead of waiting for a whole paragraph.

``NORM_VERSION`` is part of the TTS cache key. Bump it whenever the rules here
change, otherwise previously synthesized audio keeps matching the new text.
"""

from __future__ import annotations

import re

NORM_VERSION = "v1"
# Boundary/cache contract for the sentence-sized units. Bump when the split
# rules (or the meaning of a segment) change, independently of NORM_VERSION.
SEGMENT_VERSION = "v1"

CODE_OMITTED = "（コードを省略します）"
TABLE_OMITTED = "（表を省略します）"
TRUNCATION_NOTICE = "（以下省略）"

# A single segment should stay short enough for the engine to speak promptly.
MAX_SEGMENT_CHARS = 200

_FENCED_CODE_RE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$", re.DOTALL | re.MULTILINE)
_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*(.*?)[ \t]*#*[ \t]*$", re.MULTILINE)
_BLOCKQUOTE_RE = re.compile(r"^[ \t]*>[ \t]?", re.MULTILINE)
_HR_RE = re.compile(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$", re.MULTILINE)
_LIST_MARKER_RE = re.compile(r"^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+", re.MULTILINE)
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
# Only ASCII URL characters, and never end on sentence punctuation, so a URL
# pasted against Japanese text does not eat the surrounding words.
_BARE_URL_RE = re.compile(
    r"(?:https?://|www\.)[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+(?<![.,;:!?])",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_UNDERSCORE_BOLD_RE = re.compile(r"__(.+?)__", re.DOTALL)
_STRIKE_RE = re.compile(r"~~(.+?)~~", re.DOTALL)
_ITALIC_RE = re.compile(r"\*(.+?)\*", re.DOTALL)
_UNDERSCORE_ITALIC_RE = re.compile(r"(?<!\w)_(.+?)_(?!\w)", re.DOTALL)
_BACKTICK_RE = re.compile(r"`+")
_EMOJI_RE = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d\u20e3]",
)
_WHITESPACE_RE = re.compile(r"[ \t\u3000]+")
_BLANK_LINES_RE = re.compile(r"\n{2,}")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？])|(?<=[.!?])(?=\s)")


def _drop_table_blocks(text: str) -> str:
    """Replace GFM table blocks (header + delimiter + rows) with a marker."""
    lines = text.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        if lines[index].count("|") >= 2:
            end = index
            while end < len(lines) and lines[end].count("|") >= 2:
                end += 1
            block = lines[index:end]
            has_delimiter = any(
                re.fullmatch(r"[\s|:-]+", row) and "-" in row for row in block
            )
            if has_delimiter:
                out.append(TABLE_OMITTED)
                index = end
                continue
        out.append(lines[index])
        index += 1
    return "\n".join(out)


def _split_segments(text: str) -> list[str]:
    segments: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(text):
        piece = raw.strip()
        if not piece:
            continue
        while len(piece) > MAX_SEGMENT_CHARS:
            cut = piece.rfind("、", 0, MAX_SEGMENT_CHARS)
            if cut < MAX_SEGMENT_CHARS // 2:
                cut = piece.rfind(" ", 0, MAX_SEGMENT_CHARS)
            if cut < MAX_SEGMENT_CHARS // 2:
                cut = MAX_SEGMENT_CHARS
            else:
                cut += 1
            segments.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        if piece:
            segments.append(piece)
    return segments


def split_segments(normalized: str) -> list[str]:
    """Return the sentence-sized segments of *normalized* text.

    ``normalize_for_speech`` already splits at sentence boundaries and caps
    each line at ``MAX_SEGMENT_CHARS``, so the segment unit is exactly one
    non-empty line. Call this only on normalized text.
    """
    return [line.strip() for line in normalized.split("\n") if line.strip()]


def normalize_for_speech(markdown: str, *, max_chars: int | None = None) -> str:
    """Return speakable plain text for *markdown*.

    Returns an empty string when nothing readable remains (for example a
    message that is only a code block); callers turn that into a 409.
    """
    if not markdown:
        return ""

    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = _FENCED_CODE_RE.sub(CODE_OMITTED, text)
    text = _drop_table_blocks(text)
    text = _HTML_TAG_RE.sub("", text)
    text = _IMAGE_RE.sub(lambda m: m.group(1).strip(), text)
    text = _LINK_RE.sub(lambda m: m.group(1).strip(), text)
    text = _BARE_URL_RE.sub("", text)
    text = _HEADING_RE.sub(lambda m: f"{m.group(1).strip()}。", text)
    text = _HR_RE.sub("", text)
    text = _BLOCKQUOTE_RE.sub("", text)
    text = _LIST_MARKER_RE.sub("", text)
    text = _BOLD_RE.sub(lambda m: m.group(1), text)
    text = _UNDERSCORE_BOLD_RE.sub(lambda m: m.group(1), text)
    text = _STRIKE_RE.sub(lambda m: m.group(1), text)
    text = _ITALIC_RE.sub(lambda m: m.group(1), text)
    text = _UNDERSCORE_ITALIC_RE.sub(lambda m: m.group(1), text)
    text = _BACKTICK_RE.sub("", text)
    text = _EMOJI_RE.sub("", text)
    text = text.replace("|", " ")

    lines = []
    for line in text.split("\n"):
        cleaned = _WHITESPACE_RE.sub(" ", line).strip()
        if cleaned:
            lines.append(cleaned)
    text = _BLANK_LINES_RE.sub("\n", "\n".join(lines)).strip()

    segments = _split_segments(text)
    if not segments:
        return ""
    # A response that is only a code block or table leaves nothing but the
    # omission notice; reading that aloud is noise, so treat it as unreadable.
    if all(segment in (CODE_OMITTED, TABLE_OMITTED) for segment in segments):
        return ""
    result = "\n".join(segments)

    if max_chars is not None and max_chars > 0 and len(result) > max_chars:
        cut = result[:max_chars]
        last_break = cut.rfind("\n")
        if last_break > max_chars // 2:
            cut = cut[:last_break]
        result = f"{cut.strip()}\n{TRUNCATION_NOTICE}"
    return result
