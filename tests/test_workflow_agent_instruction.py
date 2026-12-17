"""Agent Node optional task instruction: validation, resolution and execution."""

from __future__ import annotations

from types import SimpleNamespace

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.workflow import store as workflow_store
from obsidian_ai_hub.workflow.execution import NodeOutcome, WorkflowEngine
from obsidian_ai_hub.workflow.runners import DefaultNodeRunner
from obsidian_ai_hub.workflow.validation import validate_graph


def _node(node_id: str, node_type: str, config: dict) -> dict:
    return {
        "node_id": node_id,
        "node_type": node_type,
        "config": config,
    }


def _edge(edge_id: str, source: str, target: str) -> dict:
    return {
        "edge_id": edge_id,
        "source_node_id": source,
        "target_node_id": target,
        "edge_kind": "normal",
        "condition": None,
        "order_index": 0,
    }


def _agent_validation_errors(
    instruction: object,
    *,
    extra_nodes: list[dict] | None = None,
    inputs_schema: dict | None = None,
) -> list[str]:
    agent = _node(
        "ag",
        "agent",
        {
            "agent_id": "agent_1",
            "instruction": instruction,
            "inputs": {"task": "x"},
            "output_schema": {"type": "object", "properties": {}},
        },
    )
    end = _node("done", "terminal", {"outcome": "success"})
    nodes = [*(extra_nodes or []), agent, end]
    if extra_nodes:
        edges = [
            _edge("e0", extra_nodes[0]["node_id"], "ag"),
            _edge("e1", "ag", "done"),
        ]
    else:
        edges = [_edge("e1", "ag", "done")]
    return validate_graph(
        nodes=nodes,
        edges=edges,
        inputs_schema=inputs_schema
        or {
            "type": "object",
            "properties": {
                "instruction": {"type": "string"},
                "count": {"type": "integer"},
                "items": {"type": "array", "items": {"type": "string"}},
            },
        },
        capability_enabled=lambda key: True,
        agent_exists=lambda agent_id: True,
    )


def test_validate_agent_instruction_accepts_literal_reference_and_pipe():
    assert _agent_validation_errors("計画だけを立ててください") == []
    assert (
        _agent_validation_errors({"$ref": "run.inputs.instruction"}) == []
    )
    assert (
        _agent_validation_errors(
            {
                "$ref": "run.inputs.instruction",
                "pipe": [{"op": "truncate", "args": {"max_len": 20}}],
            }
        )
        == []
    )


def test_validate_agent_instruction_rejects_invalid_shapes_and_types():
    assert any(
        "instruction" in error
        for error in _agent_validation_errors(123)
    )
    assert any(
        "instruction" in error
        for error in _agent_validation_errors(
            {
                "$expr": {
                    "kind": "date_math",
                    "version": 1,
                    "anchor": "now",
                    "math": "/d",
                    "timezone": "Asia/Tokyo",
                    "week_starts_on": "monday",
                    "result": "date",
                }
            }
        )
    )
    assert any(
        "string" in error
        for error in _agent_validation_errors({"$ref": "run.inputs.count"})
    )
    assert any(
        "run.inputs" in error
        for error in _agent_validation_errors({"$ref": "run.inputs.missing"})
    )


def test_validate_agent_instruction_rejects_narrative_source():
    source = _node(
        "spec",
        "capability",
        {
            "capability_key": "specialist_agent",
            "target": {"agent_id": "agent_1"},
            "inputs": {"task": "x"},
        },
    )
    errors = _agent_validation_errors(
        {"$ref": "nodes.spec.output.narrative.text"},
        extra_nodes=[source],
    )
    assert any("flow_contract" in error for error in errors), errors


def test_validate_agent_instruction_rejects_loop_iteration_reference():
    loop_node = _node(
        "loop",
        "loop",
        {
            "state_schema": {
                "type": "object",
                "properties": {"done": {"type": "boolean"}},
            },
            "input_mapping": {"done": True},
            "continuation_condition": {
                "from_path": "loop.state.done",
                "operator": "equals",
                "value": False,
            },
            "max_iterations": 1,
            "entry_node_id": "ag",
        },
    )
    agent_node = {
        "node_id": "ag",
        "node_type": "agent",
        "parent_loop_node_id": "loop",
        "config": {
            "agent_id": "agent_1",
            "instruction": {"$ref": "loop.iteration"},
            "inputs": {},
            "output_schema": {"type": "object", "properties": {}},
        },
    }
    result_node = {
        "node_id": "result",
        "node_type": "loop_result",
        "parent_loop_node_id": "loop",
        "config": {"output_mapping": {"done": True}},
    }
    end_node = _node("done", "terminal", {"outcome": "success"})
    errors = validate_graph(
        nodes=[loop_node, agent_node, result_node, end_node],
        edges=[
            _edge("e_loop", "loop", "done"),
            _edge("e_child", "ag", "result"),
        ],
        inputs_schema={"type": "object", "properties": {}},
        capability_enabled=lambda key: True,
        agent_exists=lambda agent_id: True,
    )
    assert any(
        "instruction" in error and "string" in error for error in errors
    ), errors


