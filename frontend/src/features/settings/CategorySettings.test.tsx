import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api/client", () => ({
  listPlannerCategories: vi.fn(),
  createPlannerCategory: vi.fn(),
  updatePlannerCategory: vi.fn(),
  reorderPlannerCategories: vi.fn(),
  deletePlannerCategory: vi.fn(),
  ApiError: class ApiError extends Error {},
}));

import {
  createPlannerCategory,
  listPlannerCategories,
  reorderPlannerCategories,
  updatePlannerCategory,
} from "../../api/client";
import type { PlannerCategory } from "../../api/types";
import CategorySettings from "./CategorySettings";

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
    category_id: "c13",
    name: "その他",
    color: "#6b7280",
    description: null,
    sort_order: 130,
    activity_enabled: true,
    is_fallback: true,
    archived: false,
    created_at: "2026-11-22T09:00:00+09:00",
    updated_at: "2026-11-22T09:00:00+09:00",
  },
];

const mockList = vi.mocked(listPlannerCategories);
const mockCreate = vi.mocked(createPlannerCategory);
const mockUpdate = vi.mocked(updatePlannerCategory);
const mockReorder = vi.mocked(reorderPlannerCategories);

beforeEach(() => {
  vi.clearAllMocks();
  mockList.mockResolvedValue({ categories: CATEGORIES });
  mockCreate.mockResolvedValue({ ...CATEGORIES[0], category_id: "c14", name: "勉強会" });
  mockUpdate.mockResolvedValue(CATEGORIES[0]);
  mockReorder.mockResolvedValue({ categories: CATEGORIES });
});

describe("CategorySettings", () => {
  it("lists categories and protects the fallback from archiving", async () => {
    render(<CategorySettings />);
    expect(await screen.findByText("開発")).toBeInTheDocument();
    expect(screen.getByText("その他")).toBeInTheDocument();
    expect(screen.getByText("フォールバック")).toBeInTheDocument();

    const archiveButtons = screen.getAllByRole("button", { name: "非表示" });
    expect(archiveButtons[0]).not.toBeDisabled();
    expect(archiveButtons[1]).toBeDisabled();
  });

  it("creates and renames a category", async () => {
    const user = userEvent.setup();
    render(<CategorySettings />);
    await screen.findByText("開発");

    await user.type(screen.getByLabelText("新しいカテゴリ名"), "勉強会");
    await user.click(screen.getByRole("button", { name: "追加" }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(1));
    expect(mockCreate).toHaveBeenCalledWith({
      name: "勉強会",
      color: expect.stringMatching(/^#[0-9a-f]{6}$/i),
    });

    await user.click(screen.getAllByRole("button", { name: "編集" })[0]);
    const name = screen.getByLabelText("開発 の名前");
    await user.clear(name);
    await user.type(name, "Dev");
    await user.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate).toHaveBeenCalledWith(
      "c01",
      expect.objectContaining({ name: "Dev" }),
    );
  });

  it("reorders categories through one atomic request", async () => {
    const user = userEvent.setup();
    render(<CategorySettings />);
    await screen.findByText("開発");
    await user.click(screen.getByLabelText("その他 を上へ"));
    await waitFor(() => expect(mockReorder).toHaveBeenCalledTimes(1));
    expect(mockReorder).toHaveBeenCalledWith(["c13", "c01"]);
  });

  it("archives a non-fallback category", async () => {
    const user = userEvent.setup();
    render(<CategorySettings />);
    await screen.findByText("開発");
    await user.click(screen.getAllByRole("button", { name: "非表示" })[0]);
    await waitFor(() => expect(mockUpdate).toHaveBeenCalledTimes(1));
    expect(mockUpdate).toHaveBeenCalledWith("c01", { archived: true });
  });
});
