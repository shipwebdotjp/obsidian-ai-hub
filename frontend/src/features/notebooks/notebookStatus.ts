import {
  VECTORSEARCH_SOURCE_PROVIDER_KIND,
  type NotebookRepresentation,
  type NotebookSourceCapabilities,
  type SourceRepresentationStatus,
} from "./types";

export interface SourceStatusBadge {
  /** `data-status` 属性。文言ではなく状態でテストする。 */
  status: string;
  label: string;
  className: string;
}

const STATUS_LABELS: Record<SourceRepresentationStatus, string> = {
  pending: "全文取得待ち",
  fetching: "全文取得中",
  ready: "全文取得済み",
  failed: "全文取得失敗",
  superseded: "旧版",
};

/** 全文取得 job の状態ラベル（API の state は英語のまま `data-state` に出す）。 */
export function fetchJobLabel(state: string): string {
  if (state === "pending") return "取得待ち";
  if (state === "fetching") return "取得中";
  if (state === "ready") return "取得済み";
  if (state === "failed") return "取得失敗";
  if (state === "superseded") return "旧版";
  if (state === "none") return "未取得";
  return state;
}

/** 全文取得 job の状態バッジ色。 */
export function fetchJobBadgeClass(state: string): string {
  if (state === "ready") return "bg-emerald-50 text-emerald-700";
  if (state === "failed") return "bg-rose-50 text-rose-700";
  return "bg-amber-50 text-amber-700";
}

/**
 * 資料カードの本文利用状態。
 *
 * - representation なし / reference: 参照のみ
 * - excerpt: 抜粋あり
 * - full_text: 取得状態（待ち・取得中・済み・失敗）
 */
export function sourceStatusBadge(
  representation: NotebookRepresentation | null,
): SourceStatusBadge {
  if (!representation) {
    return {
      status: "reference",
      label: "参照のみ",
      className: "bg-slate-100 text-slate-600",
    };
  }
  if (representation.kind === "reference") {
    return {
      status: "reference",
      label: "参照のみ",
      className: "bg-slate-100 text-slate-600",
    };
  }
  if (representation.kind === "excerpt") {
    return {
      status: "excerpt",
      label: "抜粋あり",
      className: "bg-blue-50 text-blue-700",
    };
  }
  const label = STATUS_LABELS[representation.status] ?? representation.status;
  const className =
    representation.status === "ready"
      ? "bg-emerald-50 text-emerald-700"
      : representation.status === "failed"
        ? "bg-rose-50 text-rose-700"
        : "bg-amber-50 text-amber-700";
  return {
    status: `full_text:${representation.status}`,
    label,
    className,
  };
}

/** Whether the source provider exposes an explicit full-text fetch action. */
export function sourceCanFetch(
  providerKind: string,
  capabilities?: NotebookSourceCapabilities | null,
): boolean {
  if (capabilities) return capabilities.fetch;
  return providerKind === VECTORSEARCH_SOURCE_PROVIDER_KIND;
}

export function notebookStatusLabel(status: string): string {
  return status === "archive" ? "アーカイブ" : "有効";
}

export function notebookStatusClassName(status: string): string {
  return status === "archive"
    ? "bg-slate-100 text-slate-600"
    : "bg-emerald-50 text-emerald-700";
}
