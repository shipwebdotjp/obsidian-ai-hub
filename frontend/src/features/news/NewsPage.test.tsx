import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api/client", () => ({
  listNews: vi.fn(),
  setNewsMark: vi.fn(),
  deleteNewsMark: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import {
  deleteNewsMark,
  listNews,
  setNewsMark,
} from "../../api/client";
import type { NewsArticle, NewsListResponse } from "../../api/types";
import NewsPage from "./NewsPage";

const mockListNews = vi.mocked(listNews);
const mockSetNewsMark = vi.mocked(setNewsMark);
const mockDeleteNewsMark = vi.mocked(deleteNewsMark);

const originalClipboard = Object.getOwnPropertyDescriptor(
  navigator,
  "clipboard",
);

const DESKTOP_QUERY = "(min-width: 768px)";

let desktopViewport = false;

function useDesktopViewport(): void {
  desktopViewport = true;
}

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
  mark: null,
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
  mark: null,
};

const candidateMark = {
  status: "candidate" as const,
  note: "既存メモ",
  marked_at: "2026-11-10T00:00:00+00:00",
  updated_at: "2026-11-10T00:00:00+00:00",
};

const candidateArticle: NewsArticle = {
  ...article1,
  mark: candidateMark,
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

function lastParams() {
  return mockListNews.mock.calls.at(-1)?.[0];
}

async function toggleDesktopFilters(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByTestId("news-filter-toggle"));
}

