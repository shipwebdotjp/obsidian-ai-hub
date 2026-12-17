import { describe, expect, it } from "vitest";
import {
  STRICT_DEFAULT_CAPABILITY_KEYS,
  buildReferenceGroups,
  conditionCandidates,
  createEdge,
  createNode,
  defaultNodeConfig,
  isReferencePath,
  nodeOptionLabel,
  parseConditionValue,
  referenceSchemaAt,
  removeNode,
  validateGraphShape,
  type WorkflowEdge,
  type WorkflowNode,
} from "./graphModel";

function node(
  id: string,
  type: WorkflowNode["node_type"],
  config: Record<string, unknown>,
  parent: string | null = null,
): WorkflowNode {
  return {
    node_id: id,
    node_type: type,
    config,
    parent_loop_node_id: parent,
    ui_position: { x: 0, y: 0 },
  };
}

function edge(id: string, source: string, target: string): WorkflowEdge {
  return {
    edge_id: id,
    source_node_id: source,
    target_node_id: target,
    edge_kind: "normal",
    condition: null,
    order_index: 0,
  };
}

const capability = (key = "vault_search") => ({
  capability_key: key,
  inputs: {},
});

describe("graphModel", () => {
  it("creates nodes with type-specific defaults", () => {
    const node = createNode("capability", { x: 10, y: 20 }, "vault_search");
    expect(node.node_type).toBe("capability");
    expect(node.config.capability_key).toBe("vault_search");
    expect(node.ui_position).toEqual({ x: 10, y: 20 });
    expect(Number(defaultNodeConfig("loop").max_iterations)).toBeGreaterThan(0);
    expect(defaultNodeConfig("terminal").outcome).toBe("success");
  });

  it("removes loop children together with the loop node", () => {
    const nodes = [
      node("loop", "loop", defaultNodeConfig("loop")),
      node("child", "capability", capability(), "loop"),
      node("end", "terminal", { outcome: "success" }),
    ];
    const edges = [edge("e1", "loop", "end")];
    const result = removeNode(nodes, edges, "loop");
    expect(result.nodes.map((n) => n.node_id)).toEqual(["end"]);
    expect(result.edges).toHaveLength(0);
  });

  it("reports a missing entry node", () => {
    const nodes = [
      node("a", "capability", capability()),
      node("b", "capability", capability()),
      node("end", "terminal", { outcome: "success" }),
    ];
    const edges = [edge("e1", "a", "end"), edge("e2", "b", "end")];
    const issues = validateGraphShape(nodes, edges, { type: "object" });
    expect(issues.some((issue) => issue.code === "entry_count")).toBe(true);
  });

  it("detects a cycle", () => {
    const nodes = [
      node("a", "capability", capability()),
      node("b", "capability", capability()),
    ];
    const edges = [edge("e1", "a", "b"), edge("e2", "b", "a")];
    const issues = validateGraphShape(nodes, edges, { type: "object" });
    expect(issues.some((issue) => issue.code === "cycle")).toBe(true);
  });

  it("requires a target for target-based capabilities", () => {
    const schemas = {
      specialist_agent: {
        type: "object",
        properties: { agent_id: { type: "string" } },
        required: ["agent_id"],
      },
    };
    const end = node("end", "terminal", { outcome: "success" });

    const missing = [
      node("a", "capability", { capability_key: "specialist_agent", inputs: {} }),
      end,
    ];
    expect(
      validateGraphShape(missing, [], { type: "object" }, schemas).some(
        (issue) => issue.code === "capability_target_required",
      ),
    ).toBe(true);

    const partial = [
      node("a", "capability", {
        capability_key: "specialist_agent",
        target: {},
        inputs: {},
      }),
      end,
    ];
    expect(
      validateGraphShape(partial, [], { type: "object" }, schemas).some(
        (issue) => issue.message === "target.agent_id が必要です",
      ),
    ).toBe(true);

    const present = [
      node("a", "capability", {
        capability_key: "specialist_agent",
        target: { agent_id: "agent_1" },
        inputs: {},
      }),
      end,
    ];
    expect(
      validateGraphShape(present, [], { type: "object" }, schemas).some(
        (issue) => issue.code === "capability_target_required",
      ),
    ).toBe(false);
  });

  it("requires capability and agent targets", () => {
    const nodes = [
      node("a", "capability", { inputs: {} }),
      node("agent", "agent", { inputs: {} }),
    ];
    const issues = validateGraphShape(nodes, [], { type: "object" });
    expect(issues.some((issue) => issue.code === "capability_key_required")).toBe(
      true,
    );
    expect(issues.some((issue) => issue.code === "agent_id_required")).toBe(true);
  });

  it("validates the optional agent instruction shape", () => {
    const end = node("end", "terminal", { outcome: "success" });
    const issuesFor = (instruction: unknown) =>
      validateGraphShape(
        [
          node("agent", "agent", { agent_id: "a1", instruction }),
          end,
        ],
        [edge("e1", "agent", "end")],
        {
          type: "object",
          properties: {
            instruction: { type: "string" },
            count: { type: "integer" },
          },
        },
      );
    expect(issuesFor("plan only")).toEqual([]);
    expect(issuesFor({ $ref: "run.inputs.instruction" })).toEqual([]);
    expect(
      issuesFor(3).some((issue) => issue.code === "agent_instruction"),
    ).toBe(true);
    expect(
      issuesFor({ $ref: "" }).some(
        (issue) => issue.code === "agent_instruction",
      ),
    ).toBe(true);
    expect(
      issuesFor({ $ref: "run.inputs.missing" }).some(
        (issue) => issue.code === "reference_scope",
      ),
    ).toBe(true);
    expect(
      issuesFor({
        $ref: "run.inputs.instruction",
        pipe: [{ op: "not-an-op" }],
      }).length,
    ).toBeGreaterThan(0);
    expect(
      issuesFor({ $ref: "run.inputs.count" }).some(
        (issue) => issue.code === "agent_instruction",
      ),
    ).toBe(true);
    expect(
      issuesFor({
        $ref: "run.inputs.count",
        pipe: [{ op: "default", args: { value: "x" } }],
      }),
    ).toEqual([]);
  });

  it("filters agent instruction reference candidates to strings", () => {
    const agent = node("agent", "agent", { agent_id: "a1" });
    const groups = buildReferenceGroups([agent], null, {
      type: "object",
      properties: {
        instruction: { type: "string" },
        mode: { type: "string", enum: ["a", "b"] },
        count: { type: "integer" },
      },
    }, { acceptedKinds: ["structured"], acceptedTypes: ["string"] });
    const paths = groups.flatMap((group) =>
      group.fields.map((field) => field.path),
    );
    expect(paths).toContain("run.inputs.instruction");
    expect(paths).toContain("run.inputs.mode");
    expect(paths).not.toContain("run.inputs.count");
  });

  it("checks capability output types for agent instructions", () => {
    const cap = node("cap", "capability", {
      capability_key: "custom_cap",
      inputs: {},
      fail_on_output_mismatch: true,
    });
    const agent = node("agent", "agent", {
      agent_id: "a1",
      instruction: { $ref: "nodes.cap.output.count" },
    });
    const end = node("end", "terminal", { outcome: "success" });
    const issues = validateGraphShape(
      [cap, agent, end],
      [edge("e1", "cap", "agent"), edge("e2", "agent", "end")],
      { type: "object" },
      undefined,
      {
        capabilityOutputSchemas: {
          custom_cap: {
            type: "object",
            properties: { count: { type: "integer" } },
            required: ["count"],
          },
        },
      },
    );
    expect(
      issues.some(
        (issue) =>
          issue.code === "agent_instruction" && issue.nodeId === "agent",
      ),
    ).toBe(true);
  });

  it("validates reference scope and accepts indexed run inputs", () => {
    const nodes = [
      node("a", "capability", {
        capability_key: "vault_search",
        inputs: { q: { $ref: "run.inputs.items[0]" } },
      }),
      node("bad", "capability", {
        capability_key: "vault_search",
        inputs: { q: { $ref: "nodes.missing.output.x" } },
      }),
    ];
    const issues = validateGraphShape(nodes, [], {
      type: "object",
      properties: { items: { type: "array", items: { type: "string" } } },
    });
    const referenceIssues = issues.filter(
      (issue) => issue.code === "reference_scope",
    );
    expect(referenceIssues).toHaveLength(1);
    expect(referenceIssues[0].nodeId).toBe("bad");
  });
});


