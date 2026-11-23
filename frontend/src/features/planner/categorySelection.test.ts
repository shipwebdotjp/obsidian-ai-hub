import { describe, expect, it } from "vitest";
import type { PlannerCategory } from "../../api/types";
import { getSelectableCategories } from "./categorySelection";

function category(
  categoryId: string,
  name: string,
  archived = false,
): PlannerCategory {
  return {
    category_id: categoryId,
    name,
    color: "#2563eb",
    description: null,
    sort_order: 10,
    activity_enabled: true,
    is_fallback: false,
    archived,
    created_at: "2026-11-22T09:00:00+09:00",
    updated_at: "2026-11-22T09:00:00+09:00",
  };
}

describe("getSelectableCategories", () => {
  it("returns active categories and re-includes an archived selection", () => {
    const categories = [
      category("c01", "開発"),
      category("c02", "旧カテゴリ", true),
    ];
    const result = getSelectableCategories(categories, "c02");
    expect(result.map((item) => item.category_id)).toEqual(["c01", "c02"]);
  });

  it("adds a placeholder for an unknown selected id", () => {
    const result = getSelectableCategories([category("c01", "開発")], "c99");
    expect(result[1]).toMatchObject({
      category_id: "c99",
      name: "(不明: c99)",
      archived: true,
    });
  });

  it("tolerates an empty category list", () => {
    expect(getSelectableCategories(undefined, "")).toEqual([]);
  });
});
