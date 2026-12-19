import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPostForm,
  apiPut,
  withQuery,
} from "../../api/client";
import { DEFAULT_SOURCE_CONTEXT_POLICY } from "./types";
import type {
  AddNotebookNotePayload,
  AddNotebookPastedTextPayload,
  AddNotebookWebExtractSourcePayload,
  CreateNotebookChatPayload,
  CreateNotebookPayload,
  Notebook,
  NotebookChatCreateResponse,
  NotebookChatItem,
  NotebookDetailResponse,
  NotebookFetchEnqueueResponse,
  NotebookFetchJobResponse,
  NotebookListResponse,
  NotebookNoteItem,
  NotebookPinnedPassage,
  NotebookProviderSearchResponse,
  NotebookSourceContentResponse,
  NotebookSourceContextPolicy,
  NotebookSourceItem,
  NotebookStatus,
  NotebookWebExtractSourceResponse,
  SourceCandidate,
  UpdateNotebookPayload,
} from "./types";

const NOTEBOOKS_API = "/api/v1/notebooks";

function notebookPath(notebookId: string): string {
  return `${NOTEBOOKS_API}/${encodeURIComponent(notebookId)}`;
}

export function listNotebooks(
  params: { status?: NotebookStatus } = {},
): Promise<NotebookListResponse> {
  return apiGet<NotebookListResponse>(
    withQuery(NOTEBOOKS_API, { status: params.status }),
  );
}

export function createNotebook(
  payload: CreateNotebookPayload,
): Promise<{ notebook: Notebook }> {
  return apiPost<{ notebook: Notebook }>(NOTEBOOKS_API, payload);
}

export function getNotebook(
  notebookId: string,
): Promise<NotebookDetailResponse> {
  return apiGet<NotebookDetailResponse>(notebookPath(notebookId));
}

export function updateNotebook(
  notebookId: string,
  payload: UpdateNotebookPayload,
): Promise<{ notebook: Notebook }> {
  return apiPatch<{ notebook: Notebook }>(notebookPath(notebookId), payload);
}

export function archiveNotebook(
  notebookId: string,
): Promise<{ notebook: Notebook }> {
  return apiPost<{ notebook: Notebook }>(
    `${notebookPath(notebookId)}/archive`,
    {},
  );
}

export function unarchiveNotebook(
  notebookId: string,
): Promise<{ notebook: Notebook }> {
  return apiPost<{ notebook: Notebook }>(
    `${notebookPath(notebookId)}/unarchive`,
    {},
  );
}

export function listNotebookSources(
  notebookId: string,
): Promise<{ items: NotebookSourceItem[]; total?: number }> {
  return apiGet<{ items: NotebookSourceItem[]; total?: number }>(
    `${notebookPath(notebookId)}/sources`,
  );
}

/** Read one active Notebook Source's ready representation for the viewer. */
export function getNotebookSourceContent(
  notebookId: string,
  notebookSourceId: string,
): Promise<NotebookSourceContentResponse> {
  return apiGet<NotebookSourceContentResponse>(
    `${notebookPath(notebookId)}/sources/${encodeURIComponent(notebookSourceId)}/content`,
  );
}

export interface RegisterNotebookSourcePayload {
  candidate: SourceCandidate;
  context_policy?: NotebookSourceContextPolicy;
}

/** Register one provider candidate as a Notebook source. */
export function registerNotebookSource(
  notebookId: string,
  payload: RegisterNotebookSourcePayload,
): Promise<unknown> {
  return apiPost<unknown>(
    `${notebookPath(notebookId)}/sources/register`,
    payload,
  );
}

/** Ingest user-pasted text as a ready full-text Notebook source. */
export function addNotebookPastedText(
  notebookId: string,
  payload: AddNotebookPastedTextPayload,
): Promise<unknown> {
  return apiPost<unknown>(
    `${notebookPath(notebookId)}/sources/pasted-text`,
    payload,
  );
}

export interface UploadNotebookFilePayload {
  file: File;
  title?: string;
  context_policy?: NotebookSourceContextPolicy;
}

/** Upload a TXT/MD/PDF/DOCX file as a ready full-text Notebook source. */
export function uploadNotebookFile(
  notebookId: string,
  payload: UploadNotebookFilePayload,
): Promise<unknown> {
  const form = new FormData();
  form.append("file", payload.file);
  if (payload.title?.trim()) form.append("title", payload.title.trim());
  form.append(
    "context_policy",
    payload.context_policy ?? DEFAULT_SOURCE_CONTEXT_POLICY,
  );
  return apiPostForm<unknown>(
    `${notebookPath(notebookId)}/sources/upload`,
    form,
  );
}

