import { useId, useMemo, useState } from "react";
import { PersonRelationSummary } from "./types";

export interface NetworkNode {
  person_id: string;
  display_name: string;
  x: number;
  y: number;
}

export interface NetworkEdge {
  relation_id: string;
  subject_person_id: string;
  object_person_id: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  labelX: number;
  labelY: number;
  label: string;
  directed: boolean;
}

export interface NetworkComponent {
  key: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface NetworkModel {
  width: number;
  height: number;
  nodes: NetworkNode[];
  edges: NetworkEdge[];
  components: NetworkComponent[];
  omitted_components: number;
  omitted_nodes: number;
  omitted_edges: number;
  self_loop_count: number;
}

export interface NetworkModelOptions {
  maxNodes?: number;
}

const DEFAULT_MAX_NODES = 300;
const NODE_RADIUS = 18;
const MIN_COMPONENT_RADIUS = 36;
const CELL_PADDING = 80;
const MIN_CELL_SIZE = 180;
const MAX_ROW_WIDTH = 1100;
const MAX_COMPONENTS = 48;
const PARALLEL_EDGE_OFFSET = 5;
const RING_GAP = 52;

function componentRadiusFor(count: number): number {
  if (count <= 1) return 0;
  // Keep roughly one node-diameter plus a gap of arc length per node on the
  // innermost ring.
  const arcLengthPerNode = NODE_RADIUS * 2 + 10;
  return Math.max(
    MIN_COMPONENT_RADIUS,
    (count * arcLengthPerNode) / (2 * Math.PI),
  );
}

interface NodeOffset {
  x: number;
  y: number;
}

/**
 * Lay out a component on one or more concentric rings. The inner ring starts
 * with up to 12 nodes; outer rings grow with their circumference. Returning
 * positions relative to the component center keeps the caller free to place
 * the component in the shelf layout.
 */
function layoutComponentNodes(count: number): {
  positions: NodeOffset[];
  radius: number;
} {
  if (count <= 1) {
    return { positions: [{ x: 0, y: 0 }], radius: 0 };
  }

  const arcLengthPerNode = NODE_RADIUS * 2 + 10;
  let radius = componentRadiusFor(Math.min(count, 12));
  let remaining = count;
  let ringIndex = 0;
  const positions: NodeOffset[] = [];

  while (remaining > 0) {
    const capacity = Math.max(
      1,
      Math.floor((2 * Math.PI * radius) / arcLengthPerNode + 1e-6),
    );
    const placed = Math.min(remaining, capacity);
    const angleOffset =
      -Math.PI / 2 + (ringIndex % 2) * (Math.PI / placed);
    for (let index = 0; index < placed; index += 1) {
      const angle = angleOffset + (2 * Math.PI * index) / placed;
      positions.push({
        x: radius * Math.cos(angle),
        y: radius * Math.sin(angle),
      });
    }
    remaining -= placed;
    if (remaining > 0) {
      radius += RING_GAP;
      ringIndex += 1;
    }
  }

  return { positions, radius };
}

interface ComponentGroup {
  key: string;
  person_ids: string[];
  relations: PersonRelationSummary[];
}

function emptyModel(
  omittedComponents = 0,
  omittedNodes = 0,
  omittedEdges = 0,
  selfLoopCount = 0,
): NetworkModel {
  return {
    width: 0,
    height: 0,
    nodes: [],
    edges: [],
    components: [],
    omitted_components: omittedComponents,
    omitted_nodes: omittedNodes,
    omitted_edges: omittedEdges,
    self_loop_count: selfLoopCount,
  };
}

function comparePerson(
  a: string,
  b: string,
  names: Map<string, string>,
): number {
  const nameA = names.get(a) ?? a;
  const nameB = names.get(b) ?? b;
  return nameA.localeCompare(nameB, "ja") || a.localeCompare(b);
}

function orderComponentNodes(
  personIds: string[],
  relations: PersonRelationSummary[],
  names: Map<string, string>,
): string[] {
  if (personIds.length <= 1) return [...personIds];

  const adjacency = new Map<string, Set<string>>();
  for (const personId of personIds) adjacency.set(personId, new Set());
  for (const relation of relations) {
    if (relation.subject.person_id === relation.object.person_id) continue;
    adjacency.get(relation.subject.person_id)?.add(relation.object.person_id);
    adjacency.get(relation.object.person_id)?.add(relation.subject.person_id);
  }

  // Start from the highest-degree person so branches stay close together on
  // the circle. Ties are resolved by display name to keep layout stable.
  const start = [...personIds].sort((a, b) => {
    const degreeDelta =
      (adjacency.get(b)?.size ?? 0) - (adjacency.get(a)?.size ?? 0);
    return degreeDelta || comparePerson(a, b, names);
  })[0];

  const visited = new Set<string>();
  const ordered: string[] = [];
  const queue: string[] = [start];
  visited.add(start);

  while (queue.length > 0) {
    const current = queue.shift() as string;
    ordered.push(current);
    const neighbors = [...(adjacency.get(current) ?? [])].sort((a, b) =>
      comparePerson(a, b, names),
    );
    for (const neighbor of neighbors) {
      if (visited.has(neighbor)) continue;
      visited.add(neighbor);
      queue.push(neighbor);
    }
  }

  // A component normally has no isolated nodes, but keep every person if the
  // relation set is inconsistent.
  if (ordered.length < personIds.length) {
    const remaining = personIds
      .filter((personId) => !visited.has(personId))
      .sort((a, b) => comparePerson(a, b, names));
    ordered.push(...remaining);
  }

  return ordered;
}

/**
 * Build a deterministic overview of all supplied relations.
 *
 * Relations that belong to the same connected component are laid out on a
 * circle. Components are arranged in a grid so disconnected groups stay
 * visually separate. The model is intentionally independent of a center
 * person: it shows the whole filtered network and lets the caller re-center
 * the 1 hop view from any node.
 */
export function buildNetworkModel(
  relations: PersonRelationSummary[],
  options: NetworkModelOptions = {},
): NetworkModel {
  const maxNodes = Math.max(0, options.maxNodes ?? DEFAULT_MAX_NODES);
  const names = new Map<string, string>();
  for (const relation of relations) {
    names.set(relation.subject.person_id, relation.subject.display_name);
    names.set(relation.object.person_id, relation.object.display_name);
  }
  if (names.size === 0) return emptyModel();

  const parent = new Map<string, string>();
  const find = (personId: string): string => {
    if (!parent.has(personId)) parent.set(personId, personId);
    let current = personId;
    while (true) {
      const next = parent.get(current);
      if (next === undefined || next === current) return current;
      const grandParent = parent.get(next) ?? next;
      parent.set(current, grandParent);
      current = grandParent;
    }
  };
  const union = (a: string, b: string) => {
    const rootA = find(a);
    const rootB = find(b);
    if (rootA !== rootB) parent.set(rootA, rootB);
  };

  for (const personId of names.keys()) parent.set(personId, personId);
  for (const relation of relations) {
    union(relation.subject.person_id, relation.object.person_id);
  }

  const groupsByRoot = new Map<string, ComponentGroup>();
  for (const personId of names.keys()) {
    const root = find(personId);
    const existing = groupsByRoot.get(root);
    if (existing) {
      existing.person_ids.push(personId);
    } else {
      groupsByRoot.set(root, {
        key: personId,
        person_ids: [personId],
        relations: [],
      });
    }
  }

  for (const relation of relations) {
    const group = groupsByRoot.get(find(relation.subject.person_id));
    if (group) group.relations.push(relation);
  }

  const allComponents = [...groupsByRoot.values()].map((group) => {
    group.person_ids.sort((a, b) => comparePerson(a, b, names));
    group.relations.sort((a, b) =>
      a.relation_id.localeCompare(b.relation_id),
    );
    return {
      ...group,
      key: group.person_ids[0],
    };
  });

  allComponents.sort(
    (a, b) =>
      b.person_ids.length - a.person_ids.length ||
      a.key.localeCompare(b.key),
  );

  const included: ComponentGroup[] = [];
  let includedNodes = 0;
  let omittedComponents = 0;
  let omittedNodes = 0;
  let omittedEdges = 0;

  for (const component of allComponents) {
    if (includedNodes + component.person_ids.length > maxNodes) {
      omittedComponents += 1;
      omittedNodes += component.person_ids.length;
      omittedEdges += component.relations.length;
      continue;
    }
    included.push(component);
    includedNodes += component.person_ids.length;
  }

  if (included.length === 0 && allComponents.length > 0) {
    // Never hide all data when a single component exceeds maxNodes. The
    // relation fetch cap still bounds how many nodes can reach this point.
    const largest = allComponents[0];
    included.push(largest);
    includedNodes += largest.person_ids.length;
    omittedComponents -= 1;
    omittedNodes -= largest.person_ids.length;
    omittedEdges -= largest.relations.length;
  }

  if (included.length > MAX_COMPONENTS) {
    const removed = included.splice(MAX_COMPONENTS);
    for (const component of removed) {
      omittedComponents += 1;
      omittedNodes += component.person_ids.length;
      omittedEdges += component.relations.length;
    }
  }

  if (included.length === 0) {
    return emptyModel(omittedComponents, omittedNodes, omittedEdges);
  }

  const nodes: NetworkNode[] = [];
  const componentModels: NetworkComponent[] = [];
  const nodePositions = new Map<string, { x: number; y: number }>();
  let selfLoopCount = 0;

  let cursorX = 0;
  let cursorY = 0;
  let rowHeight = 0;
  let width = 0;

  for (const component of included) {
    const layout = layoutComponentNodes(component.person_ids.length);
    const cellSize = Math.max(
      MIN_CELL_SIZE,
      layout.radius * 2 + CELL_PADDING,
    );
    if (cursorX > 0 && cursorX + cellSize > MAX_ROW_WIDTH) {
      cursorX = 0;
      cursorY += rowHeight;
      rowHeight = 0;
    }

    const cellX = cursorX;
    const cellY = cursorY;
    const centerX = cellX + cellSize / 2;
    const centerY = cellY + cellSize / 2;
    const orderedIds = orderComponentNodes(
      component.person_ids,
      component.relations,
      names,
    );

    orderedIds.forEach((personId, nodeIndex) => {
      const offset = layout.positions[nodeIndex];
      const x = centerX + offset.x;
      const y = centerY + offset.y;
      nodePositions.set(personId, { x, y });
      nodes.push({
        person_id: personId,
        display_name: names.get(personId) ?? personId,
        x,
        y,
      });
    });

    componentModels.push({
      key: component.key,
      x: cellX,
      y: cellY,
      width: cellSize,
      height: cellSize,
    });

    for (const relation of component.relations) {
      if (relation.subject.person_id === relation.object.person_id) {
        selfLoopCount += 1;
      }
    }

    cursorX += cellSize;
    rowHeight = Math.max(rowHeight, cellSize);
    width = Math.max(width, cursorX);
  }

  const height = cursorY + rowHeight;

  const groupedEdges = new Map<string, PersonRelationSummary[]>();
  for (const component of included) {
    for (const relation of component.relations) {
      // Self-relations are rejected by the relation service; skip them here so
      // the rendered edge count never silently includes an unrenderable edge.
      if (relation.subject.person_id === relation.object.person_id) continue;
      const pairKey = [
        relation.subject.person_id,
        relation.object.person_id,
      ]
        .sort()
        .join("|");
      const existing = groupedEdges.get(pairKey);
      if (existing) {
        existing.push(relation);
      } else {
        groupedEdges.set(pairKey, [relation]);
      }
    }
  }

  const edges: NetworkEdge[] = [];
  for (const pairRelations of groupedEdges.values()) {
    pairRelations.sort((a, b) =>
      a.relation_id.localeCompare(b.relation_id),
    );
    pairRelations.forEach((relation, index) => {
      const from = nodePositions.get(relation.subject.person_id);
      const to = nodePositions.get(relation.object.person_id);
      if (!from || !to) return;

      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const length = Math.hypot(dx, dy);
      if (length === 0) return;

      const ux = dx / length;
      const uy = dy / length;
      const perpendicularX = -uy;
      const perpendicularY = ux;
      const offset =
        (index - (pairRelations.length - 1) / 2) * PARALLEL_EDGE_OFFSET;
      const shorten = length > NODE_RADIUS * 2 + 4;
      const startX =
        from.x + ux * (shorten ? NODE_RADIUS : 0) + perpendicularX * offset;
      const startY =
        from.y + uy * (shorten ? NODE_RADIUS : 0) + perpendicularY * offset;
      const endX =
        to.x - ux * (shorten ? NODE_RADIUS : 0) + perpendicularX * offset;
      const endY =
        to.y - uy * (shorten ? NODE_RADIUS : 0) + perpendicularY * offset;

      edges.push({
        relation_id: relation.relation_id,
        subject_person_id: relation.subject.person_id,
        object_person_id: relation.object.person_id,
        x1: startX,
        y1: startY,
        x2: endX,
        y2: endY,
        labelX: (startX + endX) / 2,
        labelY: (startY + endY) / 2,
        label: `${relation.subject.display_name} ${relation.relation_type.forward_label} ${relation.object.display_name}`,
        directed: relation.relation_type.directionality === "directed",
      });
    });
  }

  edges.sort((a, b) => a.relation_id.localeCompare(b.relation_id));

  return {
    width,
    height,
    nodes,
    edges,
    components: componentModels,
    omitted_components: omittedComponents,
    omitted_nodes: omittedNodes,
    omitted_edges: omittedEdges,
    self_loop_count: selfLoopCount,
  };
}

function truncatedName(name: string, max = 5): string {
  const characters = Array.from(name);
  return characters.length > max
    ? `${characters.slice(0, max).join("")}…`
    : name;
}

interface RelationsNetworkGraphProps {
  relations: PersonRelationSummary[];
  onSelectPerson: (personId: string) => void;
  onSelectRelation: (relationId: string) => void;
  maxNodes?: number;
}

export default function RelationsNetworkGraph({
  relations,
  onSelectPerson,
  onSelectRelation,
  maxNodes = DEFAULT_MAX_NODES,
}: RelationsNetworkGraphProps) {
  const rawId = useId();
  const markerId = `network-arrow-${rawId.replace(/:/g, "")}`;
  const titleId = `network-title-${rawId.replace(/:/g, "")}`;
  const [activeEdgeId, setActiveEdgeId] = useState<string | null>(null);
  const model = useMemo(
    () => buildNetworkModel(relations, { maxNodes }),
    [relations, maxNodes],
  );
  const activeEdge = model.edges.find(
    (edge) => edge.relation_id === activeEdgeId,
  );

  if (model.nodes.length === 0) {
    return (
      <div
        data-testid="relations-network-graph"
        className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-xs text-slate-500"
      >
        <p>表示できる関係はありません。</p>
        {model.omitted_nodes > 0 && (
          <p className="mt-1 text-amber-700">
            表示上限のため {model.omitted_components} 組（{model.omitted_nodes} 人 /{" "}
            {model.omitted_edges} 関係）を省略
          </p>
        )}
      </div>
    );
  }

  return (
    <div
      data-testid="relations-network-graph"
      className="rounded-xl border border-slate-200 bg-white p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 text-[11px] text-slate-500">
        <span>
          人物 {model.nodes.length} 人 / 関係 {model.edges.length} 件 / つながり{" "}
          {model.components.length} 組
        </span>
        {model.omitted_nodes > 0 && (
          <span className="text-amber-700">
            表示上限のため {model.omitted_components} 組（{model.omitted_nodes} 人 /{" "}
            {model.omitted_edges} 関係）を省略
          </span>
        )}
        {model.self_loop_count > 0 && (
          <span className="text-amber-700">
            自己関係 {model.self_loop_count} 件は表示対象外
          </span>
        )}
      </div>
      <div className="overflow-x-auto">
        <svg
          width={model.width}
          height={model.height}
          viewBox={`0 0 ${model.width} ${model.height}`}
          role="group"
          aria-labelledby={titleId}
          className="mx-auto block"
        >
          <title id={titleId}>全関係のネットワーク</title>
          <defs>
            <marker
              id={markerId}
              markerWidth="7"
              markerHeight="7"
              refX="6"
              refY="3.5"
              orient="auto-start-reverse"
            >
              <path d="M0,0 L7,3.5 L0,7 z" fill="#94a3b8" />
            </marker>
          </defs>

          {model.components.map((component) => (
            <rect
              key={component.key}
              x={component.x + 8}
              y={component.y + 8}
              width={component.width - 16}
              height={component.height - 16}
              rx={16}
              fill="#f8fafc"
              stroke="#e2e8f0"
            />
          ))}

          {model.edges.map((edge) => {
            const active = edge.relation_id === activeEdgeId;
            return (
              <g
                key={edge.relation_id}
                role="button"
                tabIndex={0}
                aria-label={edge.label}
                className="cursor-pointer"
                onMouseEnter={() => setActiveEdgeId(edge.relation_id)}
                onMouseLeave={() =>
                  setActiveEdgeId((current) =>
                    current === edge.relation_id ? null : current,
                  )
                }
                onFocus={() => setActiveEdgeId(edge.relation_id)}
                onBlur={() =>
                  setActiveEdgeId((current) =>
                    current === edge.relation_id ? null : current,
                  )
                }
                onClick={() => onSelectRelation(edge.relation_id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onSelectRelation(edge.relation_id);
                  }
                }}
              >
                <title>{edge.label}</title>
                <line
                  x1={edge.x1}
                  y1={edge.y1}
                  x2={edge.x2}
                  y2={edge.y2}
                  stroke="transparent"
                  strokeWidth={12}
                />
                <line
                  x1={edge.x1}
                  y1={edge.y1}
                  x2={edge.x2}
                  y2={edge.y2}
                  stroke={active ? "#475569" : "#94a3b8"}
                  strokeWidth={active ? 2.2 : 1.2}
                  markerEnd={edge.directed ? `url(#${markerId})` : undefined}
                />
              </g>
            );
          })}

          {activeEdge && (
            <text
              x={activeEdge.labelX}
              y={activeEdge.labelY}
              textAnchor="middle"
              dominantBaseline="middle"
              fontSize={10}
              fill="#334155"
              stroke="#ffffff"
              strokeWidth={4}
              paintOrder="stroke"
              pointerEvents="none"
            >
              {activeEdge.label}
            </text>
          )}

          {model.nodes.map((node) => (
            <g
              key={node.person_id}
              role="button"
              tabIndex={0}
              aria-label={`${node.display_name} を中心に1 hopを表示`}
              className="cursor-pointer"
              onClick={() => onSelectPerson(node.person_id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onSelectPerson(node.person_id);
                }
              }}
            >
              <title>{node.display_name}</title>
              <circle
                cx={node.x}
                cy={node.y}
                r={NODE_RADIUS}
                fill="#ffffff"
                stroke="#94a3b8"
                strokeWidth={1.5}
              />
              <text
                x={node.x}
                y={node.y}
                textAnchor="middle"
                dominantBaseline="middle"
                fontSize={7.5}
                fontWeight={600}
                fill="#0f172a"
              >
                {truncatedName(node.display_name)}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <p className="mt-1 text-[11px] text-slate-500">
        人物を押すと1 hop、線を押すと関係の詳細を表示します。
      </p>
    </div>
  );
}
