"""Shared document text extraction contract (Notebook uploads and future Agent attachments).

Uses small committed PDF fixtures and in-memory DOCX documents. No network or
application database is touched.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest

from obsidian_ai_hub.documents import (
    DocumentExtractionError,
    extract_document,
    extraction,
)

FIXTURES = Path(__file__).parent / "fixtures" / "documents"
MIME_DOCX = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


def _docx_bytes(paragraphs=(), table_rows=()) -> bytes:
    from docx import Document

    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    if table_rows:
        rows = list(table_rows)
        table = document.add_table(rows=len(rows), cols=max(len(r) for r in rows))
        for row_index, row in enumerate(rows):
            for cell_index, value in enumerate(row):
                table.cell(row_index, cell_index).text = value
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def _expect_error(code, *args, **kwargs) -> DocumentExtractionError:
    with pytest.raises(DocumentExtractionError) as excinfo:
        extract_document(*args, **kwargs)
    assert excinfo.value.code == code
    return excinfo.value


def test_txt_and_markdown_are_decoded_and_normalized():
    txt = extract_document(
        "\ufeffline one\r\nline two\rline three".encode("utf-8"),
        filename="notes.txt",
        media_type="text/plain",
    )
    assert txt.format == "txt"
    assert txt.media_type == "text/plain"
    assert txt.text == "line one\nline two\nline three"
    assert txt.metadata["extractor"] == "plain-text"

    md = extract_document(
        "# Heading\n\nalpha-key body".encode("utf-8"),
        filename="notes.md",
        media_type="text/markdown",
    )
    assert md.format == "md"
    assert md.media_type == "text/markdown"
    assert md.text == "# Heading\n\nalpha-key body"

    inferred = extract_document(b"plain body", media_type="text/plain")
    assert inferred.format == "txt"


def test_pdf_text_extraction_and_page_metadata():
    data = (FIXTURES / "sample.pdf").read_bytes()
    extracted = extract_document(
        data, filename="sample.pdf", media_type="application/pdf"
    )

    assert extracted.format == "pdf"
    assert extracted.media_type == "application/pdf"
    assert "Sample PDF source text" in extracted.text
    assert "日本語の本文です。" in extracted.text
    assert "\r" not in extracted.text
    assert extracted.metadata["extractor"] == "pypdfium2"
    assert extracted.metadata["page_count"] == 1
    assert extracted.metadata["text_page_count"] == 1
    assert extracted.metadata["character_count"] == len(extracted.text)


def test_docx_extracts_paragraphs_and_tables_in_document_order():
    from docx import Document

    document = Document()
    document.add_paragraph("first paragraph")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "cell A"
    table.cell(0, 1).text = "cell B"
    document.add_paragraph("last paragraph")
    buf = BytesIO()
    document.save(buf)

    extracted = extract_document(
        buf.getvalue(), filename="paper.docx", media_type=MIME_DOCX
    )

    assert extracted.format == "docx"
    assert extracted.media_type == MIME_DOCX
    assert extracted.text == "first paragraph\n\ncell A\tcell B\n\nlast paragraph"
    assert extracted.metadata["extractor"] == "python-docx"
    assert extracted.metadata["paragraph_count"] == 2
    assert extracted.metadata["table_count"] == 1


def test_blank_and_encrypted_pdfs_have_specific_error_codes():
    blank = (FIXTURES / "blank.pdf").read_bytes()
    _expect_error(
        "ocr_required",
        blank,
        filename="blank.pdf",
        media_type="application/pdf",
    )
    encrypted = (FIXTURES / "encrypted.pdf").read_bytes()
    _expect_error(
        "encrypted_pdf",
        encrypted,
        filename="encrypted.pdf",
        media_type="application/pdf",
    )


def test_validation_rejects_bad_types_magic_and_encoding():
    _expect_error("unsupported_type", b"hello", filename="archive.zip")
    _expect_error("unsupported_type", b"hello", filename="legacy.doc")
    _expect_error("unsupported_type", b"hello", filename="macro.docm")
    _expect_error("empty_file", b"", filename="empty.txt")
    _expect_error("no_extractable_text", b"  \n\n", filename="blank.md")
    _expect_error("invalid_text_encoding", b"\xff\xfe", filename="bad.txt")
    _expect_error("invalid_file", b"text\x00binary", filename="binary.txt")
    _expect_error("invalid_file", b"text", filename="bad\r\nname.txt")
    _expect_error(
        "invalid_file",
        b"%PDF-1.4 broken",
        filename="broken.pdf",
        media_type="application/pdf",
    )
    _expect_error(
        "invalid_file",
        b"%PDF-1.4 is not actually a text file",
        filename="fake.txt",
        media_type="application/pdf",
    )
    _expect_error(
        "invalid_file",
        b"not a pdf",
        filename="fake.pdf",
        media_type="application/pdf",
    )
    _expect_error(
        "invalid_file",
        b"PK\x03\x04 not a real docx",
        filename="fake.docx",
        media_type=MIME_DOCX,
    )
    _expect_error(
        "no_extractable_text",
        _docx_bytes(paragraphs=[""]),
        filename="empty.docx",
        media_type=MIME_DOCX,
    )


def test_limits_are_enforced(monkeypatch):
    _expect_error(
        "file_too_large",
        b"12345",
        filename="small.txt",
        max_bytes=4,
    )
    monkeypatch.setattr(extraction, "MAX_PLAIN_TEXT_BYTES", 4)
    _expect_error("file_too_large", b"12345", filename="small.txt")
    monkeypatch.setattr(extraction, "MAX_PLAIN_TEXT_BYTES", 1024 * 1024)

    monkeypatch.setattr(extraction, "MAX_PDF_PAGES", 0)
    _expect_error(
        "too_many_pages",
        (FIXTURES / "sample.pdf").read_bytes(),
        filename="sample.pdf",
    )

    monkeypatch.setattr(extraction, "MAX_DOCX_UNCOMPRESSED_BYTES", 10)
    _expect_error(
        "file_too_large",
        _docx_bytes(paragraphs=["text"]),
        filename="paper.docx",
    )

    monkeypatch.setattr(extraction, "MAX_PDF_PAGES", 500)
    monkeypatch.setattr(extraction, "MAX_DOCX_UNCOMPRESSED_BYTES", 1024 * 1024)
    monkeypatch.setattr(extraction, "MAX_EXTRACTED_TEXT_BYTES", 5)
    _expect_error("text_too_large", b"123456", filename="long.txt")
    _expect_error(
        "text_too_large",
        (FIXTURES / "sample.pdf").read_bytes(),
        filename="sample.pdf",
    )
    _expect_error(
        "text_too_large",
        _docx_bytes(paragraphs=["more than five bytes"]),
        filename="paper.docx",
    )
