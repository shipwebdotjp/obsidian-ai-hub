import type {
  AgentContextRef,
  AgentLiveToolCall,
  AgentMessageAttachment,
  AgentRun,
  AgentPromptTemplate,
  SlashCandidate,
} from "../../api/types";
import {
  DOCUMENT_UPLOAD_ACCEPT,
  isSupportedDocumentFileName,
  resolveDocumentMimeType,
} from "../../utils/documentFiles";

// keep in sync with backend agents/vault_context.py MAX_AGENT_CONTEXT_REFS
export const MAX_AGENT_CONTEXT_REFS = 5;

// keep in sync with backend agents/attachments.py attachment limits
export const MAX_AGENT_ATTACHMENTS = 5;
export const MAX_AGENT_IMAGE_BYTES = 8 * 1024 * 1024;
export const MAX_AGENT_ATTACHMENT_TOTAL_BYTES = 40 * 1024 * 1024;
export const AGENT_ATTACHMENT_ACCEPT = `image/*,${DOCUMENT_UPLOAD_ACCEPT}`;

const IMAGE_MIME_BY_EXTENSION: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".bmp": "image/bmp",
  ".svg": "image/svg+xml",
  ".avif": "image/avif",
  ".heic": "image/heic",
  ".heif": "image/heif",
};

export type AgentAttachmentFileKind = "image" | "document";

function imageMimeFromFileName(name: string): string | null {
  const lowerName = name.toLowerCase();
  const extension = Object.keys(IMAGE_MIME_BY_EXTENSION).find((ext) =>
    lowerName.endsWith(ext),
  );
  return extension ? IMAGE_MIME_BY_EXTENSION[extension] : null;
}

/** Classify selected/dropped files with MIME first and extension fallback. */
export function classifyAgentAttachmentFile(file: {
  name: string;
  type: string;
}): AgentAttachmentFileKind | null {
  const declared = (file.type || "").trim().toLowerCase();
  if (declared.startsWith("image/")) return "image";
  if (isSupportedDocumentFileName(file.name || "")) return "document";
  if (imageMimeFromFileName(file.name || "")) return "image";
  return null;
}

/** Canonical MIME for an outgoing attachment (handles empty/uppercase File.type). */
export function resolveAgentAttachmentMimeType(file: {
  name: string;
  type: string;
}): string {
  const kind = classifyAgentAttachmentFile(file);
  const declared = (file.type || "").trim().toLowerCase();
  if (kind === "image") {
    if (declared.startsWith("image/")) return declared;
    return imageMimeFromFileName(file.name || "") ?? "application/octet-stream";
  }
  if (kind === "document") {
    return resolveDocumentMimeType(file.name || "", declared);
  }
  return declared;
}

export type AttachmentLike = Pick<
  AgentMessageAttachment,
  "mime_type" | "data"
>;

/** Images are sent to multimodal LLMs; documents only need their extracted text. */
export function isImageAttachment(attachment: AttachmentLike): boolean {
  return (
    attachment.mime_type.toLowerCase().startsWith("image/") &&
    typeof attachment.data === "string" &&
    attachment.data.length > 0
  );
}

export const AGENT_DELEGATE_TOOL_ID = "agent_delegate";

// Tailwind v4 default `lg` breakpoint is 1024px. Used to keep JS behavior
// (e.g. body scroll lock) in sync with the responsive drawer visibility.
export const LG_BREAKPOINT = 1024;

export interface PendingAttachment {
  previewUrl: string;
  name: string;
  mime_type: string;
  data: string;
  size: number;
}

export interface PendingVaultFileContextRef {
  kind: "vault_file";
  vault_id?: string;
  path: string;
}

export interface PendingNotebookSourceContextRef {
  kind: "notebook_source";
  notebook_source_id: string;
  representation_id?: string;
  passage_id?: string;
}

export type PendingContextRef =
  | PendingVaultFileContextRef
  | PendingNotebookSourceContextRef;

/** 参照チップの形状検証（下書き・キューの正規化で共用）。 */
export function isValidContextRef(value: unknown): value is PendingContextRef {
  if (!value || typeof value !== "object") return false;
  const ref = value as Record<string, unknown>;
  if (ref.kind === "notebook_source") {
    return (
      typeof ref.notebook_source_id === "string" &&
      ref.notebook_source_id.length > 0 &&
      (ref.representation_id === undefined ||
        typeof ref.representation_id === "string") &&
      (ref.passage_id === undefined || typeof ref.passage_id === "string")
    );
  }
  return (
    ref.kind === "vault_file" &&
    typeof ref.path === "string" &&
    ref.path.length > 0 &&
    (ref.vault_id === undefined || typeof ref.vault_id === "string")
  );
}

