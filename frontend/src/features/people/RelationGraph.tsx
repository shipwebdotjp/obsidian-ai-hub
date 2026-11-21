import React, { useId, useMemo } from "react";
import { getRelationDirection } from "./relationDirection";
import { PersonRelationSummary } from "./types";

export interface GraphCenter {
  person_id: string;
  display_name: string;
}

export interface GraphNode {
  person_id: string;
  display_name: string;
  x: number;
  y: number;
  labels: string[];
}

export interface GraphEdge {
  key: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  labelX: number;
  labelY: number;
  label: string;
  markerStart: boolean;
  markerEnd: boolean;
  relation_ids: string[];
}

export interface GraphModel {
  center: { x: number; y: number };
  nodes: GraphNode[];
  edges: GraphEdge[];
  hidden_count: number;
}

const WIDTH = 640;
const HEIGHT = 420;
const CENTER_X = WIDTH / 2;
const CENTER_Y = HEIGHT / 2;
const RADIUS = 140;

export function buildGraphModel(
  center: GraphCenter,
  relations: PersonRelationSummary[],
  maxNodes = 12,
): GraphModel {
  const grouped = new Map<
    string,
    {
      person: { person_id: string; display_name: string };
      labels: string[];
      relationIds: string[];
      hasIncoming: boolean;
      hasOutgoing: boolean;
    }
  >();

  for (const relation of relations) {
    const view = getRelationDirection(center.person_id, relation);
    const existing = grouped.get(view.other.person_id);
    if (existing) {
      if (!existing.labels.includes(view.label)) existing.labels.push(view.label);
      existing.relationIds.push(relation.relation_id);
      if (view.directed) {
        if (view.outgoing) {
          existing.hasOutgoing = true;
        } else {
          existing.hasIncoming = true;
        }
      }
    } else {
      grouped.set(view.other.person_id, {
        person: view.other,
        labels: [view.label],
        relationIds: [relation.relation_id],
        hasIncoming: view.directed && !view.outgoing,
        hasOutgoing: view.directed && view.outgoing,
      });
    }
  }

  const entries = Array.from(grouped.values()).sort((a, b) =>
    a.person.display_name.localeCompare(b.person.display_name, "ja"),
  );
  const visible = entries.slice(0, Math.max(0, maxNodes));
  const hiddenCount = Math.max(0, entries.length - visible.length);

  const nodes: GraphNode[] = visible.map((entry, index) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * index) / visible.length;
    return {
      person_id: entry.person.person_id,
      display_name: entry.person.display_name,
      x: CENTER_X + RADIUS * Math.cos(angle),
      y: CENTER_Y + RADIUS * Math.sin(angle),
      labels: entry.labels,
    };
  });

  const edges: GraphEdge[] = visible.map((entry, index) => {
    const node = nodes[index];
    const incomingOnly = entry.hasIncoming && !entry.hasOutgoing;
    const hasDirected = entry.hasIncoming || entry.hasOutgoing;
    return {
      key: entry.relationIds.join("|"),
      x1: incomingOnly ? node.x : CENTER_X,
      y1: incomingOnly ? node.y : CENTER_Y,
      x2: incomingOnly ? CENTER_X : node.x,
      y2: incomingOnly ? CENTER_Y : node.y,
      labelX: (CENTER_X + node.x) / 2,
      labelY: (CENTER_Y + node.y) / 2,
      label: entry.labels.join(" / "),
      markerStart: entry.hasIncoming && entry.hasOutgoing,
      markerEnd: hasDirected,
      relation_ids: entry.relationIds,
    };
  });

  return {
    center: { x: CENTER_X, y: CENTER_Y },
    nodes,
    edges,
    hidden_count: hiddenCount,
  };
}

function truncatedName(name: string, max = 8): string {
  return name.length > max ? `${name.slice(0, max)}…` : name;
}

interface RelationGraphProps {
  center: GraphCenter;
  relations: PersonRelationSummary[];
  onSelectPerson: (personId: string) => void;
  maxNodes?: number;
}

export default function RelationGraph({
  center,
  relations,
  onSelectPerson,
  maxNodes = 12,
}: RelationGraphProps) {
  const rawMarkerId = useId();
  const markerId = `relation-arrow-${rawMarkerId.replace(/:/g, "")}`;
  const model = useMemo(
    () => buildGraphModel(center, relations, maxNodes),
    [center, relations, maxNodes],
  );

  if (model.nodes.length === 0) {
    return (
      <div className="flex h-[320px] items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-50 text-xs text-slate-400">
        この人物に表示できる関係はありません。
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="mx-auto h-auto w-full max-w-3xl"
        role="group"
        aria-labelledby="relation-graph-title"
      >
        <title id="relation-graph-title">{center.display_name} の1 hop関係</title>
        <defs>
          <marker
            id={markerId}
            markerWidth="8"
            markerHeight="8"
            refX="7"
            refY="4"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L8,4 L0,8 z" fill="#64748b" />
          </marker>
        </defs>

        {model.edges.map((edge) => (
          <g key={edge.key}>
            <line
              x1={edge.x1}
              y1={edge.y1}
              x2={edge.x2}
              y2={edge.y2}
              stroke="#94a3b8"
              strokeWidth={1.5}
              markerStart={
                edge.markerStart ? `url(#${markerId})` : undefined
              }
              markerEnd={edge.markerEnd ? `url(#${markerId})` : undefined}
            />
            <text
              x={edge.labelX}
              y={edge.labelY}
              textAnchor="middle"
              dominantBaseline="middle"
              fontSize={10}
              fill="#475569"
              stroke="#ffffff"
              strokeWidth={3}
              paintOrder="stroke"
            >
              {edge.label}
            </text>
          </g>
        ))}

        <g>
          <title>{center.display_name}</title>
          <circle
            cx={model.center.x}
            cy={model.center.y}
            r={32}
            fill="#0f172a"
            stroke="#ffffff"
            strokeWidth={2}
          />
          <text
            x={model.center.x}
            y={model.center.y}
            textAnchor="middle"
            dominantBaseline="middle"
            fontSize={11}
            fontWeight={700}
            fill="#ffffff"
          >
            {truncatedName(center.display_name, 7)}
          </text>
        </g>

        {model.nodes.map((node) => (
          <g
            key={node.person_id}
            role="button"
            tabIndex={0}
            aria-label={`${node.display_name} を中心にする`}
            className="cursor-pointer"
            onClick={() => onSelectPerson(node.person_id)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onSelectPerson(node.person_id);
              }
            }}
          >
            <circle
              cx={node.x}
              cy={node.y}
              r={26}
              fill="#ffffff"
              stroke="#94a3b8"
              strokeWidth={1.5}
            />
            <text
              x={node.x}
              y={node.y}
              textAnchor="middle"
              dominantBaseline="middle"
              fontSize={10}
              fontWeight={600}
              fill="#0f172a"
            >
              {truncatedName(node.display_name)}
            </text>
            <title>{node.display_name}</title>
          </g>
        ))}
      </svg>
      {model.hidden_count > 0 && (
        <p className="mt-1 text-center text-[11px] text-slate-500">
          他 {model.hidden_count} 人
        </p>
      )}
    </div>
  );
}
