import { useEffect, useState } from "react";
import { createNotebook } from "./notebookApi";
import type { Notebook } from "./types";
import { useVaults, vaultLabel } from "../../hooks/useVaults";

export interface NotebookCreateDialogProps {
  onCreated: (notebook: Notebook) => void;
  onClose: () => void;
}

export default function NotebookCreateDialog({
  onCreated,
  onClose,
}: NotebookCreateDialogProps) {
  const { vaults, primary, error: vaultsError } = useVaults();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [defaultVaultId, setDefaultVaultId] = useState("");
  const [defaultNoteDir, setDefaultNoteDir] = useState("");
  const [vaultTouched, setVaultTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!vaultTouched && primary) {
      setDefaultVaultId(primary.vault_id);
    }
  }, [primary, vaultTouched]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (saving) return;
    if (!name.trim()) {
      setError("Notebook名を入力してください。");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await createNotebook({
        name: name.trim(),
        description: description.trim() || undefined,
        default_vault_id: defaultVaultId || null,
        default_note_dir: defaultNoteDir.trim() || null,
      });
      onCreated(res.notebook);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Notebookの作成に失敗しました。");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Notebookを作成"
    >
      <form
        onSubmit={handleSubmit}
        className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl"
      >
        <div className="flex shrink-0 items-center justify-between border-b border-slate-100 bg-slate-50 p-4">
          <h3 className="text-sm font-bold text-slate-900">Notebookを作成</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="閉じる"
            className="cursor-pointer rounded px-2 py-1 text-sm text-slate-500 hover:bg-slate-200"
          >
            ✕
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4 text-xs">
          {error && (
            <div className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-700">
              {error}
            </div>
          )}
          {vaultsError && (
            <div className="rounded border border-amber-200 bg-amber-50 p-2 text-amber-700">
              Vault一覧の取得に失敗したため、既定Vaultを選択できません。
            </div>
          )}

          <label className="block">
            <span className="mb-1 block font-semibold text-slate-600">名前</span>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              data-testid="notebook-create-name"
              className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus:outline-none"
            />
          </label>

          <label className="block">
            <span className="mb-1 block font-semibold text-slate-600">説明</span>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              data-testid="notebook-create-description"
              className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus:outline-none"
            />
          </label>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block font-semibold text-slate-600">既定Vault</span>
              <select
                value={defaultVaultId}
                onChange={(e) => {
                  setVaultTouched(true);
                  setDefaultVaultId(e.target.value);
                }}
                data-testid="notebook-create-vault"
                className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1.5 text-sm focus:outline-none"
              >
                <option value="">未設定</option>
                {(vaults ?? []).map((v) => (
                  <option key={v.vault_id} value={v.vault_id}>
                    {vaultLabel(v)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block font-semibold text-slate-600">ノート作成先ディレクトリ</span>
              <input
                type="text"
                value={defaultNoteDir}
                onChange={(e) => setDefaultNoteDir(e.target.value)}
                placeholder="例: Notebooks/講演"
                data-testid="notebook-create-dir"
                className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm focus:outline-none"
              />
            </label>
          </div>
          <p className="text-[11px] text-slate-500">
            作成してもVaultにはフォルダやファイルを作成しません。新規ノートはこの画面から明示的に作るときだけ保存されます。
          </p>
        </div>

        <div className="flex shrink-0 justify-end gap-2 border-t border-slate-100 bg-slate-50 p-4">
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
          >
            キャンセル
          </button>
          <button
            type="submit"
            disabled={saving}
            data-testid="notebook-create-submit"
            className="cursor-pointer rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? "作成中…" : "作成"}
          </button>
        </div>
      </form>
    </div>
  );
}
