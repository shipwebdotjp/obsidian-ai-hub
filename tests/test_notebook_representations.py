"""Source representation lifecycle contract (Phase 0).

Runs the reference schema on an in-memory SQLite database. No application DB,
no content store, and no network are involved.
"""

import sqlite3

import pytest

from obsidian_ai_hub.notebooks import representations as rep


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(rep.SCHEMA_SQL)
    try:
        yield connection
    finally:
        connection.close()


def _create(
    conn,
    representation_id: str,
    source_id: str,
    *,
    kind: str = "full_text",
    status: str = rep.STATUS_PENDING,
    created_at: str = "2026-01-01T00:00:00+00:00",
    content_hash: str | None = None,
    content_rel_path: str | None = None,
) -> str:
    return rep.create_representation(
        conn,
        representation_id=representation_id,
        source_id=source_id,
        kind=kind,
        status=status,
        created_at=created_at,
        content_hash=content_hash,
        content_rel_path=content_rel_path,
    )


def test_new_fetch_keeps_previous_ready_version_until_ready(conn):
    _create(
        conn,
        "rep_old",
        "src_1",
        status=rep.STATUS_READY,
        created_at="2026-01-01T00:00:00+00:00",
        content_hash="hash-old",
        content_rel_path="sha256/old.txt",
    )
    _create(conn, "rep_new", "src_1", created_at="2026-01-02T00:00:00+00:00")

    ready = rep.ready_representation(conn, "src_1")
    assert ready["representation_id"] == "rep_old"
    assert rep.build_progress(conn, "src_1")["state"] == rep.STATUS_PENDING

    assert rep.claim_for_fetch(conn, "rep_new") is True
    assert rep.ready_representation(conn, "src_1")["representation_id"] == "rep_old"
    assert rep.build_progress(conn, "src_1")["in_progress"] is True

    rep.mark_ready(
        conn,
        "rep_new",
        content_hash="hash-new",
        content_rel_path="sha256/new.txt",
    )

    assert rep.get_representation(conn, "rep_old")["fetch_status"] == (
        rep.STATUS_SUPERSEDED
    )
    ready = rep.ready_representation(conn, "src_1")
    assert ready["representation_id"] == "rep_new"
    progress = rep.build_progress(conn, "src_1")
    assert progress["state"] == rep.STATUS_READY
    assert progress["in_progress"] is False
    assert progress["ready_representation_id"] == "rep_new"


def test_only_one_active_fetch_per_source(conn):
    _create(conn, "rep_a", "src_1")

    with pytest.raises(sqlite3.IntegrityError):
        _create(conn, "rep_b", "src_1")

    # A failed fetch releases the slot for a later retry version.
    rep.mark_failed(conn, "rep_a", error_code="timeout")
    _create(conn, "rep_c", "src_1", created_at="2026-01-02T00:00:00+00:00")


def test_claim_is_a_single_winner(conn):
    _create(conn, "rep_a", "src_1")

    assert rep.claim_for_fetch(conn, "rep_a") is True
    assert rep.claim_for_fetch(conn, "rep_a") is False
    assert rep.get_representation(conn, "rep_a")["fetch_status"] == (
        rep.STATUS_FETCHING
    )

    with pytest.raises(KeyError):
        rep.claim_for_fetch(conn, "rep_missing")


def test_failed_refetch_keeps_old_ready_searchable(conn):
    _create(
        conn,
        "rep_old",
        "src_1",
        status=rep.STATUS_READY,
        created_at="2026-01-01T00:00:00+00:00",
        content_hash="hash-old",
        content_rel_path="sha256/old.txt",
    )
    _create(conn, "rep_new", "src_1", created_at="2026-01-02T00:00:00+00:00")
    rep.claim_for_fetch(conn, "rep_new")

    rep.mark_failed(
        conn,
        "rep_new",
        error_code="fetch_failed",
        error_message="provider returned 503",
    )

    assert rep.get_representation(conn, "rep_old")["fetch_status"] == (
        rep.STATUS_READY
    )
    progress = rep.build_progress(conn, "src_1")
    assert progress["state"] == rep.STATUS_FAILED
    assert progress["in_progress"] is False
    assert progress["ready_representation_id"] == "rep_old"
    assert progress["latest_representation"]["error"] == {
        "code": "fetch_failed",
        "message": "provider returned 503",
    }


