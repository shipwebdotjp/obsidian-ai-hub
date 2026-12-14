"""Full-text fetch jobs for Notebook sources (plan Phase 5 items 1-2).

All tests use the isolated per-test SQLite DB and content store from
``tests/conftest.py``; loaders are injected fakes and never touch the network.
"""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

import pytest

from obsidian_ai_hub import database
from obsidian_ai_hub.notebooks import content_store, fetch, ids, representations, store
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.notebooks.vectorsearch_source import VectorSearchProvider
from obsidian_ai_hub.utils import config as app_config

BASE_URL = "https://wol.jw.org/ja/wol/d/r7/lp-j"
SOURCE_URL = f"{BASE_URL}/2026001"


@pytest.fixture
def source() -> dict:
    return store.add_source(
        "vectorsearch",
        "2026001",
        normalized_url=SOURCE_URL,
        title="祈りを学ぶ",
        language="ja",
        metadata={"docid": "2026001", "collection": "wol-ja"},
    )


def _add_ready_full_text(
    source_id: str,
    payload: bytes = b"old full text",
    *,
    created_at: str = "2026-01-01T00:00:00+00:00",
) -> str:
    digest = hashlib.sha256(payload).hexdigest()
    representation_id = ids.new_representation_id()
    conn = database.get_db_connection()
    try:
        representations.create_representation(
            conn,
            representation_id=representation_id,
            source_id=source_id,
            kind="full_text",
            status=representations.STATUS_READY,
            content_hash=digest,
            content_rel_path=content_store.content_relative_path(digest),
            fetched_at=created_at,
            created_at=created_at,
        )
        conn.commit()
    finally:
        conn.close()
    return representation_id


def _stored_files() -> list[Path]:
    root = Path(app_config.CONTENT_STORE_ROOT)
    if not root.exists():
        return []
    return [path for path in root.rglob("*") if path.is_file()]


def test_enqueue_is_idempotent_while_active(source):
    first = fetch.enqueue_fetch(source["source_id"], actor="human")
    second = fetch.enqueue_fetch(source["source_id"])

    assert first["job_id"].startswith("ftch_")
    assert first["status"] == "queued"
    assert first["source_id"] == source["source_id"]
    assert second == first

    conn = database.get_db_connection()
    try:
        jobs = conn.execute(
            "SELECT COUNT(*) FROM notebook_fetch_jobs WHERE source_id = ?",
            (source["source_id"],),
        ).fetchone()[0]
        reps = representations.list_representations(conn, source["source_id"])
    finally:
        conn.close()
    assert jobs == 1
    assert len(reps) == 1
    assert reps[0]["representation_kind"] == "full_text"
    assert reps[0]["fetch_status"] == "pending"
    assert reps[0]["provider_metadata"]["requested_by"] == "human"


def test_enqueue_validates_source_and_provider():
    with pytest.raises(FileNotFoundError):
        fetch.enqueue_fetch("src_missing")

    manual = store.add_source(
        "manual",
        "https://example.test/note",
        normalized_url="https://example.test/note",
        title="manual",
    )
    with pytest.raises(fetch.FetchValidationError) as excinfo:
        fetch.enqueue_fetch(manual["source_id"])
    assert excinfo.value.code == "provider_unsupported"


