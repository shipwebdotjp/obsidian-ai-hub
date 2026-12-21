import type {
  NotificationSettingsResponse,
  NotificationSettingsUpdate,
  VapidPublicKeyResponse,
  WebPushSubscriptionMetadata,
  BatchReviewRequest,
  BatchReviewResponse,
  Memory,
  MemoryDetail,
  MemoryListResponse,
  MemoryCreatePayload,
  EditPayload,
  RenewPayload,
  DeleteResponse,
  BatchDeleteRequest,
  BatchDeleteResponse,
  ResearchListResponse,
  ResearchTheme,
  ResearchJob,
  ResearchMode,
  ResearchRunAcceptedResponse,
  VaultSearchResponse,
  VaultFileResponse,
  VaultFileSaveRequest,
  VaultFileWriteResponse,
  VaultFilesResponse,
  VaultListResponse,
  SummaryDetail,
  SummaryGenerateRequest,
  SummaryUpdatePayload,
  SummaryDeleteResponse,
  EditOptionsResponse,
  Person,
  PlannerGenerateResponse,
  PlannerActivityCandidate,
  PlannerActivityCandidateConfirmPayload,
  PlannerAppleEventConfirmPayload,
  PlannerCategory,
  PlannerCategoryCreatePayload,
  TodoAddPayload,
  TodoDeletePayload,
  TodoEditPayload,
  TodoMovePayload,
  TodoTogglePayload,
  TodoView,
  PlannerCategoryUpdatePayload,
  PlannerProposal,
  PlannerProposalListResponse,
  PlannerProposalUpdatePayload,
  PlannerRejectPayload,
  PlannerTimelineResponse,
  PlannerTimeEntry,
  PlannerTimeEntryCreatePayload,
  PlannerTimeEntryMutationResponse,
  PlannerTimeEntryRestoreResponse,
  PlannerTimeEntrySkipPayload,
  PlannerTimeEntryUpdatePayload,
  PlannerTimePlan,
  PlannerTimePlanConfirmPayload,
  PlannerTimePlanConfirmResponse,
  PlannerTimePlanCreatePayload,
  PlannerTimePlanUpdatePayload,
  PlannerTimeTemplate,
  PlannerTimeTemplateCreatePayload,
  PlannerTimeTemplateUpdatePayload,
  Agent,
  AgentTool,
  AgentSession,
  AgentMessageSearchResult,
  AgentMessage,
  AgentAttachmentPayload,
  AgentContextRef,
  AgentRun,
  AgentSessionDetailResponse,
  HealthcareOverviewResponse,
  HealthcareCorrelationResponse,
  HealthcareImportResponse,
  HealthcareImportStatusResponse,
  HealthcareSummaryListResponse,
  NotificationCategory,
  AgentPromptTemplate,
  SlashInvocation,
  AgentSlashCandidatesResponse,
  SchedulerJobConfigResponse,
  SchedulerJobConfigUpdateResponse,
  SchedulableWorkflowListResponse,
  CommandPreviewResponse,
  OneShotJobListResponse,
  OneShotJobDetail,
  OneShotJobSummary,
  RecurringJobUpdate,
  JobState,
  WorkflowCapabilityListResponse,
  WorkflowDetail,
  WorkflowEdge,
  WorkflowListResponse,
  WorkflowNode,
  WorkflowRevision,
  WorkflowRun,
  WorkflowTemplateListResponse,
  WorkflowUserTemplateDetail,
  WorkflowUserTemplateListResponse,
  WorkflowImportResponse,
  WorkflowDefinitionFormat,
  WorkflowValidationResponse,
  TextTemplatePreviewResponse,
  DesignerComposeResponse,
  SttStatus,
  NewsListResponse,
  NewsListParams,
  NewsMarkDeleteResult,
  NewsMarkSetResult,
  NewsMarkUpdatePayload,
  TrendOssListResponse,
  TrendOssParams,
  TrendKeywordListResponse,
  TrendKeywordParams,
} from "./types";

const TOKEN_KEY = "obsidian-ai-hub:api-token";

// TODO: migrate to httpOnly cookie once backend supports cookie-based auth
// to prevent token exfiltration via XSS.

export const AUTH_EXPIRED_EVENT = "auth:expired";

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token: string): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

/** クエリ文字列を構築する。`undefined` / `null` / 空文字は除外する。 */
export function buildQuery(params: Record<string, unknown>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null && item !== "") {
          sp.append(key, String(item));
        }
      }
      continue;
    }
    sp.set(key, String(value));
  }
  return sp.toString();
}

/** パスにクエリ文字列を付与する。クエリが空ならパスのみを返す。 */
export function withQuery(path: string, params: Record<string, unknown> = {}): string {
  const qs = buildQuery(params);
  return qs ? `${path}?${qs}` : path;
}