def test_supersede_only_touches_the_same_kind(conn):
    _create(
        conn,
        "rep_old_text",
        "src_1",
        status=rep.STATUS_READY,
        created_at="2026-01-01T00:00:00+00:00",
        content_hash="hash-old",
        content_rel_path="sha256/old.txt",
    )
    _create(
        conn,
        "rep_excerpt",
        "src_1",
        kind="excerpt",
        status=rep.STATUS_READY,
        created_at="2026-01-01T01:00:00+00:00",
        content_hash="hash-excerpt",
    )
    _create(conn, "rep_new", "src_1", created_at="2026-01-02T00:00:00+00:00")
    rep.claim_for_fetch(conn, "rep_new")
    rep.mark_ready(
        conn,
        "rep_new",
        content_hash="hash-new",
        content_rel_path="sha256/new.txt",
    )

    assert rep.get_representation(conn, "rep_old_text")["fetch_status"] == (
        rep.STATUS_SUPERSEDED
    )
    assert rep.get_representation(conn, "rep_excerpt")["fetch_status"] == (
        rep.STATUS_READY
    )


def test_invalid_transitions_are_rejected(conn):
    _create(conn, "rep_pending", "src_1")

    with pytest.raises(rep.InvalidRepresentationTransition):
        rep.mark_ready(
            conn,
            "rep_pending",
            content_hash="hash",
            content_rel_path="sha256/x.txt",
        )

    _create(
        conn,
        "rep_ref",
        "src_2",
        kind="reference",
        status=rep.STATUS_READY,
    )
    with pytest.raises(rep.InvalidRepresentationTransition):
        rep.claim_for_fetch(conn, "rep_ref")

    rep.mark_failed(conn, "rep_pending", error_code="aborted")
    with pytest.raises(rep.InvalidRepresentationTransition):
        rep.mark_failed(conn, "rep_pending", error_code="again")


def test_reference_and_excerpt_are_created_ready(conn):
    _create(
        conn,
        "rep_ref",
        "src_1",
        kind="reference",
        status=rep.STATUS_READY,
    )
    _create(
        conn,
        "rep_exc",
        "src_1",
        kind="excerpt",
        status=rep.STATUS_READY,
        created_at="2026-01-01T01:00:00+00:00",
        content_hash="hash-exc",
    )

    progress = rep.build_progress(conn, "src_1")
    assert progress["state"] == rep.STATUS_READY
    assert progress["in_progress"] is False
    assert [r["representation_id"] for r in progress["representations"]] == [
        "rep_exc",
        "rep_ref",
    ]

    with pytest.raises(ValueError, match="full_text"):
        _create(conn, "rep_bad", "src_2", kind="excerpt", status=rep.STATUS_FETCHING)


def test_progress_is_empty_for_unknown_source(conn):
    assert rep.build_progress(conn, "src_missing") == {
        "source_id": "src_missing",
        "state": "none",
        "in_progress": False,
        "ready_representation_id": None,
        "latest_representation": None,
        "representations": [],
    }


