import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import ResearchDetailPanel from "./ResearchDetailPanel";

vi.mock("../../api/client", () => ({
  getResearchTheme: vi.fn(),
  reviewResearchTheme: vi.fn(),
  rerunResearchTheme: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import { getResearchTheme } from "../../api/client";
const mockGetResearchTheme = vi.mocked(getResearchTheme);

function agentLinks(): HTMLAnchorElement[] {
  return screen
    .queryAllByRole("link")
    .filter((el) =>
      (el as HTMLAnchorElement).href.includes("/agents/handoff?"),
    ) as HTMLAnchorElement[];
}

describe("ResearchDetailPanel consult link", () => {
  it("exposes a consult link carrying the vault ref when succeeded with a saved file", async () => {
    mockGetResearchTheme.mockResolvedValue({
      theme_id: "test-consult",
      status: "approved",
      theme: "consult theme",
      normalized_key: "consult-theme",
      related_theme_ids: [],
      latest_job: {
        job_id: "job-consult",
        status: "succeeded",
        markdown: "# Title\nbody\n",
        vault_id: "main",
        relative_path: "research/report_consult.md",
      },
    });

    render(
      <MemoryRouter>
        <ResearchDetailPanel
          themeId="test-consult"
          onChanged={vi.fn()}
          onOpenTheme={vi.fn()}
          notify={vi.fn()}
        />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(agentLinks().length).toBeGreaterThan(0);
    });
    const href = agentLinks()[0].href;
    const params = new URL(href).searchParams;
    expect(JSON.parse(params.get("refs") ?? "[]")).toEqual([
      { vault_id: "main", path: "research/report_consult.md" },
    ]);
  });

  it("hides the consult link when the job has no saved file", async () => {
    mockGetResearchTheme.mockResolvedValue({
      theme_id: "test-no-consult",
      status: "approved",
      theme: "no consult",
      normalized_key: "no-consult",
      related_theme_ids: [],
      latest_job: {
        job_id: "job-no-consult",
        status: "succeeded",
        markdown: "# Title\nbody\n",
        vault_id: null,
        relative_path: null,
      },
    });

    render(
      <MemoryRouter>
        <ResearchDetailPanel
          themeId="test-no-consult"
          onChanged={vi.fn()}
          onOpenTheme={vi.fn()}
          notify={vi.fn()}
        />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("no consult")).toBeInTheDocument();
    });
    expect(agentLinks().length).toBe(0);
  });
});
