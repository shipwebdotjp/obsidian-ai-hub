import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import VaultMarkdownEditor from "./VaultMarkdownEditor";

vi.mock("../../api/client", () => ({
  getVaultFile: vi.fn(),
  saveVaultFile: vi.fn(),
  createVaultFile: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    body: unknown;
    constructor(status: number, message: string, body: unknown = null) {
      super(message);
      this.status = status;
      this.body = body;
    }
  },
}));

import {
  ApiError,
  createVaultFile,
  getVaultFile,
  saveVaultFile,
} from "../../api/client";

const mockGet = vi.mocked(getVaultFile);
const mockSave = vi.mocked(saveVaultFile);
const mockCreate = vi.mocked(createVaultFile);

const VAULT_ID = "vault-1";
const PATH = "notes/a.md";

function fileResponse(content: string, revision: string) {
  return {
    content,
    relative_path: PATH,
    vault_id: VAULT_ID,
    vault_name: "Personal",
    revision,
  };
}

function renderEditor(editable = true) {
  const notify = vi.fn();
  const utils = render(
    <VaultMarkdownEditor
      relativePath={PATH}
      vaultId={VAULT_ID}
      notify={notify}
      editable={editable}
    />,
  );
  return { notify, ...utils };
}

async function openEditorAndReplace(content: string) {
  await userEvent.click(await screen.findByTestId("vault-editor-edit"));
  const textarea = screen.getByTestId("vault-editor-textarea");
  fireEvent.change(textarea, { target: { value: content } });
  return textarea;
}

beforeEach(() => {
  vi.clearAllMocks();
  mockGet.mockResolvedValue(fileResponse("# body", "rev-1"));
  mockSave.mockResolvedValue({
    vault_id: VAULT_ID,
    relative_path: PATH,
    bytes_written: 4,
    revision: "rev-2",
  });
  mockCreate.mockResolvedValue({
    vault_id: VAULT_ID,
    relative_path: PATH,
    bytes_written: 4,
    revision: "rev-created",
  });
});