describe("typed reference groups", () => {
  const inputsSchema = {
    type: "object",
    properties: { topic: { type: "string" } },
  };

  function paths(groups: ReturnType<typeof buildReferenceGroups>): string[] {
    return groups.flatMap((group) => group.fields.map((field) => field.path));
  }

  it("exposes agent output_schema fields and hides the edited node", () => {
    const agent = node("agent", "agent", {
      agent_id: "a1",
      inputs: {},
      output_schema: {
        type: "object",
        properties: { plan: { type: "string" } },
      },
    });
    const cap = node("cap", "capability", capability());
    const groups = buildReferenceGroups([agent, cap], null, inputsSchema, {
      excludeNodeId: "cap",
    });
    const refs = paths(groups);
    expect(refs).toContain("run.inputs.topic");
    expect(refs).toContain("nodes.agent.output.plan");
    expect(refs).not.toContain("nodes.cap.output");
    // The bare container path is not resolvable at runtime.
    expect(refs).not.toContain("run.inputs");
  });

  it("expands strict structured capability fields without whole output", () => {
    const cap = node("cap", "capability", {
      capability_key: "calendar_read",
      inputs: {},
      fail_on_output_mismatch: true,
    });
    const refs = paths(
      buildReferenceGroups([cap], null, { type: "object", properties: {} }, {
        capabilityOutputSchemas: {
          calendar_read: {
            type: "object",
            properties: { events: { type: "array", items: { type: "object" } } },
            required: ["events"],
          },
        },
      }),
    );
    expect(refs).not.toContain("nodes.cap.output");
    expect(refs).toContain("nodes.cap.output.events");

    // Without strict the structured node offers no candidates.
    const lenient = node("cap", "capability", {
      capability_key: "calendar_read",
      inputs: {},
    });
    const lenientRefs = paths(
      buildReferenceGroups(
        [lenient],
        null,
        { type: "object", properties: {} },
        {
          capabilityOutputSchemas: {
            calendar_read: {
              type: "object",
              properties: { events: { type: "array" } },
              required: ["events"],
            },
          },
        },
      ),
    );
    expect(lenientRefs).not.toContain("nodes.cap.output.events");

    const opaque = paths(
      buildReferenceGroups([cap], null, { type: "object", properties: {} }),
    );
    expect(opaque).not.toContain("nodes.cap.output");
    expect(opaque).not.toContain("nodes.cap.output.events");
  });

  it("hides opaque capability outputs and expands loop outputs", () => {
    const loop = node("loop", "loop", {
      ...defaultNodeConfig("loop"),
      state_schema: {
        type: "object",
        properties: { done: { type: "boolean" } },
      },
    });
    const cap = node("cap", "capability", capability());
    const top = paths(buildReferenceGroups([loop, cap], null, inputsSchema));
    expect(top).not.toContain("nodes.cap.output");
    expect(top).toContain("nodes.loop.output.final_state.done");
    expect(top).toContain("nodes.loop.output.iterations");
    expect(top).toContain("nodes.loop.output.exit_reason");
  });

  it("creates strict-enabled nodes for P2 read capabilities", () => {
    const strictNode = createNode(
      "capability",
      { x: 0, y: 0 },
      "calendar_read",
    );
    expect(strictNode.config.fail_on_output_mismatch).toBe(true);
    const plainNode = createNode("capability", { x: 0, y: 0 }, "vault_search");
    expect(plainNode.config.fail_on_output_mismatch).toBeUndefined();
  });

  it("pins the offline strict-default set to the backend P1/P2 ledger", () => {
    // Offline fallback only: the editor prefers the backend `strict_allowed`
    // record when loaded. Any ledger change must update this set consciously.
    expect(STRICT_DEFAULT_CAPABILITY_KEYS).toEqual(
      new Set([
        "vault_read_file",
        "calendar_read",
        "reminders_read",
        "research_context_snapshot",
        "hitl_wait",
      ]),
    );
  });

  it("adds loop.state/input/iteration inside a child scope only", () => {
    const loop = node("loop", "loop", {
      ...defaultNodeConfig("loop"),
      state_schema: {
        type: "object",
        properties: { done: { type: "boolean" } },
      },
      input_mapping: { draft: "" },
    });
    const child = node("child", "capability", capability(), "loop");
    const childRefs = paths(
      buildReferenceGroups([loop, child], "loop", inputsSchema),
    );
    expect(childRefs).toContain("loop.state.done");
    expect(childRefs).toContain("loop.input.draft");
    expect(childRefs).toContain("loop.iteration");
    const topRefs = paths(
      buildReferenceGroups([loop, child], null, inputsSchema),
    );
    expect(topRefs).not.toContain("loop.iteration");
  });

  it("offers indexed candidates for scalar arrays", () => {
    const refs = paths(
      buildReferenceGroups([], null, {
        type: "object",
        properties: { tags: { type: "array", items: { type: "string" } } },
      }),
    );
    expect(refs).toContain("run.inputs.tags");
    expect(refs).toContain("run.inputs.tags[0]");
  });

  it("does not index a container array path", () => {
    const agent = node("agent", "agent", {
      agent_id: "a1",
      inputs: {},
      output_schema: { type: "array", items: { type: "string" } },
    });
    const refs = paths(
      buildReferenceGroups([agent], null, { type: "object", properties: {} }),
    );
    expect(refs).toContain("nodes.agent.output");
    expect(refs).not.toContain("nodes.agent.output[0]");
  });

  it("recognizes only resolvable reference shapes", () => {
    expect(isReferencePath("run.inputs.topic")).toBe(true);
    expect(isReferencePath("nodes.x.output.a")).toBe(true);
    expect(isReferencePath("loop.state.done")).toBe(true);
    expect(isReferencePath("loop.state")).toBe(true);
    expect(isReferencePath("loop.iteration")).toBe(true);
    expect(isReferencePath("run.inputs")).toBe(false);
    expect(isReferencePath("nodes.x")).toBe(false);
    expect(isReferencePath("nonsense")).toBe(false);
  });
});

