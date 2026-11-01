"""Guards against Whisper's silence hallucinations.

Whisper was trained mostly on YouTube videos and their captions, so a silent or
noisy window is often decoded as an outro ("ご視聴ありがとうございました",
"チャンネル登録お願いします"). The decoder reports a confidence for every
segment; these helpers drop a segment only when it is suspicious *and* matches a
known outro, so a speaker who really says the phrase in context keeps it.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

# Phrases that almost only appear when Whisper fills a silent window.
OUTRO_PHRASES = frozenset(
    {
        "ご視聴ありがとうございました",
        "ご視聴いただきありがとうございました",
        "最後までご視聴いただきありがとうございました",
        "チャンネル登録お願いします",
        "チャンネル登録よろしくお願いします",
        "高評価・チャンネル登録",
        "また次回お会いしましょう",
        "それではまた次回",
    }
)

# Plausible real utterances that Whisper also emits on silence. These are only
# dropped when the model itself reports that the window contains no speech.
LOW_CONFIDENCE_PHRASES = frozenset({"おやすみなさい"})

_PUNCTUATION = frozenset(
    " \t\r\n\u3000、。，．！？!?.,:：;；・…‥「」『』（）()[]【】〈〉《》\"'“”‘’"
)

# The thresholds Whisper uses for its own no-speech skip, applied explicitly so
# a segment that slips through the model's check can still be filtered here.
NO_SPEECH_THRESHOLD = 0.6
LOGPROB_THRESHOLD = -1.0
COMPRESSION_RATIO_THRESHOLD = 2.4
KNOWN_PHRASE_NO_SPEECH_THRESHOLD = 0.5


def normalize(text: str) -> str:
    """Strip spacing and punctuation so phrase matching is layout-independent."""
    return "".join(
        character
        for character in str(text or "")
        if not character.isspace() and character not in _PUNCTUATION
    ).lower()


_OUTRO_NORMALIZED = frozenset(normalize(phrase) for phrase in OUTRO_PHRASES)
_LOW_CONFIDENCE_NORMALIZED = frozenset(
    normalize(phrase) for phrase in LOW_CONFIDENCE_PHRASES
)


def is_known_outro(text: str) -> bool:
    return normalize(text) in _OUTRO_NORMALIZED


def is_known_phrase(text: str) -> bool:
    normalized = normalize(text)
    return normalized in _OUTRO_NORMALIZED or normalized in _LOW_CONFIDENCE_NORMALIZED


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def should_drop_segment(segment: Mapping[str, Any], *, first: bool, last: bool) -> bool:
    """Return True when a Whisper segment is almost certainly hallucinated."""
    text = str(segment.get("text") or "")
    if not normalize(text):
        return True

    known = is_known_phrase(text)
    no_speech = _number(segment.get("no_speech_prob"))
    logprob = _number(segment.get("avg_logprob"))
    compression = _number(segment.get("compression_ratio"))

    if known and (
        first
        or last
        or (no_speech is not None and no_speech >= KNOWN_PHRASE_NO_SPEECH_THRESHOLD)
    ):
        return True
    if known and compression is not None and compression >= COMPRESSION_RATIO_THRESHOLD:
        return True
    if (
        no_speech is not None
        and logprob is not None
        and no_speech > NO_SPEECH_THRESHOLD
        and logprob < LOGPROB_THRESHOLD
    ):
        return True
    return False


def filter_segment_texts(
    segments: Iterable[Mapping[str, Any]],
) -> tuple[list[str], int]:
    """Return the kept segment texts and how many segments were dropped."""
    items = list(segments)
    kept: list[str] = []
    dropped = 0
    for index, segment in enumerate(items):
        if should_drop_segment(segment, first=index == 0, last=index == len(items) - 1):
            dropped += 1
            continue
        kept.append(str(segment.get("text") or ""))
    return kept, dropped
