import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { vaultFileName } from "../../utils/vault";
import { addNotebookNote, listNotebooks } from "./notebookApi";
import type { Notebook } from "./types";

export interface NotebookLinkDialogProps {
  vaultId: string | null;
  relativePath: string;
  onClose: () => void;
  notify: (msg: string, kind?: "info" | "error") => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/**
 * Vault ノートを既存 Notebook へ関連付けるダイアログ。
 *
 * Vault 検索結果・Explorer のノート表示から開く。Notebook 側のノートタブと
 * 同じ `POST /api/v1/notebooks/{id}/notes` 契約だけを使う。
 */
export default function NotebookLinkDialog({
  vaultId,
  relativePath,
  onClose,
  notify,
}: NotebookLinkDialogProps) {
  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notebookId, setNotebookId] = useState("");
  const [displayName, setDisplayName] = useState(() => vaultFileName(relativePath));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    listNotebooks({ status: "active" })
      .then((res) => {
        if (cancelled) return;
        setNotebooks(res.items);
        setNotebookId(res.items[0]?.notebook_id ?? "");
      })
      .catch((err) => {
        if (!cancelled) {
          setError(errorMessage(err, "Notebook一覧の取得に失敗しました。"));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (saving) return;
    if (!vaultId) {
      setError("Vaultが特定できないため関連付けできません。");
      return;
    }
    if (!notebookId) {
      setError("関連付け先のNotebookを選択してください。");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await addNotebookNote(notebookId, {
        vault_id: vaultId,
        relative_path: relativePath,
        display_name: displayName.trim() || vaultFileName(relativePath),
        context_policy: "manual",
      });
      notify("VaultノートをNotebookに関連付けました。", "info");
      onClose();
    } catch (err) {
      setError(errorMessage(err, "Notebookへの関連付けに失敗しました。"));
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Notebookへ関連付け"
      data-testid="notebook-link-dialog"
    >
      <form
        onSubmit={handleSubmit}
        className="flex w-full max-w-md flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl"
      >
        <div className="flex shrink-0 items-center justify-between border-b border-slate-100 bg-slate-50 p-3">
          <h3 className="text-sm font-bold text-slate-900">Notebookへ関連付け</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="閉じる"
            className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 p-4 text-xs">
          <div className="rounded border border-slate-200 bg-slate-50 p-2">
            <p className="truncate font-mono text-[11px] text-slate-700">
              {relativePath}
            </p>
            <p className="mt-0.5 text-[10px] text-slate-400">
              Vault: {vaultId ?? "不明"}
            </p>
          </div>

          {error && (
            <p className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-700">
              {error}
            </p>
          )}
          {loading ? (
            <p className="text-slate-500">Notebook一覧を読み込み中…</p>
          ) : notebooks.length === 0 ? (
            <p className="rounded border border-dashed border-slate-200 p-3 text-slate-500">
              有効なNotebookがありません。先にNotebookを作成してください。
            </p>
          ) : (
            <>
              <label className="block">
                <span className="mb-1 block font-semibold text-slate-600">
                  関連付け先Notebook
                </span>
                <select
                  value={notebookId}
                  onChange={(e) => setNotebookId(e.target.value)}
                  data-testid="notebook-link-select"
                  className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1.5 text-sm focus:outline-none"
                >
                  {notebooks.map((notebook) => (
                    <option key={notebook.notebook_id} value={notebook.notebook_id}>
                      {notebook.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="mb-1 block font-semibold text-slate-600">
                  表示名
                </span>
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  data-testid="notebook-link-display-name"
                  className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus:outline-none"
                />
              </label>
            </>
          )}
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-slate-100 bg-slate-50 p-3">
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
          >
            キャンセル
          </button>
          <button
            type="submit"
            disabled={saving || loading || notebooks.length === 0 || !vaultId}
            data-testid="notebook-link-submit"
            className="cursor-pointer rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? "関連付け中…" : "関連付ける"}
          </button>
        </div>
      </form>
    </div>,
    document.body,
  );
}
