import type { AgentSession } from "../../api/types";

export type NotebookStatus = "active" | "archive";

/** Context policies for Notebook sources; ``pinned`` needs a brief or a pin. */
export type NotebookSourceContextPolicy = "manual" | "retrievable" | "pinned";

/** 資料を追加するときの既定の文脈ポリシー（API側の既定値と揃える）。 */
export const DEFAULT_SOURCE_CONTEXT_POLICY: NotebookSourceContextPolicy =
  "retrievable";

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
  /** 毎ターン注入するbrief。空文字は無効。 */
  brief?: string;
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

export interface NotebookSourceCapabilities {
  search: boolean;
  fetch: boolean;
  ingest: boolean;
}

export interface NotebookSourceItem {
  notebook_source_id: string;
  source: NotebookSourceRecord;
  representation: NotebookRepresentation | null;
  /** Backend capability flags; older fixtures may omit this. */
  capabilities?: NotebookSourceCapabilities;
  context_policy: string;
  added_at: string;
}

export interface AddNotebookPastedTextPayload {
  title?: string;
  text: string;
  context_policy?: NotebookSourceContextPolicy;
}

export interface AddNotebookWebExtractSourcePayload {
  url: string;
  title?: string;
  context_policy?: NotebookSourceContextPolicy;
}

export interface NotebookSourceMembership {
  notebook_source_id: string;
  notebook_id: string;
  source_id: string;
  display_order: number;
  context_policy: string;
  added_at: string;
  removed_at: string | null;
}

export interface NotebookWebExtractSourceResponse {
  source: NotebookSourceRecord;
  representation?: NotebookRepresentation | null;
  notebook_source: NotebookSourceMembership;
  fetch_job?: NotebookFetchEnqueueResponse | null;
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

export interface NotebookSourcePassage {
  passage_id: string;
  ordinal: number;
  position_label: string | null;
  text: string;
}

export interface NotebookSourceContentResponse {
  notebook_source_id: string;
  representation: NotebookRepresentation | null;
  body: string | null;
  passages: NotebookSourcePassage[];
}

export interface NotebookDetailResponse {
  notebook: Notebook;
  sources: NotebookSourceItem[];
  notes: NotebookNoteItem[];
  chats: NotebookChatItem[];
  /** 固定した段落。本文はプレビュー。 */
  pinned_passages?: NotebookPinnedPassage[];
}

/** 固定した段落（詳細 API / pin API の表示形）。 */
export interface NotebookPinnedPassage {
  passage_id: string;
  source_id: string | null;
  source_title: string | null;
  position_label: string | null;
  text: string;
  added_at: string | null;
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
  /** 索引済みなら段落を直接固定できる（未索引は null）。 */
  passage_id?: string | null;
}

/** 全文取得 job の受付結果。 */
export interface NotebookFetchEnqueueResponse {
  job_id: string;
  source_id: string;
  state: SourceRepresentationStatus | "none";
}

export interface NotebookFetchRepresentation {
  representation_id: string;
  representation_kind: SourceRepresentationKind;
  fetch_status: SourceRepresentationStatus;
  content_hash?: string | null;
  content_rel_path?: string | null;
  fetched_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  error?: { code?: string | null; message?: string | null } | null;
}

/** 全文取得 job の進捗（API は build_progress の形を返す）。 */
export interface NotebookFetchJobResponse {
  job_id: string;
  source_id: string;
  state: SourceRepresentationStatus | "none";
  in_progress: boolean;
  ready_representation_id?: string | null;
  latest_representation?: NotebookFetchRepresentation | null;
  representations: NotebookFetchRepresentation[];
}

/**
 * 検索ツールが回答に付ける出典（`sources[]`）。
 * サーバーが構造化して返した値をそのまま描画する。
 */
export interface NotebookAnswerSource {
  /** 索引済みなら段落 ID（固定操作や照合に使う）。 */
  passage_id?: string | null;
  notebook_source_id?: string;
  source_id?: string;
  title?: string;
  position_label?: string;
  excerpt?: string;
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
export const VECTORSEARCH_SOURCE_PROVIDER_KIND = "vectorsearch";
export const PASTED_TEXT_SOURCE_PROVIDER_KIND = "pasted_text";
export const UPLOADED_FILE_SOURCE_PROVIDER_KIND = "uploaded_file";
export const WEB_EXTRACT_SOURCE_PROVIDER_KIND = "web_extract";