/** Register a Web URL and enqueue its automatic Tavily full-text fetch. */
export function addNotebookWebExtractSource(
  notebookId: string,
  payload: AddNotebookWebExtractSourcePayload,
): Promise<NotebookWebExtractSourceResponse> {
  return apiPost<NotebookWebExtractSourceResponse>(
    `${notebookPath(notebookId)}/sources/web-extract`,
    {
      url: payload.url,
      title: payload.title?.trim() || undefined,
      context_policy: payload.context_policy ?? DEFAULT_SOURCE_CONTEXT_POLICY,
    },
  );
}

export function updateNotebookSourcePolicy(
  notebookId: string,
  notebookSourceId: string,
  contextPolicy: NotebookSourceContextPolicy,
): Promise<unknown> {
  return apiPatch<unknown>(
    `${notebookPath(notebookId)}/sources/${encodeURIComponent(notebookSourceId)}`,
    { context_policy: contextPolicy },
  );
}

export function removeNotebookSource(
  notebookId: string,
  notebookSourceId: string,
): Promise<void> {
  return apiDelete<void>(
    `${notebookPath(notebookId)}/sources/${encodeURIComponent(notebookSourceId)}`,
  );
}

export function searchNotebookProvider(
  notebookId: string,
  query: string,
  k = 10,
): Promise<NotebookProviderSearchResponse> {
  return apiGet<NotebookProviderSearchResponse>(
    withQuery(`${notebookPath(notebookId)}/provider-search`, { q: query, k }),
  );
}

export function listNotebookNotes(
  notebookId: string,
): Promise<{ items: NotebookNoteItem[]; total?: number }> {
  return apiGet<{ items: NotebookNoteItem[]; total?: number }>(
    `${notebookPath(notebookId)}/notes`,
  );
}

export function addNotebookNote(
  notebookId: string,
  payload: AddNotebookNotePayload,
): Promise<unknown> {
  return apiPost<unknown>(`${notebookPath(notebookId)}/notes`, payload);
}

export function removeNotebookNote(
  notebookId: string,
  notebookNoteId: string,
): Promise<void> {
  return apiDelete<void>(
    `${notebookPath(notebookId)}/notes/${encodeURIComponent(notebookNoteId)}`,
  );
}

export function listNotebookChats(
  notebookId: string,
): Promise<{ items: NotebookChatItem[]; total?: number }> {
  return apiGet<{ items: NotebookChatItem[]; total?: number }>(
    `${notebookPath(notebookId)}/chats`,
  );
}

export function createNotebookChat(
  notebookId: string,
  payload: CreateNotebookChatPayload,
): Promise<NotebookChatCreateResponse> {
  return apiPost<NotebookChatCreateResponse>(
    `${notebookPath(notebookId)}/chats`,
    payload,
  );
}

/** 毎ターン注入するbriefを保存する。空文字で解除。 */
export function setNotebookBrief(
  notebookId: string,
  brief: string,
): Promise<{ notebook: Notebook }> {
  return apiPut<{ notebook: Notebook }>(`${notebookPath(notebookId)}/brief`, {
    brief,
  });
}

/** 段落を固定する（source の有効な membership が必要）。 */
export function pinNotebookPassage(
  notebookId: string,
  passageId: string,
): Promise<{ pin: NotebookPinnedPassage }> {
  return apiPost<{ pin: NotebookPinnedPassage }>(
    `${notebookPath(notebookId)}/pins`,
    { passage_id: passageId },
  );
}

export function unpinNotebookPassage(
  notebookId: string,
  passageId: string,
): Promise<{ notebook_id: string; passage_id: string; removed: boolean }> {
  return apiDelete<{ notebook_id: string; passage_id: string; removed: boolean }>(
    `${notebookPath(notebookId)}/pins/${encodeURIComponent(passageId)}`,
  );
}

/** 全文取得をキューへ入れる（未設定の環境では 503）。 */
export function enqueueNotebookFetch(
  notebookId: string,
  sourceId: string,
): Promise<NotebookFetchEnqueueResponse> {
  return apiPost<NotebookFetchEnqueueResponse>(
    `${notebookPath(notebookId)}/fetch`,
    { source_id: sourceId },
  );
}

/** 全文取得 job の進捗を読む。 */
export function getNotebookFetchJob(
  notebookId: string,
  jobId: string,
): Promise<NotebookFetchJobResponse> {
  return apiGet<NotebookFetchJobResponse>(
    `${notebookPath(notebookId)}/fetch/${encodeURIComponent(jobId)}`,
  );
}
