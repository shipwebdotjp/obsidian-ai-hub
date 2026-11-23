import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import type { PlannerCategory, PlannerTimeTemplate } from "../../api/types";
import TemplatePalette from "./TemplatePalette";

const CATEGORIES: PlannerCategory[] = [
  {
    category_id: "c01",
    name: "開発",
    color: "#2563eb",
    description: null,
    sort_order: 10,
    activity_enabled: true,
    is_fallback: false,
    archived: false,
    created_at: "2026-11-22T09:00:00+09:00",
    updated_at: "2026-11-22T09:00:00+09:00",
  },
  {
    category_id: "c02",
    name: "調査・リサーチ",
    color: "#0891b2",
    description: null,
    sort_order: 20,
    activity_enabled: true,
    is_fallback: false,
    archived: false,
    created_at: "2026-11-22T09:00:00+09:00",
    updated_at: "2026-11-22T09:00:00+09:00",
  },
];

const template: PlannerTimeTemplate = {
  template_id: "ptm_1",
  title: "開発",
  category_id: "c01",
  category: "開発",
  category_color: "#2563eb",
  default_duration_min: 30,
  color: "blue",
  sort_order: 0,
  archived: false,
  created_at: "2026-11-22T09:00:00+09:00",
  updated_at: "2026-11-22T09:00:00+09:00",
};

function renderPalette(overrides: Partial<ComponentProps<typeof TemplatePalette>> = {}) {
  const props = {
    templates: [template],
    categories: CATEGORIES,
    busy: false,
    onAdd: vi.fn(),
    onCreate: vi.fn().mockResolvedValue(undefined),
    onUpdate: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
  render(<TemplatePalette {...props} />);
  return props;
}

describe("TemplatePalette", () => {
  it("adds a record when a chip is clicked", async () => {
    const user = userEvent.setup();
    const props = renderPalette();
    await user.click(screen.getByTestId("planner-template-chip"));
    expect(props.onAdd).toHaveBeenCalledWith(template);
  });

  it("creates and edits a template", async () => {
    const user = userEvent.setup();
    const props = renderPalette();
    await user.click(screen.getByTestId("planner-template-add"));
    await user.type(screen.getByLabelText("テンプレートのタイトル"), "調査");
    await user.selectOptions(
      screen.getByLabelText("テンプレートのカテゴリ"),
      "調査・リサーチ",
    );
    await user.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(props.onCreate).toHaveBeenCalledTimes(1));
    expect(props.onCreate).toHaveBeenCalledWith(
      expect.objectContaining({ title: "調査", category_id: "c02" }),
    );

    await user.click(screen.getByLabelText("開発を編集"));
    await user.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(props.onUpdate).toHaveBeenCalledTimes(1));
    expect(props.onUpdate).toHaveBeenCalledWith(
      "ptm_1",
      expect.objectContaining({ title: "開発" }),
    );
  });

  it("deletes a template without adding a record", async () => {
    const user = userEvent.setup();
    const props = renderPalette();
    await user.click(screen.getByLabelText("開発を削除"));
    expect(props.onDelete).toHaveBeenCalledWith("ptm_1");
    expect(props.onAdd).not.toHaveBeenCalled();
  });
});
