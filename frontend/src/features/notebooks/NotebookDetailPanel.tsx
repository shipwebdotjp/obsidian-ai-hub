import { useCallback, useEffect, useRef, useState } from "react";
import { Archive, ArchiveRestore } from "lucide-react";
import ChatsTab from "./ChatsTab";
import NotesTab from "./NotesTab";
import SourcesTab from "./SourcesTab";
import { archiveNotebook, getNotebook, unarchiveNotebook } from "./notebookApi";
import {
  notebookStatusClassName,
  notebookStatusLabel,
} from "./notebookStatus";
import type { NotebookDetailResponse } from "./types";

type NotebookTab = "sources" | "notes" | "chats";

export interface NotebookDetailPanelProps {
  notebookId: string;
  onChanged: () => Promise<void> | void;
  onOpenChat: (sessionId: string) => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export default function NotebookDetailPanel({
  notebookId,
  onChanged,
  onOpenChat,
}: NotebookDetailPanelProps) {
  const [detail, setDetail] = useState<NotebookDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<NotebookTab>("sources");
  const [notice, setNotice] = useState<{
    text: string;
    kind: "info" | "error";
  } | null>(null);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const requestRef = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await getNotebook(notebookId);
      if (requestId !== requestRef.current) return;
      setDetail(res);
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setError(errorMessage(err, "Notebookの読み込みに失敗しました。"));
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [notebookId]);

  useEffect(() => {
    void load();
  }, [load]);

  const notify = (msg: string, kind?: "info" | "error") => {
    setNotice({ text: msg, kind: kind ?? "info" });
  };

  const handleArchiveToggle = async () => {
    if (!detail || archiveBusy) return;
    setArchiveBusy(true);
    setNotice(null);
    try {
      if (detail.notebook.status === "archive") {
        await unarchiveNotebook(notebookId);
        notify("Notebookを有効に戻しました。");
      } else {
        await archiveNotebook(notebookId);
        notify("Notebookをアーカイブしました。");
      }
      await load();
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "Notebookの状態変更に失敗しました。"), "error");
    } finally {
      setArchiveBusy(false);
    }
  };

  if (loading && !detail) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-slate-500">
        Notebookを読み込み中…
      </div>
    );
  }

  if (error && !detail) {
    return (
      <div className="p-4">
        <div className="rounded border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700">
          {error}
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="mt-2 cursor-pointer rounded border border-slate-300 px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
        >
          再読み込み
        </button>
      </div>
    );
  }

  if (!detail) {
    return (
      <p className="p-6 text-sm text-slate-500">
        一覧からNotebookを選択してください。
      </p>
    );
  }

  const notebook = detail.notebook;
  const isArchived = notebook.status === "archive";

  const tabs: { key: NotebookTab; label: string; count: number }[] = [
    { key: "sources", label: "資料", count: detail.sources.length },
    { key: "notes", label: "ノート", count: detail.notes.length },
    { key: "chats", label: "会話", count: detail.chats.length },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate text-base font-bold text-slate-900">
                {notebook.name}
              </h2>
              <span
                data-testid="notebook-status"
                data-status={notebook.status}
                className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${notebookStatusClassName(
                  notebook.status,
                )}`}
              >
                {notebookStatusLabel(notebook.status)}
              </span>
            </div>
            {notebook.description && (
              <p className="mt-1 text-xs text-slate-600">{notebook.description}</p>
            )}
            <p className="mt-1 text-[10px] text-slate-400">
              既定Vault: {notebook.default_vault_id ?? "未設定"}
              {notebook.default_note_dir
                ? ` / ${notebook.default_note_dir}`
                : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleArchiveToggle()}
            disabled={archiveBusy}
            data-testid="notebook-archive-toggle"
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {isArchived ? (
              <ArchiveRestore className="h-3.5 w-3.5" />
            ) : (
              <Archive className="h-3.5 w-3.5" />
            )}
            {isArchived ? "有効に戻す" : "アーカイブ"}
          </button>
        </div>

        {notice && (
          <div
            className={`mt-2 rounded border p-2 text-[11px] ${
              notice.kind === "error"
                ? "border-rose-200 bg-rose-50 text-rose-700"
                : "border-emerald-200 bg-emerald-50 text-emerald-700"
            }`}
          >
            {notice.text}
          </div>
        )}
      </header>

      <div className="flex shrink-0 overflow-x-auto whitespace-nowrap border-b border-slate-200 bg-white">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            data-testid={`notebook-tab-${tab.key}`}
            aria-selected={activeTab === tab.key}
            className={`cursor-pointer border-b-2 px-4 py-2 text-xs font-medium transition-colors ${
              activeTab === tab.key
                ? "border-slate-900 font-semibold text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-700"
            }`}
          >
            {tab.label} ({tab.count})
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {activeTab === "sources" && (
          <SourcesTab
            notebookId={notebookId}
            sources={detail.sources}
            brief={detail.notebook.brief ?? ""}
            pinnedPassages={detail.pinned_passages ?? []}
            onChanged={load}
            notify={notify}
          />
        )}
        {activeTab === "notes" && (
          <NotesTab
            notebook={notebook}
            notes={detail.notes}
            onChanged={load}
            notify={notify}
          />
        )}
        {activeTab === "chats" && (
          <ChatsTab
            notebook={notebook}
            chats={detail.chats}
            onChanged={load}
            onOpenChat={onOpenChat}
          />
        )}
      </div>
    </div>
  );
}
