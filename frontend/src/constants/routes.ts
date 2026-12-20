const AGENT_NEW_BASE = "/agents/new";

export const ROUTES = {
  MEMORIES: "/memories",
  NEWS: "/news",
  TRENDS: "/trends",
  RESEARCH: "/research",
  AGENTS: "/agents",
  REALTIME: "/realtime",
  REALTIME_HISTORY: "/realtime/history",
  REALTIME_HISTORY_DETAIL: "/realtime/history/:liveSessionId",
  AGENT_HANDOFF: "/agents/handoff",
  AGENT_NEW: `${AGENT_NEW_BASE}/:agentId`,
  CODING: "/coding",
  VAULT_SEARCH: "/vault-search",
  NOTEBOOKS: "/notebooks",
  NOTEBOOK_DETAIL: "/notebooks/:notebookId",
  SUMMARY_DASHBOARD: "/summary-dashboard",
  HEALTHCARE: "/healthcare",
  RECURRING_EVENTS: "/recurring-events",
  PEOPLE: "/people",
  RELATION_EXPLORER: "/people/relations",
  PROJECTS: "/projects",
  COACH: "/coach",
  COACH_GOAL_DETAIL: "/coach/goals/:goalId",
  JOBS: "/jobs",
  EXECUTION_LOGS: "/execution-logs",
  EXECUTION_LOGS_LOGS: "/execution-logs/logs",
  EXECUTION_LOGS_JOB_STATES: "/execution-logs/job-states",
  HITL: "/hitl",
  TASK_AGENT: "/task-agent",
  TASK_AGENT_DETAIL: "/task-agent/:taskId",
  TASK_AGENT_CAPABILITIES: "/task-agent/capabilities",
  WORKFLOWS: "/workflows",
  WORKFLOW_DETAIL: "/workflows/:workflowId",
  WORKFLOW_EDIT: "/workflows/revisions/:revisionId/edit",
  WORKFLOW_RUN: "/workflows/runs/:runId",
  MEDIA: "/media",
  NOTIFICATIONS: "/notifications",
  PLANNER: "/planner",
  TODO: "/todo",
  SETTINGS: "/settings",
} as const;

export function taskAgentDetailPath(taskId: string): string {
  return `/task-agent/${encodeURIComponent(taskId)}`;
}

export function agentNewChatPath(agentId: string): string {
  return `${AGENT_NEW_BASE}/${encodeURIComponent(agentId)}`;
}

export interface AgentHandoffRef {
  vault_id?: string;
  path: string;
}

export const AGENT_HANDOFF_REFS_PARAM = "refs";

/**
 * 画面間の引き継ぎは `refs` に JSON 配列で載せる。
 * 例: `/agents/handoff?refs=%5B%7B%22vault_id%22%3A%22main%22%2C%22path%22%3A%22a.md%22%7D%5D`
 *
 * 最初から配列にしておくことで、将来 Vault Explorer などが複数ノートを
 * 渡す場合も、受け側の画面と送信経路を変えずに済む。
 */
export function serializeAgentHandoffRefs(refs: readonly AgentHandoffRef[]): string {
  return JSON.stringify(
    refs.map((ref) => ({ vault_id: ref.vault_id ?? "main", path: ref.path })),
  );
}

export function agentHandoffPath(refs: readonly AgentHandoffRef[]): string {
  const q = new URLSearchParams({
    [AGENT_HANDOFF_REFS_PARAM]: serializeAgentHandoffRefs(refs),
  });
  return `${ROUTES.AGENT_HANDOFF}?${q.toString()}`;
}

export function agentNewChatHandoffPath(
  agentId: string,
  refs: readonly AgentHandoffRef[],
  prompt?: string,
): string {
  const q = new URLSearchParams({
    [AGENT_HANDOFF_REFS_PARAM]: serializeAgentHandoffRefs(refs),
  });
  if (prompt) q.set("prompt", prompt);
  return `${agentNewChatPath(agentId)}?${q.toString()}`;
}

export function workflowDetailPath(workflowId: string): string {
  return `/workflows/${encodeURIComponent(workflowId)}`;
}

export function workflowEditPath(revisionId: string): string {
  return `/workflows/revisions/${encodeURIComponent(revisionId)}/edit`;
}

export function workflowRunPath(runId: string): string {
  return `/workflows/runs/${encodeURIComponent(runId)}`;
}

export function coachGoalDetailPath(goalId: string): string {
  return `/coach/goals/${encodeURIComponent(goalId)}`;
}

export function notebookDetailPath(notebookId: string): string {
  return `/notebooks/${encodeURIComponent(notebookId)}`;
}

export function realtimeHistoryDetailPath(liveSessionId: string): string {
  return `/realtime/history/${encodeURIComponent(liveSessionId)}`;
}

export function realtimeResumePath(liveSessionId: string): string {
  const q = new URLSearchParams({ resume_from: liveSessionId });
  return `${ROUTES.REALTIME}?${q.toString()}`;
}