function toNotebookSourceContextRef(
  ref: PendingNotebookSourceContextRef,
): AgentContextRef {
  const out: AgentContextRef = {
    kind: "notebook_source",
    notebook_source_id: ref.notebook_source_id,
  };
  if (ref.representation_id) out.representation_id = ref.representation_id;
  if (ref.passage_id) out.passage_id = ref.passage_id;
  return out;
}

export function toAgentContextRef(ref: PendingContextRef): AgentContextRef {
  if (ref.kind === "notebook_source") return toNotebookSourceContextRef(ref);
  return { kind: "vault_file", vault_id: ref.vault_id ?? "main", path: ref.path };
}

/**
 * 保存済み/送信済み ref を下書き・キューの形へ正規化する。
 * `toAgentContextRef` と同じ項目を保ち、経路ごとの欠落を防ぐ。
 */
export function toPendingContextRef(ref: AgentContextRef): PendingContextRef {
  return toAgentContextRef(ref);
}

/** 参照チップの表示キー（Vault をまたぐ同名ファイル・同資料の別版を区別する）。 */
export function contextRefKey(
  ref: AgentContextRef | PendingContextRef,
): string {
  if (ref.kind === "notebook_source") {
    return `notebook_source:${ref.notebook_source_id}:${
      ref.representation_id ?? ""
    }:${ref.passage_id ?? ""}`;
  }
  return `${ref.vault_id ?? "main"}:${ref.path}`;
}

/** Notebook 資料参照を正規化する。空の ID は null。 */
export function normalizeNotebookSourceContextRef(
  raw: unknown,
): PendingNotebookSourceContextRef | null {
  if (!isValidContextRef(raw)) return null;
  if (raw.kind !== "notebook_source") return null;
  const out: PendingNotebookSourceContextRef = {
    kind: "notebook_source",
    notebook_source_id: raw.notebook_source_id,
  };
  if (raw.representation_id) out.representation_id = raw.representation_id;
  if (raw.passage_id) out.passage_id = raw.passage_id;
  return out;
}

function normalizeHandoffPath(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleanPath = raw.trim();
  if (cleanPath.length === 0) return null;
  if (cleanPath.length > 1024) return null;
  if (cleanPath.includes("\u0000")) return null;
  if (cleanPath.includes("\\") || cleanPath.includes(":")) return null;
  // eslint-disable-next-line no-control-regex
  if (/[\x00-\x1f\x7f]/.test(cleanPath)) return null;
  if (cleanPath.startsWith("/")) return null;
  if (!cleanPath.toLowerCase().endsWith(".md")) return null;
  if (cleanPath.split("/").includes("..")) return null;
  return cleanPath;
}

function normalizeHandoffVaultId(raw: unknown): string | null {
  if (raw === undefined || raw === null) return "main";
  if (typeof raw !== "string") return null;
  const vaultId = raw.trim();
  if (vaultId === "") return "main";
  if (
    vaultId.includes("\u0000") ||
    vaultId.includes("/") ||
    vaultId.includes("\\") ||
    vaultId.includes("..")
  ) {
    return null;
  }
  return vaultId;
}

/**
 * Vault ファイル参照を正規化する。不正な path / vault_id は null。
 * チップ追加の呼び出し側でも共用し、画面間引き継ぎ以外の入口から
 * 不正な参照が混入しないようにする。
 */
export function normalizeContextRef(
  raw: unknown,
): PendingVaultFileContextRef | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const path = normalizeHandoffPath(record.path);
  const vaultId = normalizeHandoffVaultId(record.vault_id);
  if (!path || !vaultId) return null;
  return { kind: "vault_file", vault_id: vaultId, path };
}

/**
 * 引き継ぎ URL の `refs`（JSON 配列）を参照チップへ変換する。
 * 1〜MAX_AGENT_CONTEXT_REFS 件の配列だけを受け付け、1件でも不正なら null。
 * 存在確認は送信時のサーバー検証と実行時の再読込に委ね、ここでは行わない。
 */
export function parseAgentHandoffRefsParam(
  raw: string | null,
): PendingVaultFileContextRef[] | null {
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!Array.isArray(parsed) || parsed.length === 0) return null;
  if (parsed.length > MAX_AGENT_CONTEXT_REFS) return null;

  const refs: PendingVaultFileContextRef[] = [];
  const seen = new Set<string>();
  for (const item of parsed) {
    const ref = normalizeContextRef(item);
    if (!ref) return null;
    const key = contextRefKey(ref);
    if (seen.has(key)) return null;
    seen.add(key);
    refs.push(ref);
  }
  return refs;
}

