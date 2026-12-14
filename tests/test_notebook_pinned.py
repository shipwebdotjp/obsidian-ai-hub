"""Notebook pinned context (docs/notebook/plan.md Phase 5 items 4-5).

Pinned context is the Phase 5 replacement for "attach the whole document":
a short human-written brief plus a few chosen passages travel with the turn.
This module pins the contract:

- ``pinned`` is only savable when the Notebook has a non-empty brief or at
  least one pinned passage,
- a passage can only be pinned through an active membership of *that*
  Notebook (no cross-Notebook pinning by id),
- the brief is trimmed and capped, and ``''`` clears it,
- the per-turn block is truncated by passage count and characters,
- removed memberships and unreadable Notebooks degrade to nothing instead of
  failing the turn,
- the block comes after the explicit Vault / Notebook reference blocks.

The Phase 5 migration is owned by the fetch/passage work; until it lands these
tests apply the documented v100 shape through ``tests/phase5_schema.py``.
"""

from __future__ import annotations

import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import notebook_context, vault_context
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import content_store, ids, migrations, representations
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app
from obsidian_ai_hub.web.services import notebooks as notebook_service
from tests import phase5_schema


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    migrations.run_migration_v99(connection)
    phase5_schema.apply_phase5_schema(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def app_db():
    """Apply the Phase 5 shape to the per-test application database."""
    connection = get_db_connection()
    try:
        phase5_schema.apply_phase5_schema(connection)
    finally:
        connection.close()
    return None


@pytest.fixture
def client(api_token, app_db):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_fetch():
    notebook_service.reset_notebook_fetch()
    yield
    notebook_service.reset_notebook_fetch()


def _auth(api_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_token}"}


def _add_source(conn, key: str = "doc-1", title: str = "資料1") -> dict:
    return notebook_store.add_source(
        "manual",
        key,
        title=title,
        normalized_url=f"https://example.test/{key}",
        conn=conn,
    )


def _add_passage(
    conn,
    source_id: str,
    *,
    text: str = "抜粋本文です。",
    position_label: str = "3",
    ordinal: int = 0,
    kind: str = "full_text",
) -> dict:
    representation_id = ids.new_representation_id()
    representations.create_representation(
        conn,
        representation_id=representation_id,
        source_id=source_id,
        kind=kind,
        status=representations.STATUS_READY,
        content_hash="0" * 64,
        content_rel_path=f"passages/{representation_id}.txt",
    )
    passage_id = f"psg_{uuid.uuid4().hex}"
    conn.execute(
        "INSERT INTO source_passages (passage_id, representation_id, source_id, "
        "ordinal, position_label, text) VALUES (?, ?, ?, ?, ?, ?)",
        (passage_id, representation_id, source_id, ordinal, position_label, text),
    )
    conn.commit()
    return {"passage_id": passage_id, "representation_id": representation_id}


def _add_passage_via_store(
    notebook_id: str, *, text: str = "抜粋本文です。", position_label: str = "3"
) -> dict:
    """Create a source + ready full_text + passage on the application DB."""
    conn = get_db_connection()
    try:
        source = notebook_store.add_source(
            "manual",
            f"passage-{text[:8]}-{position_label}",
            title="ピン資料",
            conn=conn,
        )
        notebook_store.add_notebook_source(
            notebook_id, source["source_id"], conn=conn
        )
        passage = _add_passage(
            conn,
            source["source_id"],
            text=text,
            position_label=position_label,
        )
        conn.commit()
    finally:
        conn.close()
    return {"source": source, **passage}


# ---------------------------------------------------------------------------
# Policy gating
# ---------------------------------------------------------------------------


def test_pinned_policy_requires_brief_or_pin(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )

    with pytest.raises(ValueError):
        notebook_store.update_notebook_source_policy(
            link["notebook_source_id"], "pinned", conn=conn
        )

    notebook_store.set_notebook_brief(notebook["notebook_id"], "祈りについて話す", conn=conn)
    updated = notebook_store.update_notebook_source_policy(
        link["notebook_source_id"], "pinned", conn=conn
    )
    assert updated["context_policy"] == "pinned"


def test_pinned_policy_is_allowed_after_a_pin_without_a_brief(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])
    notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )

    updated = notebook_store.update_notebook_source_policy(
        link["notebook_source_id"], "pinned", conn=conn
    )
    assert updated["context_policy"] == "pinned"


