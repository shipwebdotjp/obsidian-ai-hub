"""Agent Node child-run linkage used to reach attributed LLM call logs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.workflow import runners, store as workflow_store


def test_run_agent_persists_child_run_before_wait_failure(
    monkeypatch, test_memory_db_path
):
    """A failure while waiting must not lose the Agent Run reference.

    The reference is written right after the child run is created, before
    the wait, so a timeout, crash, cancel, or schema failure still lets the
    Run detail reach the Agent Run and its attributed LLM calls.
    """
    workflow = workflow_store.create_workflow("attribution")
    revision_id = workflow["revision"]["revision_id"]
    workflow_store.set_revision_graph(
        revision_id,
        [
            {
                "node_id": "n_agent",
                "node_type": "agent",
                "config": {"agent_id": "ag_1"},
            },
            {
                "node_id": "n_end",
                "node_type": "terminal",
                "config": {"outcome": "success"},
            },
        ],
        [
            {
                "edge_id": "e1",
                "source_node_id": "n_agent",
                "target_node_id": "n_end",
                "edge_kind": "normal",
                "condition": None,
                "order_index": 0,
            }
        ],
    )
    workflow_store.publish_revision(revision_id)
    run = workflow_store.create_run(workflow["workflow_id"], revision_id, {})
    workflow_store.upsert_run_node(
        run_id=run["run_id"],
        node_id="n_agent",
        activation_id="act_agent_fail",
        attempt=1,
        status="running",
    )

    monkeypatch.setattr(
        agent_store,
        "get_agent",
        lambda agent_id: {
            "agent_id": agent_id,
            "name": "child",
            "provider": "openai",
            "model": "gpt-test",
            "tool_ids": [],
            "default_vault_ids": ["main"],
        },
    )
    monkeypatch.setattr(
        agent_store, "create_session", lambda *a, **k: {"session_id": "sess_1"}
    )
    monkeypatch.setattr(
        agent_store,
        "start_queued_run",
        lambda *a, **k: ({}, {"run_id": "arun_fail"}),
    )
    monkeypatch.setattr(
        "obsidian_ai_hub.tasks.directional.fingerprint_agent_config",
        lambda agent: SimpleNamespace(model_dump=lambda: {}),
    )

    runner = runners.DefaultNodeRunner()

    def _disappeared(*_args, **_kwargs):
        raise ValueError("child run disappeared")

    monkeypatch.setattr(runner, "_wait_for_agent_run", _disappeared)

    node = {
        "node_id": "n_agent",
        "node_type": "agent",
        "config": {"agent_id": "ag_1"},
    }
    with pytest.raises(ValueError):
        runner._run_agent(
            node,
            {},
            {
                "run_id": run["run_id"],
                "node_id": "n_agent",
                "activation_id": "act_agent_fail",
                "attempt": 1,
            },
        )

    row = workflow_store.get_run_node("act_agent_fail")
    assert row is not None
    assert row["status"] == "running"
    assert row["child_kind"] == "agent"
    assert row["child_run_id"] == "arun_fail"
