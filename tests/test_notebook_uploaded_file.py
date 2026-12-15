"""Notebook uploaded-file Source ingest (Phase C).

Drives the real FastAPI multipart endpoint against the isolated SQLite DB,
content store, and shared document extraction module. PDF fixtures are small
committed files; DOCX is generated in memory with python-docx.
"""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import notebook_context
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.documents import extraction
from obsidian_ai_hub.notebooks import content_store, fetch, notebook_index, passages
from obsidian_ai_hub.retrieval import service as retrieval_service
from obsidian_ai_hub.retrieval.service import reset_embedder_cache
from obsidian_ai_hub.web import app as web_app
from obsidian_ai_hub.web.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "documents"
MIME_DOCX = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


@pytest.fixture
def client(api_token):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


@pytest.fixture
def no_embedder(monkeypatch):
    monkeypatch.setattr(
        retrieval_service, "get_embedder_for_model", lambda model: None
    )
    reset_embedder_cache()
    yield
    reset_embedder_cache()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_notebook(client, token, name="講演準備") -> str:
    response = client.post(
        "/api/v1/notebooks", json={"name": name}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]["notebook_id"]


def _docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph("alpha-key DOCX の本文段落です。")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "表のセルA"
    table.cell(0, 1).text = "表のセルB"
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def _upload(
    client,
    token,
    notebook_id,
    filename: str,
    data: bytes,
    *,
    content_type: str = "application/octet-stream",
    **form,
):
    return client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/upload",
        files={"file": (filename, data, content_type)},
        data=form,
        headers=_auth(token),
    )


def _stored_blobs() -> list[bytes]:
    root = content_store.content_root()
    if not root.exists():
        return []
    return [path.read_bytes() for path in root.rglob("*") if path.is_file()]


def test_upload_docx_and_pdf_ingest_full_text_with_provenance(
    client, api_token, no_embedder
):
    notebook_id = _create_notebook(client, api_token)
    docx_payload = _docx_bytes()

    docx_response = _upload(
        client,
        api_token,
        notebook_id,
        "talk.docx",
        docx_payload,
        content_type=MIME_DOCX,
        title="DOCX資料",
        context_policy="retrievable",
    )
    assert docx_response.status_code == 201, docx_response.text
    docx_body = docx_response.json()
    source = docx_body["source"]
    representation = docx_body["representation"]
    membership = docx_body["notebook_source"]

    assert source["provider_kind"] == "uploaded_file"
    assert source["canonical_key"] == hashlib.sha256(docx_payload).hexdigest()
    assert source["normalized_url"] is None
    assert source["title"] == "DOCX資料"
    assert representation["kind"] == "full_text"
    assert representation["status"] == "ready"
    assert membership["context_policy"] == "retrievable"
    rep_id = representation["representation_id"]
    assert passages.count_passages(rep_id) >= 1

    pdf_payload = (FIXTURES / "sample.pdf").read_bytes()
    pdf_response = _upload(
        client,
        api_token,
        notebook_id,
        "sample.pdf",
        pdf_payload,
        content_type="application/pdf",
        context_policy="manual",
    )
    assert pdf_response.status_code == 201, pdf_response.text
    pdf_body = pdf_response.json()
    assert pdf_body["source"]["provider_kind"] == "uploaded_file"
    assert pdf_body["source"]["title"] == "sample.pdf"
    assert pdf_body["representation"]["status"] == "ready"

    detail = client.get(
        f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token)
    ).json()
    items = {item["source"]["title"]: item for item in detail["sources"]}
    docx_item = items["DOCX資料"]
    assert docx_item["representation"]["representation_id"] == rep_id
    assert docx_item["capabilities"] == {
        "search": False,
        "fetch": False,
        "ingest": True,
    }

    conn = get_db_connection()
    try:
        source_row = conn.execute(
            "SELECT metadata_json FROM sources WHERE source_id = ?",
            (source["source_id"],),
        ).fetchone()
        rep_row = conn.execute(
            "SELECT provider_metadata FROM source_representations "
            "WHERE representation_id = ?",
            (rep_id,),
        ).fetchone()
    finally:
        conn.close()
    source_meta = json.loads(source_row["metadata_json"])
    rep_meta = json.loads(rep_row["provider_metadata"])
    assert source_meta["original_filename"] == "talk.docx"
    assert source_meta["original_media_type"] == MIME_DOCX
    assert source_meta["normalized_media_type"] == MIME_DOCX
    assert source_meta["original_content_hash"] == source["canonical_key"]
    assert source_meta["extracted_format"] == "docx"
    assert rep_meta["origin"] == "uploaded_file"
    assert rep_meta["extraction"]["extractor"] == "python-docx"
    assert rep_meta["extraction"]["table_count"] == 1
    assert rep_meta["original_content_rel_path"] == source_meta[
        "original_content_rel_path"
    ]

    md_response = _upload(
        client,
        api_token,
        notebook_id,
        "notes.md",
        b"# markdown body",
        content_type="text/plain",
    )
    assert md_response.status_code == 201, md_response.text
    conn = get_db_connection()
    try:
        md_meta_row = conn.execute(
            "SELECT metadata_json FROM sources WHERE source_id = ?",
            (md_response.json()["source"]["source_id"],),
        ).fetchone()
    finally:
        conn.close()
    md_meta = json.loads(md_meta_row["metadata_json"])
    assert md_meta["original_media_type"] == "text/plain"
    assert md_meta["normalized_media_type"] == "text/markdown"

    blobs = _stored_blobs()
    assert docx_payload in blobs
    assert pdf_payload in blobs
    assert any(b"alpha-key DOCX" in blob for blob in blobs)

    found = notebook_index.search_notebook_passages(notebook_id, "alpha-key")
    assert any("alpha-key DOCX" in item["text"] for item in found["items"])

    block = notebook_context.build_source_block(
        [
            {
                "kind": "notebook_source",
                "notebook_source_id": membership["notebook_source_id"],
                "representation_id": rep_id,
            }
        ],
        notebook_id=notebook_id,
    )
    assert "alpha-key DOCX の本文段落です。" in block

    with pytest.raises(fetch.FetchValidationError) as excinfo:
        fetch.enqueue_fetch(source["source_id"])
    assert excinfo.value.code == "provider_unsupported"