def test_pinned_is_rejected_when_added_as_a_new_membership_without_context(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)

    with pytest.raises(ValueError):
        notebook_store.add_notebook_source(
            notebook["notebook_id"],
            source["source_id"],
            "pinned",
            conn=conn,
        )


def test_pinned_policy_is_refused_when_the_only_pin_belongs_to_a_removed_source(
    conn,
):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])
    notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    notebook_store.remove_notebook_source(link["notebook_source_id"], conn=conn)

    # The pin row still exists, but the injection would see nothing, so the
    # policy gate must refuse it too.
    with pytest.raises(ValueError):
        notebook_store.update_notebook_source_policy(
            link["notebook_source_id"], "pinned", conn=conn
        )


def test_unknown_policy_is_still_rejected(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    with pytest.raises(ValueError):
        notebook_store.update_notebook_source_policy(
            link["notebook_source_id"], "auto", conn=conn
        )


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------


def test_brief_is_trimmed_capped_and_clearable(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)

    stored = notebook_store.set_notebook_brief(
        notebook["notebook_id"], "  祈りについて話す  ", conn=conn
    )
    assert stored["brief"] == "祈りについて話す"
    assert notebook_store.get_notebook_brief(notebook["notebook_id"], conn=conn) == (
        "祈りについて話す"
    )

    cap = notebook_store.MAX_NOTEBOOK_BRIEF_CHARS
    notebook_store.set_notebook_brief(
        notebook["notebook_id"], "あ" * cap, conn=conn
    )
    with pytest.raises(ValueError):
        notebook_store.set_notebook_brief(
            notebook["notebook_id"], "あ" * (cap + 1), conn=conn
        )

    cleared = notebook_store.set_notebook_brief(
        notebook["notebook_id"], "", conn=conn
    )
    assert cleared["brief"] == ""
    assert notebook_store.get_notebook_brief(notebook["notebook_id"], conn=conn) == ""


def test_brief_write_is_refused_on_an_archived_notebook(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    notebook_store.archive_notebook(notebook["notebook_id"], conn=conn)

    with pytest.raises(ValueError):
        notebook_store.set_notebook_brief(notebook["notebook_id"], "x", conn=conn)


# ---------------------------------------------------------------------------
# Pins
# ---------------------------------------------------------------------------


def test_pin_and_unpin_a_passage(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])

    pinned = notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    assert pinned["passage_id"] == passage["passage_id"]
    assert pinned["source_title"] == "資料1"
    assert pinned["position_label"] == "3"

    # Pinning twice is idempotent.
    again = notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    assert again["added_at"] == pinned["added_at"]

    removed = notebook_store.unpin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    assert removed["removed"] is True

    removed_again = notebook_store.unpin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    assert removed_again["removed"] is False


def test_pin_rejects_a_passage_from_another_notebook(conn):
    first = notebook_store.create_notebook("講演準備", conn=conn)
    second = notebook_store.create_notebook("個人研究", conn=conn)
    source = _add_source(conn)
    notebook_store.add_notebook_source(
        first["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])

    with pytest.raises(ValueError):
        notebook_store.pin_passage(
            second["notebook_id"], passage["passage_id"], conn=conn
        )


def test_pin_rejects_a_removed_membership(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])
    notebook_store.remove_notebook_source(link["notebook_source_id"], conn=conn)

    with pytest.raises(ValueError):
        notebook_store.pin_passage(
            notebook["notebook_id"], passage["passage_id"], conn=conn
        )


def test_pin_unknown_passage_and_archived_notebook(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)

    with pytest.raises(FileNotFoundError):
        notebook_store.pin_passage(notebook["notebook_id"], "psg_missing", conn=conn)

    source = _add_source(conn)
    notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])
    notebook_store.archive_notebook(notebook["notebook_id"], conn=conn)

    with pytest.raises(ValueError):
        notebook_store.pin_passage(
            notebook["notebook_id"], passage["passage_id"], conn=conn
        )
    # Unpinning only drops a relation, so it stays allowed when archived.
    assert notebook_store.unpin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )["removed"] is False


