import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { FilePlus2, Pencil, RefreshCw } from "lucide-react";
import {
  createVaultFile,
  getVaultFile,
  saveVaultFile,
} from "../../api/client";
import MarkdownPreview from "../../components/MarkdownPreview";
import { parseNoteContent } from "../../utils/vault";

export interface VaultMarkdownMeta {
  vaultId: string | null;
  vaultName: string | null;
  revision: string | null;
}

export interface VaultMarkdownEditorProps {
  relativePath: string;
  vaultId?: string | null;
  notify: (msg: string, kind?: "info" | "error") => void;
  /** 編集ボタンと編集モードを表示する。既定は閲覧専用。 */
  editable?: boolean;
  /** 編集ボタンと同じ行に並べる呼び出し元の操作ボタン。 */
  headerActions?: ReactNode;
  onMetaChange?: (meta: VaultMarkdownMeta) => void;
  onSaved?: () => void;
  /** 未保存の編集があるかを通知する。 */
  onDirtyChange?: (dirty: boolean) => void;
}

type Mode = "view" | "edit";

interface DraftEntry {
  content: string;
  revision: string | null;
}

function errorStatus(err: unknown): number | null {
  if (typeof err === "object" && err !== null && "status" in err) {
    const status = (err as { status?: unknown }).status;
    return typeof status === "number" ? status : null;
  }
  return null;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function revisionOrNull(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

/**
 * Vault Markdown の共通ビューアー兼エディター。
 *
 * 取得した revision を保持し、保存時に expected_revision として送る。
 * 409 では上書きせず、再読込か下書き保持を利用者に選ばせる。
 */
export default function VaultMarkdownEditor({
  relativePath,
  vaultId,
  notify,
  editable = false,
  headerActions,
  onMetaChange,
  onSaved,
  onDirtyChange,
}: VaultMarkdownEditorProps) {
  const [content, setContent] = useState("");
  const [draft, setDraft] = useState("");
  const [revision, setRevision] = useState<string | null>(null);
  const [vaultName, setVaultName] = useState<string | null>(null);
  const [resolvedVaultId, setResolvedVaultId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("view");
  const [saving, setSaving] = useState(false);
  const [creating, setCreating] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const [heldDraft, setHeldDraft] = useState<string | null>(null);
  const [heldDraftRevision, setHeldDraftRevision] = useState<string | null>(null);
  const [overwriteNotice, setOverwriteNotice] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  const documentKey = `${vaultId ?? ""}:${relativePath}`;
  const draftsRef = useRef(new Map<string, DraftEntry>());
  const previousKeyRef = useRef(documentKey);
  const documentKeyRef = useRef(documentKey);
  const modeRef = useRef(mode);
  const draftRef = useRef(draft);
  const contentRef = useRef(content);
  const revisionRef = useRef(revision);
  const editableRef = useRef(editable);
  const onMetaChangeRef = useRef(onMetaChange);
  const onDirtyChangeRef = useRef(onDirtyChange);

  useLayoutEffect(() => {
    documentKeyRef.current = documentKey;
    modeRef.current = mode;
    draftRef.current = draft;
    contentRef.current = content;
    revisionRef.current = revision;
    editableRef.current = editable;
    onMetaChangeRef.current = onMetaChange;
    onDirtyChangeRef.current = onDirtyChange;
  });

  // 対象ノートが変わったら編集状態を持ち越さない。編集中の未保存テキストは
  // パスごとに保持し、同じノートに戻ったときに下書きとして復元できるようにする。
  useEffect(() => {
    const previousKey = previousKeyRef.current;
    if (
      previousKey !== documentKey &&
      modeRef.current === "edit" &&
      draftRef.current !== contentRef.current
    ) {
      draftsRef.current.set(previousKey, {
        content: draftRef.current,
        revision: revisionRef.current,
      });
    }
    previousKeyRef.current = documentKey;
    setMode("view");
    setDraft("");
    setSaveError(null);
    setConflict(null);
    setMissing(false);
    setHeldDraft(null);
    setHeldDraftRevision(null);
    setOverwriteNotice(false);
    setSaving(false);
    setCreating(false);
  }, [documentKey]);

  useEffect(() => {
    if (!relativePath) {
      setContent("");
      setVaultName(null);
      setResolvedVaultId(null);
      setRevision(null);
      setLoadError("相対パスが不足しているため、ノートの全文を取得できません");
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setLoadError(null);
    setContent("");
    setVaultName(null);
    setResolvedVaultId(null);
    setRevision(null);

    getVaultFile(relativePath, vaultId ?? null, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setContent(res.content);
        setVaultName(res.vault_name ?? null);
        setResolvedVaultId(res.vault_id ?? vaultId ?? null);
        setRevision(revisionOrNull(res.revision));        const storedDraft = draftsRef.current.get(documentKey);
        if (storedDraft !== undefined) {
          draftsRef.current.delete(documentKey);
          setHeldDraft(storedDraft.content);
          setHeldDraftRevision(storedDraft.revision);
        }
      })
      .catch((err) => {
        if ((err instanceof DOMException && err.name === "AbortError") || controller.signal.aborted) {
          return;
        }
        if (errorStatus(err) === 404) {
          // 外部で削除済み。閲覧専用の呼び出し元ではエラーに留め、
          // 編集可能な画面だけ新規作成の導線を出す。
          const storedDraft = draftsRef.current.get(documentKey);
          if (!editableRef.current) {
            setContent("");
            setMode("view");
            setMissing(false);
            setLoadError("このノートは外部で削除されています");
            return;
          }
          if (storedDraft !== undefined) {
            draftsRef.current.delete(documentKey);
            setDraft(storedDraft.content);
            setHeldDraftRevision(storedDraft.revision);
          }
          setContent("");
          setMode("edit");
          setMissing(true);
          setLoadError(null);
          return;
        }
        setLoadError(err instanceof Error && err.message ? err.message : "ノートの取得に失敗しました");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [relativePath, vaultId, reloadKey]);

  useEffect(() => {
    onMetaChangeRef.current?.({ vaultId: resolvedVaultId, vaultName, revision });
  }, [resolvedVaultId, vaultName, revision]);

  useEffect(() => {
    onDirtyChangeRef.current?.(mode === "edit" && draft !== content);
  }, [mode, draft, content]);

  const reload = () => setReloadKey((key) => key + 1);

  const startEdit = () => {
    if (revision === null) {
      notify("revision を取得できないため、このノートを編集できません。", "error");
      return;
    }
    setDraft(content);
    setSaveError(null);
    setConflict(null);
    setMissing(false);
    setOverwriteNotice(false);
    setMode("edit");
  };

  const cancelEdit = () => {
    setDraft("");
    setSaveError(null);
    setConflict(null);
    setMissing(false);
    setOverwriteNotice(false);
    setMode("view");
  };

  const reloadLatest = () => {
    setDraft("");
    setHeldDraft(null);
    setHeldDraftRevision(null);
    setConflict(null);
    setMissing(false);
    setSaveError(null);
    setOverwriteNotice(false);
    setMode("view");
    reload();
  };

  // 削除済みノートの再確認では、入力中の本文を消さずにそのまま残す。
  const reloadMissing = () => {
    setMissing(false);
    setSaveError(null);
    reload();
  };

  const keepDraft = () => {
    setHeldDraft(draft);
    setHeldDraftRevision(revision);
    setDraft("");
    setConflict(null);
    setMissing(false);
    setMode("view");
    reload();
  };

  const restoreDraft = () => {
    if (heldDraft === null) return;
    setDraft(heldDraft);
    setHeldDraft(null);
    setSaveError(null);
    setMissing(false);
    setOverwriteNotice(
      heldDraftRevision !== null && heldDraftRevision !== revision,
    );
    setMode("edit");
  };

  const handleSave = async () => {
    if (saving || revision === null) return;
    const requestKey = documentKey;
    const expectedRevision = revision;
    const targetVaultId = resolvedVaultId;
    const nextContent = draft;
    setSaving(true);
    setSaveError(null);
    setConflict(null);
    setMissing(false);
    try {
      const res = await saveVaultFile({
        ...(targetVaultId ? { vault_id: targetVaultId } : {}),
        path: relativePath,
        content: nextContent,
        expected_revision: expectedRevision,
      });
      if (documentKeyRef.current !== requestKey) return;
      draftsRef.current.delete(requestKey);
      setContent(nextContent);
      setRevision(revisionOrNull(res.revision));
      setDraft("");
      setHeldDraft(null);
      setHeldDraftRevision(null);
      setOverwriteNotice(false);
      if (res.vault_id) setResolvedVaultId(res.vault_id);
      setMode("view");
      notify("ノートを保存しました。", "info");
      onSaved?.();
    } catch (err) {
      if (documentKeyRef.current !== requestKey) return;
      const status = errorStatus(err);
      if (status === 409) {
        setConflict("他の場所でこのノートが変更されています。上書きしていません。");
        notify("他の場所で変更されています。上書きしていません。", "error");
      } else if (status === 404) {
        setMissing(true);
        notify("ノートが外部で削除されています。", "error");
      } else {
        setSaveError(errorMessage(err, "保存に失敗しました。"));
      }
    } finally {
      if (documentKeyRef.current === requestKey) {
        setSaving(false);
      }
    }
  };

  const handleCreate = async () => {
    if (creating) return;
    const requestKey = documentKey;
    const targetVaultId = resolvedVaultId ?? vaultId ?? null;
    if (!targetVaultId) {
      setSaveError("Vaultが不明なため、ノートを新規作成できません。");
      return;
    }
    const nextContent = draft;
    setCreating(true);
    setSaveError(null);
    try {
      const res = await createVaultFile({
        vault_id: targetVaultId,
        relative_path: relativePath,
        content: nextContent,
      });
      if (documentKeyRef.current !== requestKey) return;
      draftsRef.current.delete(requestKey);
      setContent(nextContent);
      setRevision(revisionOrNull(res.revision));
      setResolvedVaultId(res.vault_id);
      setDraft("");
      setHeldDraft(null);
      setHeldDraftRevision(null);
      setOverwriteNotice(false);
      setMissing(false);
      setMode("view");
      notify("ノートを新規作成しました。", "info");
      onSaved?.();
    } catch (err) {
      if (documentKeyRef.current !== requestKey) return;
      if (errorStatus(err) === 409) {
        setMissing(false);
        setConflict("他の場所でこのノートが再作成されています。上書きしていません。");
      } else {
        setSaveError(errorMessage(err, "ノートの新規作成に失敗しました。"));
      }
    } finally {
      if (documentKeyRef.current === requestKey) {
        setCreating(false);
      }
    }
  };

  const { frontmatter, body } = parseNoteContent(content);
  const saveBlocked =
    saving || creating || conflict !== null || missing || revision === null;
  const canEdit =
    editable && revision !== null && mode === "view" && !loading && !loadError;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {(headerActions || canEdit) && (
        <div
          className={`mb-2 flex flex-wrap items-center gap-2 ${
            headerActions ? "justify-between" : "justify-end"
          }`}
        >
          {headerActions && <div className="min-w-0">{headerActions}</div>}
          {canEdit && (
            <button
              type="button"
              onClick={startEdit}
              data-testid="vault-editor-edit"
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700"
            >
              <Pencil className="h-3.5 w-3.5" />
              編集
            </button>
          )}
        </div>
      )}

      {heldDraft !== null && mode === "view" && !loading && (
        <div
          data-testid="vault-editor-held-draft"
          className="mb-2 rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800"
        >
          <p>保存しなかったテキストを下書きとして保持しています。</p>
          <div className="mt-1 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={restoreDraft}
              data-testid="vault-editor-restore-draft"
              className="cursor-pointer rounded border border-amber-300 bg-white px-2 py-0.5 text-[11px] text-amber-900 hover:bg-amber-100"
            >
              下書きを編集に戻す
            </button>
            <button
              type="button"
              onClick={() => setHeldDraft(null)}
              className="cursor-pointer rounded px-2 py-0.5 text-[11px] text-amber-800 hover:bg-amber-100"
            >
              下書きを破棄
            </button>
          </div>
        </div>
      )}

      {loading && (
        <div className="p-4 rounded border border-slate-200 bg-slate-50 text-sm text-slate-500 animate-pulse">
          読み込み中…
        </div>
      )}

      {!loading && loadError && (
        <div className="rounded border border-red-200 bg-red-50 p-4 text-sm text-red-600">
          <p>{loadError}</p>
          {relativePath && (
            <button
              type="button"
              onClick={reload}
              data-testid="vault-editor-load-retry"
              className="mt-2 inline-flex cursor-pointer items-center gap-1 rounded border border-red-300 bg-white px-2 py-1 text-xs text-red-700 hover:bg-red-100"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              再読込
            </button>
          )}
        </div>
      )}

      {!loading && !loadError && mode === "view" && (
        <div
          role="region"
          aria-label="Markdown本文"
          tabIndex={0}
          className="flex-1 overflow-y-auto text-sm leading-relaxed text-slate-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-slate-400"
        >
          {frontmatter && (
            <pre className="mb-4 whitespace-pre-wrap break-words rounded border border-slate-200 bg-slate-50 p-3 text-xs font-mono text-slate-700">
              {frontmatter}
            </pre>
          )}
          <MarkdownPreview content={body} />
        </div>
      )}

      {!loading && !loadError && mode === "edit" && (
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
          {conflict && (
            <div
              role="alert"
              data-testid="vault-editor-conflict"
              className="rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"
            >
              <p>{conflict}</p>
              <div className="mt-1 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={reloadLatest}
                  data-testid="vault-editor-conflict-reload"
                  className="inline-flex cursor-pointer items-center gap-1 rounded border border-amber-300 bg-white px-2 py-0.5 text-[11px] text-amber-900 hover:bg-amber-100"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  最新を読み込む
                </button>
                <button
                  type="button"
                  onClick={keepDraft}
                  data-testid="vault-editor-conflict-keep-draft"
                  className="cursor-pointer rounded border border-amber-300 bg-white px-2 py-0.5 text-[11px] text-amber-900 hover:bg-amber-100"
                >
                  自分のテキストを下書きとして残す
                </button>
              </div>
            </div>
          )}

          {missing && (
            <div
              role="alert"
              data-testid="vault-editor-missing"
              className="rounded border border-rose-300 bg-rose-50 p-2 text-xs text-rose-800"
            >
              <p>このノートは外部で削除されています。保存は行われていません。</p>
              <div className="mt-1 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void handleCreate()}
                  disabled={creating}
                  data-testid="vault-editor-create"
                  className="inline-flex cursor-pointer items-center gap-1 rounded bg-blue-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  <FilePlus2 className="h-3.5 w-3.5" />
                  {creating ? "作成中…" : "新規作成して保存"}
                </button>
                <button
                  type="button"
                  onClick={reloadMissing}
                  data-testid="vault-editor-missing-reload"
                  className="cursor-pointer rounded border border-rose-300 bg-white px-2 py-0.5 text-[11px] text-rose-800 hover:bg-rose-100"
                >
                  再読込
                </button>
              </div>
            </div>
          )}

          {saveError && (
            <div
              role="alert"
              data-testid="vault-editor-save-error"
              className="rounded border border-rose-300 bg-rose-50 p-2 text-xs text-rose-800"
            >
              <p>{saveError}</p>
              {!missing && (
                <button
                  type="button"
                  onClick={() => void handleSave()}
                  data-testid="vault-editor-retry"
                  className="mt-1 cursor-pointer rounded border border-rose-300 bg-white px-2 py-0.5 text-[11px] text-rose-800 hover:bg-rose-100"
                >
                  再試行
                </button>
              )}
            </div>
          )}

          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            readOnly={saving}
            aria-label="Markdown本文"
            data-testid="vault-editor-textarea"
            className="min-h-[16rem] flex-1 resize-y rounded border border-slate-300 p-2 font-mono text-sm text-slate-800 focus:outline-none"
          />

          {overwriteNotice && (
            <div
              data-testid="vault-editor-overwrite-notice"
              className="rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900"
            >
              この下書きは外部変更前の内容です。保存すると外部の変更を上書きします。
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={cancelEdit}
              className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
            >
              キャンセル
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saveBlocked}
              data-testid="vault-editor-save"
              className={`cursor-pointer rounded px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 ${
                overwriteNotice
                  ? "bg-amber-600 hover:bg-amber-700"
                  : "bg-blue-600 hover:bg-blue-700"
              }`}
            >
              {saving ? "保存中…" : overwriteNotice ? "上書きして保存" : "保存"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