def test_upload_is_idempotent_per_file_content_and_shared_across_notebooks(
    client, api_token, no_embedder
):
    first_notebook = _create_notebook(client, api_token, name="A")
    second_notebook = _create_notebook(client, api_token, name="B")
    payload = _docx_bytes()

    first = _upload(
        client,
        api_token,
        first_notebook,
        "first.docx",
        payload,
        content_type=MIME_DOCX,
        title="資料",
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    again = _upload(
        client,
        api_token,
        first_notebook,
        "renamed.docx",
        payload,
        content_type=MIME_DOCX,
        title="別題名",
    ).json()
    other = _upload(
        client,
        api_token,
        second_notebook,
        "copy.docx",
        payload,
        content_type=MIME_DOCX,
    ).json()

    assert again["source"]["source_id"] == first_body["source"]["source_id"]
    assert (
        again["representation"]["representation_id"]
        == first_body["representation"]["representation_id"]
    )
    assert (
        again["notebook_source"]["notebook_source_id"]
        == first_body["notebook_source"]["notebook_source_id"]
    )
    assert other["source"]["source_id"] == first_body["source"]["source_id"]
    assert (
        other["representation"]["representation_id"]
        == first_body["representation"]["representation_id"]
    )
    assert (
        other["notebook_source"]["notebook_source_id"]
        != first_body["notebook_source"]["notebook_source_id"]
    )
    assert other["source"]["title"] == "資料"

    txt_a = _upload(
        client, api_token, first_notebook, "a.txt", b"alpha-key text A"
    ).json()
    txt_b = _upload(
        client, api_token, first_notebook, "b.txt", b"alpha-key text B"
    ).json()
    assert txt_a["source"]["source_id"] != txt_b["source"]["source_id"]


def test_upload_rejects_invalid_files_before_writing(
    client, api_token, monkeypatch
):
    notebook_id = _create_notebook(client, api_token)

    cases = [
        ("archive.zip", b"PK\x03\x04", "application/zip", "unsupported_type"),
        ("legacy.doc", b"legacy", "application/msword", "unsupported_type"),
        (
            "blank.pdf",
            (FIXTURES / "blank.pdf").read_bytes(),
            "application/pdf",
            "ocr_required",
        ),
        (
            "encrypted.pdf",
            (FIXTURES / "encrypted.pdf").read_bytes(),
            "application/pdf",
            "encrypted_pdf",
        ),
        (
            "fake.docx",
            b"PK\x03\x04 broken",
            MIME_DOCX,
            "invalid_file",
        ),
        ("empty.txt", b"", "text/plain", "empty_file"),
    ]
    for filename, data, mime, code in cases:
        response = _upload(
            client, api_token, notebook_id, filename, data, content_type=mime
        )
        assert response.status_code == 422, (filename, response.text)
        assert code in response.json()["detail"]

    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
        ).json()["items"]
        == []
    )
    assert _stored_blobs() == []

    bad_policy = _upload(
        client,
        api_token,
        notebook_id,
        "note.txt",
        b"text",
        content_type="text/plain",
        context_policy="pinned",
    )
    assert bad_policy.status_code == 400

    assert (
        _upload(
            client, api_token, "nb_missing", "note.txt", b"text"
        ).status_code
        == 404
    )

    client.post(
        f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token)
    )
    assert (
        _upload(
            client, api_token, notebook_id, "note.txt", b"text"
        ).status_code
        == 409
    )


def test_upload_api_enforces_file_size_cap(client, api_token, monkeypatch):
    notebook_id = _create_notebook(client, api_token)
    monkeypatch.setattr(extraction, "MAX_FILE_BYTES", 8)
    response = _upload(
        client,
        api_token,
        notebook_id,
        "big.txt",
        b"123456789",
        content_type="text/plain",
    )
    assert response.status_code == 422
    assert "file_too_large" in response.json()["detail"]
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
        ).json()["items"]
        == []
    )


def test_upload_body_middleware_rejects_oversized_request(
    client, api_token, monkeypatch
):
    notebook_id = _create_notebook(client, api_token)
    monkeypatch.setattr(extraction, "MAX_FILE_BYTES", 8)
    monkeypatch.setattr(web_app, "_MULTIPART_OVERHEAD_BYTES", 0)
    response = _upload(
        client,
        api_token,
        notebook_id,
        "big.txt",
        b"123456789",
        content_type="text/plain",
    )
    assert response.status_code == 413
    assert "file_too_large" in response.json()["detail"]
    assert (
        client.get(
            f"/api/v1/notebooks/{notebook_id}/sources", headers=_auth(api_token)
        ).json()["items"]
        == []
    )
