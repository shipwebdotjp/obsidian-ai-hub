import { useEffect, useMemo, useState } from "react";
import { FilePlus2, FileText, Link2, Plus, Trash2, X } from "lucide-react";
import { createVaultFile } from "../../api/client";
import VaultNoteDetailPanel from "../vault-search/VaultNoteDetailPanel";
import { addNotebookNote, removeNotebookNote } from "./notebookApi";
import VaultNotePicker from "./VaultNotePicker";
import type { Notebook, NotebookNoteItem } from "./types";
import { vaultFileName } from "../../utils/vault";

interface SelectedNote {
  vault_id: string;
  relative_path: string;
}

export interface NotesTabProps {
  notebook: Notebook;
  notes: NotebookNoteItem[];
  onChanged: () => Promise<void> | void;
  notify: (msg: string, kind?: "info" | "error") => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function withMarkdownExtension(filename: string): string {
  return /\.md$/i.test(filename) ? filename : `${filename}.md`;
}

function joinNotePath(directory: string | null, filename: string): string {
  const name = withMarkdownExtension(
    filename.trim().replace(/^\/+/, ""),
  );
  const dir = (directory ?? "").trim().replace(/^\/+/, "").replace(/\/+$/, "");
  return dir ? `${dir}/${name}` : name;
}

export default function NotesTab({
  notebook,
  notes,
  onChanged,
  notify,
}: NotesTabProps) {
  const [selected, setSelected] = useState<SelectedNote | null>(null);
  const [dirty, setDirty] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [filename, setFilename] = useState("");
  const [content, setContent] = useState("");
  const [creating, setCreating] = useState(false);
  const [busyNoteId, setBusyNoteId] = useState<string | null>(null);

  const defaultVaultId = notebook.default_vault_id;
  const linked = useMemo(
    () =>
      notes.map((note) => ({
        vault_id: note.vault_id,
        relative_path: note.relative_path,
      })),
    [notes],
  );

  useEffect(() => {
    setSelected(null);
    setDirty(false);
    setPickerOpen(false);
    setFilename("");
    setContent("");
  }, [notebook.notebook_id]);

  const closeSelected = () => {
    if (
      dirty &&
      !window.confirm("編集中のテキストは破棄されます。プレビューを閉じますか？")
    ) {
      return;
    }
    setDirty(false);
    setSelected(null);
  };

  const handleCreate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (creating) return;
    const trimmed = filename.trim();
    if (!trimmed) {
      notify("ノートのファイル名を入力してください。", "error");
      return;
    }
    if (!defaultVaultId) {
      notify("Notebookの既定Vaultが未設定です。", "error");
      return;
    }
    const relativePath = joinNotePath(notebook.default_note_dir, trimmed);
    setCreating(true);
    try {
      await createVaultFile({
        vault_id: defaultVaultId,
        relative_path: relativePath,
        content,
      });
      try {
        await addNotebookNote(notebook.notebook_id, {
          vault_id: defaultVaultId,
          relative_path: relativePath,
          display_name: vaultFileName(relativePath),
          context_policy: "manual",
        });
      } catch (err) {
        notify(
          `ノートは作成しましたが、Notebookへの関連付けに失敗しました: ${errorMessage(
            err,
            "不明なエラー",
          )}`,
          "error",
        );
        setFilename("");
        setContent("");
        await onChanged();
        return;
      }
      setFilename("");
      setContent("");
      setSelected({ vault_id: defaultVaultId, relative_path: relativePath });
      notify("ノートを作成してNotebookに関連付けました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "ノートの作成に失敗しました。"), "error");
    } finally {
      setCreating(false);
    }
  };

  const handleLinkExisting = async (
    vaultId: string,
    relativePath: string,
  ) => {
    setPickerOpen(false);
    try {
      await addNotebookNote(notebook.notebook_id, {
        vault_id: vaultId,
        relative_path: relativePath,
        display_name: vaultFileName(relativePath),
        context_policy: "manual",
      });
      setSelected({ vault_id: vaultId, relative_path: relativePath });
      notify("VaultノートをNotebookに関連付けました。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "ノートの関連付けに失敗しました。"), "error");
    }
  };

  const handleRemove = async (note: NotebookNoteItem) => {
    if (busyNoteId) return;
    const removedSelected =
      selected !== null &&
      selected.vault_id === note.vault_id &&
      selected.relative_path === note.relative_path;
    if (
      removedSelected &&
      dirty &&
      !window.confirm(
        "編集中のテキストは破棄されます。ノートの関連付けを外しますか？",
      )
    ) {
      return;
    }
    setBusyNoteId(note.notebook_note_id);
    try {
      await removeNotebookNote(notebook.notebook_id, note.notebook_note_id);
      if (removedSelected) {
        setDirty(false);
        setSelected(null);
      }
      notify("ノートの関連付けを外しました。Vaultファイルは残っています。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "ノートの関連付け解除に失敗しました。"), "error");
    } finally {
      setBusyNoteId(null);
    }
  };

  return (
    <div className="@container h-full min-h-0">
      <div className="flex h-full min-h-0 flex-col gap-4 overflow-y-auto p-4 @min-[48rem]:flex-row @min-[48rem]:overflow-hidden">
        <div className="space-y-4 @min-[48rem]:min-h-0 @min-[48rem]:w-72 @min-[48rem]:shrink-0 @min-[48rem]:overflow-y-auto @min-[48rem]:pr-1 @min-[56rem]:w-80">
          <section className="rounded-lg border border-slate-200 bg-white p-3">
            <div className="flex flex-col gap-2">
              <div>
                <h3 className="text-xs font-bold text-slate-700">新規ノートを作成</h3>
                <p className="mt-0.5 text-[10px] text-slate-500">
                  既定Vault「{defaultVaultId ?? "未設定"}」
                  {notebook.default_note_dir
                    ? ` / ${notebook.default_note_dir}`
                    : " / 直下"}
                  にMarkdownを作成して関連付けます。
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPickerOpen(true)}
                data-testid="note-picker-open"
                className="inline-flex cursor-pointer items-center gap-1 self-start rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-700 hover:bg-slate-50"
              >
                <Link2 className="h-3.5 w-3.5" />
                既存ノートを関連付け
              </button>
            </div>

            <form onSubmit={handleCreate} className="mt-3 space-y-2">
              <input
                type="text"
                value={filename}
                onChange={(e) => setFilename(e.target.value)}
                placeholder="ファイル名（例: 講演の筋書き.md）"
                aria-label="新規ノートのファイル名"
                data-testid="note-filename"
                className="w-full rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                rows={3}
                placeholder="初期内容（空でも作成できます）"
                aria-label="新規ノートの内容"
                data-testid="note-content"
                className="w-full rounded border border-slate-300 px-2 py-1 font-mono text-sm focus:outline-none"
              />
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={creating || !defaultVaultId}
                  data-testid="note-create-submit"
                  className="inline-flex cursor-pointer items-center gap-1 rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  <FilePlus2 className="h-3.5 w-3.5" />
                  {creating ? "作成中…" : "作成して関連付け"}
                </button>
              </div>
              {!defaultVaultId && (
                <p className="text-[11px] text-amber-700">
                  既定Vaultが未設定のため新規ノートを作成できません。
                </p>
              )}
            </form>
          </section>

          <section>
            <h3 className="mb-2 text-xs font-bold text-slate-700">
              関連付け済みノート ({notes.length})
            </h3>
            {notes.length === 0 ? (
              <p className="rounded border border-dashed border-slate-200 p-4 text-xs text-slate-500">
                関連付けられたVaultノートはありません。
              </p>
            ) : (
              <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200 bg-white">
                {notes.map((note) => {
                  const isSelected =
                    selected?.vault_id === note.vault_id &&
                    selected?.relative_path === note.relative_path;
                  return (
                    <li
                      key={note.notebook_note_id}
                      data-testid="note-row"
                      className={isSelected ? "bg-slate-100" : ""}
                    >
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() =>
                            setSelected({
                              vault_id: note.vault_id,
                              relative_path: note.relative_path,
                            })
                          }
                          className="flex min-w-0 flex-1 cursor-pointer items-start gap-2 px-3 py-2 text-left text-sm hover:bg-slate-50"
                        >
                          <FileText className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-medium text-slate-800">
                              {note.display_name || vaultFileName(note.relative_path)}
                            </span>
                            <span className="block truncate text-[11px] text-slate-400">
                              {note.vault_id}: {note.relative_path}
                            </span>
                          </span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleRemove(note)}
                          disabled={busyNoteId === note.notebook_note_id}
                          aria-label="ノートの関連付けを外す"
                          data-testid="note-remove"
                          className="mr-2 inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          {notes.length > 0 && (
            <p className="flex items-center gap-1 text-[10px] text-slate-400">
              <Plus className="h-3 w-3" />
              資料本文はVaultファイルとして表示しません。ここに表示されるのはVault上のMarkdownだけです。
            </p>
          )}
        </div>

        {selected ? (
          <section className="flex h-[70vh] min-h-[24rem] shrink-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white @min-[48rem]:h-auto @min-[48rem]:min-h-0 @min-[48rem]:shrink @min-[48rem]:flex-1">
            <div className="flex shrink-0 items-center justify-between border-b border-slate-100 bg-slate-50 px-3 py-2">
              <span className="truncate text-xs font-semibold text-slate-700">
                {vaultFileName(selected.relative_path)}
              </span>
              <button
                type="button"
                onClick={closeSelected}
                aria-label="プレビューを閉じる"
                className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-200"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="min-h-0 flex-1">
              <VaultNoteDetailPanel
                relativePath={selected.relative_path}
                vaultId={selected.vault_id}
                notify={notify}
                editable
                compact
                onDirtyChange={setDirty}
              />
            </div>
          </section>
        ) : (
          <p className="hidden flex-1 items-center justify-center rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500 @min-[48rem]:flex">
            関連付け済みノートを選ぶと、ここで表示・編集できます。
          </p>
        )}

        {pickerOpen && (
          <VaultNotePicker
            defaultVaultId={defaultVaultId}
            linked={linked}
            onSelect={(vaultId, relativePath) => {
              void handleLinkExisting(vaultId, relativePath);
            }}
            onClose={() => setPickerOpen(false)}
          />
        )}
      </div>
    </div>
  );
}
