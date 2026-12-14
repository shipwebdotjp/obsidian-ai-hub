import {
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  withQuery,
} from "../../api/client";
import type {
  AddNotebookNotePayload,
  CreateNotebookChatPayload,
  CreateNotebookPayload,
  Notebook,
  NotebookChatCreateResponse,
  NotebookChatItem,
  NotebookDetailResponse,
  NotebookListResponse,
  NotebookNoteItem,
  NotebookProviderSearchResponse,
  NotebookSourceContextPolicy,
  NotebookSourceItem,
  NotebookStatus,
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
