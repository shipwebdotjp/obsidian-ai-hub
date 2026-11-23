import { useMemo, useState } from "react";
import type {
  PlannerCategory,
  PlannerTimeTemplate,
  PlannerTimeTemplateCreatePayload,
  PlannerTimeTemplateUpdatePayload,
} from "../../api/types";
import { getSelectableCategories } from "./categorySelection";

const COLORS: Array<{ value: string; label: string; className: string }> = [
  { value: "slate", label: "グレー", className: "bg-slate-500" },
  { value: "blue", label: "青", className: "bg-blue-500" },
  { value: "cyan", label: "シアン", className: "bg-cyan-500" },
  { value: "emerald", label: "緑", className: "bg-emerald-500" },
  { value: "amber", label: "黄", className: "bg-amber-500" },
  { value: "violet", label: "紫", className: "bg-violet-500" },
  { value: "rose", label: "赤", className: "bg-rose-500" },
];

const COLOR_CLASS: Record<string, string> = Object.fromEntries(
  COLORS.map((color) => [color.value, color.className]),
);

interface FormState {
  title: string;
  categoryId: string;
  duration: number;
  color: string;
}

const EMPTY_FORM: FormState = {
  title: "",
  categoryId: "",
  duration: 30,
  color: "slate",
};

export default function TemplatePalette({
  templates,
  categories,
  busy,
  onAdd,
  onCreate,
  onUpdate,
  onDelete,
}: {
  templates: PlannerTimeTemplate[];
  categories: PlannerCategory[];
  busy: boolean;
  onAdd: (template: PlannerTimeTemplate) => void;
  onCreate: (payload: PlannerTimeTemplateCreatePayload) => Promise<void>;
  onUpdate: (
    templateId: string,
    payload: PlannerTimeTemplateUpdatePayload,
  ) => Promise<void>;
  onDelete: (templateId: string) => Promise<void>;
}) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);

  const selectableCategories = useMemo(
    () => getSelectableCategories(categories, form.categoryId),
    [categories, form.categoryId],
  );

  const openCreate = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setError(null);
    setShowForm(true);
  };

  const openEdit = (template: PlannerTimeTemplate) => {
    setEditingId(template.template_id);
    setForm({
      title: template.title,
      categoryId: template.category_id ?? "",
      duration: template.default_duration_min,
      color: template.color ?? "slate",
    });
    setError(null);
    setShowForm(true);
  };

  const closeForm = () => {
    setShowForm(false);
    setEditingId(null);
    setError(null);
  };

  const save = async () => {
    if (!form.title.trim()) {
      setError("タイトルを入力してください");
      return;
    }
    if (
      !Number.isFinite(form.duration) ||
      form.duration < 5 ||
      form.duration % 5 !== 0
    ) {
      setError("長さは5分以上・5分単位にしてください");
      return;
    }
    setError(null);
    try {
      if (editingId) {
        await onUpdate(editingId, {
          title: form.title.trim(),
          category_id: form.categoryId || null,
          default_duration_min: form.duration,
          color: form.color,
        });
      } else {
        await onCreate({
          title: form.title.trim(),
          category_id: form.categoryId || null,
          default_duration_min: form.duration,
          color: form.color,
        });
      }
      closeForm();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存に失敗しました");
    }
  };

  return (
    <div className="shrink-0 rounded border border-slate-200 bg-white p-2">
      <div className="mb-1 flex items-center gap-2">
        <span className="text-xs font-semibold text-slate-500">
          テンプレート
        </span>
        <span className="text-[10px] text-slate-400">
          クリックで記録、ドラッグで時間を指定
        </span>
        <button
          type="button"
          disabled={busy}
          onClick={openCreate}
          data-testid="planner-template-add"
          className="ml-auto cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          ＋ テンプレート
        </button>
      </div>

      {templates.length === 0 ? (
        <div className="py-1 text-[10px] text-slate-400">
          テンプレートはまだありません
        </div>
      ) : (
        <div className="flex max-h-24 flex-wrap gap-1 overflow-y-auto">
          {templates.map((template) => (
            <div
              key={template.template_id}
              draggable={!busy}
              data-testid="planner-template-chip"
              data-template-id={template.template_id}
              onDragStart={(event) => {
                event.dataTransfer.setData(
                  "application/x-planner-template",
                  template.template_id,
                );
                event.dataTransfer.effectAllowed = "copy";
              }}
              className={`flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-xs text-slate-700 ${
                busy
                  ? "pointer-events-none opacity-50"
                  : "cursor-pointer hover:bg-slate-50"
              }`}
              aria-disabled={busy}
              onClick={() => {
                if (!busy) onAdd(template);
              }}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  COLOR_CLASS[template.color ?? "slate"] ?? "bg-slate-500"
                }`}
              />
              <span>{template.title}</span>
              <span className="text-[10px] text-slate-400">
                {template.default_duration_min}m
              </span>
              <button
                type="button"
                aria-label={`${template.title}を編集`}
                disabled={busy}
                onClick={(event) => {
                  event.stopPropagation();
                  openEdit(template);
                }}
                className="cursor-pointer text-[10px] text-slate-500 hover:text-slate-800 disabled:cursor-not-allowed"
              >
                ✎
              </button>
              <button
                type="button"
                aria-label={`${template.title}を削除`}
                disabled={busy}
                onClick={(event) => {
                  event.stopPropagation();
                  void onDelete(template.template_id);
                }}
                className="cursor-pointer text-[10px] text-rose-500 hover:text-rose-700 disabled:cursor-not-allowed"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      {showForm ? (
        <div className="mt-2 flex flex-wrap items-end gap-2 border-t border-slate-200 pt-2">
          <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">
            タイトル
            <input
              value={form.title}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, title: event.target.value }))
              }
              aria-label="テンプレートのタイトル"
              className="w-36 rounded border border-slate-300 px-2 py-1 text-xs text-slate-900"
            />
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">
            カテゴリ
            <select
              value={form.categoryId}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  categoryId: event.target.value,
                }))
              }
              aria-label="テンプレートのカテゴリ"
              className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-900"
            >
              <option value="">未設定</option>
              {selectableCategories.map((category) => (
                <option
                  key={category.category_id}
                  value={category.category_id}
                >
                  {category.name}
                  {category.archived ? "（非表示）" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">
            既定の長さ
            <input
              type="number"
              min={5}
              step={5}
              value={form.duration}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  duration: Number(event.target.value),
                }))
              }
              aria-label="テンプレートの既定の長さ"
              className="w-20 rounded border border-slate-300 px-2 py-1 text-xs text-slate-900"
            />
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">
            色
            <select
              value={form.color}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, color: event.target.value }))
              }
              aria-label="テンプレートの色"
              className="rounded border border-slate-300 px-2 py-1 text-xs text-slate-900"
            >
              {COLORS.map((color) => (
                <option key={color.value} value={color.value}>
                  {color.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={busy}
            onClick={() => void save()}
            className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            保存
          </button>
          <button
            type="button"
            onClick={closeForm}
            className="cursor-pointer rounded bg-slate-900 px-3 py-1 text-xs text-white hover:bg-slate-800"
          >
            キャンセル
          </button>
          {error ? (
            <span className="text-[10px] text-rose-600">{error}</span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
