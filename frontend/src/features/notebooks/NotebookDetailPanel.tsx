import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import {
  Archive,
  ArchiveRestore,
  ChevronDown,
  ExternalLink,
  PanelLeft,
  PanelRight,
  X,
} from "lucide-react";
import SplitHandle from "../../components/SplitHandle";
import { ToastStack, useToasts } from "../../components/Toast";
import { useElementWidth } from "../../hooks/useElementWidth";
import AgentChatWorkspace from "../agents/AgentChatWorkspace";
import ChatsTab from "./ChatsTab";
import NotesTab from "./NotesTab";
import SourcesTab from "./SourcesTab";
import {
  CHATS_PANE_DEFAULT_WIDTH,
  SOURCES_PANE_DEFAULT_WIDTH,
  useNotebookPaneResize,
} from "./useNotebookPaneResize";
import { archiveNotebook, getNotebook, unarchiveNotebook } from "./notebookApi";
import {
  notebookStatusClassName,
  notebookStatusLabel,
} from "./notebookStatus";
import type { NotebookDetailResponse } from "./types";

type NotebookTab = "sources" | "notes" | "chats";

/** 詳細コンテナ幅の区分。幅を計測できない間は広い区分として扱う。 */
type LayoutBucket = "wide" | "medium" | "narrow";

const WIDE_MIN_WIDTH = 1120;
const MEDIUM_MIN_WIDTH = 760;
const PANE_OPEN_STORAGE_KEY = "notebooks:pane-open";

interface PaneOpenPreference {
  sources: boolean;
  chats: boolean;
}

