import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SourcesTab from "./SourcesTab";
import type {
  NotebookPinnedPassage,
  NotebookSourceItem,
  SourceCandidate,
} from "./types";

vi.mock("./notebookApi", () => ({
  addNotebookPastedText: vi.fn(),
  addNotebookWebExtractSource: vi.fn(),
  uploadNotebookFile: vi.fn(),
  registerNotebookSource: vi.fn(),
  removeNotebookSource: vi.fn(),
  searchNotebookProvider: vi.fn(),
  updateNotebookSourcePolicy: vi.fn(),
  setNotebookBrief: vi.fn(),
  pinNotebookPassage: vi.fn(),
  unpinNotebookPassage: vi.fn(),
  enqueueNotebookFetch: vi.fn(),
  getNotebookFetchJob: vi.fn(),
  getNotebookSourceContent: vi.fn(),
}));

import {
  enqueueNotebookFetch,
  getNotebookFetchJob,
  pinNotebookPassage,
  searchNotebookProvider,
  setNotebookBrief,
  unpinNotebookPassage,
} from "./notebookApi";

const mockSetBrief = vi.mocked(setNotebookBrief);
const mockPin = vi.mocked(pinNotebookPassage);
const mockUnpin = vi.mocked(unpinNotebookPassage);
const mockFetch = vi.mocked(enqueueNotebookFetch);
const mockFetchJob = vi.mocked(getNotebookFetchJob);
const mockSearch = vi.mocked(searchNotebookProvider);

const SOURCE: NotebookSourceItem = {
  notebook_source_id: "nbs1",
  source: {
    source_id: "src1",
    provider_kind: "vectorsearch",
    canonical_key: "doc1",
    normalized_url: null,
    title: "資料1",
    language: "ja",
  },
  representation: { kind: "full_text", status: "ready" },
  context_policy: "pinned",
  added_at: "2026-01-01T00:00:00Z",
};

const PIN: NotebookPinnedPassage = {
  passage_id: "psg1",
  source_id: "src1",
  source_title: "資料1",
  position_label: "3",
  text: "固定した段落の本文",
  added_at: "2026-01-02T00:00:00Z",
};

function renderTab(
  props: Partial<React.ComponentProps<typeof SourcesTab>> = {},
) {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const notify = vi.fn();
  render(
    <SourcesTab
      notebookId="nb1"
      sources={[SOURCE]}
      brief=""
      pinnedPassages={[]}
      onChanged={onChanged}
      notify={notify}
      {...props}
    />,
  );
  return { onChanged, notify };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockSetBrief.mockResolvedValue({} as never);
  mockPin.mockResolvedValue({} as never);
  mockUnpin.mockResolvedValue({ notebook_id: "nb1", passage_id: "psg1", removed: true });
  mockFetch.mockResolvedValue({ job_id: "rep1", source_id: "src1", state: "pending" });
  mockFetchJob.mockResolvedValue({
    job_id: "rep1",
    source_id: "src1",
    state: "pending",
    in_progress: true,
    latest_representation: null,
    representations: [],
  });
});

