import type {
  AgentContextRef,
  NotebookSourceContextRef,
} from "../../api/types";
import { contextRefKey } from "../agents/agentViewUtils";
import { sourceStatusBadge } from "./notebookStatus";
import type { NotebookRepresentation, NotebookSourceItem } from "./types";

/** 参照カードに表示するための、Notebook 資料か Vault ファイルかの正規化。 */
export interface ContextRefSourceCard {
  /** チップ・カードの安定キー。 */
  key: string;
  kind: "vault_file" | "notebook_source";
  /** 資料タイトル（Notebook）またはパス（Vault）。 */
  label: string;
  /** 補助表示。Notebook は本文利用状態、Vault は Vault ID。 */
  detail: string | null;
  /** Notebook 詳細に資料が見つからない（除外・別 Notebook など）。 */
  missing: boolean;
}

/** 資料タイトル。未設定なら URL、canonical key の順に落とす。 */
export function notebookSourceTitle(item: NotebookSourceItem): string {
  return (
    item.source.title ||
    item.source.normalized_url ||
    item.source.canonical_key ||
    item.notebook_source_id
  );
}

export function buildNotebookSourceIndex(
  sources: NotebookSourceItem[] | undefined,
): Map<string, NotebookSourceItem> | null {
  // undefined = 読み込み中。空配列 = 読み込み済みで資料なし（missing 判定可）。
  if (sources === undefined) return null;
  const map = new Map<string, NotebookSourceItem>();
  for (const source of sources) {
    map.set(source.notebook_source_id, source);
  }
  return map;
}

function representationDetail(
  representation: NotebookRepresentation | null,
): string | null {
  if (!representation) return null;
  return sourceStatusBadge(representation).label;
}

/**
 * 保存済み context_ref を表示用カードへ変換する。
 * Notebook 資料は `notebook_source_id` で Notebook 詳細の資料一覧と突合する。
 */
export function describeContextRef(
  ref: AgentContextRef,
  index: Map<string, NotebookSourceItem> | null,
): ContextRefSourceCard {
  if (ref.kind === "notebook_source") {
    // index が null の間は「まだ読み込み中」なので missing と断定しない。
    const item = index?.get(ref.notebook_source_id);
    return {
      key: contextRefKey(ref),
      kind: "notebook_source",
      label: item
        ? notebookSourceTitle(item)
        : `Notebook資料 ${ref.notebook_source_id}`,
      detail: item ? representationDetail(item.representation) : null,
      missing: index !== null && !item,
    };
  }
  return {
    key: `${ref.vault_id ?? "main"}:${ref.path}`,
    kind: "vault_file",
    label: ref.path,
    detail: ref.vault_id ?? "main",
    missing: false,
  };
}

/**
 * Notebook の送信前ピッカーに出す資料かどうか。
 * 明示参照に使えるのは本文（抜粋・全文）が ready の資料だけにする。
 */
export function isSelectableNotebookSource(item: NotebookSourceItem): boolean {
  const rep = item.representation;
  return (
    rep !== null &&
    rep.status === "ready" &&
    (rep.kind === "excerpt" || rep.kind === "full_text")
  );
}

/** 送信前チップに載せる参照を組み立てる（representation_id は分かる時だけ）。 */
export function toNotebookSourceRef(
  item: NotebookSourceItem,
): NotebookSourceContextRef {
  const ref: NotebookSourceContextRef = {
    kind: "notebook_source",
    notebook_source_id: item.notebook_source_id,
  };
  if (item.representation?.representation_id) {
    ref.representation_id = item.representation.representation_id;
  }
  return ref;
}
