import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NotebookDetailPanel from "./NotebookDetailPanel";
import type { NotebookDetailResponse } from "./types";

vi.mock("./notebookApi", () => ({
  getNotebook: vi.fn(),
  archiveNotebook: vi.fn(),
  unarchiveNotebook: vi.fn(),
}));

vi.mock("./SourcesTab", () => ({
  default: () => <div data-testid="sources-tab" />,
}));
vi.mock("./NotesTab", () => ({
  default: () => <div data-testid="notes-tab" />,
}));
vi.mock("./ChatsTab", () => ({
  default: () => <div data-testid="chats-tab" />,
}));

import {
  archiveNotebook,
  getNotebook,
  unarchiveNotebook,
} from "./notebookApi";

const mockGetNotebook = vi.mocked(getNotebook);
const mockArchive = vi.mocked(archiveNotebook);
const mockUnarchive = vi.mocked(unarchiveNotebook);

const DETAIL: NotebookDetailResponse = {
  notebook: {
    notebook_id: "nb1",
    name: "講演準備",
    description: "秋の講演",
    status: "active",
    default_vault_id: "main",
    default_note_dir: "Notebooks/講演",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
  },
  sources: [],
  notes: [],
  chats: [],
};

function renderPanel() {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const onOpenChat = vi.fn();
  render(
    <NotebookDetailPanel
      notebookId="nb1"
      onChanged={onChanged}
      onOpenChat={onOpenChat}
    />,
  );
  return { onChanged, onOpenChat };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockGetNotebook.mockResolvedValue(DETAIL);
  mockArchive.mockResolvedValue({
    notebook: { ...DETAIL.notebook, status: "archive" },
  });
  mockUnarchive.mockResolvedValue({ notebook: DETAIL.notebook });
});

describe("NotebookDetailPanel", () => {
  it("switches between the sources, notes, and chats tabs", async () => {
    const user = userEvent.setup();
    renderPanel();

    expect(await screen.findByTestId("sources-tab")).toBeInTheDocument();
    await user.click(screen.getByTestId("notebook-tab-notes"));
    expect(screen.getByTestId("notes-tab")).toBeInTheDocument();
    await user.click(screen.getByTestId("notebook-tab-chats"));
    expect(screen.getByTestId("chats-tab")).toBeInTheDocument();
  });

  it("archives an active notebook", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderPanel();
    await screen.findByTestId("sources-tab");

    await user.click(screen.getByTestId("notebook-archive-toggle"));

    await waitFor(() => {
      expect(mockArchive).toHaveBeenCalledWith("nb1");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("restores an archived notebook", async () => {
    const user = userEvent.setup();
    mockGetNotebook.mockResolvedValue({
      ...DETAIL,
      notebook: { ...DETAIL.notebook, status: "archive" },
    });
    renderPanel();
    await screen.findByTestId("sources-tab");

    await user.click(screen.getByTestId("notebook-archive-toggle"));

    await waitFor(() => {
      expect(mockUnarchive).toHaveBeenCalledWith("nb1");
    });
  });
});
