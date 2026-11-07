import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AgentHandoffPage from "../AgentHandoffPage";
import { AGENT_HANDOFF_REFS_PARAM } from "../../../constants/routes";
import type { Agent } from "../../../api/types";

vi.mock("../../../api/client", () => ({
  listAgents: vi.fn(),
}));

import { listAgents } from "../../../api/client";

const mockListAgents = vi.mocked(listAgents);

function makeAgent(overrides: Partial<Agent> = {}): Agent {
  return {
    agent_id: "agent_1",
    name: "リサーチ補助",
    system_prompt: "",
    provider: null,
    model: "gpt-5",
    tool_ids: [],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function LocationProbe() {
  const location = useLocation();
  return (
    <div
      data-testid="location-probe"
      data-pathname={location.pathname}
      data-search={location.search}
    />
  );
}

function handoffPath(refs: unknown): string {
  const q = new URLSearchParams({
    [AGENT_HANDOFF_REFS_PARAM]: JSON.stringify(refs),
  });
  return `/agents/handoff?${q.toString()}`;
}

function renderHandoff(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/agents/handoff" element={<AgentHandoffPage />} />
        <Route path="/agents/new/:agentId" element={<LocationProbe />} />
        <Route path="/agents" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("AgentHandoffPage", () => {
  it("starts a new chat for the chosen agent with the refs array", async () => {
    const refs = [
      { vault_id: "main", path: "research/report.md" },
      { vault_id: "ai", path: "notes/a.md" },
    ];
    mockListAgents.mockResolvedValue({
      agents: [
        makeAgent(),
        makeAgent({ agent_id: "agent_2", name: "別エージェント", pinned_at: "2026-01-02T00:00:00Z" }),
      ],
    });

    renderHandoff(handoffPath(refs));
    const user = userEvent.setup();

    await waitFor(() => {
      expect(mockListAgents).toHaveBeenCalledTimes(1);
    });
    expect(screen.getAllByTestId("agent-handoff-ref")).toHaveLength(2);

    await user.click(await screen.findByTestId("agent-handoff-agent-agent_2"));

    const probe = await screen.findByTestId("location-probe");
    expect(probe.getAttribute("data-pathname")).toBe("/agents/new/agent_2");
    const params = new URLSearchParams(probe.getAttribute("data-search") ?? "");
    expect(JSON.parse(params.get(AGENT_HANDOFF_REFS_PARAM) ?? "[]")).toEqual(refs);
  });

  it("carries a prompt alongside the refs", async () => {
    mockListAgents.mockResolvedValue({ agents: [makeAgent()] });
    const refs = [{ vault_id: "main", path: "research/report.md" }];
    const query = new URLSearchParams({
      [AGENT_HANDOFF_REFS_PARAM]: JSON.stringify(refs),
      prompt: "このレポートを要約して",
    });

    renderHandoff(`/agents/handoff?${query.toString()}`);
    const user = userEvent.setup();

    await waitFor(() => {
      expect(mockListAgents).toHaveBeenCalledTimes(1);
    });
    await user.click(await screen.findByTestId("agent-handoff-agent-agent_1"));

    const probe = await screen.findByTestId("location-probe");
    const params = new URLSearchParams(probe.getAttribute("data-search") ?? "");
    expect(params.get("prompt")).toBe("このレポートを要約して");
    expect(JSON.parse(params.get(AGENT_HANDOFF_REFS_PARAM) ?? "[]")).toEqual(refs);
  });

  it("does not offer agents when the refs payload is invalid", async () => {
    mockListAgents.mockResolvedValue({ agents: [makeAgent()] });

    renderHandoff(
      `/agents/handoff?${new URLSearchParams({
        [AGENT_HANDOFF_REFS_PARAM]: JSON.stringify([{ path: "not-markdown.txt" }]),
      }).toString()}`,
    );

    await waitFor(() => {
      expect(screen.queryAllByTestId(/agent-handoff-agent-/)).toHaveLength(0);
    });
    expect(mockListAgents).not.toHaveBeenCalled();

    const links = screen.getAllByRole("link");
    expect(links.some((link) => link.getAttribute("href") === "/agents")).toBe(true);
  });

  it("keeps the refs when the agent list cannot be loaded", async () => {
    mockListAgents.mockRejectedValue(new Error("boom"));

    renderHandoff(handoffPath([{ vault_id: "main", path: "research/report.md" }]));

    await waitFor(() => {
      expect(mockListAgents).toHaveBeenCalledTimes(1);
    });
    expect(screen.getAllByTestId("agent-handoff-ref")).toHaveLength(1);
  });
});