export class ApiError extends Error {
  status: number;
  body: any;
  constructor(status: number, message: string, body: any = null) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function sendRequest(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(init.headers || {});
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (init.body && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const token = getToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) {
    clearToken();
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    throw new ApiError(401, "Authentication failed. Please check your token.");
  }
  if (!res.ok) {
    let detail = res.statusText;
    let body: any = null;
    try {
      body = await res.json();
      if (body && body.detail) {
        if (typeof body.detail === "string") {
          detail = body.detail;
        } else if (typeof body.detail === "object" && body.detail.message) {
          detail = body.detail.message;
        }
      }
    } catch (_) {
      // ignore
    }
    throw new ApiError(res.status, detail, body);
  }
  return res;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await sendRequest(path, init);
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

async function requestText(path: string, init: RequestInit = {}): Promise<string> {
  const res = await sendRequest(path, init);
  return await res.text();
}

async function requestBlob(path: string): Promise<Blob> {
  const res = await sendRequest(path, { headers: { Accept: "*/*" } });
  return await res.blob();
}

/**
 * Open speech for one text candidate (progressive playback).
 *
 * The server normalizes/segments the text and shares the segment cache with
 * message playback; the body is an mp3 stream.
 */
export function openTtsSpeech(
  text: string,
  signal?: AbortSignal,
): Promise<Response> {
  return sendRequest("/api/v1/tts/speech", {
    method: "POST",
    body: JSON.stringify({ text }),
    signal,
    headers: { Accept: "audio/mpeg" },
  });
}

/** Authenticated fetch of a generated media artifact as a Blob. */
export function getMediaBlob(mediaId: string): Promise<Blob> {
  return requestBlob(`/api/v1/media/${encodeURIComponent(mediaId)}`);
}

/**
 * Open the read-aloud stream for one assistant message.
 *
 * The response body is intentionally not consumed here: the caller reads it
 * progressively and feeds the chunks to MediaSource.
 */
export function openMessageSpeech(
  sessionId: string,
  messageId: string,
  signal?: AbortSignal,
): Promise<Response> {
  return sendRequest(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/speech`,
    {
      method: "POST",
      body: JSON.stringify({}),
      signal,
      headers: { Accept: "audio/mpeg" },
    },
  );
}

/**
 * Ask the server to load the local STT model now (fire-and-forget).
 *
 * Called when the mic opens so the model load overlaps with speech instead of
 * delaying the transcript after the user stops. No audio is sent.
 */
export function warmUpStt(): Promise<{ ready: boolean }> {
  return request<{ ready: boolean }>("/api/v1/stt/warmup", { method: "POST" });
}

/** Non-secret voice-input limits; the composer hides the mic when disabled. */
export function getSttStatus(): Promise<SttStatus> {
  return request<SttStatus>("/api/v1/stt/status");
}

/** Progressive transcription: create a per-recording stream (P2). */
export interface SttStreamInfo {
  stream_id: string;
  expires_at: number;
  sample_rate: number;
}

export function createSttStream(sessionId: string): Promise<SttStreamInfo> {
  return request<SttStreamInfo>("/api/v1/stt/streams", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId }),
  });
}

/** Send one PCM chunk (16 kHz mono s16le) and get the cumulative text. */
export function appendSttChunk(
  streamId: string,
  chunk: Uint8Array,
  signal?: AbortSignal,
): Promise<{ text: string; revision: number }> {
  return request<{ text: string; revision: number }>(
    `/api/v1/stt/streams/${encodeURIComponent(streamId)}/chunks`,
    {
      method: "POST",
      body: chunk as unknown as BodyInit,
      signal,
      headers: { "Content-Type": "application/octet-stream" },
    },
  );
}

/** Transcribe the remaining tail and close the stream. */
export function finishSttStream(
  streamId: string,
): Promise<{ text: string; revision: number; final: boolean }> {
  return request<{ text: string; revision: number; final: boolean }>(
    `/api/v1/stt/streams/${encodeURIComponent(streamId)}/finish`,
    { method: "POST" },
  );
}

/** Drop a recording without transcribing it (best-effort). */
export function discardSttStream(streamId: string): Promise<void> {
  return request<void>(`/api/v1/stt/streams/${encodeURIComponent(streamId)}`, {
    method: "DELETE",
  });
}

/** 録音 Blob の MIME から、サーバーが受け付ける拡張子を決める。 */
function audioExtensionFor(mimeType: string): string {
  const type = mimeType.toLowerCase();
  if (!type) {
    throw new Error("録音形式を取得できませんでした。対応ブラウザで録音し直してください。");
  }
  if (type.includes("mp4")) return "m4a";
  if (type.includes("webm")) return "webm";
  if (type.includes("mpeg")) return "mp3";
  if (type.includes("wav")) return "wav";
  throw new Error("この音声形式には対応していません。");
}

/** Transcribe one recording. The server keeps no audio and no transcript. */
export function transcribeAudio(
  sessionId: string,
  blob: Blob,
  signal?: AbortSignal,
): Promise<{ text: string }> {
  const extension = audioExtensionFor(blob.type);
  const form = new FormData();
  form.append("audio", blob, `recording.${extension}`);
  return request<{ text: string }>(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/audio-transcriptions`,
    { method: "POST", body: form, signal },
  );
}

export function listMedia(params: {
  media_type?: string;
  source?: string;
  session_id?: string;
  task_id?: string;
  workflow_run_id?: string;
  q?: string;
  limit?: number;
  cursor?: string;
}): Promise<{
  items: Array<{
    media_id: string;
    media_type: string;
    source: string;
    relative_path: string;
    filename: string;
    mime_type: string;
    width?: number;
    height?: number;
    byte_size?: number;
    provider?: string;
    model?: string;
    prompt?: string;
    metadata_json?: string;
    metadata?: Record<string, unknown>;
    session_id?: string;
    run_id?: string;
    task_id?: string;
    workflow_run_id?: string;
    created_at: string;
    url: string;
    download_url: string;
  }>;
  next_cursor: string | null;
  has_more: boolean;
}> {
  return request(withQuery("/api/v1/media", params));
}

export function getMediaInfo(mediaId: string): Promise<{
  media_id: string;
  media_type: string;
  source: string;
  relative_path: string;
  filename: string;
  mime_type: string;
  width?: number;
  height?: number;
  byte_size?: number;
  provider?: string;
  model?: string;
  prompt?: string;
  metadata_json?: string;
  metadata?: Record<string, unknown>;
  session_id?: string;
  run_id?: string;
  task_id?: string;
  workflow_run_id?: string;
  created_at: string;
  url: string;
  download_url: string;
}> {
  return request(`/api/v1/media/${encodeURIComponent(mediaId)}/info`);
}

export function deleteMediaItem(mediaId: string): Promise<void> {
  return apiDelete(`/api/v1/media/${encodeURIComponent(mediaId)}`);
}

export function listMemories(params: {
  status?: string;
  kind?: string;
  topic?: string;
  q?: string;
  person_id?: string;
  limit?: number;
  offset?: number;
}): Promise<MemoryListResponse> {
  return request<MemoryListResponse>(withQuery("/api/v1/memories", params));
}

export function getMemory(memoryId: string): Promise<MemoryDetail> {
  return request<MemoryDetail>(`/api/v1/memories/${encodeURIComponent(memoryId)}`);
}

export function createMemory(payload: MemoryCreatePayload): Promise<MemoryDetail> {
  return request<MemoryDetail>("/api/v1/memories", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function reviewMemory(
  memoryId: string,
  action: "approve" | "reject" | "edit",
  newContent?: string,
): Promise<{ memory: Memory }> {
  return request<{ memory: Memory }>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}/review`,
    {
      method: "POST",
      body: JSON.stringify({ action, new_content: newContent }),
    },
  );
}

// --- Notification APIs ---

export function getNotificationSettings(): Promise<NotificationSettingsResponse> {
  return request<NotificationSettingsResponse>("/api/v1/notifications/settings");
}

export function updateNotificationSettings(
  payload: NotificationSettingsUpdate,
): Promise<NotificationSettingsResponse> {
  return request<NotificationSettingsResponse>("/api/v1/notifications/settings", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function getVapidPublicKey(): Promise<VapidPublicKeyResponse> {
  return request<VapidPublicKeyResponse>("/api/v1/notifications/vapid-public-key");
}

export function listWebPushSubscriptions(): Promise<WebPushSubscriptionMetadata[]> {
  return request<WebPushSubscriptionMetadata[]>("/api/v1/notifications/subscriptions");
}

export function registerWebPushSubscription(payload: {
  endpoint: string;
  p256dh: string;
  auth: string;
  user_agent?: string;
}): Promise<WebPushSubscriptionMetadata> {
  return request<WebPushSubscriptionMetadata>("/api/v1/notifications/subscriptions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function unregisterWebPushSubscription(
  subscriptionId?: string,
  endpoint?: string,
): Promise<void> {
  return apiDelete<void>(
    withQuery("/api/v1/notifications/subscriptions", {
      subscription_id: subscriptionId,
      endpoint: endpoint,
    }),
  );
}

export type NtfyTestStatus = "sent" | "not_configured" | "failed";

export function sendNtfyTestNotification(): Promise<{ status: NtfyTestStatus }> {
  return request<{ status: NtfyTestStatus }>("/api/v1/notifications/ntfy-test", {
    method: "POST",
  });
}

export type ChannelDeliveryStatus =
  | "pending"
  | "in_progress"
  | "skipped"
  | "accepted"
  | "failed"
  | "unknown";

export type WebPushDeliveryStatus = ChannelDeliveryStatus | "partial_accepted";

export interface NotificationInboxItem {
  notification_id: string;
  event_type: string;
  target_id: string;
  category: NotificationCategory;
  title: string;
  body: string;
  relative_link: string;
  created_at: string;
  read_at: string | null;
  web_push_status: WebPushDeliveryStatus;
  web_push_status_at: string | null;
  web_push_failure_reason: string | null;
  web_push_target_count: number;
  web_push_success_count: number;
  web_push_failure_count: number;
  line_status: ChannelDeliveryStatus;
  line_status_at: string | null;
  line_failure_reason: string | null;
  ntfy_status: ChannelDeliveryStatus;
  ntfy_status_at: string | null;
  ntfy_failure_reason: string | null;
}

export interface NotificationInboxList {
  items: NotificationInboxItem[];
  total: number;
  page: number;
  limit: number;
}

export interface NotificationUnreadCountResponse {
  unread_count: number;
}

export function getUnreadNotificationCount(): Promise<NotificationUnreadCountResponse> {
  return request<NotificationUnreadCountResponse>("/api/v1/notifications/unread-count");
}

export function listNotifications(
  params?: {
    status?: "unread" | "read" | "all";
    category?: NotificationCategory | "all";
    page?: number;
    limit?: number;
  },
  signal?: AbortSignal,
): Promise<NotificationInboxList> {
  return request<NotificationInboxList>(
    withQuery("/api/v1/notifications", {
      status: params?.status,
      category: params?.category,
      page: params?.page,
      limit: params?.limit,
    }),
    { signal },
  );
}

export function getNotificationDetail(
  notificationId: string,
): Promise<NotificationInboxItem> {
  return request<NotificationInboxItem>(
    `/api/v1/notifications/${encodeURIComponent(notificationId)}`,
  );
}

export function markNotificationAsRead(
  notificationId: string,
): Promise<NotificationInboxItem> {
  return request<NotificationInboxItem>(
    `/api/v1/notifications/${encodeURIComponent(notificationId)}/read`,
    { method: "POST" },
  );
}

export function renewMemory(
  memoryId: string,
  payload: RenewPayload,
): Promise<MemoryDetail> {
  return request<MemoryDetail>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}/renew`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export interface NotificationMarkAllReadResponse {
  updated_count: number;
}

export function markAllNotificationsAsRead(): Promise<NotificationMarkAllReadResponse> {
  return request<NotificationMarkAllReadResponse>(
    "/api/v1/notifications/read-all",
    { method: "POST" },
  );
}

export function composeDesignerWorkflow(
  requirement: string,
  signal?: AbortSignal,
): Promise<DesignerComposeResponse> {
  return request<DesignerComposeResponse>("/api/v1/workflows/designer/compose", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ requirement }),
    signal,
  });
}


export function reassessMemory(memoryId: string): Promise<MemoryDetail> {
  return request<MemoryDetail>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}/reassess`,
    { method: "POST" },
  );
}

export function resolveMemory(
  memoryId: string,
  action: "keep_both" | "replace_existing" | "merge_existing" | "supersede_existing",
  targetMemoryId: string,
  integratedContent?: string,
  switchDate?: string,
): Promise<{ candidate: Memory; target?: Memory }> {
  return request<{ candidate: Memory; target?: Memory }>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}/resolve`,
    {
      method: "POST",
      body: JSON.stringify({
        action,
        target_memory_id: targetMemoryId,
        integrated_content: integratedContent,
        switch_date: switchDate,
      }),
    },
  );
}