def test_detail_reports_brief_and_pinned_previews(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    notebook_store.set_notebook_brief(notebook["notebook_id"], "祈りについて", conn=conn)
    long_text = "あ" * (notebook_store.PINNED_PASSAGE_PREVIEW_CHARS + 50)
    passage = _add_passage(conn, source["source_id"], text=long_text)
    notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )

    detail = notebook_store.get_notebook_detail(notebook["notebook_id"], conn=conn)

    assert detail["brief"] == "祈りについて"
    assert len(detail["pinned_passages"]) == 1
    item = detail["pinned_passages"][0]
    assert item["passage_id"] == passage["passage_id"]
    assert item["source_title"] == "資料1"
    assert item["position_label"] == "3"
    assert len(item["text"]) == notebook_store.PINNED_PASSAGE_PREVIEW_CHARS + 1
    assert item["text"].endswith("…")


def test_pins_of_a_removed_source_disappear(conn):
    notebook = notebook_store.create_notebook("講演準備", conn=conn)
    source = _add_source(conn)
    link = notebook_store.add_notebook_source(
        notebook["notebook_id"], source["source_id"], conn=conn
    )
    passage = _add_passage(conn, source["source_id"])
    notebook_store.pin_passage(
        notebook["notebook_id"], passage["passage_id"], conn=conn
    )
    notebook_store.remove_notebook_source(link["notebook_source_id"], conn=conn)

    assert notebook_store.list_pinned_passages(notebook["notebook_id"], conn=conn) == []


# ---------------------------------------------------------------------------
# Per-turn injection
# ---------------------------------------------------------------------------


def _create_notebook_on_app_db(name: str = "講演準備") -> dict:
    return notebook_store.create_notebook(name)


def test_pinned_block_contains_brief_and_passages(app_db):
    notebook = _create_notebook_on_app_db()
    notebook_store.set_notebook_brief(notebook["notebook_id"], "祈りを中心に話す")
    first = _add_passage_via_store(notebook["notebook_id"], text="第一段落", position_label="1")
    second = _add_passage_via_store(notebook["notebook_id"], text="第二段落", position_label="2")
    notebook_store.pin_passage(notebook["notebook_id"], first["passage_id"])
    notebook_store.pin_passage(notebook["notebook_id"], second["passage_id"])

    block = notebook_context.build_pinned_block(notebook["notebook_id"])

    assert notebook_context.PINNED_BLOCK_HEADER in block
    assert "祈りを中心に話す" in block
    assert "第一段落" in block and "第二段落" in block
    # Newest pin first.
    assert block.index("第二段落") < block.index("第一段落")
    assert "（1）" in block and "（2）" in block


def test_pinned_block_is_empty_without_brief_and_pins(app_db):
    notebook = _create_notebook_on_app_db()

    assert notebook_context.build_pinned_block(notebook["notebook_id"]) == ""


def test_pinned_block_caps_passage_count(app_db, monkeypatch):
    monkeypatch.setattr(notebook_context, "MAX_PINNED_PASSAGES", 2)
    notebook = _create_notebook_on_app_db()
    for index in range(3):
        passage = _add_passage_via_store(
            notebook["notebook_id"], text=f"段落{index}", position_label=str(index)
        )
        notebook_store.pin_passage(notebook["notebook_id"], passage["passage_id"])

    block = notebook_context.build_pinned_block(notebook["notebook_id"])

    assert "段落2" in block
    assert "段落1" in block
    assert "段落0" not in block


