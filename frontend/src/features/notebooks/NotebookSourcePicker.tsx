import { useMemo, useState } from "react";
import { Check, Quote, X } from "lucide-react";
import { MAX_AGENT_CONTEXT_REFS, contextRefKey } from "../agents/agentViewUtils";
import type { PendingContextRef } from "../agents/agentViewUtils";
import { sourceStatusBadge } from "./notebookStatus";
import {
  isSelectableNotebookSource,
  notebookSourceTitle,
  toNotebookSourceRef,
} from "./notebookSourceRefs";
import type { NotebookSourceItem } from "./types";

export interface NotebookSourcePickerProps {
  sources: NotebookSourceItem[];
  /** 資料一覧の取得失敗。空状態と区別して表示する。 */
  error?: string | null;
  selected: PendingContextRef[];
  onToggle: (source: NotebookSourceItem) => void;
  onClose: () => void;
}

/**
 * Notebook の資料から明示参照する Passage を選ぶピッカー。
 *
 * - 本文（抜粋・全文）が ready の資料だけ選択できる。参照のみの資料は
 *   LLM に渡す本文がないため、状態を表示して無効化する。
 * - 選択はチップ側で保持し、最大 5 件（Vault 参照と合算）を超えるときは
 *   その場でメッセージを出す。
 */
export default function NotebookSourcePicker({
  sources,
  error,
  selected,
  onToggle,
  onClose,
}: NotebookSourcePickerProps) {
  const [query, setQuery] = useState("");

  const selectedKeys = useMemo(
    () => new Set(selected.map((ref) => contextRefKey(ref))),
    [selected],
  );
  const limitReached = selected.length >= MAX_AGENT_CONTEXT_REFS;

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return sources;
    return sources.filter((item) => {
      const title = notebookSourceTitle(item).toLowerCase();
      const url = (item.source.normalized_url ?? "").toLowerCase();
      return title.includes(q) || url.includes(q);
    });
  }, [query, sources]);

  const handleToggle = (item: NotebookSourceItem) => {
    const isSelected = selectedKeys.has(
      contextRefKey(toNotebookSourceRef(item)),
    );
    if (!isSelected && limitReached) return;
    onToggle(item);
  };

  return (
    <div
      data-testid="notebook-source-picker"
      className="absolute bottom-full left-3 right-3 z-20 mb-2 flex max-h-96 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white shadow-lg"
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <div className="flex items-center gap-2 border-b border-slate-100 px-3 py-2">
        <Quote className="h-3.5 w-3.5 shrink-0 text-slate-400" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            // This picker lives inside the composer <form>; never submit on Enter.
            if (e.key === "Enter") e.preventDefault();
            if (e.key === "Escape") {
              e.preventDefault();
              onClose();
            }
          }}
          placeholder="Notebook資料をタイトルで絞り込み"
          className="w-full bg-transparent text-xs text-slate-800 focus:outline-none"
          aria-label="Notebook資料を検索"
          autoFocus
        />
        {query && (
          <button
            type="button"
            onClick={() => setQuery("")}
            className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            aria-label="検索をクリア"
          >
            <X className="h-3 w-3" />
          </button>
        )}
        <button
          type="button"
          onClick={onClose}
          className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          aria-label="ピッカーを閉じる"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {limitReached && (
        <p
          data-testid="notebook-source-limit-notice"
          className="border-b border-amber-100 bg-amber-50 px-3 py-1.5 text-[11px] text-amber-700"
        >
          参照は最大{MAX_AGENT_CONTEXT_REFS}件までです。追加するにはチップを外してください。
        </p>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto py-1">
        {error && (
          <p
            data-testid="notebook-source-error"
            className="border-b border-rose-100 bg-rose-50 px-3 py-2 text-[11px] text-rose-700"
          >
            {error}
          </p>
        )}
        {!error && sources.length === 0 && (
          <p
            data-testid="notebook-source-empty"
            className="p-3 text-center text-xs text-slate-400"
          >
            このNotebookにはまだ資料がありません。資料タブで追加してください。
          </p>
        )}
        {sources.length > 0 && visible.length === 0 && (
          <p className="p-3 text-center text-xs text-slate-400">
            該当する資料がありません
          </p>
        )}
        {visible.map((item) => {
          const ref = toNotebookSourceRef(item);
          const isSelected = selectedKeys.has(contextRefKey(ref));
          const selectable = isSelectableNotebookSource(item);
          const disabled = !selectable && !isSelected;
          const badge = sourceStatusBadge(item.representation);
          return (
            <button
              key={item.notebook_source_id}
              type="button"
              onClick={() => handleToggle(item)}
              disabled={disabled || (limitReached && !isSelected)}
              data-testid="notebook-source-row"
              data-notebook-source-id={item.notebook_source_id}
              data-selected={isSelected}
              data-ready={selectable}
              className={`flex w-full items-start gap-2 px-3 py-1.5 text-left text-xs ${
                isSelected ? "bg-slate-100" : "hover:bg-slate-50"
              } disabled:cursor-not-allowed disabled:opacity-50`}
            >
              <Quote className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium text-slate-800">
                  {notebookSourceTitle(item)}
                </span>
                <span className="mt-0.5 flex flex-wrap items-center gap-1">
                  <span
                    className={`rounded px-1 py-0.5 text-[10px] ${badge.className}`}
                    data-status={badge.status}
                  >
                    {badge.label}
                  </span>
                  {!selectable && !isSelected && (
                    <span className="text-[10px] text-slate-400">
                      本文が未取得のため参照できません
                    </span>
                  )}
                </span>
              </span>
              {isSelected && (
                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-700" />
              )}
            </button>
          );
        })}
        {sources.length > 0 && visible.length > 0 && !limitReached && (
          <div className="px-3 py-1 text-[10px] text-slate-400">
            本文が ready の資料だけを明示参照できます。
          </div>
        )}
      </div>

      <div className="flex items-center justify-between border-t border-slate-100 px-3 py-1.5">
        <span className="text-[11px] text-slate-400">
          選択中 {selected.length}/{MAX_AGENT_CONTEXT_REFS}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="cursor-pointer rounded bg-slate-900 px-3 py-1 text-xs text-white hover:bg-slate-800"
        >
          完了
        </button>
      </div>
    </div>
  );
}