function readPaneOpenPreference(): PaneOpenPreference | null {
  try {
    const raw = window.localStorage.getItem(PANE_OPEN_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PaneOpenPreference>;
    if (typeof parsed.sources !== "boolean" || typeof parsed.chats !== "boolean") {
      return null;
    }
    return { sources: parsed.sources, chats: parsed.chats };
  } catch {
    return null;
  }
}

function bucketForWidth(width: number | null): LayoutBucket {
  if (width === null || width >= WIDE_MIN_WIDTH) return "wide";
  if (width >= MEDIUM_MIN_WIDTH) return "medium";
  return "narrow";
}

function sourcesPaneClassName(bucket: LayoutBucket, open: boolean): string {
  const visibility = open ? "flex" : "hidden";
  if (bucket === "narrow") return `${visibility} w-full`;
  return `${visibility} shrink-0 border-r border-slate-200`;
}

function chatsPaneClassName(bucket: LayoutBucket, open: boolean): string {
  const visibility = open ? "flex" : "hidden";
  if (bucket === "narrow") return `${visibility} w-full`;
  if (bucket === "medium") {
    return `${visibility} absolute inset-y-0 right-0 z-20 max-w-[85%] border-l border-slate-200 shadow-xl`;
  }
  return `${visibility} shrink-0 border-l border-slate-200`;
}

function sourcesPaneStyle(
  bucket: LayoutBucket,
  width: number,
): CSSProperties | undefined {
  if (bucket === "wide") return { width };
  if (bucket === "medium") return { width: SOURCES_PANE_DEFAULT_WIDTH };
  return undefined;
}

function chatsPaneStyle(
  bucket: LayoutBucket,
  width: number,
): CSSProperties | undefined {
  if (bucket === "wide") return { width };
  if (bucket === "medium") return { width: CHATS_PANE_DEFAULT_WIDTH };
  return undefined;
}

export interface NotebookDetailPanelProps {
  notebookId: string;
  onChanged: () => Promise<void> | void;
  /** 会話を `/agents` 画面で開く（ペイン埋め込み表示への切替はパネル内部で行う）。 */
  onOpenChatInAgents: (sessionId: string) => void;
  /** 詳細ヘッダーの「← 一覧」導線。未指定なら表示しない。 */
  onBack?: () => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export default function NotebookDetailPanel({
  notebookId,
  onChanged,
  onOpenChatInAgents,
  onBack,
}: NotebookDetailPanelProps) {
  const [detail, setDetail] = useState<NotebookDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<NotebookTab>("notes");
  // 会話ペインは初回オープン時にだけマウントする（エージェント一覧の無駄な取得を避ける）。
  const [chatsVisited, setChatsVisited] = useState(false);
  // ペイン内で開いている会話。Notebook 切替時は解除する。
  const [activeChatSessionId, setActiveChatSessionId] = useState<string | null>(
    null,
  );

  const [metaOpen, setMetaOpen] = useState(false);
  useEffect(() => {
    setActiveChatSessionId(null);
    setMetaOpen(false);
  }, [notebookId]);
  const [panePreference, setPanePreference] =
    useState<PaneOpenPreference | null>(readPaneOpenPreference);
  const { toasts, notify } = useToasts();
  const [archiveBusy, setArchiveBusy] = useState(false);
  const requestRef = useRef(0);
  const { ref: containerRef, width: containerWidth } =
    useElementWidth<HTMLDivElement>();
  const bucket = bucketForWidth(containerWidth);
  const isNarrow = bucket === "narrow";

  useEffect(() => {
    if (!isNarrow) setMetaOpen(false);
  }, [isNarrow]);
  // 狭幅ではタブ選択、広い幅では保存済みペイン開閉（未保存なら区分別の既定）に従う。
  const sourcesOpen = isNarrow
    ? activeTab === "sources"
    : (panePreference?.sources ?? true);
  const chatsOpen = isNarrow
    ? activeTab === "chats"
    : (panePreference?.chats ?? bucket === "wide");

  useEffect(() => {
    // 未計測時は幅区分が確定しないため、計測後に会話ペインを開いた事実だけを記録する。
    if (containerWidth !== null && chatsOpen) setChatsVisited(true);
  }, [chatsOpen, containerWidth]);

  const {
    sourcesWidth,
    chatsWidth,
    sourcesHandleProps,
    chatsHandleProps,
    sourcesDragging,
    chatsDragging,
  } = useNotebookPaneResize({
    wideContainerWidth: bucket === "wide" ? containerWidth : null,
    sourcesOpen,
    chatsOpen,
  });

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

  const handleArchiveToggle = async () => {
    if (!detail || archiveBusy) return;
    setArchiveBusy(true);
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
  // Notebook切替直後は前Notebookの詳細が残るため、その間は埋め込み会話を描画しない。
  const activeChat =
    detail.notebook.notebook_id === notebookId
      ? detail.chats.find((chat) => chat.session_id === activeChatSessionId) ??
        null
      : null;

  const tabs: { key: NotebookTab; label: string; count: number }[] = [
    { key: "sources", label: "資料", count: detail.sources.length },
    { key: "notes", label: "ノート", count: detail.notes.length },
    { key: "chats", label: "会話", count: detail.chats.length },
  ];

  const setPaneOpen = (next: PaneOpenPreference) => {
    setPanePreference(next);
    try {
      window.localStorage.setItem(PANE_OPEN_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Storage が使えない環境でもペイン開閉自体は機能させる。
    }
  };
  const toggleSources = () =>
    setPaneOpen({ sources: !sourcesOpen, chats: chatsOpen });
  const toggleChats = () =>
    setPaneOpen({ sources: sourcesOpen, chats: !chatsOpen });

  const paneToggleClassName = (open: boolean) =>
    `inline-flex shrink-0 cursor-pointer items-center gap-1 rounded border px-2 py-1 text-xs ${
      open
        ? "border-slate-800 bg-slate-800 text-white hover:bg-slate-700"
        : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
    }`;

  const metaContent = (
    <>
      {notebook.description && (
        <p className="mt-1 text-xs text-slate-600">{notebook.description}</p>
      )}
      <p className="mt-1 text-[10px] text-slate-400">
        既定Vault: {notebook.default_vault_id ?? "未設定"}
        {notebook.default_note_dir
          ? ` / ${notebook.default_note_dir}`
          : ""}
      </p>
    </>
  );

  const archiveLabel = isArchived ? "有効に戻す" : "アーカイブ";

  const paneHeader = (
    label: string,
    count: number,
    onClose: () => void,
    closeTestId: string,
  ) => (
    <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2">
      <span className="text-xs font-bold text-slate-700">
        {label} ({count})
      </span>
      {!isNarrow && (
        <button
          type="button"
          onClick={onClose}
          aria-label={`${label}ペインを閉じる`}
          data-testid={closeTestId}
          className="inline-flex cursor-pointer items-center rounded p-1 text-slate-500 hover:bg-slate-200"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );

  return (
    <div
      ref={containerRef}
      className="flex h-full min-h-0 flex-col bg-slate-50"
    >
      <header
        className={`shrink-0 border-b border-slate-200 bg-white ${
          isNarrow ? "px-3 py-2" : "p-4"
        }`}
      >
        <div
          className={`flex justify-between gap-2 ${
            isNarrow ? "items-center" : "flex-wrap items-start"
          }`}
        >
          <div
            className={`flex min-w-0 gap-2 ${
              isNarrow ? "flex-1 items-center" : "items-start"
            }`}
          >
            {onBack && (
              <button
                type="button"
                onClick={onBack}
                data-testid="notebook-back"
                className={`shrink-0 cursor-pointer rounded px-2 py-1 text-sm text-slate-600 hover:bg-slate-100 ${
                  isNarrow ? "" : "mt-0.5"
                }`}
              >
                ← 一覧
              </button>
            )}
            <div className="min-w-0 flex-1">
              <div
                className={`flex items-center gap-2 ${
                  isNarrow ? "min-w-0" : "flex-wrap"
                }`}
              >
                <h2 className="min-w-0 truncate text-base font-bold text-slate-900">
                  {notebook.name}
                </h2>
                <span
                  data-testid="notebook-status"
                  data-status={notebook.status}
                  className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${notebookStatusClassName(
                    notebook.status,
                  )}`}
                >
                  {notebookStatusLabel(notebook.status)}
                </span>
              </div>
              {!isNarrow && metaContent}
            </div>
          </div>
          <div
            className="flex shrink-0 items-center gap-2"
          >
            {!isNarrow && (
              <>
                <button
                  type="button"
                  onClick={toggleSources}
                  aria-expanded={sourcesOpen}
                  aria-controls="notebook-pane-sources"
                  data-testid="notebook-toggle-sources"
                  className={paneToggleClassName(sourcesOpen)}
                >
                  <PanelLeft className="h-3.5 w-3.5" />
                  資料
                </button>
                <button
                  type="button"
                  onClick={toggleChats}
                  aria-expanded={chatsOpen}
                  aria-controls="notebook-pane-chats"
                  data-testid="notebook-toggle-chats"
                  className={paneToggleClassName(chatsOpen)}
                >
                  <PanelRight className="h-3.5 w-3.5" />
                  会話
                </button>
              </>
            )}
            {isNarrow && (
              <button
                type="button"
                onClick={() => setMetaOpen((open) => !open)}
                aria-expanded={metaOpen}
                aria-controls={metaOpen ? "notebook-meta" : undefined}
                aria-label="Notebookの詳細情報"
                data-testid="notebook-meta-toggle"
                className="inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded border border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
              >
                <ChevronDown
                  className={`h-3.5 w-3.5 transition-transform ${
                    metaOpen ? "rotate-180" : ""
                  }`}
                />
              </button>
            )}
            <button
              type="button"
              onClick={() => void handleArchiveToggle()}
              disabled={archiveBusy}
              aria-label={isNarrow ? archiveLabel : undefined}
              title={isNarrow ? archiveLabel : undefined}
              data-testid="notebook-archive-toggle"
              className={`inline-flex shrink-0 cursor-pointer items-center justify-center rounded border border-slate-300 bg-white text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50 ${
                isNarrow ? "h-9 w-9" : "gap-1 px-2 py-1"
              }`}
            >
              {isArchived ? (
                <ArchiveRestore className="h-3.5 w-3.5" />
              ) : (
                <Archive className="h-3.5 w-3.5" />
              )}
              {!isNarrow && archiveLabel}
            </button>
          </div>
        </div>
        {isNarrow && metaOpen && (
          <div
            id="notebook-meta"
            className="mt-2 border-t border-slate-100 pt-2"
          >
            {metaContent}
          </div>
        )}
      </header>

      {isNarrow && (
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
      )}

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <section
          id="notebook-pane-sources"
          data-testid="notebook-pane-sources"
          aria-label="資料"
          style={sourcesPaneStyle(bucket, sourcesWidth)}
          className={`min-h-0 flex-col bg-slate-50 ${sourcesPaneClassName(bucket, sourcesOpen)}`}
        >
          {!isNarrow &&
            paneHeader(
              "資料",
              detail.sources.length,
              toggleSources,
              "notebook-close-sources",
            )}
          <div className="min-h-0 flex-1 overflow-hidden">
            <SourcesTab
              notebookId={notebookId}
              sources={detail.sources}
              brief={detail.notebook.brief ?? ""}
              pinnedPassages={detail.pinned_passages ?? []}
              archived={isArchived}
              onChanged={load}
              notify={notify}
            />
          </div>
        </section>

        {bucket === "wide" && sourcesOpen && (
          <SplitHandle
            handleProps={sourcesHandleProps}
            isDragging={sourcesDragging}
            visibilityClassName="flex"
            ariaLabel="資料ペインの幅を変更"
          />
        )}

        <section
          data-testid="notebook-pane-notes"
          aria-label="ノート"
          className={`min-h-0 min-w-0 flex-1 flex-col ${
            isNarrow && activeTab !== "notes" ? "hidden" : "flex"
          }`}
        >
          <div className="min-h-0 flex-1 overflow-hidden">
            <NotesTab
              notebook={notebook}
              notes={detail.notes}
              onChanged={load}
              notify={notify}
              isNarrow={isNarrow}
            />
          </div>
        </section>

        {bucket === "wide" && chatsOpen && (
          <SplitHandle
            handleProps={chatsHandleProps}
            isDragging={chatsDragging}
            visibilityClassName="flex"
            ariaLabel="会話ペインの幅を変更"
          />
        )}

        <section
          id="notebook-pane-chats"
          data-testid="notebook-pane-chats"
          aria-label="会話"
          style={chatsPaneStyle(bucket, chatsWidth)}
          className={`min-h-0 flex-col bg-slate-50 ${chatsPaneClassName(bucket, chatsOpen)}`}
        >
          {!isNarrow &&
            paneHeader(
              "会話",
              detail.chats.length,
              toggleChats,
              "notebook-close-chats",
            )}
          <div className="min-h-0 flex-1 overflow-hidden">
            <div className="flex h-full min-h-0 flex-col">
              {activeChat ? (
                <>
                  <div className="flex shrink-0 items-center gap-2 border-b border-slate-200 bg-white px-3 py-2">
                    <button
                      type="button"
                      onClick={() => setActiveChatSessionId(null)}
                      data-testid="chat-back-to-list"
                      className="shrink-0 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
                    >
                      会話一覧
                    </button>
                    <select
                      value={activeChat.session_id}
                      onChange={(event) =>
                        setActiveChatSessionId(event.target.value)
                      }
                      aria-label="会話選択"
                      data-testid="chat-session-select"
                      className="min-w-0 flex-1 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-xs focus:outline-none"
                    >
                      {detail.chats.map((chat) => (
                        <option key={chat.session_id} value={chat.session_id}>
                          {chat.title || "(無題の会話)"}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => onOpenChatInAgents(activeChat.session_id)}
                      aria-label="エージェント画面で開く"
                      data-testid="chat-open-fullscreen"
                      className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded border border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="min-h-0 flex-1 overflow-hidden">
                    <AgentChatWorkspace
                      key={activeChat.session_id}
                      variant="embedded"
                      sessionId={activeChat.session_id}
                      notebookId={notebookId}
                      notebookSources={detail.sources}
                      notebookSourcesError={null}
                    />
                  </div>
                </>
              ) : (
                chatsVisited && (
                  <ChatsTab
                    notebook={notebook}
                    chats={detail.chats}
                    onChanged={load}
                    onOpenChat={setActiveChatSessionId}
                  />
                )
              )}
            </div>
          </div>
        </section>
      </div>

      <ToastStack toasts={toasts} />
    </div>
  );
}