describe("condition helpers", () => {
  const schema = {
    type: "object",
    properties: { flag: { type: "boolean" } },
  };

  it("lists run.inputs, node outputs and loop state candidates", () => {
    const loop = node("loop", "loop", {
      ...defaultNodeConfig("loop"),
      state_schema: {
        type: "object",
        properties: { done: { type: "boolean" } },
      },
      input_mapping: { draft: "" },
    });
    const child = node("child", "capability", capability(), "loop");
    const end = node("end", "terminal", { outcome: "success" });
    const top = node("top", "capability", capability());

    const topCandidates = conditionCandidates([top, end], "top", schema);
    expect(topCandidates).toContain("run.inputs.flag");
    expect(topCandidates).toContain("nodes.end.output");
    expect(topCandidates).not.toContain("loop.iteration");

    const loopCandidates = conditionCandidates([loop, child, end], "child", schema);
    expect(loopCandidates).toContain("loop.state.done");
    expect(loopCandidates).toContain("loop.input.draft");
    expect(loopCandidates).toContain("loop.iteration");
  });

  it("flags malformed conditions with backend parity", () => {
    const nodes = [node("a", "capability", capability()), node("end", "terminal", { outcome: "success" })];
    const base = edge("e1", "a", "end");

    const badOperator = validateGraphShape(
      nodes,
      [{ ...base, condition: { from_path: "run.inputs.flag", operator: "nope" } }],
      schema,
    ).map((issue) => issue.code);
    expect(badOperator).toContain("condition_operator");
    expect(badOperator).not.toContain("condition_value");

    const missingValue = validateGraphShape(
      nodes,
      [{ ...base, condition: { from_path: "run.inputs.flag", operator: "equals" } }],
      schema,
    ).map((issue) => issue.code);
    expect(missingValue).toContain("condition_value");
    expect(missingValue).not.toContain("reference_scope");

    // Shape-valid condition with a broken reference still reports scope.
    const badReference = validateGraphShape(
      nodes,
      [
        {
          ...base,
          condition: { from_path: "nodes.missing.output.x", operator: "equals", value: 1 },
        },
      ],
      schema,
    ).map((issue) => issue.code);
    expect(badReference).toContain("reference_scope");
  });

  it("requires an array for the in operator", () => {
    const nodes = [node("a", "capability", capability()), node("end", "terminal", { outcome: "success" })];
    const edges: WorkflowEdge[] = [
      {
        ...edge("e1", "a", "end"),
        condition: { from_path: "run.inputs.flag", operator: "in", value: "x" },
      },
    ];
    const codes = validateGraphShape(nodes, edges, schema).map((i) => i.code);
    expect(codes).toContain("condition_value_array");
  });

  it("parses condition values by operator", () => {
    expect(parseConditionValue("true", "equals")).toEqual({ ok: true, value: true });
    expect(parseConditionValue("hello", "equals")).toEqual({ ok: true, value: "hello" });
    expect(parseConditionValue("[1,2]", "in")).toEqual({ ok: true, value: [1, 2] });
    expect(parseConditionValue("oops", "in").ok).toBe(false);
  });
});

