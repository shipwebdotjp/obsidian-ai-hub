import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api/client", () => ({
  listTrendingOss: vi.fn(),
  listTrendingKeywords: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import { listTrendingOss, listTrendingKeywords } from "../../api/client";
import type {
  TrendKeywordListResponse,
  TrendOssListResponse,
} from "../../api/types";
import TrendsPage from "./TrendsPage";

const mockListOss = vi.mocked(listTrendingOss);
const mockListKeywords = vi.mocked(listTrendingKeywords);

function makeOssResponse(
  overrides: Partial<TrendOssListResponse> = {},
): TrendOssListResponse {
  return {
    items: [
      {
        id: "r1",
        rank: 1,
        full_name: "owner/alpha",
        owner: "owner",
        repo: "alpha",
        description: "Agent toolkit",
        stars: 1234,
        summary: "短い要約",
        long_summary: "長い要約の本文",
        tags: ["ai-agents", "typescript"],
        url: "https://github.com/owner/alpha",
        first_seen: "2026-11-18T04:00:00+00:00",
        published_at: "2026-11-19T04:00:00+00:00",
        is_new: true,
      },
      {
        id: "r2",
        rank: 2,
        full_name: "owner/beta",
        owner: "owner",
        repo: "beta",
        description: "Database helper",
        stars: null,
        summary: null,
        long_summary: null,
        tags: ["database"],
        url: null,
        first_seen: "2026-11-10T04:00:00+00:00",
        published_at: "2026-11-19T04:00:00+00:00",
        is_new: false,
      },
    ],
    total: 2,
    limit: 50,
    fetched_at: "2026-11-19T04:00:00+00:00",
    tags: ["ai-agents", "database", "typescript"],
    ...overrides,
  };
}

function makeKeywordResponse(): TrendKeywordListResponse {
  return {
    items: [
      {
        tag: "llm",
        velocity: 4.5,
        recent_count: 9,
        baseline_count: 1,
        is_new: false,
        article_total: 2,
        articles: [
          {
            id: "a1",
            title: "LLM news",
            summary: "関連記事の要約",
            source_name: "Feed",
            score: 80,
            url: "https://example.com/a1",
            published_at: "2026-11-19T03:00:00+00:00",
            created_at: "2026-11-19T03:00:00+00:00",
          },
        ],
      },
    ],
    total: 1,
    limit: 30,
    window: { recent_days: 7, baseline_days: 14, min_recent: 3 },
  };
}

describe("TrendsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListOss.mockResolvedValue(makeOssResponse());
    mockListKeywords.mockResolvedValue(makeKeywordResponse());
  });

  it("shows OSS candidates and opens the selected detail", async () => {
    const user = userEvent.setup();
    render(<TrendsPage />);

    expect(await screen.findByTestId("trend-oss-row-r1")).toBeInTheDocument();
    expect(screen.getByTestId("trend-oss-row-r2")).toBeInTheDocument();

    await user.click(screen.getByTestId("trend-oss-row-r1"));

    const detail = screen.getByTestId("trend-oss-detail");
    expect(within(detail).getByText("owner/alpha")).toBeInTheDocument();
    expect(within(detail).getByText("長い要約の本文")).toBeInTheDocument();
    expect(within(detail).getByText("Agent toolkit")).toBeInTheDocument();
    expect(mockListOss).toHaveBeenCalledWith({
      q: undefined,
      tag: undefined,
      limit: 50,
    });
    expect(mockListKeywords).not.toHaveBeenCalled();
  });

  it("loads keywords on the keyword tab and shows related articles", async () => {
    const user = userEvent.setup();
    render(<TrendsPage />);

    await screen.findByTestId("trend-oss-row-r1");
    await user.click(screen.getByRole("button", { name: "キーワード" }));

    await user.click(await screen.findByTestId("trend-keyword-row-llm"));

    const detail = screen.getByTestId("trend-keyword-detail");
    expect(within(detail).getByText("4.5×")).toBeInTheDocument();
    expect(within(detail).getByText("LLM news")).toBeInTheDocument();
    expect(within(detail).getByText("関連記事の要約")).toBeInTheDocument();
    expect(mockListKeywords).toHaveBeenCalledWith({
      q: undefined,
      limit: 30,
    });
  });

  it("filters the OSS list by a tag chosen in the detail", async () => {
    const user = userEvent.setup();
    render(<TrendsPage />);

    await user.click(await screen.findByTestId("trend-oss-row-r1"));
    const detail = screen.getByTestId("trend-oss-detail");
    await user.click(within(detail).getByRole("button", { name: "ai-agents" }));

    await waitFor(() =>
      expect(mockListOss).toHaveBeenLastCalledWith({
        q: undefined,
        tag: ["ai-agents"],
        limit: 50,
      }),
    );
    expect(
      screen.getByRole("button", { name: "タグ絞り込みを解除" }),
    ).toBeInTheDocument();
  });

  it("shows a retryable error when the data source fails", async () => {
    mockListOss.mockRejectedValueOnce(new Error("boom"));
    render(<TrendsPage />);

    expect(await screen.findByTestId("trend-oss-error")).toBeInTheDocument();
  });
});