def test_pinned_block_respects_the_total_character_budget(app_db, monkeypatch):
    monkeypatch.setattr(notebook_context, "MAX_PINNED_TOTAL_CHARS", 120)
    notebook = _create_notebook_on_app_db()
    notebook_store.set_notebook_brief(notebook["notebook_id"], "あ" * 100)
    passage = _add_passage_via_store(notebook["notebook_id"], text="い" * 100)
    notebook_store.pin_passage(notebook["notebook_id"], passage["passage_id"])

    block = notebook_context.build_pinned_block(notebook["notebook_id"])

    assert len(block) < 400
    assert "先頭" in block  # truncation marker from _truncate


def test_pinned_block_is_empty_for_a_missing_notebook(app_db):
    assert notebook_context.build_pinned_block("nb_missing") == ""


def test_pinned_block_skips_pins_of_removed_sources(app_db):
    notebook = _create_notebook_on_app_db()
    passage = _add_passage_via_store(notebook["notebook_id"], text="消えた段落")
    notebook_store.pin_passage(notebook["notebook_id"], passage["passage_id"])
    for item in notebook_store.list_notebook_sources(notebook["notebook_id"]):
        notebook_store.remove_notebook_source(item["notebook_source_id"])

    block = notebook_context.build_pinned_block(notebook["notebook_id"])

    assert block == ""
    assert "消えた段落" not in block


def test_compose_user_text_orders_vault_then_explicit_source_then_pinned(
    app_db,
):
    notebook = _create_notebook_on_app_db()
    notebook_store.set_notebook_brief(notebook["notebook_id"], "固定のbrief")

    source = notebook_store.add_source("manual", "explicit-doc", title="明示資料")
    notebook_store.add_notebook_source(notebook["notebook_id"], source["source_id"])
    stored = content_store.put_bytes("明示された抜粋".encode("utf-8"))
    notebook_store.add_representation(
        source["source_id"],
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
    )
    membership = next(
        item
        for item in notebook_store.list_notebook_sources(notebook["notebook_id"])
        if item["source_id"] == source["source_id"]
    )

    pinned = _add_passage_via_store(notebook["notebook_id"], text="固定した段落")
    notebook_store.pin_passage(notebook["notebook_id"], pinned["passage_id"])

    vault_path = app_config.PRIMARY_VAULT_PATH / "下書き" / "筋書き.md"
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    vault_path.write_text("Vaultの本文", encoding="utf-8")

    composed = notebook_context.compose_user_text(
        "構成を考えて",
        [
            {"kind": "vault_file", "vault_id": "main", "path": "下書き/筋書き.md"},
            {
                "kind": notebook_context.NOTEBOOK_SOURCE_REF_KIND,
                "notebook_source_id": membership["notebook_source_id"],
            },
        ],
        notebook_id=notebook["notebook_id"],
        include_pinned=True,
    )

    vault_at = composed.index(vault_context.CONTEXT_BLOCK_HEADER)
    explicit_at = composed.index(notebook_context.CONTEXT_BLOCK_HEADER)
    pinned_at = composed.index(notebook_context.PINNED_BLOCK_HEADER)
    instruction_at = composed.index("構成を考えて")
    assert vault_at < explicit_at < pinned_at < instruction_at


def test_pinned_block_is_not_recomposed_for_history(app_db):
    notebook = _create_notebook_on_app_db()
    notebook_store.set_notebook_brief(notebook["notebook_id"], "固定のbrief")

    composed = notebook_context.compose_user_text(
        "過去のメッセージ",
        None,
        notebook_id=notebook["notebook_id"],
    )

    assert notebook_context.PINNED_BLOCK_HEADER not in composed
    assert composed == "過去のメッセージ"


