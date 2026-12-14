import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NotebookLinkDialog from "./NotebookLinkDialog";

vi.mock("./notebookApi", () => ({
  listNotebooks: vi.fn(),
  addNotebookNote: vi.fn(),
}));

import { addNotebookNote, listNotebooks } from "./notebookApi";

const mockListNotebooks = vi.mocked(listNotebooks);
const mockAddNote = vi.mocked(addNotebookNote);

beforeEach(() => {
  vi.clearAllMocks();
  mockListNotebooks.mockResolvedValue({
    items: [
      {
        notebook_id: "nb1",
        name: "講演準備",
        description: null,
        status: "active",
        default_vault_id: "main",
        default_note_dir: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ],
    total: 1,
  });
  mockAddNote.mockResolvedValue({});
});

describe("NotebookLinkDialog", () => {
  it("links the current vault note to the selected notebook", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const notify = vi.fn();

    render(
      <NotebookLinkDialog
        vaultId="main"
        relativePath="notes/a.md"
        onClose={onClose}
        notify={notify}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("notebook-link-select")).toHaveValue("nb1");
    });
    await user.click(screen.getByTestId("notebook-link-submit"));

    await waitFor(() => {
      expect(mockAddNote).toHaveBeenCalledWith("nb1", {
        vault_id: "main",
        relative_path: "notes/a.md",
        display_name: "a.md",
        context_policy: "manual",
      });
    });
    expect(onClose).toHaveBeenCalled();
  });

  it("keeps submission disabled when the vault is unknown", async () => {
    render(
      <NotebookLinkDialog
        vaultId={null}
        relativePath="notes/a.md"
        onClose={vi.fn()}
        notify={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("notebook-link-submit")).toBeDisabled();
    });
  });
});
