import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import type { PlannerTimeEntry } from "../../api/types";
import DayLogPanel from "./DayLogPanel";

function makeEntry(overrides: Partial<PlannerTimeEntry> = {}): PlannerTimeEntry {
  return {
    entry_id: "pte_1",
    entry_date: "2020-01-01",
    start_at: "2020-01-01T09:00:00+09:00",
    end_at: "2020-01-01T10:00:00+09:00",
    title: "開発",
    category: "開発",
    note: null,
    source: "manual",
    source_ref: null,
    status: "recorded",
    created_at: "2020-01-01T09:00:00+09:00",
    updated_at: "2020-01-01T09:00:00+09:00",
    ...overrides,
  };
}

function renderPanel(
  overrides: Partial<ComponentProps<typeof DayLogPanel>> = {},
) {
  const props = {
    date: "2020-01-01",
    entries: [],
    total: null,
    busy: false,
    initialCreateMinutes: null,
    createRequestKey: 0,
    selectedEntryId: null,
    onCreate: vi.fn().mockResolvedValue(undefined),
    onUpdate: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
    onSkip: vi.fn().mockResolvedValue(undefined),
    onSelectEntry: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  const view = render(<DayLogPanel {...props} />);
  return { ...view, props };
}

describe("DayLogPanel", () => {
  it("renders entries and marks the selected row", () => {
    renderPanel({
      entries: [makeEntry()],
      selectedEntryId: "pte_1",
      total: { date: "2020-01-01", recorded_minutes: 60, overlap_minutes: 0 },
    });
    const rows = screen.getAllByTestId("planner-log-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute("data-selected", "true");
  });

  it("creates a manual entry from the form", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel();

    await user.click(screen.getByTestId("planner-add-entry"));
    await user.type(screen.getByLabelText("タイトル"), "調査");
    await user.selectOptions(screen.getByLabelText("カテゴリ"), "調査・リサーチ");
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onCreate).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreate).toHaveBeenCalledWith({
      title: "調査",
      category: "調査・リサーチ",
      start_at: "2020-01-01T09:00:00+09:00",
      end_at: "2020-01-01T09:30:00+09:00",
      note: null,
    });
  });

  it("updates an existing entry", async () => {
    const user = userEvent.setup();
    const entry = makeEntry();
    const { props } = renderPanel({ entries: [entry] });

    await user.click(screen.getByRole("button", { name: "編集" }));
    const title = screen.getByLabelText("タイトル");
    await user.clear(title);
    await user.type(title, "開発2");
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onUpdate).toHaveBeenCalledTimes(1);
    });
    expect(props.onUpdate).toHaveBeenCalledWith(
      entry.entry_id,
      expect.objectContaining({
        title: "開発2",
        start_at: entry.start_at,
        end_at: entry.end_at,
      }),
    );
  });

  it("deletes a manual entry and skips a recurring entry", async () => {
    const user = userEvent.setup();
    const manual = makeEntry();
    const first = renderPanel({ entries: [manual] });
    await user.click(screen.getByRole("button", { name: "削除" }));
    expect(first.props.onDelete).toHaveBeenCalledWith(manual);
    first.unmount();

    const recurring = makeEntry({
      entry_id: "pte_2",
      source: "recurring",
      source_ref: "weekly:2020-01-01",
      title: "定例",
    });
    const second = renderPanel({ entries: [recurring] });
    await user.click(screen.getByRole("button", { name: "やらなかった" }));
    expect(second.props.onSkip).toHaveBeenCalledWith(recurring);
  });

  it("shows an overlap warning before saving", async () => {
    const user = userEvent.setup();
    renderPanel({
      entries: [
        makeEntry({
          entry_id: "pte_existing",
          start_at: "2020-01-01T09:00:00+09:00",
          end_at: "2020-01-01T10:00:00+09:00",
        }),
      ],
    });
    await user.click(screen.getByTestId("planner-add-entry"));
    expect(screen.getByTestId("planner-overlap-warning")).toBeInTheDocument();
  });

  it("disables creation for a future date", () => {
    renderPanel({ date: "2099-01-01" });
    expect(screen.getByTestId("planner-add-entry")).toBeDisabled();
  });

  it("does not show a row for another day", () => {
    renderPanel({
      entries: [makeEntry({ entry_date: "2020-01-02" })],
    });
    expect(screen.queryByTestId("planner-log-row")).not.toBeInTheDocument();
  });
});
