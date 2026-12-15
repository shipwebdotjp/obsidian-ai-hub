"""Canonical web URL validation shared by extraction callers.

The URL is sent to an external service (Tavily), so local/private destinations,
credentials, control characters, and non-http(s) schemes are rejected before
the request leaves the application. Fragment is removed because it never
identifies a different remote document; default ports and host case are
normalized for stable Source identity.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import unquote, urlsplit, urlunsplit

MAX_WEB_URL_CHARS = 2048


def _reject(message: str) -> ValueError:
    return ValueError(message)


def normalize_web_url(value: str) -> str:
    """Return the canonical http(s) URL, or raise ``ValueError``."""
    if not isinstance(value, str):
        raise _reject("URL must be a string")
    raw = value.strip()
    if not raw:
        raise _reject("URL is required")
    if len(raw) > MAX_WEB_URL_CHARS:
        raise _reject(f"URL is too long (limit {MAX_WEB_URL_CHARS} characters)")
    if any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in raw):
        raise _reject("URL contains whitespace or control characters")

    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise _reject("URL is invalid") from exc
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise _reject("URL scheme must be http or https")
    if parsed.username is not None or parsed.password is not None:
        raise _reject("URL credentials are not allowed")
    if "%" in parsed.netloc:
        raise _reject("percent-encoded URL hosts are not allowed")
    if "\\" in parsed.netloc:
        raise _reject("URL host contains a backslash")
    host = parsed.hostname
    if not host:
        raise _reject("URL has no host")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise _reject("URL host is invalid") from exc
    host = host.rstrip(".").lower()
    if not host:
        raise _reject("URL has no host")
    if host == "localhost" or host.endswith(".localhost"):
        raise _reject("local URL hosts are not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
        # inet_aton also recognizes shorthand/octal/hex IPv4 forms such as
        # ``127.1``, ``2130706433`` and ``0x7f000001`` that resolve locally.
        try:
            ip = ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            ip = None
        if ip is not None:
            host = str(ip)
    if ip is not None and (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise _reject("private or local IP URLs are not allowed")
    try:
        port = parsed.port
    except ValueError as exc:
        raise _reject("URL port is invalid") from exc
    if port is not None and not 1 <= port <= 65535:
        raise _reject("URL port is invalid")

    decoded_path = parsed.path
    for _ in range(4):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    else:
        raise _reject("URL path is over-encoded")
    if "\\" in decoded_path or any(
        segment in (".", "..") for segment in decoded_path.split("/")
    ):
        raise _reject("URL path contains traversal segments")

    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{netloc}:{port}"
    path = parsed.path or "/"
    return urlunsplit((scheme, netloc, path, parsed.query, ""))
