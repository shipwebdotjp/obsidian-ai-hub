"""Shared Web extraction client and URL rules.

Used by the existing Agent ``web_extract`` tool and the Notebook
``web_extract`` Source Provider so both paths share the same Tavily wrapper,
URL validation, external-access gate, and error model.
"""

from .client import (
    WebExtractError,
    WebExtractFailure,
    WebExtractPage,
    WebExtractResult,
    ensure_web_extract_configured,
    extract_web_pages,
)
from .url import MAX_WEB_URL_CHARS, normalize_web_url

__all__ = [
    "MAX_WEB_URL_CHARS",
    "WebExtractError",
    "WebExtractFailure",
    "WebExtractPage",
    "WebExtractResult",
    "ensure_web_extract_configured",
    "extract_web_pages",
    "normalize_web_url",
]