# ---------------------------------------------------------------------------
# Web API
# ---------------------------------------------------------------------------


def _create_notebook(client, token, name="講演準備") -> dict:
    response = client.post(
        "/api/v1/notebooks", json={"name": name}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]


def _register_manual(client, token, notebook_id: str, key: str) -> dict:
    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "manual",
                "canonical_key": key,
                "title": f"資料 {key}",
                "excerpt": "抜粋",
            }
        },
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_passage_on_app_db(source_id: str) -> dict:
    connection = get_db_connection()
    try:
        passage = _add_passage(connection, source_id)
        connection.commit()
    finally:
        connection.close()
    return passage


def test_brief_pin_and_fetch_routes(client, api_token):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]
    registered = _register_manual(client, api_token, notebook_id, "doc-1")
    source_id = registered["source"]["source_id"]

    brief_response = client.put(
        f"/api/v1/notebooks/{notebook_id}/brief",
        json={"brief": "祈りについて話す"},
        headers=_auth(api_token),
    )
    assert brief_response.status_code == 200, brief_response.text
    assert brief_response.json()["notebook"]["brief"] == "祈りについて話す"

    passage = _add_passage_on_app_db(source_id)
    pin_response = client.post(
        f"/api/v1/notebooks/{notebook_id}/pins",
        json={"passage_id": passage["passage_id"]},
        headers=_auth(api_token),
    )
    assert pin_response.status_code == 201, pin_response.text
    assert pin_response.json()["pin"]["passage_id"] == passage["passage_id"]

    detail = client.get(
        f"/api/v1/notebooks/{notebook_id}", headers=_auth(api_token)
    ).json()
    assert detail["notebook"]["brief"] == "祈りについて話す"
    assert [row["passage_id"] for row in detail["pinned_passages"]] == [
        passage["passage_id"]
    ]

    unpin_response = client.delete(
        f"/api/v1/notebooks/{notebook_id}/pins/{passage['passage_id']}",
        headers=_auth(api_token),
    )
    assert unpin_response.status_code == 200, unpin_response.text
    assert unpin_response.json()["removed"] is True


def test_notebook_list_reports_the_brief(client, api_token):
    notebook = _create_notebook(client, api_token)
    client.put(
        f"/api/v1/notebooks/{notebook['notebook_id']}/brief",
        json={"brief": "祈りについて話す"},
        headers=_auth(api_token),
    )

    listing = client.get("/api/v1/notebooks", headers=_auth(api_token))
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert [item["brief"] for item in items] == ["祈りについて話す"]


def test_brief_route_validates_length_and_unknown_fields(client, api_token):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]

    too_long = "あ" * (notebook_store.MAX_NOTEBOOK_BRIEF_CHARS + 1)
    response = client.put(
        f"/api/v1/notebooks/{notebook_id}/brief",
        json={"brief": too_long},
        headers=_auth(api_token),
    )
    assert response.status_code == 400, response.text

    unknown = client.put(
        f"/api/v1/notebooks/{notebook_id}/brief",
        json={"brief": "x", "name": "rename"},
        headers=_auth(api_token),
    )
    assert unknown.status_code == 422, unknown.text


def test_pin_route_rejects_cross_notebook_passage(client, api_token, app_db):
    first = _create_notebook(client, api_token, "講演準備")
    second = _create_notebook(client, api_token, "個人研究")
    registered = _register_manual(client, api_token, first["notebook_id"], "doc-1")
    passage = _add_passage_on_app_db(registered["source"]["source_id"])

    response = client.post(
        f"/api/v1/notebooks/{second['notebook_id']}/pins",
        json={"passage_id": passage["passage_id"]},
        headers=_auth(api_token),
    )
    assert response.status_code == 400, response.text

    missing = client.post(
        f"/api/v1/notebooks/{first['notebook_id']}/pins",
        json={"passage_id": "psg_missing"},
        headers=_auth(api_token),
    )
    assert missing.status_code == 404, missing.text


