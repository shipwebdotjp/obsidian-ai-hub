import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import RealtimePage from "./RealtimePage";
import { getLiveStatus, listAgents } from "../../api/client";

vi.mock("../../api/client", () => ({
  getLiveStatus: vi.fn(),
  listAgents: vi.fn(),
  createLiveSession: vi.fn(),
  getLiveSession: vi.fn(),
  closeLiveSession: vi.fn(),
  closeLiveSessionKeepalive: vi.fn(),
  cancelLiveDelegation: vi.fn(),
  getToken: vi.fn(() => "token"),
  ApiError: class ApiError extends Error {
    status: number;
    body: any;
    constructor(status: number, message: string, body?: any) {
      super(message);
      this.status = status;
      this.body = body;
    }
  },
}));

const agent = { agent_id: "agent_1", name: "Agent One" } as any;

beforeEach(() => {
  vi.mocked(listAgents).mockResolvedValue({ agents: [agent] } as any);
  localStorage.clear();
  sessionStorage.clear();
});

describe("RealtimePage", () => {
  it("disables start and shows reason when api key is missing", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue({
      enabled: true, model: "gpt-live-1.2", voice: "harema", speech_eagerness: "medium",
      idle_timeout_s: 60, max_session_minutes: 60, max_queued_delegations: 4, api_key_configured: false,
    });
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/API キーが設定されていません/)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "開始" })).toBeDisabled();
  });

  it("remembers last selected agent", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue({
      enabled: true, model: "gpt-live-1.2", voice: "harema", speech_eagerness: "medium",
      idle_timeout_s: 60, max_session_minutes: 60, max_queued_delegations: 4, api_key_configured: true,
    });
    localStorage.setItem("obsidian-ai-hub:realtime-agent-id", "agent_1");
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect(select.value).toBe("agent_1");
  });
});