describe("SourcesTab pinned context", () => {
  it("saves the edited brief", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab();

    await user.type(screen.getByTestId("notebook-brief-input"), "祈りについて話す");
    await user.click(screen.getByTestId("notebook-brief-save"));

    await waitFor(() => {
      expect(mockSetBrief).toHaveBeenCalledWith("nb1", "祈りについて話す");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("clears a stored brief", async () => {
    const user = userEvent.setup();
    renderTab({ brief: "既存のbrief" });

    await user.click(screen.getByTestId("notebook-brief-clear"));

    await waitFor(() => {
      expect(mockSetBrief).toHaveBeenCalledWith("nb1", "");
    });
  });

  it("disables the pinned policy until a brief or pin exists", async () => {
    renderTab({ sources: [{ ...SOURCE, context_policy: "manual" }] });
    const pinnedOption = within(screen.getByTestId("source-policy")).getByRole(
      "option",
      { name: "pinned" },
    ) as HTMLOptionElement;
    expect(pinnedOption.disabled).toBe(true);
    expect(screen.getByTestId("pinned-policy-hint")).toBeInTheDocument();
  });

  it("enables the pinned policy once a brief exists", () => {
    renderTab({ brief: "祈りについて話す" });
    const pinnedOption = within(screen.getByTestId("source-policy")).getByRole(
      "option",
      { name: "pinned" },
    ) as HTMLOptionElement;
    expect(pinnedOption.disabled).toBe(false);
    expect(screen.queryByTestId("pinned-policy-hint")).not.toBeInTheDocument();
  });

  it("unpins a pinned passage", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab({ pinnedPassages: [PIN] });

    const row = screen.getByTestId("pinned-passage-row");
    expect(row).toHaveAttribute("data-passage-id", "psg1");
    await user.click(within(row).getByTestId("pinned-passage-unpin"));

    await waitFor(() => {
      expect(mockUnpin).toHaveBeenCalledWith("nb1", "psg1");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("shows the fetched passage under its source card", () => {
    renderTab({ pinnedPassages: [PIN] });
    const cardPins = screen.getAllByTestId("source-pinned-passage");
    expect(cardPins).toHaveLength(1);
    expect(cardPins[0]).toHaveTextContent("固定した段落の本文");
  });

  it("enqueues a fetch and shows the job state", async () => {
    const user = userEvent.setup();
    renderTab();

    await user.click(screen.getByTestId("source-fetch"));

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith("nb1", "src1");
    });
    const badge = await screen.findByTestId("source-fetch-state");
    expect(badge).toHaveAttribute("data-state", "pending");
    expect(mockFetchJob).toHaveBeenCalledWith("nb1", "rep1");
  });

  it("refreshes the fetch job status", async () => {
    const user = userEvent.setup();
    mockFetchJob.mockResolvedValueOnce({
      job_id: "rep1",
      source_id: "src1",
      state: "pending",
      in_progress: true,
      latest_representation: null,
      representations: [],
    });
    const { onChanged } = renderTab();
    await user.click(screen.getByTestId("source-fetch"));
    await screen.findByTestId("source-fetch-state");
    expect(onChanged).not.toHaveBeenCalled();

    mockFetchJob.mockResolvedValueOnce({
      job_id: "rep1",
      source_id: "src1",
      state: "ready",
      in_progress: false,
      latest_representation: {
        representation_id: "rep1",
        representation_kind: "full_text",
        fetch_status: "ready",
      },
      representations: [],
    });
    await user.click(screen.getByTestId("source-fetch-refresh"));

    await waitFor(() => {
      expect(screen.getByTestId("source-fetch-state")).toHaveAttribute(
        "data-state",
        "ready",
      );
    });
    // A finished job changes the Source badge, so the detail is reloaded.
    expect(onChanged).toHaveBeenCalled();
  });

  it("does not allow a second fetch while one is running", async () => {
    const user = userEvent.setup();
    renderTab();

    await user.click(screen.getByTestId("source-fetch"));
    await screen.findByTestId("source-fetch-state");

    expect(screen.getByTestId("source-fetch")).toBeDisabled();
  });

  it("stops showing progress when the job read fails", async () => {
    const user = userEvent.setup();
    renderTab();
    await user.click(screen.getByTestId("source-fetch"));
    const badge = await screen.findByTestId("source-fetch-state");
    expect(badge.textContent).toContain("…");

    mockFetchJob.mockRejectedValueOnce(new Error("network down"));
    await user.click(screen.getByTestId("source-fetch-refresh"));

    await waitFor(() => {
      expect(screen.getByTestId("source-fetch-state").textContent).not.toContain(
        "…",
      );
    });
  });

  it("pins a passage directly from a registered search result", async () => {
    const user = userEvent.setup();
    const candidate: SourceCandidate = {
      provider_kind: "vectorsearch",
      canonical_key: "doc1",
      normalized_url: "https://example.com/doc1",
      title: "検索結果",
      excerpt: "抜粋",
      passage_id: "psg9",
    };
    mockSearch.mockResolvedValue({ items: [candidate], provider: "vectorsearch" });
    renderTab();

    await user.type(screen.getByTestId("provider-search-input"), "希望");
    await user.click(screen.getByTestId("provider-search-submit"));

    const pinButton = await screen.findByTestId("provider-search-pin");
    expect(pinButton).toHaveAttribute("data-passage-id", "psg9");
    await user.click(pinButton);

    await waitFor(() => {
      expect(mockPin).toHaveBeenCalledWith("nb1", "psg9");
    });
  });

  it("does not offer a pin for a search result outside this Notebook", async () => {
    const user = userEvent.setup();
    mockSearch.mockResolvedValue({
      items: [
        {
          provider_kind: "vectorsearch",
          canonical_key: "doc-not-added",
          title: "未登録",
          passage_id: "psg-foreign",
        },
      ],
      provider: "vectorsearch",
    });
    renderTab();

    await user.type(screen.getByTestId("provider-search-input"), "希望");
    await user.click(screen.getByTestId("provider-search-submit"));

    await screen.findByTestId("provider-search-result");
    expect(screen.queryByTestId("provider-search-pin")).not.toBeInTheDocument();
  });
});
