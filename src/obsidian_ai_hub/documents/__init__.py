"""Shared document utilities.

Text extraction lives here rather than under ``notebooks`` so Notebook file
uploads and future AI-agent file attachments use the same supported formats,
dependencies, validation, and limits. See
:mod:`obsidian_ai_hub.documents.extraction`.
"""

from .extraction import (
    MAX_DOCX_ENTRIES,
    MAX_DOCX_UNCOMPRESSED_BYTES,
    MAX_EXTRACTED_TEXT_BYTES,
    MAX_FILE_BYTES,
    MAX_PDF_PAGES,
    MAX_PLAIN_TEXT_BYTES,
    DocumentExtractionError,
    ExtractedDocument,
    extract_document,
)

__all__ = [
    "MAX_DOCX_ENTRIES",
    "MAX_DOCX_UNCOMPRESSED_BYTES",
    "MAX_EXTRACTED_TEXT_BYTES",
    "MAX_FILE_BYTES",
    "MAX_PDF_PAGES",
    "MAX_PLAIN_TEXT_BYTES",
    "DocumentExtractionError",
    "ExtractedDocument",
    "extract_document",
]
