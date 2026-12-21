"""Helpers for validating the send-only video SDP used by GPT-Live."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VideoOffer:
    has_video: bool
    valid: bool


def _sections(sdp: str) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    current_media = ""
    current_lines: list[str] | None = None
    for raw in (sdp or "").splitlines():
        line = raw.strip()
        if line.startswith("m="):
            if current_lines is not None:
                sections.append((current_media, current_lines))
            current_media = line[2:]
            current_lines = []
        elif current_lines is not None and line:
            current_lines.append(line)
    if current_lines is not None:
        sections.append((current_media, current_lines))
    return sections


def _media_parts(media: str) -> tuple[str, str, set[str]]:
    parts = media.split()
    kind = parts[0].lower() if parts else ""
    port = parts[1] if len(parts) > 1 else "0"
    formats = {p for p in parts[3:] if p} if len(parts) > 3 else set()
    return kind, port, formats


def _direction(lines: list[str]) -> str:
    for line in lines:
        lower = line.lower()
        if lower in ("a=sendonly", "a=recvonly", "a=sendrecv", "a=inactive"):
            return lower[2:]
    return "sendrecv"


def _has_h264(lines: list[str], formats: set[str]) -> bool:
    for line in lines:
        if not line.lower().startswith("a=rtpmap:"):
            continue
        value = line[len("a=rtpmap:"):].strip()
        parts = value.split(None, 1)
        if len(parts) != 2:
            continue
        payload, codec = parts[0], parts[1].upper()
        if codec.startswith("H264/") and payload in formats:
            return True
    return False


def parse_video_offer(sdp: str) -> VideoOffer:
    video_sections = [
        (media, lines)
        for media, lines in _sections(sdp)
        if _media_parts(media)[0] == "video"
    ]
    if not video_sections:
        return VideoOffer(has_video=False, valid=False)
    # Every non-rejected video section must independently be send-only and
    # offer H.264; attributes from different sections must not be combined.
    active_section_found = False
    valid = True
    for media, lines in video_sections:
        _kind, port, formats = _media_parts(media)
        if port == "0":
            continue
        active_section_found = True
        section_valid = (
            _direction(lines) == "sendonly"
            and _has_h264(lines, formats)
        )
        valid = valid and section_valid
    # An offer whose video m-lines are all rejected (port 0) is audio-only.
    return VideoOffer(has_video=active_section_found, valid=active_section_found and valid)


def answer_accepts_video(sdp: str) -> bool:
    for media, lines in _sections(sdp):
        kind, port, formats = _media_parts(media)
        if kind != "video":
            continue
        if port == "0":
            continue
        if _direction(lines) not in ("recvonly", "sendrecv"):
            continue
        if _has_h264(lines, formats):
            return True
    return False
