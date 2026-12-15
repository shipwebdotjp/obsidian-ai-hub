import { useEffect, useMemo, useState } from "react";
import { FilePlus2, FileText, Link2, Trash2, X } from "lucide-react";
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
  /** 狭幅時はツールバーの操作をアイコンのみにし、高さを抑える。 */
  isNarrow?: boolean;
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

function noteKey(note: SelectedNote): string {
  return `${note.vault_id}\u0000${note.relative_path}`;
}

export default function NotesTab({
  notebook,
  notes,
  onChanged,
  notify,
  isNarrow = false,
}: NotesTabProps) {
  const [selected, setSelected] = useState<SelectedNote | null>(null);
  const [dirty, setDirty] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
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

  const selectedNoteItem = useMemo(
    () =>
      selected === null
        ? undefined
        : notes.find(
            (note) =>
              note.vault_id === selected.vault_id &&
              note.relative_path === selected.relative_path,
          ),
    [notes, selected],
  );

  // Notebook 切替時は先頭ノートを自動選択し、フォーム類を閉じる。
  useEffect(() => {
    setDirty(false);
    setPickerOpen(false);
    setCreateOpen(false);
    setFilename("");
    setContent("");
    const first = notes[0];
    setSelected(
      first
        ? { vault_id: first.vault_id, relative_path: first.relative_path }
        : null,
    );
    // notes は Notebook 切替直後の表示対象。意図的に notebook_id のみを依存にする。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notebook.notebook_id]);

  const confirmDiscardIfDirty = (action: string): boolean => {
    if (!dirty) return true;
    return window.confirm(
      `編集中のテキストは破棄されます。${action}ますか？`,
    );
  };

  const selectNote = (
    next: SelectedNote | null,
    action: string = "ノートを切り替え",
  ) => {
    const currentKey = selected ? noteKey(selected) : null;
    const nextKey = next ? noteKey(next) : null;
    if (currentKey === nextKey) return;
    if (!confirmDiscardIfDirty(action)) return;
    setDirty(false);
    setSelected(next);
  };

  const closeSelected = () => selectNote(null, "プレビューを閉じ");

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
    if (selected && !confirmDiscardIfDirty("ノートを切り替え")) return;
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
        setCreateOpen(false);
        await onChanged();
        return;
      }
      setFilename("");
      setContent("");
      setCreateOpen(false);
      setDirty(false);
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
    if (selected && !confirmDiscardIfDirty("ノートを切り替え")) {
      setPickerOpen(false);
      return;
    }
    setPickerOpen(false);
    try {
      await addNotebookNote(notebook.notebook_id, {
        vault_id: vaultId,
        relative_path: relativePath,
        display_name: vaultFileName(relativePath),
        context_policy: "manual",
      });
      setDirty(false);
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
    if (removedSelected && !confirmDiscardIfDirty("ノートの関連付けを外し")) {
      return;
    }
    setBusyNoteId(note.notebook_note_id);
    try {
      await removeNotebookNote(notebook.notebook_id, note.notebook_note_id);
      if (removedSelected) {
        setDirty(false);
        const next = notes.find(
          (candidate) => candidate.notebook_note_id !== note.notebook_note_id,
        );
        setSelected(
          next
            ? { vault_id: next.vault_id, relative_path: next.relative_path }
            : null,
        );
      }
      notify("ノートの関連付けを外しました。Vaultファイルは残っています。", "info");
      await onChanged();
    } catch (err) {
      notify(errorMessage(err, "ノートの関連付け解除に失敗しました。"), "error");
    } finally {
      setBusyNoteId(null);
    }
  };

  const toolbarButtonClassName = `inline-flex shrink-0 cursor-pointer items-center justify-center rounded border border-slate-300 bg-white text-[11px] text-slate-700 hover:bg-slate-50 ${
    isNarrow ? "h-9 w-9" : "gap-1 px-2 py-1"
  }`;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-200 bg-white px-3 py-2">
        <FileText className="h-4 w-4 shrink-0 text-slate-400" />
        <select
          value={selected ? noteKey(selected) : ""}
          onChange={(event) => {
            const value = event.target.value;
            if (!value) {
              selectNote(null);
              return;
            }
            const note = notes.find(
              (candidate) =>
                noteKey(candidate) === value,
            );
            if (note) {
              selectNote({
                vault_id: note.vault_id,
                relative_path: note.relative_path,
              });
            }
          }}
          aria-label="ノート選択"
          data-testid="note-select"
          disabled={notes.length === 0}
          className="min-w-0 flex-1 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-sm focus:outline-none disabled:opacity-50 sm:max-w-sm"
        >
          <option value="">
            {notes.length === 0 ? "ノートはありません" : "ノートを選択"}
          </option>
          {notes.map((note) => (
            <option key={note.notebook_note_id} value={noteKey(note)}>
              {note.display_name || vaultFileName(note.relative_path)}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => setPickerOpen(true)}
          aria-label={isNarrow ? "既存を関連付け" : undefined}
          title={isNarrow ? "既存を関連付け" : undefined}
          data-testid="note-picker-open"
          className={toolbarButtonClassName}
        >
          <Link2 className="h-3.5 w-3.5" />
          {!isNarrow && "既存を関連付け"}
        </button>
        <button
          type="button"
          onClick={() => setCreateOpen((open) => !open)}
          aria-expanded={createOpen}
          aria-label={isNarrow ? "新規ノート" : undefined}
          title={isNarrow ? "新規ノート" : undefined}
          data-testid="note-create-toggle"
          className={toolbarButtonClassName}
        >
          <FilePlus2 className="h-3.5 w-3.5" />
          {!isNarrow && "新規ノート"}
        </button>
        {selectedNoteItem && (
          <button
            type="button"
            onClick={() => void handleRemove(selectedNoteItem)}
            disabled={busyNoteId === selectedNoteItem.notebook_note_id}
            aria-label="ノートの関連付けを外す"
            data-testid="note-remove"
            className={`inline-flex shrink-0 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50 ${
              isNarrow ? "h-9 w-9" : "h-6 w-6"
            }`}
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {createOpen && (
        <section className="shrink-0 border-b border-slate-200 bg-white px-3 py-3">
          <h3 className="text-xs font-bold text-slate-700">新規ノートを作成</h3>
          <p className="mt-0.5 text-[10px] text-slate-500">
            既定Vault「{defaultVaultId ?? "未設定"}」
            {notebook.default_note_dir
              ? ` / ${notebook.default_note_dir}`
              : " / 直下"}
            にMarkdownを作成して関連付けます。
          </p>
          <form onSubmit={handleCreate} className="mt-3 space-y-2">
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                type="text"
                value={filename}
                onChange={(e) => setFilename(e.target.value)}
                placeholder="ファイル名（例: 講演の筋書き.md）"
                aria-label="新規ノートのファイル名"
                data-testid="note-filename"
                className="min-w-0 flex-1 rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none"
              />
              <button
                type="submit"
                disabled={creating || !defaultVaultId}
                data-testid="note-create-submit"
                className="inline-flex shrink-0 cursor-pointer items-center justify-center gap-1 rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
              >
                <FilePlus2 className="h-3.5 w-3.5" />
                {creating ? "作成中…" : "作成して関連付け"}
              </button>
            </div>
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              rows={3}
              placeholder="初期内容（空でも作成できます）"
              aria-label="新規ノートの内容"
              data-testid="note-content"
              className="w-full rounded border border-slate-300 px-2 py-1 font-mono text-sm focus:outline-none"
            />
            {!defaultVaultId && (
              <p className="text-[11px] text-amber-700">
                既定Vaultが未設定のため新規ノートを作成できません。
              </p>
            )}
          </form>
        </section>
      )}

      {selected ? (
        <section className="flex min-h-0 flex-1 flex-col overflow-hidden bg-white">
          <div className="flex shrink-0 items-center justify-between border-b border-slate-100 bg-slate-50 px-3 py-2">
            <span className="truncate text-xs font-semibold text-slate-700">
              {vaultFileName(selected.relative_path)}
              <span className="ml-2 font-normal text-slate-400">
                {selected.vault_id}: {selected.relative_path}
              </span>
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
        <p className="flex flex-1 items-center justify-center p-6 text-center text-xs text-slate-500">
          {notes.length === 0
            ? "関連付けられたVaultノートはありません。「既存を関連付け」または「新規ノート」から追加してください。"
            : "ノートを選択すると、ここで表示・編集できます。"}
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
  );
}
