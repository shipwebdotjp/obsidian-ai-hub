import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NotebooksPage from "./NotebooksPage";
import { ROUTES } from "../../constants/routes";

vi.mock("./notebookApi", () => ({
  listNotebooks: vi.fn(),
  createNotebook: vi.fn(),
}));

vi.mock("../../hooks/useVaults", () => ({
  useVaults: () => ({
    vaults: [
      { vault_id: "main", display_name: "Personal", is_primary: true },
    ],
    primary: { vault_id: "main", display_name: "Personal", is_primary: true },
    error: null,
    loading: false,
  }),
  vaultLabel: (vault: { display_name: string; vault_id: string }) =>
    `${vault.display_name} (${vault.vault_id})`,
}));

vi.mock("./NotebookDetailPanel", () => ({
  default: () => <div data-testid="notebook-detail-stub" />,
}));

import { createNotebook, listNotebooks } from "./notebookApi";

const mockListNotebooks = vi.mocked(listNotebooks);
const mockCreateNotebook = vi.mocked(createNotebook);

const NOTEBOOKS = [
  {
    notebook_id: "nb1",
    name: "講演準備",
    description: "秋の講演",
    status: "active" as const,
    default_vault_id: "main",
    default_note_dir: "Notebooks/講演",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
    source_count: 2,
    note_count: 1,
    chat_count: 3,
  },
];

function renderPage() {
  render(
    <MemoryRouter initialEntries={[ROUTES.NOTEBOOKS]}>
      <Routes>
        <Route path={ROUTES.NOTEBOOKS} element={<NotebooksPage />} />
        <Route
          path={ROUTES.NOTEBOOK_DETAIL}
          element={<div data-testid="detail-route-stub" />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

function renderDetailPage() {
  render(
    <MemoryRouter initialEntries={[`${ROUTES.NOTEBOOKS}/nb1`]}>
      <Routes>
        <Route path={ROUTES.NOTEBOOKS} element={<NotebooksPage />} />
        <Route path={ROUTES.NOTEBOOK_DETAIL} element={<NotebooksPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockListNotebooks.mockResolvedValue({ items: NOTEBOOKS, total: 1 });
  mockCreateNotebook.mockResolvedValue({ notebook: NOTEBOOKS[0]! });
});

describe("NotebooksPage", () => {
  it("loads the active notebooks and opens a row", async () => {
    const user = userEvent.setup();
    renderPage();

    const row = await screen.findByTestId("notebook-row");
    expect(mockListNotebooks).toHaveBeenCalledWith({ status: "active" });

    await user.click(row);
    expect(await screen.findByTestId("detail-route-stub")).toBeInTheDocument();
  });

  it("shows only the detail when a notebook is selected", async () => {
    renderDetailPage();

    expect(await screen.findByTestId("notebook-detail-stub")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Notebookステータスフィルター"),
    ).not.toBeInTheDocument();
    expect(mockListNotebooks).not.toHaveBeenCalled();
  });

  it("reloads with the selected status filter", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("notebook-row");

    await user.selectOptions(
      screen.getByLabelText("Notebookステータスフィルター"),
      "archive",
    );

    await waitFor(() => {
      expect(mockListNotebooks).toHaveBeenCalledWith({ status: "archive" });
    });
  });

  it("creates a notebook and navigates to its detail", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("notebook-row");

    await user.click(screen.getByTestId("notebook-create-open"));
    await user.type(screen.getByTestId("notebook-create-name"), "新しいNotebook");
    await user.type(
      screen.getByTestId("notebook-create-description"),
      "説明",
    );
    await user.click(screen.getByTestId("notebook-create-submit"));

    await waitFor(() => {
      expect(mockCreateNotebook).toHaveBeenCalledWith(
        expect.objectContaining({
          name: "新しいNotebook",
          description: "説明",
          default_vault_id: "main",
        }),
      );
    });
    expect(await screen.findByTestId("detail-route-stub")).toBeInTheDocument();
  });
});
