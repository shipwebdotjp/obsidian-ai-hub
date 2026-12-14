import { Plus, RefreshCw } from "lucide-react";
import { formatDateTime } from "../../utils/date";
import {
  notebookStatusClassName,
  notebookStatusLabel,
} from "./notebookStatus";
import type { Notebook, NotebookStatus } from "./types";

export type NotebookStatusFilter = NotebookStatus | "all";

export interface NotebookListProps {
  notebooks: Notebook[];
  loading: boolean;
  error: string | null;
  statusFilter: NotebookStatusFilter;
  selectedNotebookId: string | null;
  onStatusFilterChange: (value: NotebookStatusFilter) => void;
  onSelect: (notebook: Notebook) => void;
  onCreate: () => void;
  onReload: () => void;
}

function countLabel(value: number | undefined): string {
  return value === undefined ? "–" : String(value);
}

export default function NotebookList({
  notebooks,
  loading,
  error,
  statusFilter,
  selectedNotebookId,
  onStatusFilterChange,
  onSelect,
  onCreate,
  onReload,
}: NotebookListProps) {
  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      <header className="shrink-0 space-y-2 border-b border-slate-200 p-3">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <h1 className="text-base font-bold text-slate-900">Notebook</h1>
            <p className="mt-0.5 text-[11px] text-slate-500">
              テーマごとの資料、Vaultノート、会話をまとめる作業空間です。
            </p>
          </div>
          <button
            type="button"
            onClick={onCreate}
            data-testid="notebook-create-open"
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            <Plus className="h-3.5 w-3.5" />
            新規
          </button>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={statusFilter}
            onChange={(e) =>
              onStatusFilterChange(e.target.value as NotebookStatusFilter)
            }
            aria-label="Notebookステータスフィルター"
            className="min-w-0 flex-1 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-xs focus:outline-none"
          >
            <option value="active">有効</option>
            <option value="archive">アーカイブ</option>
            <option value="all">すべて</option>
          </select>
          <button
            type="button"
            onClick={onReload}
            disabled={loading}
            aria-label="再読み込み"
            className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded border border-slate-300 text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && (
          <div className="m-3 rounded border border-rose-200 bg-rose-50 p-2 text-xs text-rose-700">
            {error}
          </div>
        )}
        {loading && notebooks.length === 0 && (
          <p className="p-4 text-xs text-slate-500">Notebookを読み込み中…</p>
        )}
        {!loading && notebooks.length === 0 && !error && (
          <p className="p-4 text-xs text-slate-500">
            条件に合うNotebookはありません。
          </p>
        )}
        <ul className="divide-y divide-slate-100">
          {notebooks.map((notebook) => {
            const selected = selectedNotebookId === notebook.notebook_id;
            return (
              <li key={notebook.notebook_id}>
                <button
                  type="button"
                  onClick={() => onSelect(notebook)}
                  data-testid="notebook-row"
                  data-selected={selected ? "true" : "false"}
                  className={`w-full cursor-pointer px-3 py-2.5 text-left text-xs ${
                    selected
                      ? "border-l-4 border-slate-800 bg-slate-200"
                      : "hover:bg-slate-50"
                  }`}
                >
                  <span className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate text-sm font-semibold text-slate-800">
                      {notebook.name}
                    </span>
                    <span
                      className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${notebookStatusClassName(
                        notebook.status,
                      )}`}
                    >
                      {notebookStatusLabel(notebook.status)}
                    </span>
                  </span>
                  {notebook.description && (
                    <span className="mt-1 block truncate text-[11px] text-slate-500">
                      {notebook.description}
                    </span>
                  )}
                  <span className="mt-1 flex items-center justify-between gap-2 text-[10px] text-slate-400">
                    <span>
                      資料 {countLabel(notebook.source_count)} / ノート{" "}
                      {countLabel(notebook.note_count)} / 会話{" "}
                      {countLabel(notebook.chat_count)}
                    </span>
                    <span className="shrink-0 font-mono">
                      {formatDateTime(notebook.updated_at)}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
