import { useEffect, useState } from "react";
import { buildObsidianUrl } from "../../utils/vault";
import NotebookLinkDialog from "../notebooks/NotebookLinkDialog";
import VaultMarkdownEditor, { type VaultMarkdownMeta } from "./VaultMarkdownEditor";
import { formatMtime, formatScore } from "./utils";

export interface VaultNoteDetailPanelProps {
  relativePath: string;
  vaultId?: string | null;
  notify: (msg: string, kind?: "info" | "error") => void;
  score?: number;
  chunkIndex?: number | null;
  mtime?: number | null;
  /** 編集ボタンと編集モードを表示する。既定は閲覧専用。 */
  editable?: boolean;
  /** 「詳細」見出しとメタ情報テーブルを省き、本文へ領域を割り当てる。 */
  compact?: boolean;
  /** 保存成功後に一覧などを更新するためのコールバック。 */
  onSaved?: () => void;
  /** 未保存の編集があるかを通知する。 */
  onDirtyChange?: (dirty: boolean) => void;
}

/**
 * 検索結果とファイルエクスプローラーで共用するノートパネル。
 * メタ情報・Obsidian 起動・Notebook 関連付けを担当し、本文の表示と編集は
 * 共通の VaultMarkdownEditor に委ねる。
 */
export default function VaultNoteDetailPanel({
  relativePath,
  vaultId,
  notify,
  score,
  chunkIndex,
  mtime,
  editable = false,
  compact = false,
  onSaved,
  onDirtyChange,
}: VaultNoteDetailPanelProps) {
  const [meta, setMeta] = useState<VaultMarkdownMeta | null>(null);
  const [linkOpen, setLinkOpen] = useState(false);

  useEffect(() => {
    setLinkOpen(false);
    setMeta(null);
  }, [relativePath, vaultId]);

  const handleOpenInObsidian = () => {
    const url = buildObsidianUrl(meta?.vaultName ?? null, relativePath);
    if (!url) {
      notify("Obsidian の vault 名が不明です", "error");
      return;
    }
    window.open(url, "_blank");
  };

  const effectiveVaultId = vaultId ?? meta?.vaultId ?? null;

  const actionButtons = (
    <>
      <button
        type="button"
        onClick={handleOpenInObsidian}
        className="rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700"
      >
        Obsidian で開く
      </button>
      <button
        type="button"
        onClick={() => setLinkOpen(true)}
        disabled={!relativePath || !effectiveVaultId}
        data-testid="notebook-link-open"
        className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50"
      >
        Notebookへ関連付け
      </button>
    </>
  );

  return (
    <div className="flex h-full flex-col overflow-y-auto p-4">
      {!compact && (
        <div className="mb-4 space-y-2">
          <h2 className="text-base font-semibold text-slate-900">詳細</h2>
          <table
            data-testid="vault-note-meta"
            className="w-full text-xs text-slate-600"
          >
            <tbody>
              {score !== undefined && (
                <tr>
                  <td className="pr-3 font-medium w-20">Score</td>
                  <td className="font-mono">{formatScore(score)}</td>
                </tr>
              )}
              {relativePath && (
                <tr>
                  <td className="pr-3 font-medium">Path</td>
                  <td>{relativePath}</td>
                </tr>
              )}
              {chunkIndex !== undefined && chunkIndex !== null && (
                <tr>
                  <td className="pr-3 font-medium">Chunk</td>
                  <td>{chunkIndex}</td>
                </tr>
              )}
              {mtime !== undefined && mtime !== null && (
                <tr>
                  <td className="pr-3 font-medium">Modified</td>
                  <td>{formatMtime(mtime)}</td>
                </tr>
              )}
              {meta?.vaultName && (
                <tr>
                  <td className="pr-3 font-medium">Vault</td>
                  <td>{meta.vaultName}</td>
                </tr>
              )}
            </tbody>
          </table>
          <div className="flex flex-wrap items-center gap-2">
            {actionButtons}
          </div>
        </div>
      )}
      <div
        className={`flex-1 flex flex-col min-h-0${compact ? "" : " mt-4"}`}
      >
        <VaultMarkdownEditor
          relativePath={relativePath}
          vaultId={vaultId}
          notify={notify}
          editable={editable}
          headerActions={
            compact ? (
              <div
                role="group"
                aria-label={
                  relativePath ? `${relativePath} の操作` : "ノートの操作"
                }
                className="flex flex-wrap items-center gap-2"
              >
                {actionButtons}
              </div>
            ) : undefined
          }
          onMetaChange={setMeta}
          onSaved={onSaved}
          onDirtyChange={onDirtyChange}
        />
      </div>
      {linkOpen && (
        <NotebookLinkDialog
          vaultId={effectiveVaultId}
          relativePath={relativePath}
          onClose={() => setLinkOpen(false)}
          notify={notify}
        />
      )}
    </div>
  );
}