describe("VaultMarkdownEditor", () => {
  it("is read-only unless the caller enables editing", async () => {
    renderEditor(false);
    expect(await screen.findByText("body")).toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-edit")).not.toBeInTheDocument();
  });

  it("holds the read revision and sends it as expected_revision, then adopts the saved revision", async () => {
    renderEditor();
    await openEditorAndReplace("v2");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    await waitFor(() => {
      expect(mockSave).toHaveBeenCalledWith({
        vault_id: VAULT_ID,
        path: PATH,
        content: "v2",
        expected_revision: "rev-1",
      });
    });

    mockSave.mockResolvedValueOnce({
      vault_id: VAULT_ID,
      relative_path: PATH,
      bytes_written: 4,
      revision: "rev-3",
    });
    await screen.findByText("v2");
    await openEditorAndReplace("v3");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    await waitFor(() => {
      expect(mockSave).toHaveBeenLastCalledWith(
        expect.objectContaining({ content: "v3", expected_revision: "rev-2" }),
      );
    });
  });

  it("shows a conflict without overwriting and reloads the latest content", async () => {
    mockSave.mockRejectedValueOnce(
      new ApiError(409, "revision mismatch", { revision_current: "rev-external" }),
    );
    mockGet
      .mockResolvedValueOnce(fileResponse("mine", "rev-1"))
      .mockResolvedValueOnce(fileResponse("external", "rev-external"));

    renderEditor();
    await openEditorAndReplace("my draft");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    expect(await screen.findByTestId("vault-editor-conflict")).toBeInTheDocument();
    expect(screen.getByTestId("vault-editor-textarea")).toHaveValue("my draft");
    expect(mockSave).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByTestId("vault-editor-conflict-reload"));

    expect(await screen.findByText("external")).toBeInTheDocument();
    await waitFor(() => {
      expect(mockGet).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByTestId("vault-editor-conflict")).not.toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-textarea")).not.toBeInTheDocument();
  });

  it("keeps the user's text as a draft on conflict without writing it", async () => {
    mockSave.mockRejectedValueOnce(new ApiError(409, "revision mismatch"));
    mockGet
      .mockResolvedValueOnce(fileResponse("mine", "rev-1"))
      .mockResolvedValueOnce(fileResponse("external", "rev-external"));

    renderEditor();
    await openEditorAndReplace("my draft");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    await userEvent.click(
      await screen.findByTestId("vault-editor-conflict-keep-draft"),
    );

    expect(await screen.findByText("external")).toBeInTheDocument();
    expect(screen.getByTestId("vault-editor-held-draft")).toBeInTheDocument();
    expect(mockSave).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByTestId("vault-editor-restore-draft"));
    expect(screen.getByTestId("vault-editor-textarea")).toHaveValue("my draft");
    expect(screen.getByTestId("vault-editor-overwrite-notice")).toBeInTheDocument();

    await userEvent.click(screen.getByTestId("vault-editor-save"));
    await waitFor(() => {
      expect(mockSave).toHaveBeenLastCalledWith(
        expect.objectContaining({
          content: "my draft",
          expected_revision: "rev-external",
        }),
      );
    });
  });

  it("shows a save error with a retry that uses the held draft", async () => {
    mockSave.mockRejectedValueOnce(new Error("network down"));

    renderEditor();
    await openEditorAndReplace("keep me");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    expect(await screen.findByTestId("vault-editor-save-error")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("vault-editor-retry"));

    await waitFor(() => {
      expect(mockSave).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByText("keep me")).toBeInTheDocument();
  });

  it("offers to create the note when the save target was deleted externally", async () => {
    mockSave.mockRejectedValueOnce(new ApiError(404, "not found"));

    renderEditor();
    await openEditorAndReplace("recreated body");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    expect(await screen.findByTestId("vault-editor-missing")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("vault-editor-create"));

    await waitFor(() => {
      expect(mockCreate).toHaveBeenCalledWith({
        vault_id: VAULT_ID,
        relative_path: PATH,
        content: "recreated body",
      });
    });
    expect(await screen.findByText("recreated body")).toBeInTheDocument();
  });

  it("offers the create flow when the note is already missing on load", async () => {
    mockGet.mockRejectedValueOnce(new ApiError(404, "not found"));

    renderEditor();

    expect(await screen.findByTestId("vault-editor-missing")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("vault-editor-create"));

    await waitFor(() => {
      expect(mockCreate).toHaveBeenCalledWith({
        vault_id: VAULT_ID,
        relative_path: PATH,
        content: "",
      });
    });
  });

  it("does not offer creation from a read-only surface", async () => {
    mockGet.mockRejectedValueOnce(new ApiError(404, "not found"));

    renderEditor(false);

    expect(await screen.findByTestId("vault-editor-load-retry")).toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-missing")).not.toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-edit")).not.toBeInTheDocument();
  });

  it("keeps the create action available when the create request fails", async () => {
    mockSave.mockRejectedValueOnce(new ApiError(404, "not found"));
    mockCreate.mockRejectedValueOnce(new Error("create failed"));

    renderEditor();
    await openEditorAndReplace("draft body");
    await userEvent.click(screen.getByTestId("vault-editor-save"));
    await userEvent.click(await screen.findByTestId("vault-editor-create"));

    expect(await screen.findByTestId("vault-editor-save-error")).toBeInTheDocument();
    expect(screen.getByTestId("vault-editor-missing")).toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-retry")).not.toBeInTheDocument();
  });

  it("retains an unsaved draft across note switches and restores it on return", async () => {
    mockGet.mockImplementation((path) =>
      Promise.resolve(
        path === PATH
          ? fileResponse("A body", "rev-a")
          : {
              content: "B body",
              relative_path: "notes/b.md",
              vault_id: VAULT_ID,
              vault_name: "Personal",
              revision: "rev-b",
            },
      ),
    );

    const { rerender } = renderEditor();
    await screen.findByText("A body");
    await openEditorAndReplace("A draft");

    rerender(
      <VaultMarkdownEditor
        relativePath="notes/b.md"
        vaultId={VAULT_ID}
        notify={vi.fn()}
        editable
      />,
    );
    expect(await screen.findByText("B body")).toBeInTheDocument();
    expect(screen.queryByTestId("vault-editor-held-draft")).not.toBeInTheDocument();

    rerender(
      <VaultMarkdownEditor
        relativePath={PATH}
        vaultId={VAULT_ID}
        notify={vi.fn()}
        editable
      />,
    );
    expect(await screen.findByTestId("vault-editor-held-draft")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("vault-editor-restore-draft"));
    expect(screen.getByTestId("vault-editor-textarea")).toHaveValue("A draft");
  });

  it("ignores a save response that arrives after the selected note changed", async () => {
    let resolveSave!: (value: {
      vault_id: string;
      relative_path: string;
      bytes_written: number;
      revision: string;
    }) => void;
    mockSave.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSave = resolve;
      }),
    );
    mockGet.mockImplementation((path) =>
      Promise.resolve(
        path === PATH
          ? fileResponse("A body", "rev-a")
          : {
              content: "B body",
              relative_path: "notes/b.md",
              vault_id: VAULT_ID,
              vault_name: "Personal",
              revision: "rev-b",
            },
      ),
    );

    const { rerender } = renderEditor();
    await openEditorAndReplace("A draft");
    await userEvent.click(screen.getByTestId("vault-editor-save"));

    rerender(
      <VaultMarkdownEditor
        relativePath="notes/b.md"
        vaultId={VAULT_ID}
        notify={vi.fn()}
        editable
      />,
    );
    expect(await screen.findByText("B body")).toBeInTheDocument();

    resolveSave({
      vault_id: VAULT_ID,
      relative_path: PATH,
      bytes_written: 4,
      revision: "rev-a2",
    });

    await waitFor(() => {
      expect(mockSave).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText("B body")).toBeInTheDocument();
    expect(screen.queryByText("A draft")).not.toBeInTheDocument();
  });
});
