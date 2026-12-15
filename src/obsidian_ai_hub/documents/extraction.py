"""Shared, Notebook-independent document text extraction.

This module is the common extraction contract for user-supplied files. It is
pure with respect to application storage and the network: callers pass bytes
plus the original filename/media type and receive normalized text and
JSON-friendly metadata. Notebook uploaded-file ingest uses it today, and
future Agent conversation attachments can call the same function (and inherit
the same dependency set, allowlist, and limits) without going through the
Notebook domain.

Supported formats:

- ``.txt`` / ``.md`` (``.markdown``): strict UTF-8 text
- ``.pdf``: text-based PDFs via ``pypdfium2`` (PDFium)
- ``.docx``: WordprocessingML via ``python-docx`` (paragraphs and tables in
  document order)

Scanned/image-only PDFs are rejected with ``ocr_required`` instead of silently
producing an empty body. Legacy ``.doc``, macro-enabled ``.docm``, and other
formats are rejected with ``unsupported_type``.
"""

from __future__ import annotations

import io
import re
import threading
import zipfile
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError as MetadataNotFoundError
from importlib.metadata import version as package_version
from pathlib import PurePosixPath
from typing import Any

#: Hard upper bound for one uploaded file before format-specific limits.
MAX_FILE_BYTES = 20 * 1024 * 1024
#: Upper bound for plain text / Markdown inputs.
MAX_PLAIN_TEXT_BYTES = 2 * 1024 * 1024
#: Upper bound for extracted full-text UTF-8 bytes.
MAX_EXTRACTED_TEXT_BYTES = 5 * 1024 * 1024
#: PDF page limit.
MAX_PDF_PAGES = 500
#: DOCX archive guardrails (zip bomb protection).
MAX_DOCX_ENTRIES = 5000
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

_MIME_TXT = "text/plain"
_MIME_MD = "text/markdown"
_MIME_PDF = "application/pdf"
_MIME_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_FORMAT_CONFIG: dict[str, dict[str, Any]] = {
    "txt": {
        "extensions": {".txt"},
        "media_types": {_MIME_TXT},
        "result_media_type": _MIME_TXT,
    },
    "md": {
        "extensions": {".md", ".markdown"},
        "media_types": {_MIME_MD, "text/x-markdown", _MIME_TXT},
        "result_media_type": _MIME_MD,
    },
    "pdf": {
        "extensions": {".pdf"},
        "media_types": {_MIME_PDF},
        "result_media_type": _MIME_PDF,
    },
    "docx": {
        "extensions": {".docx"},
        "media_types": {_MIME_DOCX},
        "result_media_type": _MIME_DOCX,
    },
}
_EXTENSION_TO_FORMAT: dict[str, str] = {
    ext: fmt
    for fmt, config in _FORMAT_CONFIG.items()
    for ext in config["extensions"]
}
_GENERIC_MEDIA_TYPES = frozenset(
    {"", "application/octet-stream", "binary/octet-stream"}
)
# Only media types that unambiguously identify one format are used when a
# filename has no extension (e.g. an attachment name supplied by a client).
_MEDIA_TYPE_TO_FORMAT: dict[str, str] = {
    _MIME_PDF: "pdf",
    _MIME_DOCX: "docx",
    _MIME_MD: "md",
    "text/x-markdown": "md",
    _MIME_TXT: "txt",
}
_ALLOWED_DOCX_COMPRESSION = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_MAX_MEDIA_TYPE_CHARS = 255

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FILENAME_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")

#: PDFium is not thread-safe; FastAPI may extract multiple uploads in worker
#: threads at once, so all PDFium calls are serialized behind this lock.
_PDFIUM_LOCK = threading.Lock()


