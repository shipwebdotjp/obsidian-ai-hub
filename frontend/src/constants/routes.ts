const AGENT_NEW_BASE = "/agents/new";

export const ROUTES = {
  MEMORIES: "/memories",
  RESEARCH: "/research",
  AGENTS: "/agents",
  AGENT_NEW: `${AGENT_NEW_BASE}/:agentId`,
  CODING: "/coding",
  VAULT_SEARCH: "/vault-search",
  SUMMARY_DASHBOARD: "/summary-dashboard",
  HEALTHCARE: "/healthcare",
  RECURRING_EVENTS: "/recurring-events",
  PEOPLE: "/people",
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
  SETTINGS: "/settings",
} as const;

export function taskAgentDetailPath(taskId: string): string {
  return `/task-agent/${encodeURIComponent(taskId)}`;
}

export function agentNewChatPath(agentId: string): string {
  return `${AGENT_NEW_BASE}/${encodeURIComponent(agentId)}`;
}

export const AGENT_REF_VAULT_PARAM = "ref_vault_id";
export const AGENT_REF_PATH_PARAM = "ref_path";

export function agentConsultPath(vaultId: string, relativePath: string): string {
  const q = new URLSearchParams({
    [AGENT_REF_VAULT_PARAM]: vaultId,
    [AGENT_REF_PATH_PARAM]: relativePath,
  });
  return `${ROUTES.AGENTS}?${q.toString()}`;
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
