import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NotesTab from "./NotesTab";
import type { Notebook, NotebookNoteItem } from "./types";

vi.mock("./notebookApi", () => ({
  addNotebookNote: vi.fn(),
  removeNotebookNote: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  createVaultFile: vi.fn(),
}));

vi.mock("../vault-search/VaultNoteDetailPanel", () => ({
  default: ({
    editable,
    relativePath,
  }: {
    editable?: boolean;
    relativePath?: string;
  }) => (
    <div
      data-testid="note-preview"
      data-editable={editable ? "true" : "false"}
      data-path={relativePath ?? ""}
    />
  ),
}));

vi.mock("./VaultNotePicker", () => ({
  default: ({
    onSelect,
  }: {
    onSelect: (vaultId: string, relativePath: string) => void;
  }) => (
    <button
      type="button"
      data-testid="picker-select"
      onClick={() => onSelect("main", "B.md")}
    >
      pick
    </button>
  ),
}));

import { createVaultFile } from "../../api/client";
import { addNotebookNote, removeNotebookNote } from "./notebookApi";

const mockCreateVaultFile = vi.mocked(createVaultFile);
const mockAddNote = vi.mocked(addNotebookNote);
const mockRemoveNote = vi.mocked(removeNotebookNote);

const NOTEBOOK: Notebook = {
  notebook_id: "nb1",
  name: "講演準備",
  description: null,
  status: "active",
  default_vault_id: "main",
  default_note_dir: "Notebooks/講演",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const NOTES: NotebookNoteItem[] = [
  {
    notebook_note_id: "nbn1",
    vault_id: "main",
    relative_path: "notes/a.md",
    display_name: "a.md",
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
  },
];

function renderTab(notes: NotebookNoteItem[] = NOTES) {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const notify = vi.fn();
  render(
    <NotesTab
      notebook={NOTEBOOK}
      notes={notes}
      onChanged={onChanged}
      notify={notify}
    />,
  );
  return { onChanged, notify };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockCreateVaultFile.mockResolvedValue({
    vault_id: "main",
    relative_path: "Notebooks/講演/筋書き.md",
    bytes_written: 6,
    revision: "rev-1",
  });
  mockAddNote.mockResolvedValue({});
  mockRemoveNote.mockResolvedValue(undefined);
});

describe("NotesTab", () => {
  it("selects the first linked note and unlinks it without deleting the vault file", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab();

    expect(await screen.findByTestId("note-preview")).toHaveAttribute(
      "data-path",
      "notes/a.md",
    );
    await user.click(screen.getByTestId("note-remove"));

    await waitFor(() => {
      expect(mockRemoveNote).toHaveBeenCalledWith("nb1", "nbn1");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("switches the editor target with the note selector", async () => {
    const user = userEvent.setup();
    renderTab([
      ...NOTES,
      {
        notebook_note_id: "nbn2",
        vault_id: "main",
        relative_path: "notes/b.md",
        display_name: "b.md",
        context_policy: "manual",
        added_at: "2026-01-02T00:00:00Z",
      },
    ]);

    expect(await screen.findByTestId("note-preview")).toHaveAttribute(
      "data-path",
      "notes/a.md",
    );
    await user.selectOptions(screen.getByTestId("note-select"), "b.md");
    expect(screen.getByTestId("note-preview")).toHaveAttribute(
      "data-path",
      "notes/b.md",
    );
  });

  it("creates a new markdown note in the default vault/dir and links it", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);

    await user.click(screen.getByTestId("note-create-toggle"));
    await user.type(screen.getByTestId("note-filename"), "筋書き");
    await user.type(screen.getByTestId("note-content"), "本文");
    await user.click(screen.getByTestId("note-create-submit"));

    await waitFor(() => {
      expect(mockCreateVaultFile).toHaveBeenCalledWith({
        vault_id: "main",
        relative_path: "Notebooks/講演/筋書き.md",
        content: "本文",
      });
    });
    await waitFor(() => {
      expect(mockAddNote).toHaveBeenCalledWith("nb1", {
        vault_id: "main",
        relative_path: "Notebooks/講演/筋書き.md",
        display_name: "筋書き.md",
        context_policy: "manual",
      });
    });
    expect(onChanged).toHaveBeenCalled();
    expect(await screen.findByTestId("note-preview")).toHaveAttribute(
      "data-editable",
      "true",
    );
  });

  it("links an existing vault note selected from the picker", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);

    await user.click(screen.getByTestId("note-picker-open"));
    await user.click(screen.getByTestId("picker-select"));

    await waitFor(() => {
      expect(mockAddNote).toHaveBeenCalledWith("nb1", {
        vault_id: "main",
        relative_path: "B.md",
        display_name: "B.md",
        context_policy: "manual",
      });
    });
    expect(onChanged).toHaveBeenCalled();
  });
});
