import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import NotebookDetailPanel from "./NotebookDetailPanel";
import type { NotebookDetailResponse } from "./types";

const widthState = vi.hoisted(() => ({ width: 1400 as number | null }));

vi.mock("./notebookApi", () => ({
  getNotebook: vi.fn(),
  archiveNotebook: vi.fn(),
  unarchiveNotebook: vi.fn(),
}));

vi.mock("../../hooks/useElementWidth", () => ({
  useElementWidth: () => ({ ref: { current: null }, width: widthState.width }),
}));

vi.mock("./SourcesTab", () => ({
  default: () => <div data-testid="sources-tab" />,
}));
vi.mock("./NotesTab", () => ({
  default: () => <div data-testid="notes-tab" />,
}));
vi.mock("./ChatsTab", () => ({
  default: ({
    onOpenChat,
  }: {
    onOpenChat: (sessionId: string) => void;
  }) => (
    <div data-testid="chats-tab">
      <button
        type="button"
        data-testid="chats-tab-open"
        onClick={() => onOpenChat("s1")}
      >
        open
      </button>
    </div>
  ),
}));

vi.mock("../agents/AgentChatWorkspace", () => ({
  default: ({ sessionId }: { sessionId: string }) => (
    <div data-testid="embedded-chat" data-session={sessionId} />
  ),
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
  chats: [
    {
      session_id: "s1",
      agent_id: "a1",
      title: "構成の相談",
      updated_at: "2026-01-03T00:00:00Z",
    },
  ],
};

function renderPanel() {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const onOpenChatInAgents = vi.fn();
  const onBack = vi.fn();
  render(
    <NotebookDetailPanel
      notebookId="nb1"
      onChanged={onChanged}
      onOpenChatInAgents={onOpenChatInAgents}
      onBack={onBack}
    />,
  );
  return { onChanged, onOpenChatInAgents, onBack };
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  widthState.width = 1400;
  mockGetNotebook.mockResolvedValue(DETAIL);
  mockArchive.mockResolvedValue({
    notebook: { ...DETAIL.notebook, status: "archive" },
  });
  mockUnarchive.mockResolvedValue({ notebook: DETAIL.notebook });
});

describe("NotebookDetailPanel", () => {
  it("shows sources, notes, and chats panes together at wide width", async () => {
    renderPanel();

    expect(await screen.findByTestId("sources-tab")).toBeInTheDocument();
    expect(screen.getByTestId("notes-tab")).toBeInTheDocument();
    expect(screen.getByTestId("chats-tab")).toBeInTheDocument();
    expect(screen.getByTestId("notebook-toggle-sources")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByTestId("notebook-toggle-chats")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.queryByTestId("notebook-tab-notes")).not.toBeInTheDocument();
  });

  it("closes and reopens panes with the header toggles", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("sources-tab");

    await user.click(screen.getByTestId("notebook-toggle-sources"));
    expect(screen.getByTestId("notebook-toggle-sources")).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.getByTestId("notebook-pane-sources")).toHaveClass("hidden");
    expect(screen.getByTestId("notebook-pane-notes")).not.toHaveClass("hidden");

    await user.click(screen.getByTestId("notebook-close-chats"));
    expect(screen.getByTestId("notebook-pane-chats")).toHaveClass("hidden");

    await user.click(screen.getByTestId("notebook-toggle-sources"));
    expect(screen.getByTestId("notebook-pane-sources")).not.toHaveClass(
      "hidden",
    );
  });

  it("calls onBack from the list navigation", async () => {
    const user = userEvent.setup();
    const { onBack } = renderPanel();
    await screen.findByTestId("notes-tab");

    await user.click(screen.getByTestId("notebook-back"));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("collapses notebook metadata at narrow width until toggled", async () => {
    widthState.width = 500;
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("notes-tab");

    expect(screen.queryByText("秋の講演")).not.toBeInTheDocument();
    const toggle = screen.getByTestId("notebook-meta-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("秋の講演")).toBeInTheDocument();

    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("秋の講演")).not.toBeInTheDocument();
  });

  it("shows notebook metadata directly at wide width", async () => {
    renderPanel();
    await screen.findByTestId("sources-tab");

    expect(screen.getByText("秋の講演")).toBeInTheDocument();
    expect(screen.queryByTestId("notebook-meta-toggle")).not.toBeInTheDocument();
  });

  it("does not repeat pane headers below the tabs at narrow width", async () => {
    widthState.width = 500;
    renderPanel();
    await screen.findByTestId("notes-tab");

    expect(
      screen.getByTestId("notebook-pane-sources").querySelector(
        '[data-testid="notebook-close-sources"]',
      ),
    ).toBeNull();
    expect(
      screen.getByTestId("notebook-pane-chats").textContent,
    ).not.toContain("会話 (1)");
    expect(
      screen.getByTestId("notebook-pane-sources").textContent,
    ).not.toContain("資料 (0)");
  });

  it("uses segmented tabs and defaults to notes at narrow width", async () => {
    widthState.width = 500;
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("notes-tab");

    expect(screen.queryByTestId("notebook-toggle-sources")).not.toBeInTheDocument();
    expect(screen.getByTestId("notebook-tab-notes")).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByTestId("notebook-pane-notes")).not.toHaveClass("hidden");
    expect(screen.getByTestId("notebook-pane-sources")).toHaveClass("hidden");
    expect(screen.queryByTestId("chats-tab")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("notebook-tab-chats"));
    expect(await screen.findByTestId("chats-tab")).toBeInTheDocument();

    await user.click(screen.getByTestId("notebook-tab-sources"));
    expect(screen.getByTestId("notebook-pane-sources")).not.toHaveClass(
      "hidden",
    );
    expect(screen.getByTestId("notebook-pane-notes")).toHaveClass("hidden");
  });

  it("opens a chat embedded in the pane and can open it in the agents screen", async () => {
    const user = userEvent.setup();
    const { onOpenChatInAgents } = renderPanel();
    await screen.findByTestId("chats-tab");

    await user.click(screen.getByTestId("chats-tab-open"));

    const embedded = await screen.findByTestId("embedded-chat");
    expect(embedded).toHaveAttribute("data-session", "s1");
    expect(screen.getByTestId("chat-session-select")).toBeInTheDocument();

    await user.click(screen.getByTestId("chat-open-fullscreen"));
    expect(onOpenChatInAgents).toHaveBeenCalledWith("s1");
  });

  it("resizes the sources pane with the separator keyboard", async () => {
    const user = userEvent.setup();
    renderPanel();
    await screen.findByTestId("sources-tab");

    const separators = screen.getAllByRole("separator");
    expect(separators).toHaveLength(2);
    expect(screen.getByTestId("notebook-pane-sources")).toHaveStyle({
      width: "352px",
    });

    separators[0]?.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByTestId("notebook-pane-sources")).toHaveStyle({
      width: "368px",
    });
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
    expect(mockUnarchive).toHaveBeenCalledWith("nb1");
  });
});
