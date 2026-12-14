import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ChatsTab from "./ChatsTab";
import type { Agent } from "../../api/types";
import type { Notebook, NotebookChatItem } from "./types";

vi.mock("../../api/client", () => ({
  listAgents: vi.fn(),
}));

vi.mock("./notebookApi", () => ({
  createNotebookChat: vi.fn(),
}));

import { listAgents } from "../../api/client";
import { createNotebookChat } from "./notebookApi";

const mockListAgents = vi.mocked(listAgents);
const mockCreateChat = vi.mocked(createNotebookChat);

const NOTEBOOK: Notebook = {
  notebook_id: "nb1",
  name: "講演準備",
  description: null,
  status: "active",
  default_vault_id: "main",
  default_note_dir: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const AGENTS = [
  { agent_id: "a1", name: "Assistant" },
  { agent_id: "a2", name: "Writer" },
] as Agent[];

const CHATS: NotebookChatItem[] = [
  {
    session_id: "s1",
    agent_id: "a1",
    title: "構成の相談",
    updated_at: "2026-01-03T00:00:00Z",
  },
];

function renderTab(
  notebook: Notebook = NOTEBOOK,
  chats: NotebookChatItem[] = CHATS,
) {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const onOpenChat = vi.fn();
  render(
    <ChatsTab
      notebook={notebook}
      chats={chats}
      onChanged={onChanged}
      onOpenChat={onOpenChat}
    />,
  );
  return { onChanged, onOpenChat };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockListAgents.mockResolvedValue({ agents: AGENTS });
  mockCreateChat.mockResolvedValue({
    session: {
      session_id: "sess-new",
      agent_id: "a2",
      title: "新しい会話",
      created_at: "2026-01-04T00:00:00Z",
      updated_at: "2026-01-04T00:00:00Z",
    },
  });
});

describe("ChatsTab", () => {
  it("creates a notebook chat for the selected agent and opens it", async () => {
    const user = userEvent.setup();
    const { onChanged, onOpenChat } = renderTab();

    const select = screen.getByTestId("chat-agent-select");
    await waitFor(() => expect(select).toHaveValue("a1"));
    await user.selectOptions(select, "a2");
    await user.type(screen.getByTestId("chat-title"), "新しい会話");
    await user.click(screen.getByTestId("chat-create"));

    await waitFor(() => {
      expect(mockCreateChat).toHaveBeenCalledWith("nb1", {
        agent_id: "a2",
        title: "新しい会話",
      });
    });
    expect(onChanged).toHaveBeenCalled();
    expect(onOpenChat).toHaveBeenCalledWith("sess-new");
  });

  it("opens an existing notebook chat", async () => {
    const user = userEvent.setup();
    const { onOpenChat } = renderTab();

    await user.click(screen.getByTestId("chat-row"));
    expect(onOpenChat).toHaveBeenCalledWith("s1");
  });

  it("disables new chats for an archived notebook", async () => {
    renderTab({ ...NOTEBOOK, status: "archive" });
    await waitFor(() => {
      expect(screen.getByTestId("chat-create")).toBeDisabled();
    });
  });
});
