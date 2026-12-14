"""Notebook source context refs (docs/notebook/plan.md Phase 4 items 1-2).

The contract pinned here is the one the Notebook composer builds against:

- ``notebook_source`` refs are validated against the *session's* Notebook
  (server-side trusted id), never a client/LLM-supplied one,
- a removed membership degrades to a notice at run time instead of failing,
- excerpt bodies are re-read live on every turn and truncated by budget,
- passage selection changes the idempotency hash.

Tests use the per-test SQLite database and content store from
``tests/conftest.py``; nothing touches production data.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from obsidian_ai_hub.agents import notebook_context, runtime, store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import content_store, ids, representations
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.app import create_app
from tests import phase5_schema

KIND = notebook_context.NOTEBOOK_SOURCE_REF_KIND


@pytest.fixture
def client(api_token):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _phase5_schema():
    """Give the per-test database the Phase 5 shape (see tests/phase5_schema.py)."""
    connection = get_db_connection()
    try:
        phase5_schema.apply_phase5_schema(connection)
    finally:
        connection.close()
    yield


def _auth(api_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_token}"}


def _create_notebook(client, token, name="講演準備") -> dict:
    response = client.post(
        "/api/v1/notebooks", json={"name": name}, headers=_auth(token)
    )
    assert response.status_code == 201, response.text
    return response.json()["notebook"]


def _create_agent(client, token, name="Notebook Assistant") -> str:
    response = client.post(
        "/api/v1/agents",
        json={"name": name, "system_prompt": "Help with notebooks."},
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["agent"]["agent_id"]


def _create_chat(client, token, notebook_id: str, agent_id: str) -> dict:
    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/chats",
        json={"agent_id": agent_id},
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["session"]


def _register_source(client, token, notebook_id: str, key: str, excerpt: str) -> dict:
    response = client.post(
        f"/api/v1/notebooks/{notebook_id}/sources/register",
        json={
            "candidate": {
                "provider_kind": "manual",
                "canonical_key": key,
                "title": f"資料 {key}",
                "excerpt": excerpt,
            }
        },
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return _membership(notebook_id, key)


def _membership(notebook_id: str, key: str) -> dict:
    for item in notebook_store.list_notebook_sources(notebook_id):
        if item["source"]["canonical_key"] == key:
            return item
    raise AssertionError(f"membership for {key!r} not found")


def _notebook_ref(membership: dict, **extra) -> dict:
    ref = {
        "kind": KIND,
        "notebook_source_id": membership["notebook_source_id"],
    }
    ref.update(extra)
    return ref


def _add_source_with_excerpt(
    notebook_id: str,
    key: str,
    excerpt: str,
    *,
    position_label: str | None = None,
) -> dict:
    """Create a source + ready excerpt + membership directly in the store."""
    source = notebook_store.add_source(
        "manual", key, title=f"資料 {key}", normalized_url=None
    )
    stored = content_store.put_bytes(excerpt.encode("utf-8"))
    representation = notebook_store.add_representation(
        source["source_id"],
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
        provider_metadata=(
            {"position_label": position_label} if position_label else {}
        ),
    )
    membership = notebook_store.add_notebook_source(notebook_id, source["source_id"])
    return {
        "source": source,
        "representation": representation,
        "notebook_source": membership,
    }


def _add_excerpt_version(source_id: str, excerpt: str) -> dict:
    stored = content_store.put_bytes(excerpt.encode("utf-8"))
    return notebook_store.add_representation(
        source_id,
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
    )


def _create_notebook_session(agent_id: str, notebook_id: str) -> dict:
    session = store.create_session(agent_id, source="notebook")
    notebook_store.bind_session_to_notebook(session["session_id"], notebook_id)
    loaded = store.get_session(session["session_id"])
    assert loaded is not None
    return loaded


def _post_run(client, token, session_id: str, refs: list[dict], content="見て"):
    return client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={"content": content, "context_refs": refs},
        headers=_auth(token),
    )


def _stored_user_message(client, token, session_id: str) -> dict:
    detail = client.get(
        f"/api/v1/agent-sessions/{session_id}", headers=_auth(token)
    ).json()
    return next(m for m in detail["messages"] if m["role"] == "user")


async def _run_stream(agent, session, run, history, user_content, refs):
    captured: list = []
    mock_llm = MagicMock()

    async def astream(messages):
        captured.extend(messages)
        yield AIMessageChunk(content="ok")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm", return_value=mock_llm
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=history,
                user_content=user_content,
                context_refs=refs,
            )
        ]
    payloads = [json.loads(e.removeprefix("data: ").strip()) for e in events]
    assert payloads[-1]["type"] == "done"
    return [
        m.content for m in captured if m.__class__.__name__ == "HumanMessage"
    ]


# ---------------------------------------------------------------------------
# Intake validation
# ---------------------------------------------------------------------------


def test_intake_rejects_notebook_ref_on_chat_session(client, api_token):
    agent_id = _create_agent(client, api_token)
    session = client.post(
        f"/api/v1/agents/{agent_id}/sessions", json={}, headers=_auth(api_token)
    ).json()["session"]

    res = _post_run(
        client,
        api_token,
        session["session_id"],
        [{"kind": KIND, "notebook_source_id": "nbs_missing"}],
    )
    assert res.status_code == 400
    assert "Notebook sessions" in res.json()["detail"]


def test_intake_rejects_membership_from_another_notebook(client, api_token):
    notebook_a = _create_notebook(client, api_token, name="A")
    membership = _register_source(
        client, api_token, notebook_a["notebook_id"], "doc-a", "Aの抜粋"
    )
    notebook_b = _create_notebook(client, api_token, name="B")
    agent_id = _create_agent(client, api_token)
    chat_b = _create_chat(
        client, api_token, notebook_b["notebook_id"], agent_id
    )

    res = _post_run(
        client,
        api_token,
        chat_b["session_id"],
        [_notebook_ref(membership)],
    )
    assert res.status_code == 400
    assert "not found in this Notebook" in res.json()["detail"]


def test_intake_rejects_unknown_membership(client, api_token):
    notebook = _create_notebook(client, api_token)
    agent_id = _create_agent(client, api_token)
    chat = _create_chat(client, api_token, notebook["notebook_id"], agent_id)

    res = _post_run(
        client,
        api_token,
        chat["session_id"],
        [{"kind": KIND, "notebook_source_id": "nbs_unknown"}],
    )
    assert res.status_code == 400


def test_intake_rejects_representation_of_another_source(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    first = _register_source(client, api_token, notebook_id, "doc-1", "第一の抜粋")
    second = _register_source(client, api_token, notebook_id, "doc-2", "第二の抜粋")
    other_representation_id = second["representations"][0]["representation_id"]
    agent_id = _create_agent(client, api_token)
    chat = _create_chat(client, api_token, notebook_id, agent_id)

    res = _post_run(
        client,
        api_token,
        chat["session_id"],
        [
            _notebook_ref(
                first, representation_id=other_representation_id
            )
        ],
    )
    assert res.status_code == 400
    assert "Representation not found" in res.json()["detail"]


def test_intake_rejects_representation_that_is_not_ready(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    membership = _register_source(client, api_token, notebook_id, "doc-1", "抜粋")
    agent_id = _create_agent(client, api_token)
    chat = _create_chat(client, api_token, notebook_id, agent_id)

    pending_id = ids.new_representation_id()
    conn = get_db_connection()
    try:
        representations.create_representation(
            conn,
            representation_id=pending_id,
            source_id=membership["source_id"],
            kind="full_text",
            status=representations.STATUS_PENDING,
        )
        conn.commit()
    finally:
        conn.close()

    res = _post_run(
        client,
        api_token,
        chat["session_id"],
        [_notebook_ref(membership, representation_id=pending_id)],
    )
    assert res.status_code == 400
    assert "not ready" in res.json()["detail"]


def test_intake_rejects_unknown_kind_and_shared_limit(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    membership = _register_source(client, api_token, notebook_id, "doc-1", "抜粋")
    agent_id = _create_agent(client, api_token)
    chat = _create_chat(client, api_token, notebook_id, agent_id)

    unknown = _post_run(
        client, api_token, chat["session_id"], [{"kind": "passage", "path": "a.md"}]
    )
    assert unknown.status_code == 400

    too_many = _post_run(
        client,
        api_token,
        chat["session_id"],
        [_notebook_ref(membership) for _ in range(6)],
    )
    assert too_many.status_code == 400

    # Mixed kinds share the same budget of five.
    mixed = [
        _notebook_ref(membership),
        {"kind": "vault_file", "path": "note-a.md"},
    ] * 3
    res = _post_run(client, api_token, chat["session_id"], mixed)
    assert res.status_code == 400


def test_intake_stores_canonical_notebook_ref(client, api_token):
    notebook_id = _create_notebook(client, api_token)["notebook_id"]
    membership = _register_source(client, api_token, notebook_id, "doc-1", "抜粋")
    representation_id = membership["representations"][0]["representation_id"]
    agent_id = _create_agent(client, api_token)
    chat = _create_chat(client, api_token, notebook_id, agent_id)

    res = _post_run(
        client,
        api_token,
        chat["session_id"],
        [
            _notebook_ref(
                membership,
                representation_id=representation_id,
                passage_id="passage-7",
            )
        ],
    )
    assert res.status_code == 202, res.text
    stored = _stored_user_message(client, api_token, chat["session_id"])
    assert stored["context_refs"] == [
        {
            "kind": KIND,
            "notebook_source_id": membership["notebook_source_id"],
            "representation_id": representation_id,
            "passage_id": "passage-7",
        }
    ]

    # Omitted optional ids stay canonical (explicit None). A separate chat
    # keeps this assertion independent of the active-run guard.
    plain_chat = _create_chat(client, api_token, notebook_id, agent_id)
    plain = _post_run(
        client, api_token, plain_chat["session_id"], [_notebook_ref(membership)]
    )
    assert plain.status_code == 202, plain.text
    messages = client.get(
        f"/api/v1/agent-sessions/{plain_chat['session_id']}", headers=_auth(api_token)
    ).json()["messages"]
    latest = [m for m in messages if m["role"] == "user"][-1]
    assert latest["context_refs"] == [
        {
            "kind": KIND,
            "notebook_source_id": membership["notebook_source_id"],
            "representation_id": None,
            "passage_id": None,
        }
    ]


# ---------------------------------------------------------------------------
# Normalization and idempotency
# ---------------------------------------------------------------------------


def test_normalize_notebook_refs_keeps_selection_canonical():
    refs = notebook_context.normalize_notebook_source_refs(
        [
            {"kind": KIND, "notebook_source_id": " nbs_1 "},
            {"kind": KIND, "notebook_source_id": "nbs_1"},
            {
                "kind": KIND,
                "notebook_source_id": "nbs_1",
                "representation_id": "rep_1",
            },
            {"kind": KIND, "notebook_source_id": "nbs_1", "passage_id": 3},
            {"kind": "vault_file", "path": "note.md"},
            {"kind": KIND, "notebook_source_id": ""},
        ]
    )
    assert refs == [
        {
            "kind": KIND,
            "notebook_source_id": "nbs_1",
            "representation_id": None,
            "passage_id": None,
        },
        {
            "kind": KIND,
            "notebook_source_id": "nbs_1",
            "representation_id": "rep_1",
            "passage_id": None,
        },
    ]


def test_idempotency_hash_tracks_passage_selection():
    base = {
        "kind": KIND,
        "notebook_source_id": "nbs_1",
        "representation_id": "rep_1",
        "passage_id": "p1",
    }
    same = dict(base)
    other_passage = {**base, "passage_id": "p2"}
    other_representation = {**base, "representation_id": "rep_2"}

    first = store.compute_idempotency_hash("q", context_refs=[base])
    assert first == store.compute_idempotency_hash("q", context_refs=[same])
    assert first != store.compute_idempotency_hash("q", context_refs=[other_passage])
    assert first != store.compute_idempotency_hash(
        "q", context_refs=[other_representation]
    )


def test_same_key_with_different_passage_conflicts():
    agent = store.create_agent(name="Passage Agent", system_prompt="x")
    session = store.create_session(agent["agent_id"])
    key = "idem-passage-1"
    ref = {
        "kind": KIND,
        "notebook_source_id": "nbs_1",
        "representation_id": None,
        "passage_id": "p1",
    }
    _, first = store.start_queued_run(
        session["session_id"], "text", idempotency_key=key, context_refs=[ref]
    )
    _, replay = store.start_queued_run(
        session["session_id"], "text", idempotency_key=key, context_refs=[ref]
    )
    assert replay["run_id"] == first["run_id"]
    with pytest.raises(ValueError, match="conflict"):
        store.start_queued_run(
            session["session_id"],
            "text",
            idempotency_key=key,
            context_refs=[{**ref, "passage_id": "p2"}],
        )


# ---------------------------------------------------------------------------
# Runtime resolution, liveness, degradation
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_runtime_injects_and_rereads_notebook_source_live():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    created = _add_source_with_excerpt(
        notebook_id, "doc-live", "最初の抜粋", position_label="15"
    )
    agent = store.create_agent(name="Notebook Runtime", system_prompt="x")
    session = _create_notebook_session(agent["agent_id"], notebook_id)
    ref = _notebook_ref(created["notebook_source"])

    user_msg, run = store.start_user_run(
        session["session_id"], "構成を考えて", context_refs=[ref]
    )
    texts = await _run_stream(
        agent,
        session,
        run,
        store.list_messages(session["session_id"]),
        "構成を考えて",
        [ref],
    )
    assert "最初の抜粋" in texts[-1]
    assert "15" in texts[-1]
    assert notebook_context.CONTEXT_BLOCK_NOTE in texts[-1]
    assert texts[-1].index("最初の抜粋") < texts[-1].index("構成を考えて")

    # A new excerpt version is picked up on the next turn without re-sending
    # anything; the old body must be gone.
    _add_excerpt_version(created["source"]["source_id"], "更新された抜粋")
    user_msg, run = store.start_user_run(
        session["session_id"], "続けて", context_refs=[ref]
    )
    texts = await _run_stream(
        agent,
        session,
        run,
        store.list_messages(session["session_id"]),
        "続けて",
        [ref],
    )
    assert "更新された抜粋" in texts[-1]
    assert "最初の抜粋" not in texts[-1]


@pytest.mark.anyio
async def test_runtime_degrades_after_membership_removal():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    created = _add_source_with_excerpt(notebook_id, "doc-removed", "消える本文")
    agent = store.create_agent(name="Removed Ref Agent", system_prompt="x")
    session = _create_notebook_session(agent["agent_id"], notebook_id)
    ref = _notebook_ref(created["notebook_source"])

    user_msg, run = store.start_user_run(
        session["session_id"], "見て", context_refs=[ref]
    )
    notebook_store.remove_notebook_source(
        created["notebook_source"]["notebook_source_id"]
    )
    texts = await _run_stream(
        agent,
        session,
        run,
        store.list_messages(session["session_id"]),
        "見て",
        [ref],
    )
    assert notebook_context.NOTICE_REMOVED in texts[-1]
    assert "消える本文" not in texts[-1]


@pytest.mark.anyio
async def test_runtime_injects_nothing_without_explicit_refs():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    _add_source_with_excerpt(notebook_id, "doc-idle", "自動では入らない本文")
    agent = store.create_agent(name="No Auto Agent", system_prompt="x")
    session = _create_notebook_session(agent["agent_id"], notebook_id)

    user_msg, run = store.start_user_run(session["session_id"], "構成を考えて")
    texts = await _run_stream(
        agent,
        session,
        run,
        store.list_messages(session["session_id"]),
        "構成を考えて",
        None,
    )
    assert texts[-1] == "構成を考えて"
    assert "自動では入らない本文" not in texts[-1]


@pytest.mark.anyio
async def test_runtime_trusted_ctx_carries_session_notebook_id():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    agent = store.create_agent(name="Ctx Agent", system_prompt="x")
    session = _create_notebook_session(agent["agent_id"], notebook_id)
    user_msg, run = store.start_user_run(session["session_id"], "hi")

    captured: dict = {}

    def fake_resolve(tool_ids, trusted_ctx):
        captured["ctx"] = dict(trusted_ctx)
        return []

    mock_llm = MagicMock()

    async def astream(_messages):
        yield AIMessageChunk(content="ok")

    mock_llm.astream.side_effect = astream
    mock_llm.bind_tools.return_value = mock_llm

    with (
        patch(
            "obsidian_ai_hub.agents.runtime.create_langchain_llm",
            return_value=mock_llm,
        ),
        patch(
            "obsidian_ai_hub.agents.runtime.registry.resolve_tools_with_context",
            side_effect=fake_resolve,
        ),
    ):
        events = [
            event
            async for event in runtime.generate_agent_stream(
                agent=agent,
                session=session,
                run=run,
                history_messages=[user_msg],
                user_content="hi",
            )
        ]

    assert events
    assert captured["ctx"]["notebook_id"] == notebook_id


# ---------------------------------------------------------------------------
# Block building: order, truncation, missing Notebook scope
# ---------------------------------------------------------------------------


def test_block_order_is_vault_then_notebook_then_instruction():
    vault = config.PRIMARY_VAULT_PATH
    (vault / "outline.md").write_text("# 筋書き\nVaultの本文\n", encoding="utf-8")
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    created = _add_source_with_excerpt(notebook_id, "doc-order", "資料の本文")

    composed = notebook_context.compose_user_text(
        "構成を考えて",
        [
            _notebook_ref(created["notebook_source"]),
            {"kind": "vault_file", "vault_id": "main", "path": "outline.md"},
        ],
        notebook_id=notebook_id,
    )
    assert composed.index("Vaultの本文") < composed.index("資料の本文")
    assert composed.index("資料の本文") < composed.index("構成を考えて")
    assert notebook_context.CONTEXT_BLOCK_NOTE in composed


def test_source_block_truncates_per_reference():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    created = _add_source_with_excerpt(notebook_id, "doc-long", "あ" * 9000)

    block = notebook_context.build_source_block(
        [_notebook_ref(created["notebook_source"])], notebook_id=notebook_id
    )
    assert "あ" * notebook_context.MAX_NOTEBOOK_REF_CHARS in block
    assert "あ" * (notebook_context.MAX_NOTEBOOK_REF_CHARS + 1) not in block
    assert f"先頭{notebook_context.MAX_NOTEBOOK_REF_CHARS}文字" in block


def test_source_block_truncates_total_budget(monkeypatch):
    monkeypatch.setattr(notebook_context, "MAX_NOTEBOOK_TOTAL_CHARS", 5000)
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    first = _add_source_with_excerpt(notebook_id, "doc-budget-1", "い" * 6000)
    second = _add_source_with_excerpt(notebook_id, "doc-budget-2", "う" * 6000)

    block = notebook_context.build_source_block(
        [
            _notebook_ref(first["notebook_source"]),
            _notebook_ref(second["notebook_source"]),
        ],
        notebook_id=notebook_id,
    )
    assert "い" * 4000 in block
    # The second body gets only the remaining budget, not another 4000 chars.
    assert "う" * 4000 not in block
    assert block.count("文字のみ参照しています") == 2


def test_source_block_without_notebook_id_degrades():
    block = notebook_context.build_source_block(
        [{"kind": KIND, "notebook_source_id": "nbs_1"}], notebook_id=None
    )
    assert notebook_context.NOTICE_NO_NOTEBOOK in block


def test_source_block_with_missing_notebook_row_uses_scope_notice():
    block = notebook_context.build_source_block(
        [{"kind": KIND, "notebook_source_id": "nbs_1"}],
        notebook_id="nb_missing",
    )
    assert notebook_context.NOTICE_NO_NOTEBOOK in block
    assert notebook_context.NOTICE_REMOVED not in block


def test_passage_ref_resolves_parent_excerpt_in_phase4():
    notebook = notebook_store.create_notebook("講演準備")
    notebook_id = notebook["notebook_id"]
    created = _add_source_with_excerpt(notebook_id, "doc-passage", "親抜粋の本文")

    block = notebook_context.build_source_block(
        [_notebook_ref(created["notebook_source"], passage_id="passage-1")],
        notebook_id=notebook_id,
    )
    assert "親抜粋の本文" in block
    assert "passage-1" in block