class DocumentExtractionError(ValueError):
    """A user-supplied file failed validation or text extraction."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class ExtractedDocument:
    """Normalized text plus provenance-safe extraction metadata."""

    text: str
    format: str
    media_type: str
    metadata: dict[str, Any] = field(default_factory=dict)


def _package_version(name: str) -> str:
    try:
        return package_version(name)
    except MetadataNotFoundError:
        return "unknown"


def _base_filename(filename: str | None) -> str:
    if filename is None:
        return ""
    if not isinstance(filename, str):
        raise TypeError("filename must be a string or None")
    # Clients may send a Windows or POSIX path; only the basename is metadata.
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if _FILENAME_CONTROL_CHARS_RE.search(base):
        raise DocumentExtractionError(
            "invalid_file", "filename contains control characters"
        )
    if len(base) > 255:
        base = base[:255]
    return base


def _normalize_declared_media_type(media_type: str | None) -> str:
    if media_type is None:
        return ""
    if not isinstance(media_type, str):
        raise DocumentExtractionError("invalid_file", "media_type must be a string")
    if (
        len(media_type) > _MAX_MEDIA_TYPE_CHARS
        or _FILENAME_CONTROL_CHARS_RE.search(media_type)
    ):
        raise DocumentExtractionError("invalid_file", "invalid media_type")
    return media_type.split(";", 1)[0].strip().lower()


def _detect_format(
    filename: str, media_type: str | None
) -> tuple[str, str, str]:
    declared = _normalize_declared_media_type(media_type)
    suffix = PurePosixPath(filename).suffix.lower() if filename else ""
    fmt: str | None = None
    if suffix:
        fmt = _EXTENSION_TO_FORMAT.get(suffix)
        if fmt is None:
            raise DocumentExtractionError(
                "unsupported_type",
                f"unsupported file extension: {suffix}",
            )
    else:
        fmt = _MEDIA_TYPE_TO_FORMAT.get(declared) if declared else None
        if fmt is None:
            raise DocumentExtractionError(
                "unsupported_type",
                "supported formats are .txt, .md, .pdf, and .docx",
            )
    allowed_mimes = _FORMAT_CONFIG[fmt]["media_types"]
    if declared not in _GENERIC_MEDIA_TYPES and declared not in allowed_mimes:
        raise DocumentExtractionError(
            "invalid_file",
            f"media type {declared!r} does not match {fmt}",
        )
    return fmt, str(_FORMAT_CONFIG[fmt]["result_media_type"]), declared


def _normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS_RE.sub("", text)
    return text.strip()


def _extract_plain(data: bytes) -> tuple[str, dict[str, Any]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError(
            "invalid_text_encoding", "text files must be valid UTF-8"
        ) from exc
    if _CONTROL_CHARS_RE.search(text):
        raise DocumentExtractionError(
            "invalid_file", "text file contains binary control characters"
        )
    return text, {"extractor": "plain-text", "extractor_version": "1"}


def _validate_docx_archive(data: bytes) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise DocumentExtractionError("invalid_file", "DOCX is not a ZIP archive")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise DocumentExtractionError(
                    "file_too_large",
                    f"DOCX contains too many entries (limit {MAX_DOCX_ENTRIES})",
                )
            names: set[str] = set()
            total_uncompressed = 0
            for info in infos:
                names.add(info.filename)
                if info.flag_bits & 0x1:
                    raise DocumentExtractionError(
                        "invalid_file", "encrypted DOCX archives are not supported"
                    )
                if info.compress_type not in _ALLOWED_DOCX_COMPRESSION:
                    raise DocumentExtractionError(
                        "invalid_file", "unsupported DOCX compression method"
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise DocumentExtractionError(
                        "file_too_large",
                        "DOCX uncompressed size exceeds the limit",
                    )
            if (
                "[Content_Types].xml" not in names
                or "word/document.xml" not in names
            ):
                raise DocumentExtractionError(
                    "invalid_file", "file is not a valid DOCX document"
                )
    except zipfile.BadZipFile as exc:
        raise DocumentExtractionError("invalid_file", "DOCX is not a valid ZIP") from exc


def _extract_docx(data: bytes) -> tuple[str, dict[str, Any]]:
    # Import lazily so plain/PDF paths do not load lxml/document classes.
    from docx import Document
    from docx.opc.exceptions import OpcError, PackageNotFoundError
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from lxml.etree import XMLSyntaxError

    try:
        _validate_docx_archive(data)
        document = Document(io.BytesIO(data))
        blocks: list[str] = []
        paragraph_count = 0
        table_count = 0
        total_text_bytes = 0
        for block in document.iter_inner_content():
            block_text: str | None = None
            if isinstance(block, Paragraph):
                text = block.text.strip()
                if text:
                    block_text = text
                    paragraph_count += 1
            elif isinstance(block, Table):
                rows: list[str] = []
                for row in block.rows:
                    cells = [" ".join(cell.text.split()).strip() for cell in row.cells]
                    if any(cells):
                        rows.append("\t".join(cells))
                if rows:
                    block_text = "\n".join(rows)
                    table_count += 1
            if block_text is not None:
                blocks.append(block_text)
                # Track the joined UTF-8 size incrementally so a small
                # compressed DOCX cannot expand into an unbounded string.
                total_text_bytes += len(block_text.encode("utf-8")) + 2
                if total_text_bytes > MAX_EXTRACTED_TEXT_BYTES:
                    raise DocumentExtractionError(
                        "text_too_large",
                        "extracted text exceeds the UTF-8 size limit",
                    )
        text = "\n\n".join(blocks)
    except DocumentExtractionError:
        raise
    except (
        PackageNotFoundError,
        OpcError,
        XMLSyntaxError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        NotImplementedError,
        KeyError,
        ValueError,
    ) as exc:
        raise DocumentExtractionError(
            "invalid_file", "DOCX could not be parsed"
        ) from exc
    return text, {
        "extractor": "python-docx",
        "extractor_version": _package_version("python-docx"),
        "paragraph_count": paragraph_count,
        "table_count": table_count,
    }


def _extract_pdf(data: bytes) -> tuple[str, dict[str, Any]]:
    with _PDFIUM_LOCK:
        return _extract_pdf_locked(data)


def _extract_pdf_locked(data: bytes) -> tuple[str, dict[str, Any]]:
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        message = str(exc)
        if "password" in message.lower():
            raise DocumentExtractionError(
                "encrypted_pdf", "password-protected PDFs are not supported"
            ) from exc
        raise DocumentExtractionError(
            "invalid_file", "PDF could not be opened"
        ) from exc
    try:
        page_count = len(document)
        if page_count == 0:
            raise DocumentExtractionError("invalid_file", "PDF has no pages")
        if page_count > MAX_PDF_PAGES:
            raise DocumentExtractionError(
                "too_many_pages",
                f"PDF has {page_count} pages; limit is {MAX_PDF_PAGES}",
            )
        pages: list[str] = []
        total_text_bytes = 0
        for index in range(page_count):
            page = document[index]
            try:
                textpage = page.get_textpage()
                try:
                    raw = textpage.get_text_range() or ""
                finally:
                    textpage.close()
            finally:
                page.close()
            cleaned = raw.strip()
            if cleaned:
                pages.append(cleaned)
                total_text_bytes += len(cleaned.encode("utf-8")) + 2
                if total_text_bytes > MAX_EXTRACTED_TEXT_BYTES:
                    raise DocumentExtractionError(
                        "text_too_large",
                        "extracted text exceeds the UTF-8 size limit",
                    )
        text = "\n\n".join(pages)
    except pdfium.PdfiumError as exc:
        raise DocumentExtractionError(
            "invalid_file", "PDF text extraction failed"
        ) from exc
    finally:
        document.close()
    return text, {
        "extractor": "pypdfium2",
        "extractor_version": _package_version("pypdfium2"),
        "page_count": page_count,
        "text_page_count": len(pages),
    }


def extract_document(
    data: bytes,
    *,
    filename: str | None = None,
    media_type: str | None = None,
    max_bytes: int | None = None,
) -> ExtractedDocument:
    """Extract normalized text from a supported document byte payload.

    The function is storage-free and network-free so Notebook uploads and
    future Agent attachments can share it directly. ``DocumentExtractionError``
    carries a stable machine-readable ``code``; the original bytes are never
    modified and no filesystem path is read or written here.
    """
    if isinstance(data, str) or not isinstance(data, (bytes, bytearray)):
        raise TypeError("data must be bytes")
    payload = bytes(data)
    cap = MAX_FILE_BYTES if max_bytes is None else max_bytes
    if isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if not payload:
        raise DocumentExtractionError("empty_file", "file is empty")
    if len(payload) > cap:
        raise DocumentExtractionError(
            "file_too_large", f"file is {len(payload)} bytes; limit is {cap}"
        )

    base_name = _base_filename(filename)
    fmt, result_media_type, declared_media_type = _detect_format(
        base_name, media_type
    )

    if fmt in ("txt", "md"):
        if len(payload) > MAX_PLAIN_TEXT_BYTES:
            raise DocumentExtractionError(
                "file_too_large",
                f"text file is {len(payload)} bytes; "
                f"limit is {MAX_PLAIN_TEXT_BYTES}",
            )
        text, metadata = _extract_plain(payload)
    elif fmt == "pdf":
        if b"%PDF-" not in payload[:1024]:
            raise DocumentExtractionError(
                "invalid_file", "PDF signature was not found"
            )
        text, metadata = _extract_pdf(payload)
    else:
        text, metadata = _extract_docx(payload)

    normalized = _normalize_text(text)
    if not normalized:
        if fmt == "pdf":
            raise DocumentExtractionError(
                "ocr_required",
                "PDF has no extractable text (scanned PDFs are not supported yet)",
            )
        raise DocumentExtractionError(
            "no_extractable_text", "document has no extractable text"
        )
    if len(normalized.encode("utf-8")) > MAX_EXTRACTED_TEXT_BYTES:
        raise DocumentExtractionError(
            "text_too_large",
            "extracted text exceeds the UTF-8 size limit",
        )
    metadata = {
        **metadata,
        "format": fmt,
        "original_filename": base_name or None,
        "declared_media_type": declared_media_type or None,
        "character_count": len(normalized),
    }
    return ExtractedDocument(
        text=normalized,
        format=fmt,
        media_type=result_media_type,
        metadata=metadata,
    )