describe("NewsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSetNewsMark.mockReset();
    mockDeleteNewsMark.mockReset();
    desktopViewport = false;
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      writable: true,
      value: vi.fn((query: string) => ({
        matches: desktopViewport && query === DESKTOP_QUERY,
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    mockListNews.mockResolvedValue(makeResponse());
  });

  afterEach(() => {
    if (originalClipboard) {
      Object.defineProperty(navigator, "clipboard", originalClipboard);
    } else {
      delete (navigator as { clipboard?: Clipboard }).clipboard;
    }
  });

  it("loads the first page without a date range", async () => {
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    expect(mockListNews.mock.calls[0]?.[0]).toMatchObject({
      limit: 20,
      offset: 0,
    });
    expect(mockListNews.mock.calls[0]?.[0]?.from_date).toBeUndefined();
    expect(mockListNews.mock.calls[0]?.[0]?.to_date).toBeUndefined();
  });

  it("toggles the long summary from the read more button", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    const toggle = screen.getByTestId("news-toggle-a1");
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);
    expect(screen.getByText("Long summary one")).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      screen
        .getByTestId("news-long-a1")
        .compareDocumentPosition(screen.getByTestId("news-copy-markdown-a1")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    await user.click(toggle);
    expect(screen.queryByText("Long summary one")).not.toBeInTheDocument();
    expect(screen.queryByTestId("news-toggle-a2")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Article Two" }),
    ).toBeInTheDocument();
  });

  it("links the title only for valid http(s) urls", async () => {
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    const link = screen.getByTestId("news-title-link-a1");
    expect(link).toHaveAttribute("href", "https://example.com/a1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("rel")).toContain("noreferrer");
    expect(screen.queryByTestId("news-title-link-a2")).not.toBeInTheDocument();
  });

  it("copies an article as Markdown with frontmatter", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    expect(
      screen.queryByTestId("news-copy-markdown-a1"),
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("news-copy-markdown-a2")).toBeInTheDocument();

    await user.click(screen.getByTestId("news-toggle-a1"));
    await user.click(screen.getByTestId("news-copy-markdown-a1"));

    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    const markdown = writeText.mock.calls[0]?.[0] as string;
    expect(markdown.startsWith("---\n")).toBe(true);
    expect(markdown).toContain('title: "Article One"');
    expect(markdown).toContain('  - "agent"');
    expect(markdown).toContain("# Article One");
    expect(markdown).toContain("## サマリ");
    expect(markdown).toContain("## 本文");
  });

  it("keeps mobile filter changes in a draft until applied", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    mockListNews.mockClear();

    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByTestId("news-source-section"));
    await user.click(screen.getByTestId("news-source-1"));

    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(mockListNews).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("news-filter-apply"));

    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ source_id: [1], offset: 0 }),
      );
    });
    expect(screen.queryByTestId("news-filter-sheet")).not.toBeInTheDocument();
  });

  it("discards the mobile filter draft when the sheet is closed", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    mockListNews.mockClear();

    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByTestId("news-source-section"));
    await user.click(screen.getByTestId("news-source-1"));
    await user.click(screen.getByTestId("news-filter-close"));

    expect(screen.queryByTestId("news-filter-sheet")).not.toBeInTheDocument();
    expect(mockListNews).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByTestId("news-source-section"));
    expect(screen.getByTestId("news-source-1")).not.toBeChecked();
  });

  it("discards the mobile filter draft on Escape", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    mockListNews.mockClear();

    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByLabelText("スコア下限"));
    await user.keyboard("50");
    await user.keyboard("{Escape}");

    expect(screen.queryByTestId("news-filter-sheet")).not.toBeInTheDocument();
    expect(mockListNews).not.toHaveBeenCalled();
  });

  it("clears a mobile filter group from its section header", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByTestId("news-source-section"));
    await user.click(screen.getByTestId("news-source-1"));

    expect(screen.getByTestId("news-source-1")).toBeChecked();
    await user.click(screen.getByTestId("news-source-section-clear"));

    expect(screen.getByTestId("news-source-1")).not.toBeChecked();
    expect(
      screen.queryByTestId("news-source-section-clear"),
    ).not.toBeInTheDocument();
  });

  it("resets the mobile filter draft to the defaults", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    mockListNews.mockClear();

    await user.click(screen.getByTestId("news-filter-open"));
    await user.click(screen.getByTestId("news-source-section"));
    await user.click(screen.getByTestId("news-source-1"));
    await user.click(screen.getByTestId("news-filter-reset"));

    expect(screen.getByTestId("news-source-1")).not.toBeChecked();
    await user.click(screen.getByTestId("news-filter-apply"));

    await waitFor(() => {
      expect(lastParams()?.source_id).toBeUndefined();
    });
    expect(mockListNews).not.toHaveBeenCalledWith(
      expect.objectContaining({ source_id: [1] }),
    );
  });

  it("replaces only the same filter kind from card metadata", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();

    await user.type(screen.getByLabelText("NEWS を検索"), "one");
    await waitFor(() => {
      expect(lastParams()).toEqual(expect.objectContaining({ q: "one" }));
    });

    await user.click(screen.getByTestId("news-card-source-a1"));
    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ source_id: [1], q: "one" }),
      );
    });

    await user.click(screen.getByTestId("news-card-source-a2"));
    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ source_id: [2], q: "one" }),
      );
    });

    await user.click(screen.getByTestId("news-card-tag-a1-0"));
    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ tag: ["agent"], q: "one" }),
      );
    });

    await user.click(screen.getByTestId("news-card-tag-a2-0"));
    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ tag: ["llm"], q: "one" }),
      );
    });

    await user.click(screen.getByTestId("news-card-category-a1"));
    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({
          category: ["ai"],
          source_id: [2],
          tag: ["llm"],
          q: "one",
        }),
      );
    });
    expect(lastParams()?.from_date).toBeUndefined();
    expect(lastParams()?.min_score).toBeUndefined();
  });

  it("applies desktop filters immediately and returns to the first page", async () => {
    useDesktopViewport();
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "次へ" }));
    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 20 }),
      );
    });

    await toggleDesktopFilters(user);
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

  it("collapses desktop filters by default and toggles them from the keyboard", async () => {
    useDesktopViewport();
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    const toggle = screen.getByTestId("news-filter-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("news-filter-summary-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("news-source-group")).not.toBeInTheDocument();

    toggle.focus();
    await user.keyboard("{Enter}");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("news-source-group")).toBeInTheDocument();
    expect(screen.getByTestId("news-filter-summary-empty")).toBeInTheDocument();

    await user.keyboard("{Enter}");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("news-source-group")).not.toBeInTheDocument();
    expect(screen.getByTestId("news-filter-summary-empty")).toBeInTheDocument();
  });

  it("summarizes selected filters while the desktop panel is collapsed", async () => {
    useDesktopViewport();
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await toggleDesktopFilters(user);
    await user.click(screen.getByTestId("news-source-1"));
    await user.click(screen.getByTestId("news-category-ai"));
    await user.click(screen.getByTestId("news-tag-agent"));

    await waitFor(() => {
      expect(mockListNews).toHaveBeenLastCalledWith(
        expect.objectContaining({
          source_id: [1],
          category: ["ai"],
          tag: ["agent"],
        }),
      );
    });

    expect(screen.getByTestId("news-filter-summary-sources")).toHaveTextContent(
      "Source One",
    );

    await toggleDesktopFilters(user);
    expect(screen.getByTestId("news-filter-toggle")).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.queryByTestId("news-source-group")).not.toBeInTheDocument();
    expect(screen.getByTestId("news-filter-summary-sources")).toHaveTextContent(
      "Source One",
    );
    expect(
      screen.getByTestId("news-filter-summary-categories"),
    ).toHaveTextContent("ai");
    expect(screen.getByTestId("news-filter-summary-tags")).toHaveTextContent(
      "agent",
    );
  });

  it("scrolls the results to the top when the page changes", async () => {
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    const list = screen.getByTestId("news-list-scroll");
    list.scrollTop = 400;

    await user.click(screen.getByRole("button", { name: "次へ" }));

    await waitFor(() => expect(list.scrollTop).toBe(0));
  });

  it("does not fetch the stale page when a filter changes", async () => {
    useDesktopViewport();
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
    await toggleDesktopFilters(user);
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
    useDesktopViewport();
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await toggleDesktopFilters(user);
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

  it("marks an article as a candidate and reveals the note editor", async () => {
    const user = userEvent.setup();
    mockSetNewsMark.mockResolvedValue({
      status: "candidate",
      note: null,
      marked_at: "2026-11-10T00:00:00+00:00",
      updated_at: "2026-11-10T00:00:00+00:00",
      source_sync: "ok",
    });
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.click(screen.getByTestId("news-star-a1"));

    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenCalledWith("a1", {
        status: "candidate",
        note: "",
      });
    });
    expect(screen.getByTestId("news-note-a1")).toBeInTheDocument();
    expect(screen.getByTestId("news-select-a1")).toBeInTheDocument();
  });

  it("keeps the star and warns when the source mark sync fails", async () => {
    const user = userEvent.setup();
    mockSetNewsMark.mockResolvedValue({
      ...candidateMark,
      note: null,
      source_sync: "failed",
    });
    render(<NewsPage />);

    await user.click(await screen.findByTestId("news-star-a1"));

    expect(
      await screen.findByTestId("news-source-sync-warning"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("news-note-a1")).toBeInTheDocument();
  });

  it("does not hide a failed source sync warning on note autosave", async () => {
    const user = userEvent.setup();
    mockSetNewsMark
      .mockResolvedValueOnce({
        ...candidateMark,
        note: null,
        source_sync: "failed",
      })
      .mockResolvedValueOnce({
        ...candidateMark,
        note: "メモ",
        source_sync: "skipped",
      });
    render(<NewsPage />);

    await user.click(await screen.findByTestId("news-star-a1"));
    expect(
      await screen.findByTestId("news-source-sync-warning"),
    ).toBeInTheDocument();

    const note = screen.getByTestId("news-note-a1");
    await user.type(note, "メモ");
    await user.tab();

    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByTestId("news-source-sync-warning")).toBeInTheDocument();
  });

  it("promotes a candidate to selected and back", async () => {
    const user = userEvent.setup();
    mockListNews.mockResolvedValue(
      makeResponse({ items: [candidateArticle], total: 1 }),
    );
    mockSetNewsMark
      .mockResolvedValueOnce({
        ...candidateMark,
        status: "selected",
        source_sync: "ok",
      })
      .mockResolvedValueOnce({ ...candidateMark, source_sync: "ok" });
    render(<NewsPage />);

    await user.click(await screen.findByTestId("news-select-a1"));
    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenLastCalledWith("a1", {
        status: "selected",
        note: "既存メモ",
      });
    });

    await user.click(screen.getByTestId("news-select-a1"));
    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenLastCalledWith("a1", {
        status: "candidate",
        note: "既存メモ",
      });
    });
  });

  it("auto-saves the note when the field loses focus", async () => {
    const user = userEvent.setup();
    mockListNews.mockResolvedValue(
      makeResponse({ items: [candidateArticle], total: 1 }),
    );
    mockSetNewsMark.mockResolvedValue({
      ...candidateMark,
      note: "新しいメモ",
      source_sync: "ok",
    });
    render(<NewsPage />);

    const note = await screen.findByTestId("news-note-a1");
    await user.clear(note);
    await user.type(note, "新しいメモ");
    await user.tab();

    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenCalledWith("a1", {
        status: "candidate",
        note: "新しいメモ",
      });
    });
  });

  it("asks before discarding a candidate note and deletes the mark", async () => {
    const user = userEvent.setup();
    mockListNews.mockResolvedValue(
      makeResponse({ items: [candidateArticle], total: 1 }),
    );
    mockDeleteNewsMark.mockResolvedValue({
      deleted: true,
      source_sync: "ok",
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
    render(<NewsPage />);

    await user.click(await screen.findByTestId("news-star-a1"));
    expect(mockDeleteNewsMark).not.toHaveBeenCalled();

    confirm.mockReturnValueOnce(true);
    await user.click(screen.getByTestId("news-star-a1"));
    await waitFor(() => {
      expect(mockDeleteNewsMark).toHaveBeenCalledWith("a1");
    });
    confirm.mockRestore();
  });

  it("saves the note together with the selected status when promoting after typing", async () => {
    const user = userEvent.setup();
    mockListNews.mockResolvedValue(
      makeResponse({ items: [candidateArticle], total: 1 }),
    );
    mockSetNewsMark.mockResolvedValue({
      ...candidateMark,
      status: "selected",
      note: "追記",
      source_sync: "ok",
    });
    render(<NewsPage />);

    const note = await screen.findByTestId("news-note-a1");
    await user.clear(note);
    await user.type(note, "追記");
    await user.click(screen.getByTestId("news-select-a1"));

    await waitFor(() => {
      expect(mockSetNewsMark).toHaveBeenCalledTimes(1);
    });
    expect(mockSetNewsMark).toHaveBeenCalledWith("a1", {
      status: "selected",
      note: "追記",
    });
  });

  it("filters by mark from the desktop header", async () => {
    useDesktopViewport();
    const user = userEvent.setup();
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.selectOptions(screen.getByTestId("news-mark-filter"), "selected");

    await waitFor(() => {
      expect(lastParams()).toEqual(
        expect.objectContaining({ mark: "selected" }),
      );
    });
  });

  it("keeps the source sync warning after a filtered refresh", async () => {
    useDesktopViewport();
    const user = userEvent.setup();
    mockSetNewsMark.mockResolvedValue({
      ...candidateMark,
      note: null,
      source_sync: "failed",
    });
    render(<NewsPage />);

    expect(await screen.findByText("Article One")).toBeInTheDocument();
    await user.selectOptions(screen.getByTestId("news-mark-filter"), "none");
    await waitFor(() => {
      expect(mockListNews).toHaveBeenCalledTimes(2);
    });

    await user.click(screen.getByTestId("news-star-a1"));

    await waitFor(() => {
      expect(mockListNews).toHaveBeenCalledTimes(3);
    });
    expect(screen.getByTestId("news-source-sync-warning")).toBeInTheDocument();
  });
});
