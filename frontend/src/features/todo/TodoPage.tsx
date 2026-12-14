import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  addTodoItem,
  deleteTodoItem,
  editTodoItem,
  getTodo,
  moveTodoItem,
  toggleTodoItem,
} from "../../api/client";
import type { TodoView } from "../../api/types";
import { getApiErrorMessage } from "../../utils/error";

const PRIMARY_BTN_SM =
  "cursor-pointer rounded bg-blue-600 px-2 py-0.5 text-xs text-white hover:bg-blue-700 disabled:opacity-50";
const PRIMARY_BTN =
  "cursor-pointer rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700 disabled:opacity-50";
const NEUTRAL_BTN =
  "cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white disabled:opacity-50";
const DANGER_BTN =
  "cursor-pointer rounded bg-rose-800 px-2 py-0.5 text-xs text-white disabled:opacity-50";

export default function TodoPage() {
  const [view, setView] = useState<TodoView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [addDrafts, setAddDrafts] = useState<Record<number, string>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [confirmingDeleteId, setConfirmingDeleteId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async (initial = false) => {
    if (initial) setLoading(true);
    try {
      const next = await getTodo();
      setView(next);
      setError(null);
      return next;
    } catch (e) {
      setError(getApiErrorMessage(e, "ToDoの読み込みに失敗しました。"));
      throw e;
    } finally {
      if (initial) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload(true).catch(() => undefined);
  }, [reload]);

  const runMutation = useCallback(
    async (fn: (current: TodoView) => Promise<TodoView>) => {
      if (!view || busy) return;
      setBusy(true);
      setError(null);
      try {
        setView(await fn(view));
        setEditingId(null);
        setConfirmingDeleteId(null);
      } catch (e) {
        // Clear transient editor state on any failure: item ids are positional,
        // so keeping a stale draft open could overwrite newer content.
        setEditingId(null);
        setConfirmingDeleteId(null);
        if (e instanceof ApiError && e.status === 409) {
          try {
            await reload();
            setError("他の場所で変更されていました。再読込しました。");
          } catch (reloadError) {
            setError(getApiErrorMessage(reloadError, "再読込に失敗しました。"));
          }
        } else {
          setError(getApiErrorMessage(e, "操作に失敗しました。"));
        }
      } finally {
        setBusy(false);
      }
    },
    [view, busy, reload],
  );

  if (loading) {
    return (
      <div className="h-full overflow-y-auto bg-slate-50 p-4" data-testid="todo-page">
        <p className="text-sm text-slate-500">読み込み中…</p>
      </div>
    );
  }

  if (!view) {
    return (
      <div className="h-full overflow-y-auto bg-slate-50 p-4" data-testid="todo-page">
        {error && <p className="text-sm text-rose-700">{error}</p>}
        <button
          type="button"
          className={`mt-3 ${PRIMARY_BTN}`}
          disabled={busy}
          onClick={() => void reload(true).catch(() => undefined)}
        >
          再試行
        </button>
      </div>
    );
  }

  const isExpanded = (section: TodoView["sections"][number]) =>
    expanded[section.ordinal] ?? section.kind === "open";

  return (
    <div className="h-full overflow-y-auto bg-slate-50 p-4" data-testid="todo-page">
      <header className="mb-4 border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-800">ToDo（期限なし）</h1>
        <p className="mt-1 text-xs text-slate-500">
          {view.path} · 日時や期限が決まったタスクはプランナー（カレンダー／リマインダー）へ移します。
        </p>
      </header>

      {error && (
        <p className="mb-3 rounded bg-rose-50 px-3 py-2 text-sm text-rose-700" role="alert">
          {error}
        </p>
      )}

      <div className="space-y-3">
        {view.sections.map((section) => {
          const open = isExpanded(section);
          return (
            <section
              key={section.ordinal}
              className="rounded bg-white shadow-sm"
              data-testid="todo-section"
              data-kind={section.kind}
            >
              <button
                type="button"
                className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left"
                aria-expanded={open}
                onClick={() =>
                  setExpanded((prev) => ({ ...prev, [section.ordinal]: !open }))
                }
              >
                <span aria-hidden="true">{open ? "▾" : "▸"}</span>
                <span className="font-medium text-slate-800">{section.heading}</span>
                <span className="text-xs text-slate-500">{section.items.length} 件</span>
              </button>

              {open && (
                <div>
                  <ul className="divide-y divide-slate-100 border-t border-slate-200">
                    {section.items.map((item) => (
                      <li
                        key={item.id}
                        className="flex items-center gap-2 px-3 py-1.5 hover:bg-slate-50"
                        data-testid="todo-item"
                      >
                        <input
                          type="checkbox"
                          className="cursor-pointer"
                          checked={item.checked}
                          disabled={busy}
                          aria-label={`${item.text}を完了として切り替え`}
                          onChange={(e) => {
                            const checked = e.target.checked;
                            const destination = checked
                              ? view.sections.find((s) => s.kind === "completed")
                              : section.kind === "completed"
                                ? view.sections.find((s) => s.kind === "open")
                                : undefined;
                            if (destination) {
                              const ordinal = destination.ordinal;
                              setExpanded((prev) => ({ ...prev, [ordinal]: true }));
                            }
                            void runMutation((current) =>
                              toggleTodoItem(item.id, {
                                expected_text: item.text,
                                checked,
                                file_revision: current.file_revision,
                              }),
                            );
                          }}
                        />
                        {editingId === item.id ? (
                          <>
                            <input
                              type="text"
                              className="flex-1 rounded border border-slate-300 px-2 py-0.5 text-sm"
                              value={editDraft}
                              disabled={busy}
                              onChange={(e) => setEditDraft(e.target.value)}
                              data-testid="todo-item-edit-input"
                            />
                            <button
                              type="button"
                              className={PRIMARY_BTN_SM}
                              disabled={busy || editDraft.trim() === ""}
                              onClick={() =>
                                void runMutation((current) =>
                                  editTodoItem(item.id, {
                                    expected_text: item.text,
                                    text: editDraft.trim(),
                                    file_revision: current.file_revision,
                                  }),
                                )
                              }
                            >
                              保存
                            </button>
                            <button
                              type="button"
                              className={NEUTRAL_BTN}
                              disabled={busy}
                              onClick={() => setEditingId(null)}
                            >
                              キャンセル
                            </button>
                          </>
                        ) : (
                          <>
                            <span
                              className={`flex-1 text-sm ${
                                item.checked ? "text-slate-400 line-through" : "text-slate-800"
                              }`}
                            >
                              {item.text}
                            </span>
                            <button
                              type="button"
                              className={NEUTRAL_BTN}
                              disabled={busy}
                              onClick={() => {
                                setEditingId(item.id);
                                setEditDraft(item.text);
                              }}
                            >
                              編集
                            </button>
                            <select
                              className="cursor-pointer rounded border border-slate-300 px-1 py-0.5 text-xs"
                              aria-label="移動先セクション"
                              disabled={busy}
                              value=""
                              onChange={(e) => {
                                if (e.target.value === "") return;
                                const target = Number(e.target.value);
                                if (!Number.isNaN(target)) {
                                  setExpanded((prev) => ({
                                    ...prev,
                                    [target]: true,
                                  }));
                                  void runMutation((current) =>
                                    moveTodoItem(item.id, {
                                      expected_text: item.text,
                                      target_section_ordinal: target,
                                      file_revision: current.file_revision,
                                    }),
                                  );
                                }
                              }}
                            >
                              <option value="" disabled>
                                移動
                              </option>
                              {view.sections
                                .filter((s) => s.ordinal !== section.ordinal)
                                .map((s) => (
                                  <option key={s.ordinal} value={s.ordinal}>
                                    {s.heading}
                                  </option>
                                ))}
                            </select>
                            {confirmingDeleteId === item.id ? (
                              <>
                                <button
                                  type="button"
                                  className={DANGER_BTN}
                                  disabled={busy}
                                  onClick={() =>
                                    void runMutation((current) =>
                                      deleteTodoItem(item.id, {
                                        expected_text: item.text,
                                        file_revision: current.file_revision,
                                      }),
                                    )
                                  }
                                >
                                  本当に削除
                                </button>
                                <button
                                  type="button"
                                  className={NEUTRAL_BTN}
                                  disabled={busy}
                                  onClick={() => setConfirmingDeleteId(null)}
                                >
                                  削除中止
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                className={DANGER_BTN}
                                disabled={busy}
                                onClick={() => setConfirmingDeleteId(item.id)}
                              >
                                削除
                              </button>
                            )}
                          </>
                        )}
                      </li>
                    ))}
                  </ul>

                  <form
                    className="flex items-center gap-2 border-t border-slate-200 px-3 py-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const text = (addDrafts[section.ordinal] ?? "").trim();
                      if (!text) return;
                      void runMutation(async (current) => {
                        const next = await addTodoItem({
                          section_ordinal: section.ordinal,
                          text,
                          file_revision: current.file_revision,
                        });
                        setAddDrafts((prev) => ({ ...prev, [section.ordinal]: "" }));
                        return next;
                      });
                    }}
                  >
                    <input
                      type="text"
                      className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
                      placeholder="新しいタスク"
                      aria-label="新しいタスク"
                      value={addDrafts[section.ordinal] ?? ""}
                      disabled={busy}
                      onChange={(e) =>
                        setAddDrafts((prev) => ({ ...prev, [section.ordinal]: e.target.value }))
                      }
                    />
                    <button
                      type="submit"
                      className={PRIMARY_BTN}
                      disabled={busy || (addDrafts[section.ordinal] ?? "").trim() === ""}
                    >
                      追加
                    </button>
                  </form>
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
