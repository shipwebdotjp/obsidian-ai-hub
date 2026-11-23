import type { PlannerCategory } from "../../api/types";

/**
 * Active categories plus the currently selected category even when it is
 * archived. Existing records must keep their selection visible while editing.
 * An unknown ID gets a placeholder option so the select never silently drops
 * the stored value.
 */
export function getSelectableCategories(
  categories: PlannerCategory[] | null | undefined,
  selectedId: string,
): PlannerCategory[] {
  const list = categories ?? [];
  const active = list.filter((category) => !category.archived);
  const selected = list.find(
    (category) => category.category_id === selectedId,
  );
  if (selected) {
    if (
      !active.some(
        (category) => category.category_id === selected.category_id,
      )
    ) {
      return [...active, selected];
    }
    return active;
  }
  if (selectedId) {
    return [
      ...active,
      {
        category_id: selectedId,
        name: `(不明: ${selectedId})`,
        color: "#6b7280",
        description: null,
        sort_order: Number.MAX_SAFE_INTEGER,
        activity_enabled: false,
        is_fallback: false,
        archived: true,
        created_at: "",
        updated_at: "",
      },
    ];
  }
  return active;
}
