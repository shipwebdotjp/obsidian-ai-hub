import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import NotebookSourcePicker from "./NotebookSourcePicker";
import type { NotebookSourceItem } from "./types";
import type { PendingContextRef } from "../agents/agentViewUtils";

function source(
  id: string,
  overrides: Partial<NotebookSourceItem> = {},
): NotebookSourceItem {
  return {
    notebook_source_id: id,
    source: {
      source_id: `src_${id}`,
      provider_kind: "vectorsearch",
      canonical_key: `doc-${id}`,
      normalized_url: null,
      title: `資料 ${id}`,
      language: "ja",
    },
    representation: { kind: "excerpt", status: "ready" },
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function selectedNotebookRefs(count: number): PendingContextRef[] {
  return Array.from({ length: count }, (_, i) => ({
    kind: "notebook_source" as const,
    notebook_source_id: `selected_${i}`,
  }));
}

function setup(props: {
  sources?: NotebookSourceItem[];
  selected?: PendingContextRef[];
  error?: string | null;
}) {
  const onToggle = vi.fn();
  const onClose = vi.fn();
  render(
    <NotebookSourcePicker
      sources={props.sources ?? [source("nsrc_1")]}
      error={props.error}
      selected={props.selected ?? []}
      onToggle={onToggle}
      onClose={onClose}
    />,
  );
  return { onToggle, onClose };
}

describe("NotebookSourcePicker", () => {
  it("selects a ready excerpt source", async () => {
    const user = userEvent.setup();
    const { onToggle } = setup({});
    await user.click(screen.getByTestId("notebook-source-row"));
    expect(onToggle).toHaveBeenCalledWith(
      expect.objectContaining({ notebook_source_id: "nsrc_1" }),
    );
  });

  it("marks selected sources", () => {
    setup({
      selected: [{ kind: "notebook_source", notebook_source_id: "nsrc_1" }],
    });
    expect(screen.getByTestId("notebook-source-row")).toHaveAttribute(
      "data-selected",
      "true",
    );
  });

  it("disables sources without a ready body", () => {
    setup({
      sources: [
        source("ref_only", {
          representation: { kind: "reference", status: "ready" },
        }),
      ],
    });
    const row = screen.getByTestId("notebook-source-row");
    expect(row).toBeDisabled();
    expect(row).toHaveAttribute("data-ready", "false");
  });

  it("shows a limit notice at five refs and refuses another source", async () => {
    const user = userEvent.setup();
    const { onToggle } = setup({ selected: selectedNotebookRefs(5) });
    expect(
      screen.getByTestId("notebook-source-limit-notice"),
    ).toBeInTheDocument();
    await user.click(screen.getByTestId("notebook-source-row"));
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("filters by title", async () => {
    const user = userEvent.setup();
    setup({
      sources: [source("a"), source("b")],
    });
    await user.type(screen.getByLabelText("Notebook資料を検索"), "資料 b");
    expect(screen.getAllByTestId("notebook-source-row")).toHaveLength(1);
  });

  it("shows a load error instead of the empty state", () => {
    setup({ sources: [], error: "取得に失敗しました" });
    expect(screen.getByTestId("notebook-source-error")).toBeInTheDocument();
    expect(screen.queryByTestId("notebook-source-empty")).not.toBeInTheDocument();
  });
});
