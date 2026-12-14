import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import MasterDetailLayout from "../../components/MasterDetailLayout";
import { DEFAULT_LIST_RATIO } from "../../hooks/usePaneResize";
import { ROUTES, notebookDetailPath } from "../../constants/routes";
import NotebookCreateDialog from "./NotebookCreateDialog";
import NotebookDetailPanel from "./NotebookDetailPanel";
import NotebookList, { type NotebookStatusFilter } from "./NotebookList";
import { listNotebooks } from "./notebookApi";
import type { Notebook } from "./types";

export default function NotebooksPage() {
  const { notebookId } = useParams<{ notebookId: string }>();
  const navigate = useNavigate();
  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] =
    useState<NotebookStatusFilter>("active");
  const [createOpen, setCreateOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listNotebooks(
        statusFilter === "all" ? {} : { status: statusFilter },
      );
      setNotebooks(res.items);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Notebook一覧の読み込みに失敗しました。",
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter, refreshKey]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreated = (notebook: Notebook) => {
    setCreateOpen(false);
    setRefreshKey((v) => v + 1);
    navigate(notebookDetailPath(notebook.notebook_id));
  };

  const handleChanged = () => {
    setRefreshKey((v) => v + 1);
  };

  const handleOpenChat = (sessionId: string) => {
    const params = new URLSearchParams({ session_id: sessionId });
    // エージェント画面の composer に Notebook の資料候補を渡す。
    if (notebookId) params.set("notebook_id", notebookId);
    navigate(`${ROUTES.AGENTS}?${params.toString()}`);
  };

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <MasterDetailLayout
        mobileOpen={Boolean(notebookId)}
        onBack={() => navigate(ROUTES.NOTEBOOKS)}
        mobileTitle="Notebook"
        listClassName="h-full w-full min-h-0 border-slate-200 lg:w-[var(--pane-size)]"
        detailClassName="h-full w-full min-w-0 min-h-0 overflow-hidden lg:flex-1"
        detailContentClassName="min-h-0 flex-1 overflow-hidden"
        paneOptions={{
          defaultSize: DEFAULT_LIST_RATIO,
          minSize: 280,
          minOther: 400,
          storageKey: "notebooks",
        }}
        list={
          <NotebookList
            notebooks={notebooks}
            loading={loading}
            error={error}
            statusFilter={statusFilter}
            selectedNotebookId={notebookId ?? null}
            onStatusFilterChange={setStatusFilter}
            onSelect={(notebook) =>
              navigate(notebookDetailPath(notebook.notebook_id))
            }
            onCreate={() => setCreateOpen(true)}
            onReload={() => setRefreshKey((v) => v + 1)}
          />
        }
        detail={
          notebookId ? (
            <NotebookDetailPanel
              notebookId={notebookId}
              onChanged={handleChanged}
              onOpenChat={handleOpenChat}
            />
          ) : (
            <p className="p-6 text-sm text-slate-500">
              一覧からNotebookを選択してください。
            </p>
          )
        }
      />

      {createOpen && (
        <NotebookCreateDialog
          onCreated={handleCreated}
          onClose={() => setCreateOpen(false)}
        />
      )}
    </div>
  );
}
