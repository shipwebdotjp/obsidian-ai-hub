import { describe, expect, it } from "vitest";
import { buildGraphModel } from "./RelationGraph";
import { PersonRelationSummary, PersonRelationType } from "./types";

function relationType(
  overrides: Partial<PersonRelationType> = {}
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
  overrides: Partial<PersonRelationSummary> = {}
): PersonRelationSummary {
  return {
    relation_id: "rel_1",
    subject: { person_id: "p_center", display_name: "中央" },
    object: { person_id: "p_other", display_name: "相手" },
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

describe("buildGraphModel", () => {
  it("groups relations to the same person and combines labels", () => {
    const model = buildGraphModel(
      { person_id: "p_center", display_name: "中央" },
      [
        relation({ relation_id: "rel_1" }),
        relation({
          relation_id: "rel_2",
          relation_type: relationType({
            relation_type_id: "rlt_friend",
            slug: "friend",
            forward_label: "友人である",
            reverse_label: "友人である",
            directionality: "symmetric",
          }),
        }),
      ],
    );

    expect(model.nodes).toHaveLength(1);
    expect(model.nodes[0].labels).toEqual(["親である", "友人である"]);
    expect(model.edges[0].relation_ids).toEqual(["rel_1", "rel_2"]);
    expect(model.hidden_count).toBe(0);
  });

  it("swaps the label and arrow direction when the center is the object", () => {
    const outgoing = buildGraphModel(
      { person_id: "p_center", display_name: "中央" },
      [relation()],
    );
    expect(outgoing.edges[0].markerEnd).toBe(true);
    expect(outgoing.edges[0].markerStart).toBe(false);
    expect(outgoing.edges[0].x1).toBe(outgoing.center.x);
    expect(outgoing.edges[0].y1).toBe(outgoing.center.y);
    expect(outgoing.edges[0].x2).toBe(outgoing.nodes[0].x);
    expect(outgoing.edges[0].y2).toBe(outgoing.nodes[0].y);
    expect(outgoing.edges[0].label).toBe("親である");

    const incoming = buildGraphModel(
      { person_id: "p_other", display_name: "相手" },
      [relation()],
    );
    expect(incoming.edges[0].markerEnd).toBe(true);
    expect(incoming.edges[0].markerStart).toBe(false);
    expect(incoming.edges[0].x1).toBe(incoming.nodes[0].x);
    expect(incoming.edges[0].y1).toBe(incoming.nodes[0].y);
    expect(incoming.edges[0].x2).toBe(incoming.center.x);
    expect(incoming.edges[0].y2).toBe(incoming.center.y);
    expect(incoming.edges[0].label).toBe("子である");
  });

  it("caps nodes and reports the hidden count", () => {
    const relations = ["A", "B", "C"].map((name, index) =>
      relation({
        relation_id: `rel_${index}`,
        object: { person_id: `p_${name}`, display_name: name },
      }),
    );

    const model = buildGraphModel(
      { person_id: "p_center", display_name: "中央" },
      relations,
      2,
    );

    expect(model.nodes).toHaveLength(2);
    expect(model.hidden_count).toBe(1);
  });

  it("does not draw an arrow for symmetric relations", () => {
    const model = buildGraphModel(
      { person_id: "p_center", display_name: "中央" },
      [
        relation({
          relation_type: relationType({
            directionality: "symmetric",
            forward_label: "友人である",
            reverse_label: "友人である",
          }),
        }),
      ],
    );

    expect(model.edges[0].markerEnd).toBe(false);
    expect(model.edges[0].markerStart).toBe(false);
  });

  it("renders arrows on both ends for mutual directed relations", () => {
    const model = buildGraphModel(
      { person_id: "p_center", display_name: "中央" },
      [
        relation({ relation_id: "rel_out" }),
        relation({
          relation_id: "rel_in",
          subject: { person_id: "p_other", display_name: "相手" },
          object: { person_id: "p_center", display_name: "中央" },
        }),
      ],
    );

    expect(model.edges[0].markerStart).toBe(true);
    expect(model.edges[0].markerEnd).toBe(true);
    expect(model.edges[0].x1).toBe(model.center.x);
    expect(model.edges[0].x2).toBe(model.nodes[0].x);
  });
});