def test_run_fetch_success_publishes_ready_and_supersedes_old(source):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])
    seen: dict = {}
    during_loader: dict = {}

    def loader(candidate: SourceCandidate) -> bytes:
        seen["candidate"] = candidate
        conn = database.get_db_connection()
        try:
            during_loader.update(
                representations.build_progress(conn, source["source_id"])
            )
        finally:
            conn.close()
        return b"<html><body><p>new full text</p></body></html>"

    result = fetch.run_fetch(job["job_id"], loader=loader)

    assert isinstance(seen["candidate"], SourceCandidate)
    assert seen["candidate"].canonical_key == "2026001"
    assert seen["candidate"].normalized_url == SOURCE_URL
    assert seen["candidate"].raw_metadata["docid"] == "2026001"
    assert during_loader["state"] == "fetching"
    assert during_loader["in_progress"] is True

    assert result["status"] == "done"
    assert result["error"] is None

    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
        old = representations.get_representation(conn, old_id)
    finally:
        conn.close()

    assert old["fetch_status"] == "superseded"
    assert progress["state"] == "ready"
    assert progress["in_progress"] is False
    assert progress["ready_representation_id"] != old_id
    latest = progress["latest_representation"]
    assert latest["representation_id"] == progress["ready_representation_id"]
    assert latest["representation_kind"] == "full_text"
    assert latest["fetch_status"] == "ready"
    assert latest["content_hash"] == hashlib.sha256(
        b"<html><body><p>new full text</p></body></html>"
    ).hexdigest()
    stored_path = Path(app_config.CONTENT_STORE_ROOT) / latest["content_rel_path"]
    assert stored_path.read_bytes() == (
        b"<html><body><p>new full text</p></body></html>"
    )


def test_successful_refetch_creates_new_version_and_job(source):
    first_job = fetch.enqueue_fetch(source["source_id"])
    first = fetch.run_fetch(
        first_job["job_id"], loader=lambda candidate: b"first body"
    )
    second_job = fetch.enqueue_fetch(source["source_id"])

    assert first["status"] == "done"
    assert second_job["job_id"] != first_job["job_id"]
    second = fetch.run_fetch(
        second_job["job_id"], loader=lambda candidate: b"second body"
    )

    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()

    assert second["status"] == "done"
    assert progress["state"] == "ready"
    statuses = {
        row["representation_id"]: row["fetch_status"]
        for row in progress["representations"]
    }
    assert sorted(statuses.values()) == ["ready", "superseded"]
    assert (
        progress["ready_representation_id"]
        == progress["latest_representation"]["representation_id"]
    )


def test_oversize_failure_keeps_old_ready_searchable(source):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(
        job["job_id"],
        loader=lambda candidate: b"x" * (fetch.MAX_FETCH_BYTES + 1),
    )

    assert result["status"] == "failed"
    assert "content_too_large" in result["error"]

    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()

    assert progress["state"] == "failed"
    assert progress["in_progress"] is False
    assert progress["ready_representation_id"] == old_id
    assert progress["latest_representation"]["fetch_status"] == "failed"
    assert progress["latest_representation"]["error"]["code"] == "content_too_large"
    assert _stored_files() == []

    retry = fetch.enqueue_fetch(source["source_id"])
    assert retry["job_id"] != job["job_id"]
    assert retry["status"] == "queued"


