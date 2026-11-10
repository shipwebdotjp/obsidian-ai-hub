import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api/client", () => ({
  listNews: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import { listNews } from "../../api/client";
import type { NewsArticle, NewsListResponse } from "../../api/types";
import NewsPage from "./NewsPage";

const mockListNews = vi.mocked(listNews);

const article1: NewsArticle = {
  id: "a1",
  source_id: 1,
  source_name: "Source One",
  title: "Article One",
  summary: "Short summary one",
  long_summary: "Long summary one",
  category: "ai",
  tags: ["agent"],
  score: 80,
  url: "https://example.com/a1",
  published_at: "2026-11-09T12:00:00+00:00",
  created_at: "2026-11-09T00:00:00+00:00",
};

const article2: NewsArticle = {
  id: "a2",
  source_id: 2,
  source_name: "Source Two",
  title: "Article Two",
  summary: "Short summary two",
  long_summary: null,
  category: "news",
  tags: ["llm"],
  score: 20,
  url: "javascript:alert(1)",
  published_at: null,
  created_at: "2026-11-08T00:00:00+00:00",
};

function makeResponse(overrides: Partial<NewsListResponse> = {}): NewsListResponse {
  return {
    items: [article1, article2],
    total: 45,
    limit: 20,
    offset: 0,
    sources: [
      { source_id: 1, name: "Source One" },
      { source_id: 2, name: "Source Two" },
    ],
    categories: ["ai", "news"],
    tags: ["agent", "llm"],
    ...overrides,
  };
}

describe("NewsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListNews.mockResolvedValue(makeResponse());
  });

  it("expands a card to show the long summary and original link", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.click(screen.getByTestId("news-toggle-a1"));

    expect(screen.getByText("Long summary one")).toBeInTheDocument();
    const link = screen.getByTestId("news-original-link-a1");
    expect(link).toHaveAttribute("href", "https://example.com/a1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");

    await user.click(screen.getByTestId("news-toggle-a1"));
    expect(screen.queryByText("Long summary one")).not.toBeInTheDocument();
  });

  it("shows an explicit state when the article has no long summary", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article Two")).toBeInTheDocument();
    await user.click(screen.getByTestId("news-toggle-a2"));

    expect(screen.getByTestId("news-no-long-summary-a2")).toBeInTheDocument();
    expect(screen.queryByTestId("news-original-link-a2")).not.toBeInTheDocument();
  });

  it("sends repeated multi-select filters and returns to the first page", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "次へ" }));
    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      );
    });

    await user.click(screen.getByTestId("news-source-1"));
    await user.click(screen.getByTestId("news-source-2"));
    await user.click(screen.getByTestId("news-category-ai"));
    await user.click(screen.getByTestId("news-tag-agent"));

    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({
          source_id: [1, 2],
          category: ["ai"],
          tag: ["agent"],
          offset: 0,
        }),
      );
    });
  });

  it("does not fetch the stale page when a filter changes", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "次へ" }));
    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      );
    });

    mockListNews.mockClear();
    await user.click(screen.getByTestId("news-source-1"));
    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({ source_id: [1], offset: 0 }),
      );
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(
      mockListNews.mock.calls.every((call) => call[0]?.offset === 0),
    ).toBe(true);
  });

  it("clears all selected values in a filter group", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.click(screen.getByTestId("news-source-1"));
    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({ source_id: [1] }),
      );
    });

    await user.click(screen.getByTestId("news-source-clear"));

    await waitFor(() => {
      const lastCall = mockListNews.mock.calls.at(-1)?.[0];
      expect(lastCall?.source_id).toBeUndefined();
    });
  });

  it("shows the empty state when no article matches", async () => {
    mockListNews.mockResolvedValue(makeResponse({ items: [], total: 0 }));
    render(<NewsPage />);

    expect(await screen.findByTestId("news-empty")).toBeInTheDocument();
  });

  it("shows an error state when loading fails", async () => {
    mockListNews.mockRejectedValue(new Error("network down"));
    render(<NewsPage />);

    expect(await screen.findByTestId("news-error")).toBeInTheDocument();
  });
});
