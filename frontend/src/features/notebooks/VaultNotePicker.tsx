import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { FileText, RefreshCw, Search, X } from "lucide-react";
import { listVaultFiles } from "../../api/client";
import type { VaultFileListItem } from "../../api/types";
import { useVaults, vaultLabel } from "../../hooks/useVaults";
import {
  filterVaultFilesByName,
  formatVaultFileSize,
  vaultFileDirectory,
  vaultFileName,
} from "../../utils/vault";

export interface VaultNotePickerProps {
  defaultVaultId?: string | null;
  linked?: { vault_id: string; relative_path: string }[];
  onSelect: (vaultId: string, relativePath: string) => void;
  onClose: () => void;
}

/**
 * Notebook に既存 Vault ノートを関連付けるためのピッカー。
 *
 * Agent chat の `AgentVaultFilePicker` と同じ `listVaultFiles` / Vault 一覧
 * を使うが、Notebook のノート関連付けは件数上限がなく、選択は即時に関連付け
 * へ渡すため、この画面専用の軽量モーダルにしている。
 */
export default function VaultNotePicker({
  defaultVaultId,
  linked = [],
  onSelect,
  onClose,
}: VaultNotePickerProps) {
  const { vaults, primary, error: vaultsError } = useVaults();
  const [vaultId, setVaultId] = useState(defaultVaultId ?? "");
  const [touched, setTouched] = useState(false);
  const [query, setQuery] = useState("");
  const [files, setFiles] = useState<VaultFileListItem[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (touched || vaultId) return;
    const fallback = primary?.vault_id ?? vaults?.[0]?.vault_id;
    if (fallback) setVaultId(fallback);
  }, [primary, touched, vaultId, vaults]);

  useEffect(() => {
    if (!vaultId) {
      setFiles([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    listVaultFiles(vaultId)
      .then((res) => {
        if (!cancelled) setFiles(res.items);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            err instanceof Error && err.message
              ? err.message
              : "ファイル一覧の取得に失敗しました。",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [vaultId, reloadKey]);

  const linkedPaths = useMemo(
    () => new Set(linked.map((n) => `${n.vault_id}:${n.relative_path}`)),
    [linked],
  );
  const visible = useMemo(
    () => (files ? filterVaultFilesByName(files, query) : []),
    [files, query],
  );

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Vaultノートを関連付ける"
    >
      <div className="flex max-h-[85vh] w-full max-w-xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
        <div className="flex shrink-0 items-center justify-between border-b border-slate-100 bg-slate-50 p-3">
          <h3 className="text-sm font-bold text-slate-900">Vaultノートを関連付ける</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="閉じる"
            className="cursor-pointer rounded px-2 py-1 text-sm text-slate-500 hover:bg-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-100 p-3">
          <select
            value={vaultId}
            onChange={(e) => {
              setTouched(true);
              setVaultId(e.target.value);
            }}
            aria-label="Vault"
            disabled={!vaults || vaults.length === 0}
            className="max-w-40 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-50"
          >
            {!vaultId && <option value="">Vaultを選択</option>}
            {(vaults ?? []).map((v) => (
              <option key={v.vault_id} value={v.vault_id}>
                {vaultLabel(v)}
              </option>
            ))}
          </select>
          <div className="flex min-w-0 flex-1 items-center gap-1 rounded border border-slate-300 px-2 py-1">
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="ファイル名で絞り込み"
              aria-label="ファイル名フィルター"
              className="min-w-0 flex-1 bg-transparent text-sm focus:outline-none"
            />
          </div>
          <button
            type="button"
            onClick={() => setReloadKey((v) => v + 1)}
            aria-label="再読み込み"
            className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-slate-100"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>

        {vaultsError && (
          <p className="border-b border-amber-100 bg-amber-50 px-3 py-2 text-xs text-amber-700">
            Vault一覧の取得に失敗しました。
          </p>
        )}
        {error && (
          <p className="border-b border-rose-100 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </p>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto">
          {loading && !files && (
            <p className="p-4 text-xs text-slate-500">ファイル一覧を読み込み中…</p>
          )}
          {!loading && files && visible.length === 0 && (
            <p className="p-4 text-xs text-slate-500">該当するファイルはありません。</p>
          )}
          <ul className="divide-y divide-slate-100">
            {visible.map((file) => {
              const already = linkedPaths.has(`${vaultId}:${file.relative_path}`);
              return (
                <li key={file.relative_path}>
                  <button
                    type="button"
                    disabled={already}
                    onClick={() => onSelect(vaultId, file.relative_path)}
                    data-testid="vault-note-picker-row"
                    className="flex w-full cursor-pointer items-start gap-2 px-3 py-2 text-left text-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <FileText className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium text-slate-800">
                        {vaultFileName(file.relative_path)}
                      </span>
                      {vaultFileDirectory(file.relative_path) && (
                        <span className="block truncate text-[11px] text-slate-400">
                          {vaultFileDirectory(file.relative_path)}
                        </span>
                      )}
                    </span>
                    <span className="shrink-0 text-[10px] text-slate-400">
                      {already ? "関連付け済み" : formatVaultFileSize(file.size)}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </div>,
    document.body,
  );
}