def test_allowlist_failure_keeps_old_ready_searchable(source):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(
        job["job_id"],
        loader=lambda candidate: b"body",
        allowed_url_prefixes=("https://allowed.example",),
    )

    assert result["status"] == "failed"
    assert "url_not_allowed" in result["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["ready_representation_id"] == old_id
    assert progress["latest_representation"]["error"]["code"] == "url_not_allowed"


def test_allowlist_accepts_matching_prefix(source):
    job = fetch.enqueue_fetch(source["source_id"])
    result = fetch.run_fetch(
        job["job_id"],
        loader=lambda candidate: b"body",
        allowed_url_prefixes=("https://wol.jw.org/ja/wol/d",),
    )
    assert result["status"] == "done"


@pytest.mark.parametrize(
    "traversal_url",
    [
        "https://allowed.example/base/../secret",
        "https://allowed.example/base/%2e%2e/secret",
        "https://allowed.example/base/%252e%252e/secret",
        "https://allowed.example/base/./secret",
        "https://allowed.example/base/%5c..%5csecret",
        "https://allowed.example/base/foo%0d%0aX-Injected:%20x",
        "https://allowed.example/base/foo%00.txt",
    ],
)
def test_allowlist_rejects_path_traversal(traversal_url):
    source = store.add_source(
        "vectorsearch",
        "2026004",
        normalized_url=traversal_url,
        metadata={"docid": "2026004"},
    )
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(
        job["job_id"],
        loader=lambda candidate: b"body",
        allowed_url_prefixes=("https://allowed.example/base",),
    )

    assert result["status"] == "failed"
    assert "url_not_allowed" in result["error"]


def test_max_bytes_cannot_exceed_hard_cap(source):
    job = fetch.enqueue_fetch(source["source_id"])
    with pytest.raises(ValueError):
        fetch.run_fetch(
            job["job_id"],
            loader=lambda candidate: b"body",
            max_bytes=fetch.MAX_FETCH_BYTES + 1,
        )
    # The rejected call did not claim/consume the queued job.
    assert fetch.get_fetch_job(job["job_id"])["status"] == "queued"


def test_non_http_source_url_is_rejected_keeping_old_ready():
    source = store.add_source(
        "vectorsearch",
        "2026002",
        normalized_url="file:///etc/passwd",
        metadata={"docid": "2026002"},
    )
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(job["job_id"], loader=lambda candidate: b"body")

    assert result["status"] == "failed"
    assert "url_not_allowed" in result["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["ready_representation_id"] == old_id


def test_canonical_key_mismatch_keeps_old_ready(source):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(
        job["job_id"],
        loader=lambda candidate: fetch.FetchedDocument(
            canonical_key="9999999", content=b"wrong document"
        ),
    )

    assert result["status"] == "failed"
    assert "canonical_key_mismatch" in result["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["ready_representation_id"] == old_id
    assert (
        progress["latest_representation"]["error"]["code"]
        == "canonical_key_mismatch"
    )


def test_stored_metadata_docid_mismatch_is_rejected():
    source = store.add_source(
        "vectorsearch",
        "2026003",
        normalized_url=f"{BASE_URL}/2026003",
        metadata={"docid": "2026999"},
    )
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(job["job_id"], loader=lambda candidate: b"body")

    assert result["status"] == "failed"
    assert "canonical_key_mismatch" in result["error"]


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b"", "empty_content"),
        (b"   \n\t", "empty_content"),
        (b"\xff\xfe\xfd", "invalid_text_encoding"),
        (b"text\x00with nul", "invalid_content_type"),
    ],
)
def test_invalid_content_failure_keeps_old_ready(source, payload, code):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(job["job_id"], loader=lambda candidate: payload)

    assert result["status"] == "failed"
    assert code in result["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["ready_representation_id"] == old_id
    assert progress["latest_representation"]["error"]["code"] == code


def test_loader_exception_fails_job_and_keeps_old_ready(source):
    old_id = _add_ready_full_text(source["source_id"])
    job = fetch.enqueue_fetch(source["source_id"])

    def failing_loader(candidate):
        raise RuntimeError("provider unavailable")

    result = fetch.run_fetch(job["job_id"], loader=failing_loader)

    assert result["status"] == "failed"
    assert "provider_fetch_failed" in result["error"]
    assert "provider unavailable" in result["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["ready_representation_id"] == old_id


def test_concurrent_run_fetch_has_single_winner(source):
    job = fetch.enqueue_fetch(source["source_id"])
    start = threading.Barrier(3)
    calls: list[str] = []
    results: list[dict] = []

    def loader(candidate: SourceCandidate) -> bytes:
        calls.append(candidate.canonical_key)
        time.sleep(0.25)
        return b"winner body"

    def worker() -> None:
        start.wait()
        results.append(fetch.run_fetch(job["job_id"], loader=loader))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    start.wait()
    for thread in threads:
        thread.join(timeout=10)

    assert len(calls) == 1
    assert len(results) == 2
    final = fetch.get_fetch_job(job["job_id"])
    assert final["status"] == "done"
    assert {result["status"] for result in results} <= {"running", "done"}
    assert "done" in {result["status"] for result in results}

    # Running a completed job again is a no-op and never invokes the loader.
    again = fetch.run_fetch(job["job_id"], loader=loader)
    assert again["status"] == "done"
    assert len(calls) == 1

    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["state"] == "ready"
    assert progress["latest_representation"]["content_hash"] == hashlib.sha256(
        b"winner body"
    ).hexdigest()


def test_run_fetch_rejects_unknown_job():
    with pytest.raises(FileNotFoundError):
        fetch.run_fetch("ftch_missing", loader=lambda candidate: b"body")
    assert fetch.get_fetch_job("ftch_missing") is None


def test_vectorsearch_fetch_full_text_uses_injected_loader():
    provider = VectorSearchProvider(
        base_url=BASE_URL,
        fetch_loader=lambda source: b"<html>full text</html>",
    )
    candidate = provider.resolve("2026001")

    assert provider.fetch_full_text(candidate) == b"<html>full text</html>"

    with pytest.raises(NotImplementedError):
        VectorSearchProvider(base_url=BASE_URL).fetch_full_text(candidate)

    mismatched = SourceCandidate(
        provider_kind="vectorsearch",
        canonical_key="2026001",
        normalized_url=f"{BASE_URL}/9999999",
    )
    with pytest.raises(ValueError):
        provider.fetch_full_text(mismatched)

    wrong_docid = SourceCandidate(
        provider_kind="vectorsearch",
        canonical_key="2026001",
        normalized_url=SOURCE_URL,
        raw_metadata={"docid": "9999999"},
    )
    with pytest.raises(ValueError):
        provider.fetch_full_text(wrong_docid)

    missing_url = SourceCandidate(
        provider_kind="vectorsearch",
        canonical_key="2026001",
        normalized_url="",
    )
    with pytest.raises(ValueError):
        provider.fetch_full_text(missing_url)


def test_run_fetch_can_use_provider_fetch_full_text_as_loader(source):
    provider = VectorSearchProvider(
        base_url=BASE_URL,
        fetch_loader=lambda candidate: b"provider full text",
    )
    job = fetch.enqueue_fetch(source["source_id"])

    result = fetch.run_fetch(job["job_id"], loader=provider.fetch_full_text)

    assert result["status"] == "done"


def test_recover_stale_fetches_releases_active_guard(source):
    job = fetch.enqueue_fetch(source["source_id"])
    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE notebook_fetch_jobs SET status = ? WHERE job_id = ?",
            ("running", job["job_id"]),
        )
        representations.claim_for_fetch(conn, representations.list_representations(
            conn, source["source_id"]
        )[0]["representation_id"])
        conn.commit()
    finally:
        conn.close()

    # A fresh running job is not touched by recovery.
    assert fetch.recover_stale_fetches(older_than_seconds=300) == 0
    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE notebook_fetch_jobs SET updated_at = ? WHERE job_id = ?",
            ("2020-01-01T00:00:00.000000+00:00", job["job_id"]),
        )
        conn.commit()
    finally:
        conn.close()
    recovered = fetch.recover_stale_fetches(older_than_seconds=0)
    assert recovered == 1

    failed = fetch.get_fetch_job(job["job_id"])
    assert failed["status"] == "failed"
    assert "fetch_interrupted" in failed["error"]
    conn = database.get_db_connection()
    try:
        progress = representations.build_progress(conn, source["source_id"])
    finally:
        conn.close()
    assert progress["state"] == "failed"
    assert progress["in_progress"] is False

    retry = fetch.enqueue_fetch(source["source_id"])
    assert retry["job_id"] != job["job_id"]


def test_heartbeat_fetch_job_keeps_running_lease(source):
    job = fetch.enqueue_fetch(source["source_id"])
    state, running, _src, _rep = fetch._claim_job(job["job_id"])
    assert state == "claimed"
    heartbeat_at = "2030-01-01T00:00:00.000000+00:00"
    from datetime import datetime, timezone

    assert fetch.heartbeat_fetch_job(
        job["job_id"], now=datetime(2030, 1, 1, tzinfo=timezone.utc)
    )
    current = fetch.get_fetch_job(job["job_id"])
    assert current["updated_at"] == heartbeat_at
    assert current["status"] == "running"
    assert not fetch.heartbeat_fetch_job("ftch_missing")
