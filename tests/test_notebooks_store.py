"""Notebook store and ID contract (docs/notebook/plan.md Phase 1 items 1-2).

The store tests run the real v99 migration on an in-memory SQLite database, so
they also pin that the Phase 0 representation helpers operate on the schema
Phase 1 creates. No network, content store, or application DB is touched.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from obsidian_ai_hub import database
from obsidian_ai_hub.notebooks import ids, migrations, representations, store


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    migrations.run_migration_v99(connection)
    migrations.run_migration_v100(connection)
    try:
        yield connection
    finally:
        connection.close()


def _create_notebook(conn, name: str = "Talk prep") -> dict:
    return store.create_notebook(name, conn=conn)


def _add_source(conn, canonical_key: str = "doc-1", provider: str = "jw_vectorsearch"):
    return store.add_source(
        provider,
        canonical_key,
        normalized_url=f"https://example.test/{canonical_key}",
        title=f"Title {canonical_key}",
        language="ja",
        metadata={"docid": canonical_key},
        conn=conn,
    )


# ---------------------------------------------------------------------------
# IDs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "prefix"),
    [
        ("notebook", "nb"),
        ("source", "src"),
        ("representation", "rep"),
        ("notebook_source", "nbs"),
        ("notebook_note", "nbn"),
    ],
)
def test_id_prefixes_and_shape(kind, prefix):
    value = ids.generate_id(kind)
    assert re.fullmatch(rf"{prefix}_[0-9a-f]{{32}}", value)


def test_generated_ids_are_unique_and_kind_is_validated():
    assert len({ids.new_notebook_id() for _ in range(200)}) == 200
    for factory, prefix in (
        (ids.new_notebook_id, "nb_"),
        (ids.new_source_id, "src_"),
        (ids.new_representation_id, "rep_"),
        (ids.new_notebook_source_id, "nbs_"),
        (ids.new_notebook_note_id, "nbn_"),
    ):
        assert factory().startswith(prefix)

    with pytest.raises(ValueError):
        ids.generate_id("unknown")


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


def test_create_get_list_update_archive_notebook(conn):
    created = _create_notebook(conn, "  Talk prep  ")

    assert created["notebook_id"].startswith("nb_")
    assert created["name"] == "Talk prep"
    assert created["status"] == store.NOTEBOOK_STATUS_ACTIVE
    assert created["description"] is None
    assert created["default_vault_id"] is None
    assert created["created_at"] == created["updated_at"]

    assert store.get_notebook(created["notebook_id"], conn=conn) == created
    assert store.get_notebook("nb_missing", conn=conn) is None
    assert [row["notebook_id"] for row in store.list_notebooks(conn=conn)] == [
        created["notebook_id"]
    ]

    updated = store.update_notebook(
        created["notebook_id"],
        name="Talk prep v2",
        description="October talk",
        default_vault_id="main",
        default_note_dir="talks/2026",
        conn=conn,
    )
    assert updated["name"] == "Talk prep v2"
    assert updated["description"] == "October talk"
    assert updated["default_vault_id"] == "main"
    assert updated["default_note_dir"] == "talks/2026"
    assert updated["created_at"] == created["created_at"]

    cleared = store.update_notebook(created["notebook_id"], description=None, conn=conn)
    assert cleared["description"] is None
    assert cleared["name"] == "Talk prep v2"

    with pytest.raises(ValueError):
        store.create_notebook("Bad dir", default_note_dir="/absolute", conn=conn)
    with pytest.raises(ValueError):
        store.update_notebook(
            created["notebook_id"], default_note_dir="../escape", conn=conn
        )
    assert store.update_notebook(
        created["notebook_id"], default_note_dir=None, conn=conn
    )["default_note_dir"] is None

    archived = store.archive_notebook(created["notebook_id"], conn=conn)
    assert archived["status"] == store.NOTEBOOK_STATUS_ARCHIVED
    assert store.list_notebooks("active", conn=conn) == []
    assert [row["notebook_id"] for row in store.list_notebooks("archive", conn=conn)] == [
        created["notebook_id"]
    ]
    # Archiving twice is idempotent.
    assert store.archive_notebook(created["notebook_id"], conn=conn) == archived

    with pytest.raises(ValueError):
        store.list_notebooks("deleted", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.update_notebook("nb_missing", name="x", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.archive_notebook("nb_missing", conn=conn)
    with pytest.raises(ValueError):
        store.create_notebook("   ", conn=conn)


# ---------------------------------------------------------------------------
# Sources and representations
# ---------------------------------------------------------------------------


def test_add_source_is_idempotent_on_provider_and_canonical_key(conn):
    first = _add_source(conn, "doc-1")
    second = store.add_source(
        "jw_vectorsearch",
        "doc-1",
        title="Different title must not overwrite",
        conn=conn,
    )

    assert first["source_id"].startswith("src_")
    assert second["source_id"] == first["source_id"]
    assert second["title"] == first["title"]
    assert second["metadata"] == {"docid": "doc-1"}
    assert store.get_source(first["source_id"], conn=conn) == first

    other_key = _add_source(conn, "doc-2")
    other_provider = _add_source(conn, "doc-1", provider="manual_url")
    assert other_key["source_id"] != first["source_id"]
    assert other_provider["source_id"] != first["source_id"]

    with pytest.raises(ValueError):
        store.add_source("", "doc-3", conn=conn)
    with pytest.raises(ValueError):
        store.add_source("jw_vectorsearch", " ", conn=conn)
    with pytest.raises(ValueError):
        store.add_source("jw_vectorsearch", "doc-3", metadata=["not", "a", "dict"], conn=conn)


def test_add_representation_stores_reference_and_excerpt_as_ready(conn):
    source = _add_source(conn)

    reference = store.add_representation(
        source["source_id"],
        "reference",
        provider_metadata={"paragraph": 3},
        conn=conn,
    )
    excerpt = store.add_representation(
        source["source_id"],
        "excerpt",
        content_hash="a" * 64,
        content_path="sha256/aa/excerpt.html",
        provider_metadata={"paragraph": 4},
        conn=conn,
    )

    assert reference["representation_id"].startswith("rep_")
    assert reference["representation_kind"] == "reference"
    assert reference["fetch_status"] == representations.STATUS_READY
    assert reference["content_rel_path"] is None
    assert reference["provider_metadata"] == {"paragraph": 3}
    assert excerpt["representation_kind"] == "excerpt"
    assert excerpt["fetch_status"] == representations.STATUS_READY
    assert excerpt["content_hash"] == "a" * 64
    assert excerpt["content_rel_path"] == "sha256/aa/excerpt.html"
    assert excerpt["fetched_at"] is not None

    stored = representations.list_representations(conn, source["source_id"])
    assert {row["representation_id"] for row in stored} == {
        reference["representation_id"],
        excerpt["representation_id"],
    }
    ready = representations.ready_representation(conn, source["source_id"])
    assert ready["representation_id"] in {
        reference["representation_id"],
        excerpt["representation_id"],
    }

    full_text = store.add_representation(
        source["source_id"],
        "full_text",
        content_hash="b" * 64,
        content_path="sha256/bb/full.txt",
        conn=conn,
    )
    assert full_text["representation_kind"] == "full_text"
    assert full_text["fetch_status"] == representations.STATUS_READY
    assert store.get_ready_representation(
        source["source_id"], kind="full_text", conn=conn
    )["representation_id"] == full_text["representation_id"]

    with pytest.raises(ValueError):
        store.add_representation(
            source["source_id"],
            "reference",
            status=representations.STATUS_PENDING,
            conn=conn,
        )
    with pytest.raises(ValueError):
        store.add_representation(
            source["source_id"],
            "excerpt",
            content_path="/absolute/path.html",
            conn=conn,
        )
    with pytest.raises(FileNotFoundError):
        store.add_representation("src_missing", "reference", conn=conn)


# ---------------------------------------------------------------------------
# Notebook sources
# ---------------------------------------------------------------------------


def test_source_membership_is_per_notebook_and_removal_keeps_source(conn):
    first_nb = _create_notebook(conn, "First")
    second_nb = _create_notebook(conn, "Second")
    source = _add_source(conn)

    first_link = store.add_notebook_source(
        first_nb["notebook_id"], source["source_id"], conn=conn
    )
    second_link = store.add_notebook_source(
        second_nb["notebook_id"], source["source_id"], conn=conn
    )
    assert first_link["notebook_source_id"].startswith("nbs_")
    assert first_link["notebook_source_id"] != second_link["notebook_source_id"]
    assert first_link["context_policy"] == "manual"

    # Adding the same active pair again is idempotent and keeps the id.
    same = store.add_notebook_source(
        first_nb["notebook_id"], source["source_id"], conn=conn
    )
    assert same["notebook_source_id"] == first_link["notebook_source_id"]

    store.remove_notebook_source(first_link["notebook_source_id"], conn=conn)

    assert store.list_notebook_sources(first_nb["notebook_id"], conn=conn) == []
    remaining = store.list_notebook_sources(second_nb["notebook_id"], conn=conn)
    assert [item["notebook_source_id"] for item in remaining] == [
        second_link["notebook_source_id"]
    ]
    assert store.get_source(source["source_id"], conn=conn) is not None

    # Re-adding issues a new membership id instead of reviving the old one.
    re_added = store.add_notebook_source(
        first_nb["notebook_id"], source["source_id"], conn=conn
    )
    assert re_added["notebook_source_id"] not in {
        first_link["notebook_source_id"],
        second_link["notebook_source_id"],
    }
    assert re_added["removed_at"] is None


def test_source_membership_validation_and_policy(conn):
    notebook = _create_notebook(conn)
    source = _add_source(conn)
    link = store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )

    assert (
        store.update_notebook_source_policy(
            link["notebook_source_id"], "retrievable", conn=conn
        )["context_policy"]
        == "retrievable"
    )
    # Re-adding an active pair applies the requested policy.
    assert (
        store.add_notebook_source(
            notebook["notebook_id"],
            source["source_id"],
            "manual",
            conn=conn,
        )["context_policy"]
        == "manual"
    )

    with pytest.raises(ValueError):
        store.add_notebook_source(
            notebook["notebook_id"], source["source_id"], "pinned", conn=conn
        )
    with pytest.raises(ValueError):
        store.update_notebook_source_policy(
            link["notebook_source_id"], "pinned", conn=conn
        )
    with pytest.raises(ValueError):
        store.update_notebook_source_policy(
            link["notebook_source_id"], "auto", conn=conn
        )
    with pytest.raises(FileNotFoundError):
        store.update_notebook_source_policy("nbs_missing", "manual", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.add_notebook_source(notebook["notebook_id"], "src_missing", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.add_notebook_source("nb_missing", source["source_id"], conn=conn)

    removed = store.remove_notebook_source(link["notebook_source_id"], conn=conn)
    assert removed["removed_at"] is not None
    again = store.remove_notebook_source(link["notebook_source_id"], conn=conn)
    assert again["removed_at"] == removed["removed_at"]
    with pytest.raises(ValueError):
        store.update_notebook_source_policy(
            link["notebook_source_id"], "manual", conn=conn
        )
    with pytest.raises(FileNotFoundError):
        store.remove_notebook_source("nbs_missing", conn=conn)


def test_archived_notebook_rejects_new_memberships(conn):
    notebook = _create_notebook(conn)
    source = _add_source(conn)
    store.archive_notebook(notebook["notebook_id"], conn=conn)

    with pytest.raises(ValueError):
        store.add_notebook_source(notebook["notebook_id"], source["source_id"], conn=conn)
    with pytest.raises(ValueError):
        store.add_notebook_note(
            notebook["notebook_id"], "main", "notes/talk.md", conn=conn
        )


def test_database_enforces_membership_uniqueness_and_foreign_keys(conn):
    notebook = _create_notebook(conn)
    source = _add_source(conn)
    store.add_notebook_source(notebook["notebook_id"], source["source_id"], conn=conn)

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO notebook_sources ("
            "notebook_source_id, notebook_id, source_id, display_order, "
            "context_policy, added_at"
            ") VALUES (?, ?, ?, 9, 'manual', ?)",
            ("nbs_duplicate", notebook["notebook_id"], source["source_id"], "now"),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO notebook_sources ("
            "notebook_source_id, notebook_id, source_id, display_order, "
            "context_policy, added_at"
            ") VALUES (?, 'nb_missing', ?, 9, 'manual', ?)",
            ("nbs_bad_fk", source["source_id"], "now"),
        )


# ---------------------------------------------------------------------------
# Notebook notes
# ---------------------------------------------------------------------------


def test_notebook_note_links_are_reversible_and_get_new_ids_on_re_add(conn):
    notebook = _create_notebook(conn)
    other_notebook = _create_notebook(conn, "Other")

    first = store.add_notebook_note(
        notebook["notebook_id"],
        "main",
        "notes/talk.md",
        display_name="Talk outline",
        conn=conn,
    )
    second = store.add_notebook_note(
        notebook["notebook_id"], "main", "notes/ideas.md", conn=conn
    )
    other = store.add_notebook_note(
        other_notebook["notebook_id"], "main", "notes/talk.md", conn=conn
    )

    assert first["notebook_note_id"].startswith("nbn_")
    assert first["context_policy"] == "manual"
    assert first["display_name"] == "Talk outline"
    assert [first["display_order"], second["display_order"]] == [0, 1]
    assert other["notebook_note_id"] != first["notebook_note_id"]

    # The same active tuple returns the existing link.
    same = store.add_notebook_note(
        notebook["notebook_id"], "main", "notes/talk.md", conn=conn
    )
    assert same["notebook_note_id"] == first["notebook_note_id"]

    removed = store.remove_notebook_note(first["notebook_note_id"], conn=conn)
    assert removed["removed_at"] is not None
    assert [item["notebook_note_id"] for item in store.list_notebook_notes(
        notebook["notebook_id"], conn=conn
    )] == [second["notebook_note_id"]]

    re_added = store.add_notebook_note(
        notebook["notebook_id"], "main", "notes/talk.md", conn=conn
    )
    assert re_added["notebook_note_id"] != first["notebook_note_id"]
    assert re_added["removed_at"] is None

    with pytest.raises(FileNotFoundError):
        store.remove_notebook_note("nbn_missing", conn=conn)


def test_notebook_note_path_validation(conn):
    notebook = _create_notebook(conn)

    for bad_path in ("", "   ", "/notes/talk.md", "notes\\talk.md", "notes/../talk.md", "./talk.md"):
        with pytest.raises(ValueError):
            store.add_notebook_note(
                notebook["notebook_id"], "main", bad_path, conn=conn
            )
    with pytest.raises(ValueError):
        store.add_notebook_note(notebook["notebook_id"], " ", "notes/talk.md", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.add_notebook_note("nb_missing", "main", "notes/talk.md", conn=conn)


# ---------------------------------------------------------------------------
# Detail and application DB integration
# ---------------------------------------------------------------------------


def test_get_notebook_detail_returns_active_sources_notes_and_representations(conn):
    notebook = _create_notebook(conn)
    source = _add_source(conn)
    link = store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    store.add_representation(
        source["source_id"], "reference", conn=conn
    )
    note = store.add_notebook_note(
        notebook["notebook_id"], "main", "notes/talk.md", conn=conn
    )
    removed_source = _add_source(conn, "doc-2")
    removed_link = store.add_notebook_source(
        notebook["notebook_id"], removed_source["source_id"], conn=conn
    )
    store.remove_notebook_source(removed_link["notebook_source_id"], conn=conn)
    removed_note = store.add_notebook_note(
        notebook["notebook_id"], "main", "notes/old.md", conn=conn
    )
    store.remove_notebook_note(removed_note["notebook_note_id"], conn=conn)

    detail = store.get_notebook_detail(notebook["notebook_id"], conn=conn)

    assert detail["notebook"]["notebook_id"] == notebook["notebook_id"]
    assert [item["notebook_source_id"] for item in detail["sources"]] == [
        link["notebook_source_id"]
    ]
    assert detail["sources"][0]["source"]["source_id"] == source["source_id"]
    assert detail["sources"][0]["source"]["metadata"] == {"docid": "doc-1"}
    assert [row["representation_kind"] for row in detail["sources"][0]["representations"]] == [
        "reference"
    ]
    assert [item["notebook_note_id"] for item in detail["notes"]] == [
        note["notebook_note_id"]
    ]

    with pytest.raises(FileNotFoundError):
        store.get_notebook_detail("nb_missing", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.list_notebook_sources("nb_missing", conn=conn)
    with pytest.raises(FileNotFoundError):
        store.list_notebook_notes("nb_missing", conn=conn)


def test_store_works_on_plain_connections_without_row_factory():
    connection = sqlite3.connect(":memory:")
    try:
        migrations.run_migration_v99(connection)
        migrations.run_migration_v100(connection)
        notebook = store.create_notebook("Plain connection", conn=connection)
        source = store.add_source("scratch", "key", conn=connection)
        store.add_notebook_source(
            notebook["notebook_id"], source["source_id"], conn=connection
        )
        store.add_notebook_note(
            notebook["notebook_id"], "main", "notes/plain.md", conn=connection
        )

        assert [row["notebook_id"] for row in store.list_notebooks(conn=connection)] == [
            notebook["notebook_id"]
        ]
        detail = store.get_notebook_detail(notebook["notebook_id"], conn=connection)
        assert detail["sources"][0]["source"]["canonical_key"] == "key"
        assert detail["notes"][0]["relative_path"] == "notes/plain.md"
    finally:
        connection.close()


def test_store_uses_the_migrated_application_db(test_memory_db_path):
    created = store.create_notebook("Application DB notebook")

    assert store.get_notebook(created["notebook_id"])["name"] == (
        "Application DB notebook"
    )
    conn = database.get_db_connection()
    try:
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
    finally:
        conn.close()
    assert version == 103


def test_archived_notebook_keeps_existing_memberships_readable(conn):
    notebook = _create_notebook(conn)
    source = _add_source(conn)
    link = store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    store.archive_notebook(notebook["notebook_id"], conn=conn)

    detail = store.get_notebook_detail(notebook["notebook_id"], conn=conn)
    assert detail["notebook"]["status"] == "archive"
    assert [item["notebook_source_id"] for item in detail["sources"]] == [
        link["notebook_source_id"]
    ]
    # Removal stays allowed after archiving.
    removed = store.remove_notebook_source(link["notebook_source_id"], conn=conn)
    assert removed["removed_at"] is not None
