import type { AgentSession } from "../../api/types";

export type NotebookStatus = "active" | "archive";

/** Phase 2 exposes manual / retrievable for Notebook sources. */
export type NotebookSourceContextPolicy = "manual" | "retrievable";

export type SourceRepresentationKind = "reference" | "excerpt" | "full_text";

export type SourceRepresentationStatus =
  | "pending"
  | "fetching"
  | "ready"
  | "failed"
  | "superseded";

export interface Notebook {
  notebook_id: string;
  name: string;
  description: string | null;
  status: NotebookStatus;
  default_vault_id: string | null;
  default_note_dir: string | null;
  created_at: string;
  updated_at: string;
  /** 一覧 API が返す場合だけ表示する。契約上は任意。 */
  source_count?: number;
  note_count?: number;
  chat_count?: number;
}

export interface NotebookListResponse {
  items: Notebook[];
  total: number;
}

export interface NotebookSourceRecord {
  source_id: string;
  provider_kind: string;
  canonical_key: string;
  normalized_url: string | null;
  title: string | null;
  language: string | null;
}

export interface NotebookRepresentation {
  /** Detail API が返せば送信時の notebook_source ref に含める。 */
  representation_id?: string;
  kind: SourceRepresentationKind;
  status: SourceRepresentationStatus;
}

export interface NotebookSourceItem {
  notebook_source_id: string;
  source: NotebookSourceRecord;
  representation: NotebookRepresentation | null;
  context_policy: string;
  added_at: string;
}

export interface NotebookNoteItem {
  notebook_note_id: string;
  vault_id: string;
  relative_path: string;
  display_name: string;
  context_policy: string;
  added_at: string;
}

export interface NotebookChatItem {
  session_id: string;
  agent_id: string;
  title: string;
  updated_at: string;
}

export interface NotebookDetailResponse {
  notebook: Notebook;
  sources: NotebookSourceItem[];
  notes: NotebookNoteItem[];
  chats: NotebookChatItem[];
}

/** Provider search result; canonical_key / normalized_url are optional here. */
export interface SourceCandidate {
  provider_kind: string;
  canonical_key: string;
  normalized_url?: string;
  title?: string;
  language?: string;
  excerpt?: string;
  position_label?: string;
}

export interface NotebookProviderSearchResponse {
  items: SourceCandidate[];
  provider: string;
}

export interface CreateNotebookPayload {
  name: string;
  description?: string;
  default_vault_id?: string | null;
  default_note_dir?: string | null;
}

export interface UpdateNotebookPayload {
  name?: string;
  description?: string | null;
  default_vault_id?: string | null;
  default_note_dir?: string | null;
}

export interface AddNotebookNotePayload {
  vault_id: string;
  relative_path: string;
  display_name?: string;
  context_policy?: NotebookSourceContextPolicy;
}

export interface CreateNotebookChatPayload {
  agent_id: string;
  title?: string;
}

export interface NotebookChatCreateResponse {
  session: AgentSession;
}

/**
 * Where a manually entered reference is stored. The API receives a candidate
 * like provider search results do; the Notebook service decides whether this
 * provider kind is registrable.
 */
export const MANUAL_SOURCE_PROVIDER_KIND = "manual";