/**
 * 音声文字起こしを composer の下書きへ結合する。
 * 下書きが空なら文字起こしだけ、どちらかが空なら他方をそのまま返す。
 * 前後の空白は1メッセージとして整えるため落とす（内部の改行・字下げは保つ）。
 */
export function combineTranscriptWithDraft(
  draft: string,
  transcript: string,
): string {
  const existing = draft.trim();
  const spoken = transcript.trim();
  if (!existing) return spoken;
  if (!spoken) return existing;
  return `${existing}\n${spoken}`;
}

// keep in sync with runtime.py _LIVE_RESULT_MAX_CHARS (DB is 20000)
export const LIVE_RESULT_MAX_CHARS = 2000;

export function filterSlashCandidates(
  candidates: SlashCandidate[],
  inputText: string,
): SlashCandidate[] {
  if (!inputText.startsWith("/")) return [];
  const rawQuery = inputText.slice(1);
  const explicitTemplateMatch = rawQuery.match(/^template\s+(.*)/i);

  if (explicitTemplateMatch) {
    const query = (explicitTemplateMatch[1] || "").trim().toLowerCase();
    const templatesOnly = candidates.filter((c) => c.kind === "template");
    if (!query) return templatesOnly.slice(0, 8);

    const startsWith: SlashCandidate[] = [];
    const includes: SlashCandidate[] = [];
    for (const c of templatesOnly) {
      const lower = c.name.toLowerCase();
      if (lower.startsWith(query)) startsWith.push(c);
      else if (lower.includes(query)) includes.push(c);
    }
    return [...startsWith, ...includes].slice(0, 8);
  }

  const query = rawQuery.trim().toLowerCase();
  if (!query) return candidates.slice(0, 16);

  const startsWith: SlashCandidate[] = [];
  const includes: SlashCandidate[] = [];
  for (const c of candidates) {
    const lower = c.name.toLowerCase();
    if (lower.startsWith(query)) startsWith.push(c);
    else if (lower.includes(query)) includes.push(c);
  }
  return [...startsWith, ...includes].slice(0, 16);
}

export const LIVE_STATUS_CONFIG: Record<AgentLiveToolCall["status"], { label: string; cls: string }> = {
  succeeded: { label: "成功", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  failed: { label: "失敗", cls: "bg-rose-50 text-rose-700 border-rose-200" },
  running: { label: "実行中…", cls: "bg-amber-50 text-amber-700 border-amber-200" },
  preparing: { label: "準備中…", cls: "bg-blue-50 text-blue-700 border-blue-200" },
};

export function getLiveStatusLabel(s: AgentLiveToolCall["status"]): string {
  return LIVE_STATUS_CONFIG[s].label;
}

export function getLiveStatusClass(s: AgentLiveToolCall["status"]): string {
  return LIVE_STATUS_CONFIG[s].cls;
}

export function matchesLiveToolCall(
  toolCall: AgentLiveToolCall,
  callKey?: string,
  callId?: string,
): boolean {
  return (
    (Boolean(callKey) && (toolCall.call_key === callKey || toolCall.id === callKey)) ||
    (Boolean(callId) && (toolCall.call_id === callId || toolCall.id === callId))
  );
}

/** assistant_message_id -> run の対応表を作る。 */
export function buildRunsByMessageId(runs: AgentRun[]): Map<string, AgentRun> {
  const map = new Map<string, AgentRun>();
  for (const r of runs) {
    if (r.assistant_message_id) map.set(r.assistant_message_id, r);
  }
  return map;
}

/** user_message_id -> run の対応表を作る。 */
export function buildRunsByUserMessageId(runs: AgentRun[]): Map<string, AgentRun> {
  const map = new Map<string, AgentRun>();
  for (const r of runs) {
    if (r.user_message_id) map.set(r.user_message_id, r);
  }
  return map;
}

/** ライブ表示用に長いツール結果を切り詰める。 */
export function truncateLiveResult(result: string): string {
  if (result && result.length > LIVE_RESULT_MAX_CHARS) {
    return result.slice(0, LIVE_RESULT_MAX_CHARS) + "\n…(truncated for live view)";
  }
  return result;
}

/** プロンプトテンプレートをスラッシュ候補形式へ変換する。 */
export function toClientTemplateCandidates(
  promptTemplates: AgentPromptTemplate[],
): SlashCandidate[] {
  return promptTemplates.map((t) => ({
    kind: "template",
    name: t.name,
    description: t.content,
    template_id: t.template_id,
    content: t.content,
  }));
}
