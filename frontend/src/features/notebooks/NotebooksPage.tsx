import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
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
    // 詳細表示中は一覧を描画しないため、一覧の取得も行わない。
    if (notebookId) return;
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
  }, [statusFilter, refreshKey, notebookId]);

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

  const handleOpenChatInAgents = (sessionId: string) => {
    const params = new URLSearchParams({ session_id: sessionId });
    // エージェント画面の composer に Notebook の資料候補を渡す。
    if (notebookId) params.set("notebook_id", notebookId);
    navigate(`${ROUTES.AGENTS}?${params.toString()}`);
  };

  if (notebookId) {
    return (
      <div className="h-full min-h-0 bg-slate-50">
        <NotebookDetailPanel
          notebookId={notebookId}
          onChanged={handleChanged}
          onOpenChatInAgents={handleOpenChatInAgents}
          onBack={() => navigate(ROUTES.NOTEBOOKS)}
        />
      </div>
    );
  }

  return (
    <div className="h-full min-h-0 overflow-y-auto bg-slate-50">
      <div className="mx-auto h-full min-h-0 w-full max-w-3xl border-x border-slate-200">
        <NotebookList
          notebooks={notebooks}
          loading={loading}
          error={error}
          statusFilter={statusFilter}
          selectedNotebookId={null}
          onStatusFilterChange={setStatusFilter}
          onSelect={(notebook) =>
            navigate(notebookDetailPath(notebook.notebook_id))
          }
          onCreate={() => setCreateOpen(true)}
          onReload={() => setRefreshKey((v) => v + 1)}
        />
      </div>

      {createOpen && (
        <NotebookCreateDialog
          onCreated={handleCreated}
          onClose={() => setCreateOpen(false)}
        />
      )}
    </div>
  );
}