def test_schema_rejects_unknown_status_and_kind(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO source_representations ("
            "representation_id, source_id, representation_kind, fetch_status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("bad", "src_1", "full_text", "unknown", "now", "now"),
        )

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO source_representations ("
            "representation_id, source_id, representation_kind, fetch_status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("bad2", "src_2", "podcast", "ready", "now", "now"),
        )


def test_provider_metadata_round_trips(conn):
    _create(conn, "rep_ref", "src_1", kind="reference", status=rep.STATUS_READY)
    conn.execute(
        "UPDATE source_representations SET provider_metadata = ? "
        "WHERE representation_id = ?",
        ('{"docid": "2026001", "paragraph": "15"}', "rep_ref"),
    )

    row = rep.get_representation(conn, "rep_ref")
    assert row["provider_metadata"] == {"docid": "2026001", "paragraph": "15"}


def test_helpers_work_without_row_factory():
    connection = sqlite3.connect(":memory:")
    connection.executescript(rep.SCHEMA_SQL)
    try:
        _create(
            connection,
            "rep_1",
            "src_1",
            status=rep.STATUS_READY,
            content_hash="hash",
        )

        assert rep.get_representation(connection, "rep_1")["fetch_status"] == (
            rep.STATUS_READY
        )
        assert rep.ready_representation(connection, "src_1")[
            "representation_id"
        ] == "rep_1"
        assert rep.build_progress(connection, "src_1")[
            "ready_representation_id"
        ] == "rep_1"
    finally:
        connection.close()


def test_ready_representation_prefers_full_text(conn):
    _create(
        conn,
        "rep_full",
        "src_1",
        status=rep.STATUS_READY,
        created_at="2026-01-01T00:00:00+00:00",
    )
    _create(
        conn,
        "rep_exc",
        "src_1",
        kind="excerpt",
        status=rep.STATUS_READY,
        created_at="2026-01-02T00:00:00+00:00",
    )

    assert rep.ready_representation(conn, "src_1")["representation_id"] == (
        "rep_full"
    )
    assert rep.ready_representation(conn, "src_1", kind="excerpt")[
        "representation_id"
    ] == "rep_exc"


def test_late_stale_worker_cannot_supersede_a_newer_ready_version(conn):
    _create(
        conn,
        "rep_newer",
        "src_1",
        status=rep.STATUS_READY,
        created_at="2026-01-03T00:00:00+00:00",
    )
    _create(conn, "rep_late", "src_1", created_at="2026-01-02T00:00:00+00:00")
    rep.claim_for_fetch(conn, "rep_late")

    rep.mark_ready(
        conn,
        "rep_late",
        content_hash="hash-late",
        content_rel_path="sha256/late.txt",
    )

    assert rep.get_representation(conn, "rep_newer")["fetch_status"] == (
        rep.STATUS_READY
    )
    assert rep.ready_representation(conn, "src_1")["representation_id"] == (
        "rep_newer"
    )


def test_mark_ready_does_not_overwrite_a_concurrent_status(conn, monkeypatch):
    _create(conn, "rep_1", "src_1")
    rep.claim_for_fetch(conn, "rep_1")
    stale = rep.get_representation(conn, "rep_1")

    # A watchdog marked it failed after this worker read the row.
    conn.execute(
        "UPDATE source_representations SET fetch_status = ? "
        "WHERE representation_id = ?",
        (rep.STATUS_FAILED, "rep_1"),
    )
    monkeypatch.setattr(rep, "get_representation", lambda c, rid: stale)

    with pytest.raises(rep.InvalidRepresentationTransition):
        rep.mark_ready(conn, "rep_1", content_hash="h", content_rel_path="p")


def test_mark_failed_does_not_unpublish_a_published_version(conn, monkeypatch):
    _create(conn, "rep_1", "src_1")
    stale = rep.get_representation(conn, "rep_1")

    conn.execute(
        "UPDATE source_representations SET fetch_status = ? "
        "WHERE representation_id = ?",
        (rep.STATUS_READY, "rep_1"),
    )
    monkeypatch.setattr(rep, "get_representation", lambda c, rid: stale)

    with pytest.raises(rep.InvalidRepresentationTransition):
        rep.mark_failed(conn, "rep_1", error_code="late-timeout")
    row = conn.execute(
        "SELECT fetch_status FROM source_representations "
        "WHERE representation_id = ?",
        ("rep_1",),
    ).fetchone()
    assert row["fetch_status"] == rep.STATUS_READY