export function editMemory(
  memoryId: string,
  payload: EditPayload,
): Promise<{ found: boolean; updated: boolean; changes: Record<string, unknown>; memory: Memory }> {
  return request(`/api/v1/memories/${encodeURIComponent(memoryId)}/edit`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function batchReview(body: BatchReviewRequest): Promise<BatchReviewResponse> {
  return request<BatchReviewResponse>("/api/v1/memories/batch-review", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function apiPut<T>(path: string, body: any): Promise<T> {
  return request<T>(path, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

// --- HITL client functions ---

import type {
  HitlBatchAnswer,
  HitlCompleteAnswer,
  HitlCompleteRunResponse,
  HitlRunDetail,
  HitlRunListResponse,
} from "./types";

export const NOTIFICATION_ID_PATTERN = /^ntf_[A-Za-z0-9_-]+$/;

export function listHitlRuns(params: {
  status?: string;
  limit?: number;
  offset?: number;
  exclude_display_type?: string;
}): Promise<HitlRunListResponse> {
  return request<HitlRunListResponse>(
    withQuery("/api/v1/hitl/runs", {
      status: params.status,
      limit: params.limit,
      offset: params.offset,
      exclude_display_type: params.exclude_display_type,
    }),
  );
}

export function getHitlRun(runId: string): Promise<HitlRunDetail> {
  return request<HitlRunDetail>(`/api/v1/hitl/runs/${encodeURIComponent(runId)}`);
}

export function submitHitlAnswer(
  runId: string,
  questionKey: string,
  answer: any,
  comment?: string | null,
): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/api/v1/hitl/runs/${encodeURIComponent(runId)}/questions/${encodeURIComponent(questionKey)}/answer`,
    {
      method: "POST",
      body: JSON.stringify({ answer, comment }),
    },
  );
}

export function submitHitlAnswers(
  runId: string,
  answers: HitlBatchAnswer[],
): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/api/v1/hitl/runs/${encodeURIComponent(runId)}/answers/batch`,
    {
      method: "POST",
      body: JSON.stringify({ answers }),
    },
  );
}

export function cancelHitlRun(runId: string): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/api/v1/hitl/runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST" },
  );
}

export function completeHitlRun(
  runId: string,
  answers: HitlCompleteAnswer[],
): Promise<HitlCompleteRunResponse> {
  return request<HitlCompleteRunResponse>(
    `/api/v1/hitl/runs/${encodeURIComponent(runId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify({ answers }),
    },
  );
}

// --- Scheduler Job APIs ---

export function getRecurringJobs(): Promise<SchedulerJobConfigResponse> {
  return request<SchedulerJobConfigResponse>("/api/v1/scheduler-jobs/recurring-jobs");
}

export function updateRecurringJobs(revision: string, jobs: RecurringJobUpdate[]): Promise<SchedulerJobConfigUpdateResponse> {
  return request<SchedulerJobConfigUpdateResponse>("/api/v1/scheduler-jobs/recurring-jobs", {
    method: "PUT",
    body: JSON.stringify({ revision, jobs }),
  });
}

export function runRecurringJobNow(jobId: string): Promise<OneShotJobSummary> {
  return request<OneShotJobSummary>(
    `/api/v1/scheduler-jobs/recurring-jobs/${encodeURIComponent(jobId)}/run`,
    { method: "POST" },
  );
}

export function previewCommand(command: string): Promise<CommandPreviewResponse> {
  return request<CommandPreviewResponse>("/api/v1/scheduler-jobs/preview", {
    method: "POST",
    body: JSON.stringify({ command }),
  });
}

export function listOneShotJobs(limit = 100, offset = 0): Promise<OneShotJobListResponse> {
  const safeLimit = Number.isFinite(limit) ? Math.min(200, Math.max(1, Math.floor(limit))) : 100;
  const safeOffset = Number.isFinite(offset) ? Math.max(0, Math.floor(offset)) : 0;
  return request<OneShotJobListResponse>(
    withQuery("/api/v1/scheduler-jobs/one-shot-jobs", {
      limit: safeLimit,
      offset: safeOffset,
    }),
  );
}

export function getSchedulableWorkflows(): Promise<SchedulableWorkflowListResponse> {
  return request<SchedulableWorkflowListResponse>("/api/v1/workflows/schedulable");
}

export function createOneShotWorkflowJob(
  workflowId: string,
  inputs: Record<string, unknown>,
  runAt?: string | null,
): Promise<OneShotJobSummary> {
  return request<OneShotJobSummary>("/api/v1/scheduler-jobs/one-shot-jobs", {
    method: "POST",
    body: JSON.stringify({ workflow_id: workflowId, inputs, run_at: runAt ?? null }),
  });
}

export function getOneShotJobDetail(jobId: string): Promise<OneShotJobDetail> {
  return request<OneShotJobDetail>(
    `/api/v1/scheduler-jobs/one-shot-jobs/${encodeURIComponent(jobId)}`,
  );
}

export function cancelOneShotJob(jobId: string): Promise<OneShotJobSummary> {
  return request<OneShotJobSummary>(
    `/api/v1/scheduler-jobs/one-shot-jobs/${encodeURIComponent(jobId)}/cancel`,
    { method: "POST" },
  );
}

export function listJobStates(): Promise<{ items: JobState[] }> {
  return request<{ items: JobState[] }>("/api/v1/scheduler-jobs/job-states");
}

export function apiPatch<T>(path: string, body: any): Promise<T> {
  return request<T>(path, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, {
    method: "DELETE",
  });
}

export function deleteMemory(memoryId: string): Promise<DeleteResponse> {
  return request<DeleteResponse>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}`,
    { method: "DELETE" },
  );
}

export function batchDeleteMemories(body: BatchDeleteRequest): Promise<BatchDeleteResponse> {
  return request<BatchDeleteResponse>("/api/v1/memories/batch-delete", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function health(): Promise<{
  status: string;
  auth_required: boolean;
}> {
  return request("/health");
}

export function getMemoryOptions(): Promise<{ kinds: string[]; topics: string[] }> {
  return request<{ kinds: string[]; topics: string[] }>("/api/v1/memory-options");
}

export function renderCopilotProfile(): Promise<{ updated_files: string[] }> {
  return request<{ updated_files: string[] }>("/api/v1/copilot-profile/render", {
    method: "POST",
  });
}

// Research Theme API

export function listNews(params: NewsListParams = {}): Promise<NewsListResponse> {
  return request<NewsListResponse>(
    withQuery("/api/v1/news", params as Record<string, unknown>),
  );
}

export function setNewsMark(
  articleId: string,
  payload: NewsMarkUpdatePayload,
): Promise<NewsMarkSetResult> {
  return request<NewsMarkSetResult>(
    `/api/v1/news/${encodeURIComponent(articleId)}/mark`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

export function deleteNewsMark(
  articleId: string,
): Promise<NewsMarkDeleteResult> {
  return request<NewsMarkDeleteResult>(
    `/api/v1/news/${encodeURIComponent(articleId)}/mark`,
    { method: "DELETE" },
  );
}

export function listTrendingOss(
  params: TrendOssParams = {},
): Promise<TrendOssListResponse> {
  return request<TrendOssListResponse>(
    withQuery("/api/v1/trends/opensource", params as Record<string, unknown>),
  );
}

export function listTrendingKeywords(
  params: TrendKeywordParams = {},
): Promise<TrendKeywordListResponse> {
  return request<TrendKeywordListResponse>(
    withQuery("/api/v1/trends/keywords", params as Record<string, unknown>),
  );
}

export function listResearchThemes(params: {
  status?: string;
  job_status?: string;
  q?: string;
}): Promise<ResearchListResponse> {
  return request<ResearchListResponse>(withQuery("/api/v1/research-themes", params));
}

export function getResearchTheme(themeId: string): Promise<ResearchTheme> {
  return request<ResearchTheme>(`/api/v1/research-themes/${encodeURIComponent(themeId)}`);
}

export function rerunResearchTheme(themeId: string): Promise<ResearchJob> {
  return request<ResearchJob>(
    `/api/v1/research-themes/${encodeURIComponent(themeId)}/rerun`,
    { method: "POST" },
  );
}

export function runResearchTheme(
  theme: string,
  mode: ResearchMode,
  projectId?: number,
): Promise<ResearchRunAcceptedResponse> {
  const body: Record<string, unknown> = { theme, mode };
  if (projectId != null) body.project_id = projectId;
  return request<ResearchRunAcceptedResponse>("/api/v1/research-themes/run", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

// Vault Search API

export function listVaults(signal?: AbortSignal): Promise<VaultListResponse> {
  return request<VaultListResponse>("/api/v1/vaults", { signal });
}

export function searchVault(params: {
  q: string;
  k?: number;
  mode?: "hybrid" | "keyword" | "similarity";
  vault?: string[];
}, signal?: AbortSignal): Promise<VaultSearchResponse> {
  return request<VaultSearchResponse>(withQuery("/api/v1/vault-search", params), { signal });
}

export function getVaultFile(path: string, vault?: string | null, signal?: AbortSignal): Promise<VaultFileResponse> {
  return request<VaultFileResponse>(withQuery("/api/v1/vault-file", vault ? { path, vault } : { path }), { signal });
}

export function listVaultFiles(vault?: string | null, signal?: AbortSignal): Promise<VaultFilesResponse> {
  return request<VaultFilesResponse>(withQuery("/api/v1/vault-files", vault ? { vault } : {}), { signal });
}

/**
 * Create a new Markdown note in a Vault (human-initiated create).
 *
 * The endpoint never overwrites an existing file; callers choose a relative
 * path that does not exist yet.
 */
export function createVaultFile(payload: {
  vault_id: string;
  relative_path: string;
  content: string;
}): Promise<VaultFileWriteResponse> {
  return request<VaultFileWriteResponse>("/api/v1/vault-files", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * Update an existing Vault Markdown note as a human.
 *
 * `expected_revision` is the revision returned by a previous read (or save).
 * The server rejects a stale revision with 409 and writes nothing, so the UI
 * can surface the external change instead of overwriting it.
 */
export function saveVaultFile(
  payload: VaultFileSaveRequest,
): Promise<VaultFileWriteResponse> {
  return request<VaultFileWriteResponse>("/api/v1/vault-file", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

// Summary Dashboard API

import type {
  DashboardHomeResponse,
  DashboardBrowseResponse,
  DashboardDayDetailsResponse,
  DashboardStatsResponse,
} from "./types";

export function getDashboardHome(): Promise<DashboardHomeResponse> {
  return request<DashboardHomeResponse>("/api/v1/summary-dashboard/home");
}

export function getDashboardBrowse(params: {
  year?: string;
  month?: string;
}): Promise<DashboardBrowseResponse> {
  return request<DashboardBrowseResponse>(
    withQuery("/api/v1/summary-dashboard/browse", params)
  );
}

export function getDashboardSummary(summaryId: string): Promise<SummaryDetail> {
  return request<SummaryDetail>(
    `/api/v1/summary-dashboard/summaries/${encodeURIComponent(summaryId)}`
  );
}

export function generateSummary(payload: SummaryGenerateRequest): Promise<SummaryDetail> {
  return request<SummaryDetail>("/api/v1/summary-dashboard/summaries/generate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getDashboardDayDetails(targetDate: string): Promise<DashboardDayDetailsResponse> {
  return request<DashboardDayDetailsResponse>(
    `/api/v1/summary-dashboard/days/${encodeURIComponent(targetDate)}`
  );
}

export function getDashboardStats(params: {
  start_date: string;
  end_date: string;
}): Promise<DashboardStatsResponse> {
  return request<DashboardStatsResponse>(
    withQuery("/api/v1/summary-dashboard/stats", params)
  );
}

export function getEditOptions(): Promise<EditOptionsResponse> {
  return request<EditOptionsResponse>("/api/v1/summary-dashboard/edit-options");
}

export function updateSummary(
  summaryId: string,
  payload: SummaryUpdatePayload,
): Promise<SummaryDetail> {
  return request<SummaryDetail>(
    `/api/v1/summary-dashboard/summaries/${encodeURIComponent(summaryId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deleteSummary(
  summaryId: string,
): Promise<SummaryDeleteResponse> {
  return request<SummaryDeleteResponse>(
    `/api/v1/summary-dashboard/summaries/${encodeURIComponent(summaryId)}`,
    { method: "DELETE" },
  );
}

export function getHealthcareOverview(params: {
  start_date: string;
  end_date: string;
}): Promise<HealthcareOverviewResponse> {
  return request<HealthcareOverviewResponse>(
    withQuery("/api/v1/healthcare/overview", params),
  );
}

export function getHealthcareCorrelation(params: {
  metric_x: string;
  metric_y: string;
  start_date: string;
  end_date: string;
}): Promise<HealthcareCorrelationResponse> {
  return request<HealthcareCorrelationResponse>(
    withQuery("/api/v1/healthcare/correlation", params),
  );
}

export function listHealthcareSummaries(
  limit: number,
): Promise<HealthcareSummaryListResponse> {
  return request<HealthcareSummaryListResponse>(
    withQuery("/api/v1/healthcare/summaries", { limit }),
  );
}

export function getHealthcareImportStatus(): Promise<HealthcareImportStatusResponse> {
  return request<HealthcareImportStatusResponse>("/api/v1/healthcare/import-status");
}

export function importHealthcareZip(input: {
  file?: File;
  path?: string;
}): Promise<HealthcareImportResponse> {
  const form = new FormData();
  if (input.file) {
    form.append("file", input.file);
  } else if (input.path && input.path.trim()) {
    form.append("path", input.path.trim());
  } else {
    throw new Error("file or path is required");
  }
  return request<HealthcareImportResponse>("/api/v1/healthcare/import", {
    method: "POST",
    body: form,
  });
}

export function listPeople(): Promise<Person[]> {
  return request<Person[]>("/api/v1/people");
}

export function getPlannerTimeline(start: string, end: string): Promise<PlannerTimelineResponse> {
  return request<PlannerTimelineResponse>(
    withQuery("/api/v1/planner/timeline", { start, end }),
  );
}

export function listPlannerCategories(
  includeArchived = true,
): Promise<{ categories: PlannerCategory[] }> {
  return request<{ categories: PlannerCategory[] }>(
    withQuery("/api/v1/categories", { include_archived: includeArchived }),
  );
}

export function createPlannerCategory(
  payload: PlannerCategoryCreatePayload,
): Promise<PlannerCategory> {
  return request<PlannerCategory>("/api/v1/categories", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePlannerCategory(
  categoryId: string,
  payload: PlannerCategoryUpdatePayload,
): Promise<PlannerCategory> {
  return request<PlannerCategory>(
    `/api/v1/categories/${encodeURIComponent(categoryId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function reorderPlannerCategories(
  categoryIds: string[],
): Promise<{ categories: PlannerCategory[] }> {
  return request<{ categories: PlannerCategory[] }>(
    "/api/v1/categories/reorder",
    {
      method: "POST",
      body: JSON.stringify({ category_ids: categoryIds }),
    },
  );
}

export function deletePlannerCategory(categoryId: string): Promise<void> {
  return request<void>(
    `/api/v1/categories/${encodeURIComponent(categoryId)}`,
    { method: "DELETE" },
  );
}

export function createPlannerTimeEntry(
  payload: PlannerTimeEntryCreatePayload,
): Promise<PlannerTimeEntryMutationResponse> {
  return request<PlannerTimeEntryMutationResponse>("/api/v1/planner/time-entries", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function confirmPlannerAppleEvent(
  payload: PlannerAppleEventConfirmPayload,
): Promise<PlannerTimeEntryMutationResponse> {
  return request<PlannerTimeEntryMutationResponse>(
    "/api/v1/planner/apple-events/confirm",
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function confirmPlannerActivityCandidate(
  candidateId: string,
  payload: PlannerActivityCandidateConfirmPayload,
): Promise<PlannerTimeEntryMutationResponse> {
  return request<PlannerTimeEntryMutationResponse>(
    `/api/v1/planner/activity-candidates/${encodeURIComponent(candidateId)}/confirm`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function dismissPlannerActivityCandidate(
  candidateId: string,
): Promise<PlannerTimeEntry> {
  return request<PlannerTimeEntry>(
    `/api/v1/planner/activity-candidates/${encodeURIComponent(candidateId)}/dismiss`,
    { method: "POST" },
  );
}

export function updatePlannerTimeEntry(
  entryId: string,
  payload: PlannerTimeEntryUpdatePayload,
): Promise<PlannerTimeEntryMutationResponse> {
  return request<PlannerTimeEntryMutationResponse>(
    `/api/v1/planner/time-entries/${encodeURIComponent(entryId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deletePlannerTimeEntry(entryId: string): Promise<void> {
  return request<void>(
    `/api/v1/planner/time-entries/${encodeURIComponent(entryId)}`,
    { method: "DELETE" },
  );
}

export function skipPlannerTimeEntry(
  payload: PlannerTimeEntrySkipPayload,
): Promise<PlannerTimeEntry> {
  return request<PlannerTimeEntry>("/api/v1/planner/time-entries/skip", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function restorePlannerTimeEntry(
  entryId: string,
): Promise<PlannerTimeEntryRestoreResponse> {
  return request<PlannerTimeEntryRestoreResponse>(
    `/api/v1/planner/time-entries/${encodeURIComponent(entryId)}/restore`,
    { method: "POST" },
  );
}

export function listPlannerTimeTemplates(
  includeArchived = false,
): Promise<{ templates: PlannerTimeTemplate[] }> {
  return request<{ templates: PlannerTimeTemplate[] }>(
    withQuery("/api/v1/planner/time-templates", {
      include_archived: includeArchived,
    }),
  );
}

export function createPlannerTimeTemplate(
  payload: PlannerTimeTemplateCreatePayload,
): Promise<PlannerTimeTemplate> {
  return request<PlannerTimeTemplate>("/api/v1/planner/time-templates", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePlannerTimeTemplate(
  templateId: string,
  payload: PlannerTimeTemplateUpdatePayload,
): Promise<PlannerTimeTemplate> {
  return request<PlannerTimeTemplate>(
    `/api/v1/planner/time-templates/${encodeURIComponent(templateId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deletePlannerTimeTemplate(templateId: string): Promise<void> {
  return request<void>(
    `/api/v1/planner/time-templates/${encodeURIComponent(templateId)}`,
    { method: "DELETE" },
  );
}

export function createPlannerTimePlan(
  payload: PlannerTimePlanCreatePayload,
): Promise<PlannerTimePlan> {
  return request<PlannerTimePlan>("/api/v1/planner/time-plans", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePlannerTimePlan(
  planId: string,
  payload: PlannerTimePlanUpdatePayload,
): Promise<PlannerTimePlan> {
  return request<PlannerTimePlan>(
    `/api/v1/planner/time-plans/${encodeURIComponent(planId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deletePlannerTimePlan(planId: string): Promise<void> {
  return request<void>(
    `/api/v1/planner/time-plans/${encodeURIComponent(planId)}`,
    { method: "DELETE" },
  );
}

export function confirmPlannerTimePlan(
  planId: string,
  payload: PlannerTimePlanConfirmPayload,
): Promise<PlannerTimePlanConfirmResponse> {
  return request<PlannerTimePlanConfirmResponse>(
    `/api/v1/planner/time-plans/${encodeURIComponent(planId)}/confirm`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function skipPlannerTimePlan(planId: string): Promise<PlannerTimePlan> {
  return request<PlannerTimePlan>(
    `/api/v1/planner/time-plans/${encodeURIComponent(planId)}/skip`,
    { method: "POST" },
  );
}

export function listPlannerProposals(params: {
  status?: string;
  kind?: string;
  limit?: number;
  offset?: number;
}): Promise<PlannerProposalListResponse> {
  return request<PlannerProposalListResponse>(
    withQuery("/api/v1/planner/proposals", params),
  );
}

export function getPlannerProposal(proposalId: string): Promise<PlannerProposal> {
  return request<PlannerProposal>(
    `/api/v1/planner/proposals/${encodeURIComponent(proposalId)}`,
  );
}

export function updatePlannerProposal(
  proposalId: string,
  payload: PlannerProposalUpdatePayload,
): Promise<PlannerProposal> {
  return request<PlannerProposal>(
    `/api/v1/planner/proposals/${encodeURIComponent(proposalId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deletePlannerProposal(proposalId: string): Promise<void> {
  return request<void>(
    `/api/v1/planner/proposals/${encodeURIComponent(proposalId)}`,
    { method: "DELETE" },
  );
}

export function rejectPlannerProposal(
  proposalId: string,
  payload: PlannerRejectPayload = {},
): Promise<PlannerProposal> {
  return request<PlannerProposal>(
    `/api/v1/planner/proposals/${encodeURIComponent(proposalId)}/reject`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function promotePlannerProposal(proposalId: string): Promise<PlannerProposal> {
  return request<PlannerProposal>(
    `/api/v1/planner/proposals/${encodeURIComponent(proposalId)}/promote`,
    { method: "POST" },
  );
}

export function generatePlannerProposals(): Promise<PlannerGenerateResponse> {
  return request<PlannerGenerateResponse>("/api/v1/planner/generate", {
    method: "POST",
  });
}

// --- AI Agent APIs ---

export function listAgents(): Promise<{ agents: Agent[] }> {
  return request<{ agents: Agent[] }>("/api/v1/agents");
}

export function createAgent(payload: {
  name: string;
  system_prompt: string;
  tool_ids?: string[];
  delegate_agent_ids?: string[];
  default_vault_ids?: string[];
  provider?: string;
  model?: string;
  advanced_params?: { max_tokens?: number; reasoning?: { effort?: string } } | null;
}): Promise<{ agent: Agent }> {
  return request<{ agent: Agent }>("/api/v1/agents", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getAgent(agentId: string): Promise<{ agent: Agent }> {
  return request<{ agent: Agent }>(`/api/v1/agents/${encodeURIComponent(agentId)}`);
}

export function updateAgent(
  agentId: string,
  payload: {
    name?: string;
    system_prompt?: string;
    tool_ids?: string[];
    delegate_agent_ids?: string[];
    default_vault_ids?: string[];
    provider?: string;
    model?: string;
    advanced_params?: { max_tokens?: number; reasoning?: { effort?: string } } | null;
    pinned?: boolean;
  },
): Promise<{ agent: Agent }> {
  return request<{ agent: Agent }>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteAgent(agentId: string): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
    method: "DELETE",
  });
}

export function listAgentTools(): Promise<{ tools: AgentTool[] }> {
  return request<{ tools: AgentTool[] }>("/api/v1/agent-tools");
}

export function listAgentSessions(
  agentId: string,
  options?: { limit?: number; offset?: number },
): Promise<{ sessions: AgentSession[]; has_more?: boolean }> {
  return request<{ sessions: AgentSession[]; has_more?: boolean }>(
    withQuery(`/api/v1/agents/${encodeURIComponent(agentId)}/sessions`, {
      limit: options?.limit,
      offset: options?.offset,
    }),
  );
}

export function searchAgentMessages(
  query: string,
): Promise<{ results: AgentMessageSearchResult[] }> {
  return request<{ results: AgentMessageSearchResult[] }>(
    withQuery("/api/v1/agent-sessions/search", { q: query }),
  );
}

export function createAgentSession(
  agentId: string,
  payload?: { title?: string; ephemeral?: boolean },
): Promise<{ session: AgentSession }> {
  return request<{ session: AgentSession }>(
    `/api/v1/agents/${encodeURIComponent(agentId)}/sessions`,
    {
      method: "POST",
      body: JSON.stringify(payload || {}),
    },
  );
}

export function getAgentSessionDetail(
  sessionId: string,
): Promise<AgentSessionDetailResponse> {
  return request<AgentSessionDetailResponse>(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}`,
  );
}

export function deleteAgentSession(sessionId: string): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
}

export function updateAgentSession(
  sessionId: string,
  payload: { title?: string; pinned?: boolean },
): Promise<{ session: AgentSession }> {
  return request<{ session: AgentSession }>(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function getAgentSlashCandidates(
  sessionId: string,
): Promise<AgentSlashCandidatesResponse> {
  return request<AgentSlashCandidatesResponse>(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/slash-candidates`,
  );
}

export function listPromptTemplates(agentId: string): Promise<{ templates: AgentPromptTemplate[] }> {
  return request<{ templates: AgentPromptTemplate[] }>(
    `/api/v1/agents/${encodeURIComponent(agentId)}/prompt-templates`,
  );
}

export function createPromptTemplate(
  agentId: string,
  payload: { name: string; content: string },
): Promise<{ template: AgentPromptTemplate }> {
  return request<{ template: AgentPromptTemplate }>(
    `/api/v1/agents/${encodeURIComponent(agentId)}/prompt-templates`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function getPromptTemplate(templateId: string): Promise<{ template: AgentPromptTemplate }> {
  return request<{ template: AgentPromptTemplate }>(
    `/api/v1/agent-prompt-templates/${encodeURIComponent(templateId)}`,
  );
}

export function updatePromptTemplate(
  templateId: string,
  payload: { name?: string; content?: string; display_order?: number },
): Promise<{ template: AgentPromptTemplate }> {
  return request<{ template: AgentPromptTemplate }>(
    `/api/v1/agent-prompt-templates/${encodeURIComponent(templateId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function deletePromptTemplate(templateId: string): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/api/v1/agent-prompt-templates/${encodeURIComponent(templateId)}`,
    { method: "DELETE" },
  );
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path);
}

export function apiPost<T>(path: string, body: any): Promise<T> {
  return request<T>(path, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function apiPostForm<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, {
    method: "POST",
    body: form,
  });
}

// --- Reconnectable Run APIs (docs/run-sse) ---

export function startAgentRun(
  sessionId: string,
  payload: {
    content: string;
    attachments?: AgentAttachmentPayload[];
    slash_invocation?: SlashInvocation | null;
    context_refs?: AgentContextRef[];
  },
  idempotencyKey?: string,
): Promise<{ run: AgentRun }> {
  const headers = new Headers();
  headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  const body: Record<string, unknown> = { content: payload.content };
  if (payload.attachments && payload.attachments.length > 0) {
    body.attachments = payload.attachments.map((att) => ({
      name: att.name,
      mime_type: att.mime_type,
      data: att.data,
    }));
  }
  if (payload.slash_invocation) {
    body.slash_invocation = payload.slash_invocation;
  }
  if (payload.context_refs && payload.context_refs.length > 0) {
    body.context_refs = payload.context_refs.map(
      (ref): AgentContextRef => {
        if (ref.kind === "notebook_source") {
          const out: AgentContextRef = {
            kind: "notebook_source",
            notebook_source_id: ref.notebook_source_id,
          };
          if (ref.representation_id) out.representation_id = ref.representation_id;
          if (ref.passage_id) out.passage_id = ref.passage_id;
          return out;
        }
        return {
          kind: "vault_file",
          vault_id: ref.vault_id ?? "main",
          path: ref.path,
        };
      },
    );
  }
  return fetch(`/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/runs`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  }).then(async (res) => {
    if (res.status === 401) {
      clearToken();
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw new ApiError(401, "Authentication failed.");
    }
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const errJson = await res.json();
        if (errJson?.detail) detail = errJson.detail;
      } catch {}
      throw new ApiError(res.status, detail);
    }
    return (await res.json()) as { run: import("./types").AgentRun };
  });
}

export function cancelAgentRun(
  runId: string,
): Promise<{ run: import("./types").AgentRun }> {
  return request<{ run: import("./types").AgentRun }>(
    `/api/v1/agent-runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

export async function subscribeAgentRunEvents(
  runId: string,
  opts: {
    lastEventId: number;
    signal?: AbortSignal;
    onEnvelope: (envelope: import("./runSse").RunSseEnvelope) => void;
  },
): Promise<void> {
  const { subscribeRunEvents } = await import("./runSse");
  return subscribeRunEvents({
    url: `/api/v1/agent-runs/${encodeURIComponent(runId)}/events`,
    lastEventId: opts.lastEventId,
    signal: opts.signal,
    onEnvelope: opts.onEnvelope,
    isTerminal: (envelope) => {
      const type = String(
        envelope.data["type"] ?? envelope.data["event"] ?? "",
      );
      return type === "done" || type === "error" || type === "cancelled";
    },
  });
}

// --- Task Agent APIs ---

import type {
  TaskAgentCapability,
  TaskAgentCapabilityUpdate,
  TaskAgentCreateRequest,
  TaskAgentListResponse,
  TaskAgentProjectResolutionBody,
  TaskAgentTargetOptionsResponse,
  TaskAgentTask,
  TaskAgentTaskDetail,
} from "./types";

export function createTaskAgentTask(
  body: TaskAgentCreateRequest,
): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(`/api/v1/task-agent/tasks`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function listTaskAgentTasks(params: {
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<TaskAgentListResponse> {
  return request<TaskAgentListResponse>(
    withQuery("/api/v1/task-agent/tasks", {
      status: params.status,
      limit: params.limit,
      offset: params.offset,
    }),
  );
}

export function getTaskAgentTask(taskId: string): Promise<TaskAgentTaskDetail> {
  return request<TaskAgentTaskDetail>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}`,
  );
}

export function approveTaskAgentTask(taskId: string): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}/approve`,
    { method: "POST" },
  );
}

export function rejectTaskAgentTask(
  taskId: string,
  reason: string,
): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    },
  );
}

export function cancelTaskAgentTask(taskId: string): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}/cancel`,
    { method: "POST" },
  );
}

export function replanTaskAgentTask(taskId: string): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}/replan`,
    { method: "POST" },
  );
}

export function listTaskAgentTargetOptions(): Promise<TaskAgentTargetOptionsResponse> {
  return request<TaskAgentTargetOptionsResponse>(
    `/api/v1/task-agent/target-options`,
  );
}

export function setTaskAgentProjectResolution(
  taskId: string,
  body: TaskAgentProjectResolutionBody,
): Promise<TaskAgentTask> {
  return request<TaskAgentTask>(
    `/api/v1/task-agent/tasks/${encodeURIComponent(taskId)}/project-resolution`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}

export function listTaskAgentCapabilities(): Promise<TaskAgentCapability[]> {
  return request<TaskAgentCapability[]>(`/api/v1/task-agent/capabilities`);
}

export function updateTaskAgentCapability(
  capabilityKey: string,
  update: TaskAgentCapabilityUpdate,
): Promise<TaskAgentCapability> {
  return request<TaskAgentCapability>(
    `/api/v1/task-agent/capabilities/${encodeURIComponent(capabilityKey)}`,
    {
      method: "PUT",
      body: JSON.stringify(update),
    },
  );
}

// --- Workflow --------------------------------------------------------------

export function listWorkflows(params: {
  limit?: number;
  offset?: number;
} = {}): Promise<WorkflowListResponse> {
  return request<WorkflowListResponse>(withQuery("/api/v1/workflows", params));
}

export function createWorkflow(payload: {
  name: string;
  description?: string;
  inputs_schema?: Record<string, unknown>;
}): Promise<WorkflowDetail> {
  return request<WorkflowDetail>("/api/v1/workflows", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getWorkflow(workflowId: string): Promise<WorkflowDetail> {
  return request<WorkflowDetail>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
  );
}

export function updateWorkflow(
  workflowId: string,
  payload: { name?: string; description?: string; skip_approval?: boolean },
): Promise<WorkflowDetail> {
  return request<WorkflowDetail>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export function deleteWorkflow(
  workflowId: string,
): Promise<{ success: boolean; workflow_id: string }> {
  return request<{ success: boolean; workflow_id: string }>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
    { method: "DELETE" },
  );
}

export function createWorkflowRevision(
  workflowId: string,
): Promise<WorkflowRevision> {
  return request<WorkflowRevision>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}/revisions`,
    { method: "POST" },
  );
}

export function listWorkflowCapabilities(): Promise<WorkflowCapabilityListResponse> {
  return request<WorkflowCapabilityListResponse>("/api/v1/workflows/capabilities");
}

export function getWorkflowRevision(
  revisionId: string,
): Promise<WorkflowRevision> {
  return request<WorkflowRevision>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}`,
  );
}

export function updateWorkflowRevision(
  revisionId: string,
  payload: {
    inputs_schema: Record<string, unknown>;
    nodes: WorkflowNode[];
    edges: WorkflowEdge[];
  },
): Promise<WorkflowRevision> {
  return request<WorkflowRevision>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

export function validateWorkflowRevision(
  revisionId: string,
): Promise<WorkflowValidationResponse> {
  return request<WorkflowValidationResponse>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}/validate`,
    { method: "POST" },
  );
}

export function previewTextTemplate(payload: {
  template: string;
  values: Record<string, unknown>;
}): Promise<TextTemplatePreviewResponse> {
  return request<TextTemplatePreviewResponse>(
    "/api/v1/workflows/text-template/preview",
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function publishWorkflowRevision(
  revisionId: string,
): Promise<WorkflowRevision> {
  return request<WorkflowRevision>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}/publish`,
    { method: "POST" },
  );
}

export function deleteWorkflowRevision(
  revisionId: string,
): Promise<{ success: boolean; revision_id: string }> {
  return request<{ success: boolean; revision_id: string }>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}`,
    { method: "DELETE" },
  );
}

export function createWorkflowRun(
  revisionId: string,
  inputs: Record<string, unknown>,
): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}/runs`,
    { method: "POST", body: JSON.stringify({ inputs }) },
  );
}

export function rerunWorkflowRun(
  runId: string,
  inputs?: Record<string, unknown>,
): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}/rerun`,
    { method: "POST", body: JSON.stringify(inputs === undefined ? {} : { inputs }) },
  );
}

export function getWorkflowRun(runId: string): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}`,
  );
}

export function deleteWorkflowRun(
  runId: string,
): Promise<{ success: boolean; run_id: string }> {
  return request<{ success: boolean; run_id: string }>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}`,
    { method: "DELETE" },
  );
}

export function approveWorkflowRun(runId: string): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}/approve`,
    { method: "POST" },
  );
}

export function cancelWorkflowRun(runId: string): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST" },
  );
}

export function resumeWorkflowRun(runId: string): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}/resume`,
    { method: "POST" },
  );
}

export function resolveWorkflowAttention(
  runId: string,
  payload: { decision: "adopt" | "fail" | "reexecute" | "interrupt" },
): Promise<WorkflowRun> {
  return request<WorkflowRun>(
    `/api/v1/workflows/runs/${encodeURIComponent(runId)}/attention`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function listWorkflowTemplates(): Promise<WorkflowTemplateListResponse> {
  return request<WorkflowTemplateListResponse>("/api/v1/workflows/templates");
}

export function createWorkflowFromTemplate(payload: {
  template_key: string;
  name?: string;
}): Promise<WorkflowDetail> {
  return request<WorkflowDetail>("/api/v1/workflows/from-template", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listWorkflowUserTemplates(): Promise<WorkflowUserTemplateListResponse> {
  return request<WorkflowUserTemplateListResponse>(
    "/api/v1/workflows/user-templates",
  );
}

export function getWorkflowUserTemplate(
  templateId: string,
): Promise<WorkflowUserTemplateDetail> {
  return request<WorkflowUserTemplateDetail>(
    `/api/v1/workflows/user-templates/${encodeURIComponent(templateId)}`,
  );
}

export function createWorkflowUserTemplate(payload: {
  source_revision_id: string;
  name?: string;
  description?: string;
}): Promise<WorkflowUserTemplateDetail> {
  return request<WorkflowUserTemplateDetail>("/api/v1/workflows/user-templates", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateWorkflowUserTemplate(
  templateId: string,
  payload: {
    source_revision_id?: string;
    name?: string;
    description?: string;
  },
): Promise<WorkflowUserTemplateDetail> {
  return request<WorkflowUserTemplateDetail>(
    `/api/v1/workflows/user-templates/${encodeURIComponent(templateId)}`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

export function deleteWorkflowUserTemplate(
  templateId: string,
): Promise<{ success: boolean; template_id: string }> {
  return request<{ success: boolean; template_id: string }>(
    `/api/v1/workflows/user-templates/${encodeURIComponent(templateId)}`,
    { method: "DELETE" },
  );
}

export function instantiateWorkflowUserTemplate(
  templateId: string,
  payload: { name?: string; description?: string } = {},
): Promise<WorkflowImportResponse> {
  return request<WorkflowImportResponse>(
    `/api/v1/workflows/user-templates/${encodeURIComponent(templateId)}/instantiate`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function exportWorkflowRevision(
  revisionId: string,
  format: WorkflowDefinitionFormat,
): Promise<string> {
  return requestText(
    `/api/v1/workflows/revisions/${encodeURIComponent(revisionId)}/export?format=${format}`,
  );
}

export function exportWorkflowUserTemplate(
  templateId: string,
  format: WorkflowDefinitionFormat,
): Promise<string> {
  return requestText(
    `/api/v1/workflows/user-templates/${encodeURIComponent(templateId)}/export?format=${format}`,
  );
}

export function getTodo(): Promise<TodoView> {
  return request<TodoView>("/api/v1/todo");
}

export function addTodoItem(payload: TodoAddPayload): Promise<TodoView> {
  return request<TodoView>("/api/v1/todo/items", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function editTodoItem(itemId: string, payload: TodoEditPayload): Promise<TodoView> {
  return request<TodoView>(`/api/v1/todo/items/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function toggleTodoItem(itemId: string, payload: TodoTogglePayload): Promise<TodoView> {
  return request<TodoView>(`/api/v1/todo/items/${encodeURIComponent(itemId)}/toggle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function moveTodoItem(itemId: string, payload: TodoMovePayload): Promise<TodoView> {
  return request<TodoView>(`/api/v1/todo/items/${encodeURIComponent(itemId)}/move`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteTodoItem(itemId: string, payload: TodoDeletePayload): Promise<TodoView> {
  // POST (not DELETE with a body) so the optimistic-concurrency guard in the
  // request body survives intermediaries that may strip DELETE bodies.
  return request<TodoView>(`/api/v1/todo/items/${encodeURIComponent(itemId)}/delete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function importWorkflowDefinition(
  body: string,
  format: WorkflowDefinitionFormat,
): Promise<WorkflowImportResponse> {
  return request<WorkflowImportResponse>(
    `/api/v1/workflows/import?format=${format}`,
    {
      method: "POST",
      headers: { "Content-Type": format === "json" ? "application/json" : "application/x-yaml" },
      body,
    },
  );
}

export interface LiveInstructionSettings {
  assistant_name: string;
  user_name: string;
  tone: string;
  speech_pace: string;
  backchannel_policy: string;
  interruption_policy: string;
  patience: string;
  in_progress_speech: string;
  extra: string;
}

export interface LiveStatus {
  enabled: boolean;
  model: string;
  voice: string;
  speech_eagerness: string;
  idle_timeout_s: number;
  max_session_minutes: number;
  max_queued_delegations: number;
  typed_input_max_chars: number;
  video_enabled?: boolean;
  ask_user_enabled?: boolean;
  api_key_configured: boolean;
  voices: string[];
  instructions: LiveInstructionSettings;
}

export interface LiveVideoEvent {
  id: number;
  state: string;
  start_ms: number;
  append_state?: string | null;
  created_at: string | null;
}

export interface LiveVideoStateResponse {
  video_event: LiveVideoEvent | null;
  append_status: "sent" | "failed" | "deferred" | "unchanged";
}

export interface LiveVoiceAnswer {
  live_session_id: string | null;
  hitl_run_id: string;
  delegation_id: string | null;
  question_key: string;
  answered_via: "voice";
  fragment_ids: number[];
  created_at: string | null;
}

export interface LiveDelegation {
  delegation_id: string;
  status: string;
  task_text: string | null;
  run_id: string | null;
  agent_session_id: string | null;
  hitl_run_id: string | null;
  hitl_run_ids?: string[];
  seed_snapshot_id?: string | null;
  cancel_reason: string | null;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface LiveSessionSnapshot {
  live_session_id: string;
  agent_id: string;
  agent_session_id: string;
  status: string;
  inference_state: string | null;
  video_enabled?: boolean;
  finalization_state: string | null;
  usage_seconds: number | null;
  close_reason: string | null;
  error: string | null;
  resumed_from_live_session_id?: string | null;
  resume_eligible?: boolean;
  resume_unavailable_reason?: string | null;
  conversation_revision: number | null;
  created_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  delegations: LiveDelegation[];
  voice_answers?: LiveVoiceAnswer[];
}

export interface LiveHistorySession {
  live_session_id: string;
  agent_id: string;
  agent_name: string | null;
  status: string;
  inference_state: string | null;
  video_enabled?: boolean;
  finalization_state: string | null;
  usage_seconds: number | null;
  close_reason: string | null;
  error: string | null;
  resumed_from_live_session_id?: string | null;
  resume_eligible?: boolean;
  resume_unavailable_reason?: string | null;
  created_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  delegation_count: number;
}

export interface LiveHistoryListResponse {
  sessions: LiveHistorySession[];
  total: number;
  limit: number;
  offset: number;
}

export interface LiveHistoryFragment {
  id: number;
  speaker: string;
  source?: string;
  delta: string;
  start_ms: number;
  end_ms: number;
  created_at: string | null;
}

export interface LiveTypedFragment {
  id: number;
  speaker: string;
  source: string;
  delta: string;
  start_ms: number;
  end_ms: number;
  created_at: string | null;
}

export interface LiveTypedInputResponse {
  fragment: LiveTypedFragment;
  append_status: "sent" | "failed";
}

export interface LiveHistoryDelegation extends LiveDelegation {
  offset_ms: number | null;
}

export interface LiveHistorySettings {
  model: string | null;
  voice: string | null;
  speech_eagerness: string | null;
  idle_timeout_s: number | null;
  instructions: string | null;
  instructions_overrides: Partial<LiveInstructionSettings> | null;
}

export interface LiveSeedMessage {
  role: "developer" | "user" | "assistant";
  kind: string;
  text: string;
  item_id?: string | null;
  timestamp?: string | null;
}

export interface LiveUnfinishedItem {
  kind: "delegation" | "hitl";
  delegation_id: string | null;
  status: string;
  hitl_run_id: string | null;
  agent_session_id?: string | null;
  label: string;
  created_at: string | null;
}

export interface LiveSeedSnapshot {
  seed_id: string;
  source_live_session_id: string;
  messages: LiveSeedMessage[];
  message_count: number;
  estimated_tokens: number;
  truncated: boolean;
  content_hash: string;
  unfinished: LiveUnfinishedItem[];
  created_at: string | null;
}

export interface LiveHistoryVideoEvent {
  id: number;
  state: string;
  start_ms: number;
  created_at: string | null;
}

export interface LiveHistoryRecord extends LiveHistorySession {
  conversation_revision: number | null;
  fragments: LiveHistoryFragment[];
  video_events?: LiveHistoryVideoEvent[];
  delegations: LiveHistoryDelegation[];
  settings: LiveHistorySettings;
  seed: LiveSeedSnapshot | null;
  voice_answers?: LiveVoiceAnswer[];
}

export interface LiveResumeSettings {
  voice: string | null;
  speech_eagerness: string | null;
  idle_timeout_s: number | null;
  instructions_overrides: Partial<LiveInstructionSettings> | null;
}

export interface LiveResumePreview {
  source_live_session_id: string;
  source_created_at: string | null;
  source_started_at: string | null;
  source_ended_at: string | null;
  agent_id: string;
  agent_name: string | null;
  settings: LiveResumeSettings;
  eligible: boolean;
  reason: string | null;
  messages: LiveSeedMessage[];
  message_count: number;
  estimated_tokens: number;
  truncated: boolean;
  content_hash: string;
  unfinished: LiveUnfinishedItem[];
}

export function getLiveStatus(): Promise<LiveStatus> {
  return request<LiveStatus>("/api/v1/live/status");
}

export function listLiveHistory(params?: {
  limit?: number;
  offset?: number;
}): Promise<LiveHistoryListResponse> {
  return request<LiveHistoryListResponse>(
    withQuery("/api/v1/live/sessions", {
      limit: params?.limit,
      offset: params?.offset,
    }),
  );
}

export function getLiveHistoryRecord(
  liveSessionId: string,
): Promise<LiveHistoryRecord> {
  return request<LiveHistoryRecord>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/record`,
  );
}

export function getLiveResumePreview(
  liveSessionId: string,
): Promise<LiveResumePreview> {
  return request<LiveResumePreview>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/resume-preview`,
  );
}

export function createLiveSession(payload: {
  agent_id: string;
  sdp_offer: string;
  idempotency_key: string;
  voice?: string;
  speech_eagerness?: string;
  idle_timeout_s?: number;
  instructions?: LiveInstructionSettings;
  resume_from_live_session_id?: string;
}): Promise<{
  live_session_id: string;
  agent_id: string;
  agent_session_id: string;
  openai_session_id: string | null;
  sdp_answer: string | null;
  status: string;
  video_enabled?: boolean;
  resumed_from_live_session_id?: string | null;
}> {
  return request("/api/v1/live/sessions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getLiveSession(liveSessionId: string): Promise<LiveSessionSnapshot> {
  return request<LiveSessionSnapshot>(`/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}`);
}

export function submitLiveTypedInput(
  liveSessionId: string,
  text: string,
  clientEventId: string,
): Promise<LiveTypedInputResponse> {
  return request<LiveTypedInputResponse>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/typed-input`,
    {
      method: "POST",
      body: JSON.stringify({ text, client_event_id: clientEventId }),
    },
  );
}

export function retryLiveTypedInputAppend(
  liveSessionId: string,
  fragmentId: number,
): Promise<LiveTypedInputResponse> {
  return request<LiveTypedInputResponse>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/typed-input/${encodeURIComponent(String(fragmentId))}/append`,
    { method: "POST" },
  );
}

export function reportLiveVideoState(
  liveSessionId: string,
  state: "off" | "camera" | "screen",
  clientEventId: string,
): Promise<LiveVideoStateResponse> {
  return request<LiveVideoStateResponse>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/video-state`,
    {
      method: "POST",
      body: JSON.stringify({ state, client_event_id: clientEventId }),
    },
  );
}

export function cancelLiveDelegation(
  liveSessionId: string,
  delegationId: string,
): Promise<LiveSessionSnapshot> {
  return request<LiveSessionSnapshot>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/delegations/${encodeURIComponent(delegationId)}/cancel`,
    { method: "POST" },
  );
}

export function closeLiveSession(liveSessionId: string): Promise<LiveSessionSnapshot> {
  return request<LiveSessionSnapshot>(
    `/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/close`,
    { method: "POST" },
  );
}

export function closeLiveSessionKeepalive(liveSessionId: string): void {
  const token = getToken();
  fetch(`/api/v1/live/sessions/${encodeURIComponent(liveSessionId)}/close`, {
    method: "POST",
    keepalive: true,
    headers: {
      Accept: "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  }).catch(() => undefined);
}
