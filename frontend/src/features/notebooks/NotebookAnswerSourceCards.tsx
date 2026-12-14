import { Quote } from "lucide-react";
import type { NotebookAnswerSource } from "./types";

/**
 * 検索ツールが回答に付けた出典（`sources[]`）の表示。
 *
 * Phase 4b の明示参照カード（`answer-source-card`）と同じ見た目の小さな
 * カードで、段落・位置・資料名を出す。サーバーが構造化して返した
 * `sources[]` をそのまま描画し、raw な tool result 文字列は再解析しない。
 * 型は ``./types`` に置き、API 層からも同じ契約を参照する。
 */
export interface NotebookAnswerSourceCardsProps {
  sources?: NotebookAnswerSource[] | null;
  /** テスト・呼び出し側で区別するための data-testid 接頭辞。 */
  testId?: string;
}

export default function NotebookAnswerSourceCards({
  sources,
  testId = "notebook-answer-source-card",
}: NotebookAnswerSourceCardsProps) {
  if (!sources || sources.length === 0) return null;
  return (
    <div
      className="flex flex-wrap gap-1.5"
      data-testid={`${testId}s`}
      role="list"
      aria-label="回答に使用した資料"
    >
      {sources.map((source, index) => {
        const label =
          source.title || source.source_id || source.passage_id || "Notebook資料";
        return (
          <span
            key={`${source.passage_id ?? source.source_id ?? "src"}-${index}`}
            data-testid={testId}
            role="listitem"
            data-kind="notebook_search_source"
            data-passage-id={source.passage_id ?? undefined}
            data-source-id={source.source_id}
            title={source.excerpt || label}
            className="inline-flex max-w-full items-center gap-1.5 rounded border border-slate-200 bg-white px-2 py-1 text-[10px] text-slate-600"
          >
            <Quote className="h-3 w-3 shrink-0 text-slate-400" />
            <span className="max-w-64 truncate font-medium">{label}</span>
            {source.position_label && (
              <span className="shrink-0 text-slate-400">
                {source.position_label}
              </span>
            )}
          </span>
        );
      })}
    </div>
  );
}