describe("referenceSchemaAt", () => {
  const inputsSchema = {
    type: "object",
    properties: {
      topic: { type: "string" },
      options: {
        type: "object",
        properties: { limit: { type: "integer" } },
      },
    },
  };

  it("resolves nested fields of a strict capability output schema", () => {
    const nodes = [
      node("cal", "capability", {
        capability_key: "calendar_read",
        fail_on_output_mismatch: true,
      }),
    ];
    const outputSchemas = {
      calendar_read: {
        type: "object",
        properties: {
          events: {
            type: "array",
            items: {
              type: "object",
              properties: { title: { type: "string" } },
              required: ["title"],
            },
          },
        },
        required: ["events"],
      },
    };
    const events = referenceSchemaAt(
      nodes,
      "nodes.cal.output.events",
      inputsSchema,
      { capabilityOutputSchemas: outputSchemas },
    );
    expect(events?.type).toBe("array");
    const title = referenceSchemaAt(
      nodes,
      "nodes.cal.output.events[0].title",
      inputsSchema,
      { capabilityOutputSchemas: outputSchemas },
    );
    expect(title?.type).toBe("string");
  });

  it("resolves run.inputs and returns null for opaque outputs", () => {
    const nodes = [node("opaque", "capability", { capability_key: "unknown" })];
    expect(
      referenceSchemaAt(nodes, "run.inputs.options.limit", inputsSchema)?.type,
    ).toBe("integer");
    expect(referenceSchemaAt(nodes, "run.inputs.missing", inputsSchema)).toBeNull();
    expect(
      referenceSchemaAt(nodes, "nodes.opaque.output.anything", inputsSchema),
    ).toBeNull();
  });

  it("resolves loop.state against the owning scope", () => {
    const nodes = [
      node("loop", "loop", {
        state_schema: {
          type: "object",
          properties: { draft: { type: "string" } },
        },
      }),
    ];
    const draft = referenceSchemaAt(nodes, "loop.state.draft", inputsSchema, {
      scopeId: "loop",
    });
    expect(draft?.type).toBe("string");
    expect(referenceSchemaAt(nodes, "loop.iteration", inputsSchema)?.type).toBe(
      "integer",
    );
  });
});