class _FakeRunner:
    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def run(self, *, node, inputs, context):
        self.calls += 1
        return self.handler(node, inputs, context)


def _setup_run(
    instruction_config: object,
    inputs_schema: dict,
    run_inputs: dict,
) -> dict:
    workflow = workflow_store.create_workflow(
        "instruction-test", inputs_schema=inputs_schema
    )
    revision = workflow["revision"]
    workflow_store.set_revision_graph(
        revision["revision_id"],
        [
            _node(
                "ag",
                "agent",
                {
                    "agent_id": "agent_1",
                    "instruction": instruction_config,
                    "inputs": {"task": {"$ref": "run.inputs.task"}},
                    "output_schema": {"type": "object", "properties": {}},
                },
            ),
            _node("done", "terminal", {"outcome": "success"}),
        ],
        [_edge("e1", "ag", "done")],
    )
    workflow_store.publish_revision(revision["revision_id"])
    workflow_store.create_run(
        workflow["workflow_id"], revision["revision_id"], run_inputs
    )
    claimed = workflow_store.claim_run("test-instance")
    assert claimed is not None
    return claimed


def test_engine_resolves_run_input_instruction_before_runner():
    run = _setup_run(
        {"$ref": "run.inputs.instruction"},
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "instruction": {"type": "string"},
            },
            "required": ["task"],
        },
        {"task": "analyze", "instruction": "unique-run-instruction"},
    )
    seen: list[object] = []

    def handler(node, inputs, context):
        seen.append((node, inputs))
        return NodeOutcome(status="succeeded", output={})

    outcome = WorkflowEngine(_FakeRunner(handler)).execute(run)
    assert outcome.kind == "completed"
    assert seen[0][0]["config"]["instruction"] == "unique-run-instruction"
    assert seen[0][1] == {"task": "analyze"}
    # The persisted graph snapshot keeps the reference, not the resolved text.
    stored = workflow_store.get_run(run["run_id"])
    stored_node = next(
        n for n in stored["graph_snapshot"]["nodes"] if n["node_id"] == "ag"
    )
    assert stored_node["config"]["instruction"] == {
        "$ref": "run.inputs.instruction"
    }


def test_engine_fails_node_before_runner_when_instruction_not_string():
    run = _setup_run(
        {
            "$ref": "run.inputs.items",
            "pipe": [{"op": "slice", "args": {"limit": 1}}],
        },
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "items": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["task", "items"],
        },
        {"task": "analyze", "items": ["not", "a", "string"]},
    )
    runner = _FakeRunner(
        lambda node, inputs, context: NodeOutcome(
            status="succeeded", output={}
        )
    )
    outcome = WorkflowEngine(runner).execute(run)
    assert outcome.kind == "failed"
    assert runner.calls == 0
    row = workflow_store.list_run_nodes(run["run_id"])[0]
    assert row["status"] == "failed"
    assert "指示文の解決" in (row["error_summary"] or "")


def test_engine_fails_node_before_runner_when_optional_instruction_missing():
    run = _setup_run(
        {"$ref": "run.inputs.instruction"},
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "instruction": {"type": "string"},
            },
            "required": ["task"],
        },
        {"task": "analyze"},
    )
    runner = _FakeRunner(
        lambda node, inputs, context: NodeOutcome(
            status="succeeded", output={}
        )
    )
    outcome = WorkflowEngine(runner).execute(run)
    assert outcome.kind == "failed"
    assert runner.calls == 0


def test_default_runner_sends_resolved_instruction_to_agent(monkeypatch):
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        agent_store,
        "get_agent",
        lambda agent_id: {"agent_id": agent_id, "name": "child"},
    )
    monkeypatch.setattr(
        agent_store,
        "create_session",
        lambda agent_id, title=None, source=None: {"session_id": "sess_1"},
    )

    def start_run(session_id, content, created_instance_id=None):
        captured["content"] = content
        return {}, {"run_id": "arun_1"}

    monkeypatch.setattr(agent_store, "start_queued_run", start_run)
    monkeypatch.setattr(
        agent_store,
        "get_run",
        lambda run_id: {
            "run_id": run_id,
            "status": "succeeded",
            "assistant_message_id": "amsg_1",
        },
    )
    monkeypatch.setattr(
        agent_store,
        "get_message",
        lambda message_id: {
            "message_id": message_id,
            "content": '{"result": "ok"}',
        },
    )
    monkeypatch.setattr(
        "obsidian_ai_hub.tasks.directional.fingerprint_agent_config",
        lambda agent: SimpleNamespace(model_dump=lambda: {}),
    )

    run = _setup_run(
        {"$ref": "run.inputs.instruction"},
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "instruction": {"type": "string"},
            },
            "required": ["task", "instruction"],
        },
        {"task": "analyze", "instruction": "unique-run-instruction"},
    )
    outcome = WorkflowEngine(DefaultNodeRunner(poll_interval=0.01)).execute(run)
    assert outcome.kind == "completed"
    content = str(captured["content"])
    assert content.startswith("unique-run-instruction")
    assert '"task": "analyze"' in content
    row = workflow_store.list_run_nodes(run["run_id"])[0]
    assert row["child_kind"] == "agent"
    assert row["child_run_id"] == "arun_1"
