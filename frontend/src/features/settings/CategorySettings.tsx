import { useEffect, useState } from "react";
import {
  createPlannerCategory,
  listPlannerCategories,
  reorderPlannerCategories,
  updatePlannerCategory,
} from "../../api/client";
import type { PlannerCategory } from "../../api/types";
import { getErrorMessage } from "../../utils/error";

const DEFAULT_COLOR = "#2563eb";
const NAME_MAX_LENGTH = 30;
const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

interface EditState {
  name: string;
  color: string;
  description: string;
  activity_enabled: boolean;
}

function toEditState(category: PlannerCategory): EditState {
  return {
    name: category.name,
    color: category.color,
    description: category.description ?? "",
    activity_enabled: category.activity_enabled,
  };
}

export default function CategorySettings() {
  const [categories, setCategories] = useState<PlannerCategory[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const [newColor, setNewColor] = useState(DEFAULT_COLOR);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [edit, setEdit] = useState<EditState | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await listPlannerCategories(true);
      setCategories(response.categories);
    } catch (e) {
      setError(getErrorMessage(e, "カテゴリの操作に失敗しました"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const active = categories.filter((category) => !category.archived);
  const archived = categories.filter((category) => category.archived);

  const handleCreate = async () => {
    const name = newName.trim();
    if (!name) {
      setError("カテゴリ名を入力してください");
      return;
    }
    if (name.length > NAME_MAX_LENGTH) {
      setError(`カテゴリ名は${NAME_MAX_LENGTH}文字以内で入力してください`);
      return;
    }
    if (!HEX_COLOR_RE.test(newColor)) {
      setError("色は #RRGGBB 形式で指定してください");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await createPlannerCategory({
        name,
        color: newColor,
      });
      setNewName("");
      setNewColor(DEFAULT_COLOR);
      setMessage("カテゴリを追加しました");
      await load();
    } catch (e) {
      setError(getErrorMessage(e, "カテゴリの操作に失敗しました"));
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (category: PlannerCategory) => {
    setEditingId(category.category_id);
    setEdit(toEditState(category));
    setError(null);
    setMessage(null);
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEdit(null);
  };

  const saveEdit = async () => {
    if (!editingId || !edit) return;
    const name = edit.name.trim();
    if (!name) {
      setError("カテゴリ名を入力してください");
      return;
    }
    if (name.length > NAME_MAX_LENGTH) {
      setError(`カテゴリ名は${NAME_MAX_LENGTH}文字以内で入力してください`);
      return;
    }
    if (!HEX_COLOR_RE.test(edit.color)) {
      setError("色は #RRGGBB 形式で指定してください");
      return;
    }
    const current = categories.find(
      (category) => category.category_id === editingId,
    );
    if (
      current?.is_fallback &&
      !edit.activity_enabled
    ) {
      setError("フォールバックカテゴリは活動ログ分類から外せません");
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await updatePlannerCategory(editingId, {
        name,
        color: edit.color,
        description: edit.description.trim() || null,
        activity_enabled: edit.activity_enabled,
      });
      setMessage("カテゴリを更新しました");
      cancelEdit();
      await load();
    } catch (e) {
      setError(getErrorMessage(e, "カテゴリの操作に失敗しました"));
    } finally {
      setBusy(false);
    }
  };

  const setArchived = async (category: PlannerCategory, value: boolean) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await updatePlannerCategory(category.category_id, { archived: value });
      setMessage(value ? "カテゴリを非表示にしました" : "カテゴリを復元しました");
      await load();
    } catch (e) {
      setError(getErrorMessage(e, "カテゴリの操作に失敗しました"));
    } finally {
      setBusy(false);
    }
  };

  const move = async (category: PlannerCategory, direction: -1 | 1) => {
    const index = active.findIndex(
      (item) => item.category_id === category.category_id,
    );
    const target = active[index + direction];
    if (!target) return;
    const ordered = active.map((item) => item.category_id);
    [ordered[index], ordered[index + direction]] = [
      ordered[index + direction],
      ordered[index],
    ];
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await reorderPlannerCategories(ordered);
      await load();
    } catch (e) {
      setError(getErrorMessage(e, "カテゴリの操作に失敗しました"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="w-full max-w-xl space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <div>
        <h2 className="text-base font-semibold text-slate-900">カテゴリ</h2>
        <p className="mt-1 text-sm text-slate-600">
          プランナーの記録・予定・テンプレートで使う分類です。活動ログの分類に使うかどうかもここで選べます。色は自由に設定できます。
        </p>
      </div>

      {error ? (
        <div className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
          {error}
        </div>
      ) : null}
      {message ? (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
          {message}
        </div>
      ) : null}

      <div className="flex flex-wrap items-end gap-2 rounded border border-slate-200 bg-slate-50 p-3">
        <label className="flex flex-col gap-0.5 text-xs text-slate-600">
          新しいカテゴリ
          <input
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder="例: 勉強会"
            className="w-44 rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
            aria-label="新しいカテゴリ名"
          />
        </label>
        <label className="flex flex-col gap-0.5 text-xs text-slate-600">
          色
          <input
            type="color"
            value={newColor}
            onChange={(event) => setNewColor(event.target.value)}
            className="h-8 w-12 cursor-pointer rounded border border-slate-300 bg-white"
            aria-label="新しいカテゴリの色"
          />
        </label>
        <button
          type="button"
          onClick={() => void handleCreate()}
          disabled={busy}
          className="cursor-pointer rounded bg-blue-600 px-3 py-1.5 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          追加
        </button>
      </div>

      {loading ? (
        <div className="text-sm text-slate-500">読み込み中…</div>
      ) : (
        <div className="space-y-2">
          {active.map((category, index) => (
            <div
              key={category.category_id}
              className="rounded border border-slate-200 p-2"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className="h-4 w-4 rounded border border-black/10"
                  style={{ backgroundColor: category.color }}
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-800">
                  {category.name}
                </span>
                {category.is_fallback ? (
                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">
                    フォールバック
                  </span>
                ) : null}
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] ${
                    category.activity_enabled
                      ? "bg-blue-50 text-blue-700"
                      : "bg-slate-100 text-slate-500"
                  }`}
                >
                  活動ログ分類{category.activity_enabled ? "あり" : "なし"}
                </span>
                <button
                  type="button"
                  onClick={() => startEdit(category)}
                  disabled={busy}
                  className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  編集
                </button>
                <button
                  type="button"
                  onClick={() => void move(category, -1)}
                  disabled={busy || index === 0}
                  className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  aria-label={`${category.name} を上へ`}
                >
                  ↑
                </button>
                <button
                  type="button"
                  onClick={() => void move(category, 1)}
                  disabled={busy || index === active.length - 1}
                  className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  aria-label={`${category.name} を下へ`}
                >
                  ↓
                </button>
                <button
                  type="button"
                  onClick={() => void setArchived(category, true)}
                  disabled={busy || category.is_fallback}
                  className="cursor-pointer rounded border border-rose-300 px-2 py-0.5 text-xs text-rose-700 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-50"
                  title={
                    category.is_fallback
                      ? "フォールバックカテゴリは非表示にできません"
                      : undefined
                  }
                >
                  非表示
                </button>
              </div>

              {editingId === category.category_id && edit ? (
                <div className="mt-2 grid gap-2 border-t border-slate-100 pt-2">
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                      名前
                      <input
                        value={edit.name}
                        onChange={(event) =>
                          setEdit((prev) =>
                            prev ? { ...prev, name: event.target.value } : prev,
                          )
                        }
                        className="w-44 rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                        aria-label={`${category.name} の名前`}
                      />
                    </label>
                    <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                      色
                      <input
                        type="color"
                        value={edit.color}
                        onChange={(event) =>
                          setEdit((prev) =>
                            prev
                              ? { ...prev, color: event.target.value }
                              : prev,
                          )
                        }
                        className="h-8 w-12 cursor-pointer rounded border border-slate-300 bg-white"
                        aria-label={`${category.name} の色`}
                      />
                    </label>
                    <label className="flex items-center gap-1 text-xs text-slate-700">
                      <input
                        type="checkbox"
                        checked={edit.activity_enabled}
                        onChange={(event) =>
                          setEdit((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  activity_enabled: event.target.checked,
                                }
                              : prev,
                          )
                        }
                        disabled={category.is_fallback}
                        className="h-4 w-4 cursor-pointer accent-blue-600 disabled:cursor-not-allowed"
                      />
                      活動ログの分類に使う
                    </label>
                  </div>
                  <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                    説明（活動ログ分類の補足）
                    <textarea
                      value={edit.description}
                      onChange={(event) =>
                        setEdit((prev) =>
                          prev
                            ? { ...prev, description: event.target.value }
                            : prev,
                        )
                      }
                      rows={2}
                      className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                      aria-label={`${category.name} の説明`}
                    />
                  </label>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => void saveEdit()}
                      disabled={busy}
                      className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      保存
                    </button>
                    <button
                      type="button"
                      onClick={cancelEdit}
                      disabled={busy}
                      className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      キャンセル
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          ))}
        </div>
      )}

      {archived.length > 0 ? (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-slate-700">非表示中</h3>
          {archived.map((category) => (
            <div
              key={category.category_id}
              className="flex flex-wrap items-center gap-2 rounded border border-slate-200 bg-slate-50 p-2"
            >
              <span
                className="h-4 w-4 rounded border border-black/10"
                style={{ backgroundColor: category.color }}
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1 truncate text-sm text-slate-600">
                {category.name}
              </span>
              <button
                type="button"
                onClick={() => void setArchived(category, false)}
                disabled={busy}
                className="cursor-pointer rounded border border-slate-300 bg-white px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                復元
              </button>
            </div>
          ))}
        </div>
      ) : null}

      <p className="text-xs text-slate-500">
        「活動ログの分類に使う」を変更した場合、次回の定期観測から反映されます。非表示にしても過去の記録のカテゴリと色は残ります。
      </p>
    </section>
  );
}
