"""Energy-based voice activity detection shared by batch and stream STT.

Whisper invents an outro (typically "ご視聴ありがとうございました") when it is
handed silence, noise, or music. The cheapest reliable countermeasure is not to
hand it those windows at all, so both transcription paths use the same 20 ms
RMS rule: the progressive path cuts utterances, the batch path trims an upload
to its first and last voiced frame.

This is deliberately dependency-free. A neural VAD (Silero) would need an extra
package and a model download; the energy rule below is already tuned for the
composer's microphone path.
"""

from __future__ import annotations

import math
import os
import tempfile
import wave
from pathlib import Path
from typing import Optional

SAMPLE_RATE = 16_000
BYTES_PER_SAMPLE = 2
FRAME_SAMPLES = 320  # 20 ms
FRAME_BYTES = FRAME_SAMPLES * BYTES_PER_SAMPLE

# Silence long enough to end a segment, and the forced cut for non-stop speech.
SILENCE_SAMPLES = int(0.35 * SAMPLE_RATE)
PAD_SAMPLES = int(0.12 * SAMPLE_RATE)
MAX_SEGMENT_SAMPLES = int(6.0 * SAMPLE_RATE)

# Keep 0.3 s on each side when trimming an upload: a soft onset or a trailing
# consonant must not be clipped, and the extra room does not invite a
# hallucination the way several seconds of true silence do.
TRIM_PAD_SAMPLES = int(0.3 * SAMPLE_RATE)

# Simple energy VAD. Quiet rooms sit far below this; normal speech is well above.
VOICE_RMS_THRESHOLD = 250.0


def frame_rms(pcm: bytes, offset: int) -> float:
    end = min(offset + FRAME_BYTES, len(pcm))
    if end <= offset:
        return 0.0
    total = 0.0
    count = 0
    for index in range(offset, end - 1, 2):
        value = int.from_bytes(pcm[index : index + 2], "little", signed=True)
        total += value * value
        count += 1
    if count == 0:
        return 0.0
    return math.sqrt(total / count)


def next_segment(
    pcm: bytearray, start_sample: int, total_samples: int
) -> Optional[tuple[int, int]]:
    """Return the next silence-terminated (start, end) sample range.

    ``None`` means the current speech either has not started or is still open
    (no silence long enough yet).
    """
    start_byte = start_sample * BYTES_PER_SAMPLE
    frame_start: Optional[int] = None
    last_voice_end = 0
    silence = 0
    index = start_byte
    while index + FRAME_BYTES <= len(pcm):
        sample = index // BYTES_PER_SAMPLE
        if sample >= total_samples:
            break
        rms = frame_rms(pcm, index)
        if rms >= VOICE_RMS_THRESHOLD:
            if frame_start is None:
                frame_start = sample
            last_voice_end = sample + FRAME_SAMPLES
            silence = 0
        elif frame_start is not None:
            silence += FRAME_SAMPLES
        if frame_start is not None:
            if silence >= SILENCE_SAMPLES:
                end = min(last_voice_end + PAD_SAMPLES, total_samples)
                return frame_start, end
            if last_voice_end - frame_start >= MAX_SEGMENT_SAMPLES:
                return frame_start, min(sample + FRAME_SAMPLES, total_samples)
        index += FRAME_BYTES
    return None


def speech_span(
    pcm: bytes, pad_samples: int = TRIM_PAD_SAMPLES
) -> Optional[tuple[int, int]]:
    """Return the first-to-last voiced (start, end) sample range.

    ``None`` means no frame reached the voice threshold, so the provider must
    not be called at all.
    """
    total_samples = len(pcm) // BYTES_PER_SAMPLE
    first: Optional[int] = None
    last_voice_end = 0
    index = 0
    while index + FRAME_BYTES <= len(pcm):
        sample = index // BYTES_PER_SAMPLE
        if sample >= total_samples:
            break
        if frame_rms(pcm, index) >= VOICE_RMS_THRESHOLD:
            if first is None:
                first = sample
            last_voice_end = sample + FRAME_SAMPLES
        index += FRAME_BYTES
    if first is None:
        return None
    return max(0, first - pad_samples), min(total_samples, last_voice_end + pad_samples)


def write_wav(
    pcm: bytes, directory: Optional[Path], prefix: str = "obsidian-stt-"
) -> Path:
    """Write 16 kHz mono s16le *pcm* to a server-named temporary WAV."""
    fd, name = tempfile.mkstemp(prefix=prefix, suffix=".wav", dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            with wave.open(handle, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(BYTES_PER_SAMPLE)
                wav.setframerate(SAMPLE_RATE)
                wav.writeframes(pcm)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path