def test_archived_notebook_refuses_brief_and_fetch(client, api_token, app_db):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]
    registered = _register_manual(client, api_token, notebook_id, "doc-1")
    source_id = registered["source"]["source_id"]
    client.post(f"/api/v1/notebooks/{notebook_id}/archive", headers=_auth(api_token))

    brief = client.put(
        f"/api/v1/notebooks/{notebook_id}/brief",
        json={"brief": "x"},
        headers=_auth(api_token),
    )
    assert brief.status_code == 409, brief.text

    fetch = client.post(
        f"/api/v1/notebooks/{notebook_id}/fetch",
        json={"source_id": source_id},
        headers=_auth(api_token),
    )
    assert fetch.status_code == 409, fetch.text


def test_fetch_is_503_when_unconfigured_and_404_for_foreign_sources(
    client, api_token
):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]
    registered = _register_manual(client, api_token, notebook_id, "doc-1")
    source_id = registered["source"]["source_id"]

    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/fetch",
        json={"source_id": source_id},
        headers=_auth(api_token),
    )
    assert response.status_code == 503, response.text

    foreign = client.post(
        f"/api/v1/notebooks/{notebook_id}/fetch",
        json={"source_id": "src_foreign"},
        headers=_auth(api_token),
    )
    assert foreign.status_code == 404, foreign.text


def test_fetch_enqueues_and_reports_progress(client, api_token, app_db):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]
    registered = _register_manual(client, api_token, notebook_id, "doc-1")
    source_id = registered["source"]["source_id"]

    def _enqueue(notebook_id_arg: str, source_id_arg: str) -> dict:
        connection = get_db_connection()
        try:
            representation_id = ids.new_representation_id()
            representations.create_representation(
                connection,
                representation_id=representation_id,
                source_id=source_id_arg,
                kind="full_text",
                status=representations.STATUS_PENDING,
            )
            connection.commit()
        finally:
            connection.close()
        return {"job_id": representation_id, "state": "pending"}

    notebook_service.configure_notebook_fetch(_enqueue)

    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/fetch",
        json={"source_id": source_id},
        headers=_auth(api_token),
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["source_id"] == source_id
    assert payload["state"] == "pending"

    progress = client.get(
        f"/api/v1/notebooks/{notebook_id}/fetch/{payload['job_id']}",
        headers=_auth(api_token),
    )
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["job_id"] == payload["job_id"]
    assert body["source_id"] == source_id
    assert body["state"] == "pending"
    assert body["in_progress"] is True
    assert body["latest_representation"]["fetch_status"] == "pending"

    missing = client.get(
        f"/api/v1/notebooks/{notebook_id}/fetch/rep_missing",
        headers=_auth(api_token),
    )
    assert missing.status_code == 404, missing.text


def test_pinned_policy_route_requires_brief_or_pin(client, api_token):
    notebook = _create_notebook(client, api_token)
    notebook_id = notebook["notebook_id"]
    registered = _register_manual(client, api_token, notebook_id, "doc-1")
    notebook_source_id = registered["notebook_source"]["notebook_source_id"]

    rejected = client.patch(
        f"/api/v1/notebooks/{notebook_id}/sources/{notebook_source_id}",
        json={"context_policy": "pinned"},
        headers=_auth(api_token),
    )
    assert rejected.status_code == 400, rejected.text

    client.put(
        f"/api/v1/notebooks/{notebook_id}/brief",
        json={"brief": "祈りについて話す"},
        headers=_auth(api_token),
    )
    accepted = client.patch(
        f"/api/v1/notebooks/{notebook_id}/sources/{notebook_source_id}",
        json={"context_policy": "pinned"},
        headers=_auth(api_token),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["notebook_source"]["context_policy"] == "pinned"
