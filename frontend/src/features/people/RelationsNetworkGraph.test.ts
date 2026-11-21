import { describe, expect, it } from "vitest";
import { buildNetworkModel } from "./RelationsNetworkGraph";
import { PersonRelationSummary, PersonRelationType } from "./types";

function relationType(
  overrides: Partial<PersonRelationType> = {},
): PersonRelationType {
  return {
    relation_type_id: "rlt_parent",
    slug: "parent-child",
    forward_label: "親である",
    reverse_label: "子である",
    directionality: "directed",
    description: null,
    is_builtin: true,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function relation(
  overrides: Partial<PersonRelationSummary> = {},
): PersonRelationSummary {
  return {
    relation_id: "rel_1",
    subject: { person_id: "a", display_name: "A" },
    object: { person_id: "b", display_name: "B" },
    relation_type: relationType(),
    started_on: null,
    ended_on: null,
    note: null,
    status: "undated",
    evidence_count: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("buildNetworkModel", () => {
  it("keeps disconnected relation groups in separate components", () => {
    const model = buildNetworkModel([
      relation({
        relation_id: "rel_1",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "b", display_name: "B" },
      }),
      relation({
        relation_id: "rel_2",
        subject: { person_id: "c", display_name: "C" },
        object: { person_id: "d", display_name: "D" },
      }),
    ]);

    expect(model.nodes).toHaveLength(4);
    expect(model.edges).toHaveLength(2);
    expect(model.components).toHaveLength(2);
    expect(model.omitted_nodes).toBe(0);
  });

  it("collapses a person that appears in multiple relations", () => {
    const model = buildNetworkModel([
      relation({
        relation_id: "rel_1",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "b", display_name: "B" },
      }),
      relation({
        relation_id: "rel_2",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "c", display_name: "C" },
      }),
    ]);

    expect(model.nodes).toHaveLength(3);
    expect(model.edges).toHaveLength(2);
    expect(model.components).toHaveLength(1);
  });

  it("lays out the same relations deterministically", () => {
    const relations = [
      relation({
        relation_id: "rel_1",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "b", display_name: "B" },
      }),
      relation({
        relation_id: "rel_2",
        subject: { person_id: "b", display_name: "B" },
        object: { person_id: "c", display_name: "C" },
      }),
      relation({
        relation_id: "rel_3",
        subject: { person_id: "d", display_name: "D" },
        object: { person_id: "e", display_name: "E" },
      }),
    ];

    expect(buildNetworkModel(relations)).toEqual(buildNetworkModel(relations));
  });

  it("offsets parallel relations between the same pair", () => {
    const model = buildNetworkModel([
      relation({ relation_id: "rel_1" }),
      relation({ relation_id: "rel_2" }),
    ]);

    expect(model.edges).toHaveLength(2);
    expect(
      model.edges[0].x1 !== model.edges[1].x1 ||
        model.edges[0].y1 !== model.edges[1].y1,
    ).toBe(true);
  });

  it("shows the largest component even when it exceeds the node limit", () => {
    const model = buildNetworkModel([relation()], { maxNodes: 1 });

    expect(model.nodes).toHaveLength(2);
    expect(model.components).toHaveLength(1);
    expect(model.omitted_nodes).toBe(0);
  });

  it("omits whole components when the node limit is exceeded", () => {
    const model = buildNetworkModel(
      [
        relation({
          relation_id: "rel_1",
          subject: { person_id: "a", display_name: "A" },
          object: { person_id: "b", display_name: "B" },
        }),
        relation({
          relation_id: "rel_2",
          subject: { person_id: "c", display_name: "C" },
          object: { person_id: "d", display_name: "D" },
        }),
      ],
      { maxNodes: 2 },
    );

    expect(model.nodes).toHaveLength(2);
    expect(model.components).toHaveLength(1);
    expect(model.omitted_components).toBe(1);
    expect(model.omitted_nodes).toBe(2);
    expect(model.omitted_edges).toBe(1);
  });

  it("uses concentric rings for a large component", () => {
    const relations = Array.from({ length: 99 }, (_, index) =>
      relation({
        relation_id: `rel_${index}`,
        subject: {
          person_id: `p_${index}`,
          display_name: `P${index}`,
        },
        object: {
          person_id: `p_${index + 1}`,
          display_name: `P${index + 1}`,
        },
      }),
    );

    const model = buildNetworkModel(relations);
    const xs = model.nodes.map((node) => node.x);
    const ys = model.nodes.map((node) => node.y);
    const span = Math.max(
      Math.max(...xs) - Math.min(...xs),
      Math.max(...ys) - Math.min(...ys),
    );

    expect(model.nodes).toHaveLength(100);
    expect(model.components).toHaveLength(1);
    expect(span).toBeLessThan(800);
  });

  it("counts self-loop relations without rendering an edge", () => {
    const model = buildNetworkModel([
      relation({
        relation_id: "rel_self",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "a", display_name: "A" },
      }),
      relation({
        relation_id: "rel_normal",
        subject: { person_id: "a", display_name: "A" },
        object: { person_id: "b", display_name: "B" },
      }),
    ]);

    expect(model.self_loop_count).toBe(1);
    expect(model.edges).toHaveLength(1);
  });

  it("caps the number of rendered components", () => {
    const relations = Array.from({ length: 49 }, (_, index) =>
      relation({
        relation_id: `rel_${index}`,
        subject: { person_id: `a_${index}`, display_name: `A${index}` },
        object: { person_id: `b_${index}`, display_name: `B${index}` },
      }),
    );

    const model = buildNetworkModel(relations);

    expect(model.components.length).toBeLessThan(49);
    expect(model.omitted_components).toBeGreaterThan(0);
    expect(model.omitted_nodes).toBeGreaterThan(0);
  });

  it("marks directed and symmetric relations", () => {
    const model = buildNetworkModel([
      relation({ relation_id: "rel_1" }),
      relation({
        relation_id: "rel_2",
        subject: { person_id: "c", display_name: "C" },
        object: { person_id: "d", display_name: "D" },
        relation_type: relationType({ directionality: "symmetric" }),
      }),
    ]);

    expect(model.edges.find((edge) => edge.relation_id === "rel_1")?.directed).toBe(
      true,
    );
    expect(model.edges.find((edge) => edge.relation_id === "rel_2")?.directed).toBe(
      false,
    );
  });
});
