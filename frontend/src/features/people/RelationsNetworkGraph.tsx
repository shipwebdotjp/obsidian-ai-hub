import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type {
  KeyboardEvent as ReactKeyboardEvent,
  MouseEvent as ReactMouseEvent,
  PointerEvent as ReactPointerEvent,
} from "react";
import { Maximize2, Minus, Plus } from "lucide-react";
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
const NODE_RADIUS = 24;
const MIN_COMPONENT_RADIUS = 36;
const CELL_PADDING = 80;
const MIN_CELL_SIZE = 180;
const MAX_ROW_WIDTH = 1100;
const MAX_COMPONENTS = 48;
const PARALLEL_EDGE_OFFSET = 5;
const RING_GAP = 52;
const MIN_ZOOM = 0.1;
const MAX_ZOOM = 4;
const ZOOM_STEP = 1.25;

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

interface ZoomAnchor {
  contentX: number;
  contentY: number;
  viewportX: number;
  viewportY: number;
  ratio: number;
}

interface PanState {
  pointerId: number;
  startX: number;
  startY: number;
  scrollLeft: number;
  scrollTop: number;
  active: boolean;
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

function truncatedName(name: string, max = 4): string {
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

  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const scaleRef = useRef(1);
  const pendingZoom = useRef<ZoomAnchor | null>(null);
  const panState = useRef<PanState | null>(null);
  const suppressClick = useRef(false);
  const wheelZoom = useRef({
    factor: 1,
    clientX: 0,
    clientY: 0,
    raf: 0,
  });
  const [scale, setScale] = useState(1);
  const [isPanning, setIsPanning] = useState(false);

  useEffect(() => {
    scaleRef.current = 1;
    setScale(1);
    pendingZoom.current = null;
    const element = scrollRef.current;
    if (element) {
      element.scrollLeft = 0;
      element.scrollTop = 0;
    }
  }, [relations]);

  const renderedScale = () => {
    const content = contentRef.current;
    if (!content || model.width <= 0) return scale;
    const width = content.getBoundingClientRect().width;
    return width > 0 ? width / model.width : scale;
  };

  const applyScale = (
    nextScale: number,
    clientX?: number,
    clientY?: number,
  ) => {
    const element = scrollRef.current;
    if (!element) return;
    const currentScale = renderedScale();
    const lowerBound = Math.min(MIN_ZOOM, currentScale);
    const clamped = Math.min(MAX_ZOOM, Math.max(lowerBound, nextScale));
    if (
      Math.abs(clamped - currentScale) < 0.001 &&
      Math.abs(clamped - scaleRef.current) < 0.001
    ) {
      return;
    }

    const rect = element.getBoundingClientRect();
    const viewportX =
      clientX !== undefined ? clientX - rect.left : element.clientWidth / 2;
    const viewportY =
      clientY !== undefined ? clientY - rect.top : element.clientHeight / 2;
    const contentX = element.scrollLeft + viewportX;
    const contentY = element.scrollTop + viewportY;

    pendingZoom.current = {
      contentX,
      contentY,
      viewportX,
      viewportY,
      ratio: clamped / currentScale,
    };
    scaleRef.current = clamped;
    setScale(clamped);
  };

  useLayoutEffect(() => {
    const element = scrollRef.current;
    const pending = pendingZoom.current;
    if (!element || !pending) return;
    element.scrollLeft =
      pending.contentX * pending.ratio - pending.viewportX;
    element.scrollTop = pending.contentY * pending.ratio - pending.viewportY;
    pendingZoom.current = null;
  }, [scale]);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;

    const handleWheel = (event: WheelEvent) => {
      if (!(event.ctrlKey || event.metaKey)) return;
      event.preventDefault();
      const state = wheelZoom.current;
      state.factor *= event.deltaY < 0 ? 1.1 : 1 / 1.1;
      state.clientX = event.clientX;
      state.clientY = event.clientY;
      if (state.raf) return;
      state.raf = window.requestAnimationFrame(() => {
        state.raf = 0;
        const factor = state.factor;
        state.factor = 1;
        applyScale(scaleRef.current * factor, state.clientX, state.clientY);
      });
    };

    element.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      element.removeEventListener("wheel", handleWheel);
      if (wheelZoom.current.raf) {
        window.cancelAnimationFrame(wheelZoom.current.raf);
        wheelZoom.current.raf = 0;
        wheelZoom.current.factor = 1;
      }
    };
  }, [model.width]);

  const fitToView = () => {
    const element = scrollRef.current;
    if (
      !element ||
      !model.width ||
      !model.height ||
      element.clientWidth === 0 ||
      element.clientHeight === 0
    ) {
      return;
    }
    const currentScale = renderedScale();
    const nextScale = Math.min(
      MAX_ZOOM,
      Math.min(
        element.clientWidth / model.width,
        element.clientHeight / model.height,
      ),
    );
    if (Math.abs(nextScale - currentScale) < 0.001) {
      element.scrollLeft = 0;
      element.scrollTop = 0;
      scaleRef.current = nextScale;
      if (Math.abs(scale - nextScale) >= 0.001) setScale(nextScale);
      return;
    }
    pendingZoom.current = {
      contentX: 0,
      contentY: 0,
      viewportX: 0,
      viewportY: 0,
      ratio: nextScale / currentScale,
    };
    scaleRef.current = nextScale;
    setScale(nextScale);
  };

  const resetZoom = () => {
    const element = scrollRef.current;
    if (!element) return;
    const currentScale = renderedScale();
    if (Math.abs(currentScale - 1) < 0.001) {
      element.scrollLeft = 0;
      element.scrollTop = 0;
      scaleRef.current = 1;
      if (Math.abs(scale - 1) >= 0.001) setScale(1);
      return;
    }
    pendingZoom.current = {
      contentX: 0,
      contentY: 0,
      viewportX: 0,
      viewportY: 0,
      ratio: 1 / currentScale,
    };
    scaleRef.current = 1;
    setScale(1);
  };

  const handlePointerDown = (
    event: ReactPointerEvent<HTMLDivElement>,
  ) => {
    if (event.pointerType === "touch" || event.button !== 0) return;
    const element = scrollRef.current;
    if (!element) return;
    suppressClick.current = false;
    panState.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      scrollLeft: element.scrollLeft,
      scrollTop: element.scrollTop,
      active: false,
    };
  };

  const handlePointerMove = (
    event: ReactPointerEvent<HTMLDivElement>,
  ) => {
    const pan = panState.current;
    const element = scrollRef.current;
    if (!pan || !element || pan.pointerId !== event.pointerId) return;
    const deltaX = event.clientX - pan.startX;
    const deltaY = event.clientY - pan.startY;
    if (!pan.active) {
      if (Math.hypot(deltaX, deltaY) < 4) return;
      pan.active = true;
      setIsPanning(true);
      try {
        element.setPointerCapture(event.pointerId);
      } catch {
        // The pointer may already be released; scrolling still works.
      }
    }
    element.scrollLeft = pan.scrollLeft - deltaX;
    element.scrollTop = pan.scrollTop - deltaY;
  };

  const endPan = (event: ReactPointerEvent<HTMLDivElement>) => {
    const element = scrollRef.current;
    const pan = panState.current;
    if (pan?.pointerId === event.pointerId) {
      if (pan.active) {
        suppressClick.current = true;
        window.setTimeout(() => {
          suppressClick.current = false;
        }, 0);
      }
      panState.current = null;
      setIsPanning(false);
    }
    try {
      if (element?.hasPointerCapture(event.pointerId)) {
        element.releasePointerCapture(event.pointerId);
      }
    } catch {
      // The pointer may already be released.
    }
  };

  const handleCanvasClickCapture = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (!suppressClick.current) return;
    suppressClick.current = false;
    event.preventDefault();
    event.stopPropagation();
  };

  const handleCanvasKeyDown = (
    event: ReactKeyboardEvent<HTMLDivElement>,
  ) => {
    const element = scrollRef.current;
    if (!element || event.target !== element) return;
    const step = 48;
    switch (event.key) {
      case "ArrowLeft":
        event.preventDefault();
        element.scrollLeft -= step;
        break;
      case "ArrowRight":
        event.preventDefault();
        element.scrollLeft += step;
        break;
      case "ArrowUp":
        event.preventDefault();
        element.scrollTop -= step;
        break;
      case "ArrowDown":
        event.preventDefault();
        element.scrollTop += step;
        break;
      case "+":
      case "=":
        event.preventDefault();
        applyScale(scaleRef.current * ZOOM_STEP);
        break;
      case "-":
      case "_":
        event.preventDefault();
        applyScale(scaleRef.current / ZOOM_STEP);
        break;
      case "0":
        event.preventDefault();
        resetZoom();
        break;
      case "f":
      case "F":
        event.preventDefault();
        fitToView();
        break;
      default:
        break;
    }
  };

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
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2">
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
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
        <div className="flex items-center gap-0.5 rounded border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            data-testid="relations-network-zoom-out"
            aria-label="縮小"
            title="縮小"
            onClick={() => applyScale(scaleRef.current / ZOOM_STEP)}
            className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded text-slate-700 hover:bg-slate-100"
          >
            <Minus size={14} />
          </button>
          <button
            type="button"
            data-testid="relations-network-zoom-reset"
            aria-label="100%に戻す"
            aria-live="polite"
            title="100%に戻す"
            onClick={resetZoom}
            className="h-7 min-w-12 cursor-pointer rounded px-1 text-[11px] font-semibold tabular-nums text-slate-700 hover:bg-slate-100"
          >
            {Math.round(scale * 100)}%
          </button>
          <button
            type="button"
            data-testid="relations-network-zoom-in"
            aria-label="拡大"
            title="拡大"
            onClick={() => applyScale(scaleRef.current * ZOOM_STEP)}
            className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded text-slate-700 hover:bg-slate-100"
          >
            <Plus size={14} />
          </button>
          <span
            className="mx-0.5 h-4 w-px bg-slate-200"
            aria-hidden="true"
          />
          <button
            type="button"
            data-testid="relations-network-fit"
            aria-label="全体を表示"
            title="全体を表示"
            onClick={fitToView}
            className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded text-slate-700 hover:bg-slate-100"
          >
            <Maximize2 size={14} />
          </button>
        </div>
      </div>
      <div
          ref={scrollRef}
          data-testid="relations-network-canvas"
          tabIndex={0}
          role="region"
          aria-label="全体図キャンバス"
          className={`h-[65vh] min-h-[420px] select-none overflow-auto rounded-lg border border-slate-200 bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-slate-400 ${
            isPanning ? "cursor-grabbing" : "cursor-grab"
          }`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={endPan}
          onPointerCancel={endPan}
          onClickCapture={handleCanvasClickCapture}
          onKeyDown={handleCanvasKeyDown}
        >
          <div
            ref={contentRef}
            className="relative mx-auto"
            style={{
              width: model.width * scale,
              height: model.height * scale,
            }}
          >
            <svg
              width="100%"
              height="100%"
              viewBox={`0 0 ${model.width} ${model.height}`}
              role="group"
              aria-labelledby={titleId}
              className="block"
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
                fontSize={9.5}
                fontWeight={600}
                fill="#0f172a"
              >
                {truncatedName(node.display_name)}
              </text>
            </g>
          ))}
            </svg>
          </div>
        </div>
      <p className="mt-1 text-[11px] text-slate-500">
        ドラッグ／矢印キーで移動、＋−／Ctrl/Cmd＋ホイールで拡大縮小できます。人物を押すと1
        hop、線を押すと関係の詳細を表示します。
      </p>
    </div>
  );
}