describe("llm node", () => {
  const llmOutputSchema = {
    type: "object",
    properties: { answer: { type: "string" } },
    required: ["answer"],
  };
  const validLlmConfig = (overrides: Record<string, unknown> = {}) => ({
    provider: "openai",
    model: "gpt-test",
    system_prompt: "You answer.",
    max_tokens: 4096,
    inputs: {},
    output_schema: llmOutputSchema,
    ...overrides,
  });

  it("creates the documented default config", () => {
    expect(defaultNodeConfig("llm")).toEqual({
      provider: "openai",
      model: "",
      system_prompt: "",
      max_tokens: 4096,
      inputs: {},
      output_schema: { type: "object", properties: {} },
    });
  });

  it("accepts a valid llm node", () => {
    const nodes = [
      node("llm", "llm", validLlmConfig()),
      node("end", "terminal", { outcome: "success" }),
    ];
    const issues = validateGraphShape(nodes, [edge("e1", "llm", "end")], {
      type: "object",
    });
    expect(issues).toEqual([]);
  });

  it("flags invalid provider, model, max_tokens and reasoning effort", () => {
    const nodes = [
      node(
        "llm",
        "llm",
        validLlmConfig({
          provider: "gemini",
          model: "",
          max_tokens: 0,
          reasoning_effort: "high",
        }),
      ),
      node("end", "terminal", { outcome: "success" }),
    ];
    const codes = validateGraphShape(
      nodes,
      [edge("e1", "llm", "end")],
      { type: "object" },
    ).map((issue) => issue.code);
    expect(codes).toContain("llm_model");
    expect(codes).toContain("llm_max_tokens");
    expect(codes).toContain("llm_reasoning_effort");
  });

  it("exposes llm output_schema fields and resolves nested output", () => {
    const nodes = [node("llm", "llm", validLlmConfig())];
    const groups = buildReferenceGroups(nodes, null, { type: "object" });
    const fieldPaths = groups.flatMap((group) =>
      group.fields.map((field) => field.path),
    );
    expect(fieldPaths).toContain("nodes.llm.output.answer");
    expect(
      referenceSchemaAt(nodes, "nodes.llm.output.answer", { type: "object" })
        ?.type,
    ).toBe("string");
  });

  it("offers mixed narrative and condition receipt fields without strict", () => {
    const groupPaths = (groups: { fields: { path: string }[] }[]): string[] =>
      groups.flatMap((group) => group.fields.map((field) => field.path));
    const contracts = {
      specialist_agent: {
        "receipt.status": { value_kind: "receipt", allowed_uses: ["condition"] },
        "receipt.child_run_id": { value_kind: "receipt", allowed_uses: [] },
        "narrative.text": { value_kind: "narrative", allowed_uses: ["payload"] },
      },
    };
    const spec = node("spec", "capability", {
      capability_key: "specialist_agent",
      target: { agent_id: "a1" },
      inputs: { task: "x" },
    });
    const refs = groupPaths(
      buildReferenceGroups([spec], null, { type: "object" }, {
        capabilityOutputFieldContracts: contracts,
      }),
    );
    expect(refs).toContain("nodes.spec.output.narrative.text");
    expect(refs).toContain("nodes.spec.output.receipt.status");
    // Identifier receipts and whole outputs are never offered.
    expect(refs).not.toContain("nodes.spec.output.receipt.child_run_id");
    expect(refs).not.toContain("nodes.spec.output");
    expect(
      referenceSchemaAt(
        [spec],
        "nodes.spec.output.narrative.text",
        { type: "object" },
        { capabilityOutputFieldContracts: contracts },
      )?.type,
    ).toBe("string");
  });

  it("filters mixed candidates by destination", () => {
    const groupPaths = (groups: { fields: { path: string }[] }[]): string[] =>
      groups.flatMap((group) => group.fields.map((field) => field.path));
    const contracts = {
      research_agent: {
        "receipt.status": { value_kind: "receipt", allowed_uses: ["condition"] },
        "receipt.is_published": { value_kind: "receipt", allowed_uses: ["condition"] },
        "receipt.job_id": { value_kind: "receipt", allowed_uses: [] },
        "narrative.text": { value_kind: "narrative", allowed_uses: ["payload"] },
      },
    };
    const options = { capabilityOutputFieldContracts: contracts };
    const res = node("res", "capability", {
      capability_key: "research_agent",
      inputs: { theme: "x" },
    });
    const end = node("end", "terminal", { outcome: "success" });

    const payloadRefs = groupPaths(
      buildReferenceGroups([res], null, { type: "object" }, {
        ...options,
        acceptedKinds: ["structured", "narrative"],
      }),
    );
    expect(payloadRefs).toContain("nodes.res.output.narrative.text");
    expect(payloadRefs).not.toContain("nodes.res.output.receipt.status");

    const structuredRefs = groupPaths(
      buildReferenceGroups([res], null, { type: "object" }, {
        ...options,
        acceptedKinds: ["structured"],
      }),
    );
    expect(structuredRefs).not.toContain("nodes.res.output.narrative.text");
    expect(structuredRefs).not.toContain("nodes.res.output.receipt.status");

    const condRefs = conditionCandidates([res, end], "res", { type: "object" }, options);
    expect(condRefs).toContain("nodes.res.output.receipt.status");
    expect(condRefs).toContain("nodes.res.output.receipt.is_published");
    expect(condRefs).not.toContain("nodes.res.output.narrative.text");
    expect(condRefs).not.toContain("nodes.res.output.receipt.job_id");
  });
});

describe("nodeOptionLabel", () => {
  it("includes the display name, type, and short id", () => {
    const n = node("abcdef123456", "capability", {
      capability_key: "image_generate",
    });
    expect(nodeOptionLabel(n)).toBe("image_generate（capability・abcdef）");
  });

  it("prefers an explicit label and keeps distinct suffixes", () => {
    const a = { ...node("aaaaaa111111", "capability", { capability_key: "x" }), label: "素材" };
    const b = { ...node("bbbbbb222222", "capability", { capability_key: "x" }), label: "素材" };
    expect(nodeOptionLabel(a)).not.toBe(nodeOptionLabel(b));
  });
});
