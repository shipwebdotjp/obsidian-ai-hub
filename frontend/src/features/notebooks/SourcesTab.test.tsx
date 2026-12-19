import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SourcesTab from "./SourcesTab";
import {
  PASTED_TEXT_SOURCE_PROVIDER_KIND,
  UPLOADED_FILE_SOURCE_PROVIDER_KIND,
  WEB_EXTRACT_SOURCE_PROVIDER_KIND,
} from "./types";
import type { NotebookSourceItem, SourceCandidate } from "./types";

vi.mock("./notebookApi", () => ({
  addNotebookPastedText: vi.fn(),
  addNotebookWebExtractSource: vi.fn(),
  getNotebookFetchJob: vi.fn(),
  getNotebookSourceContent: vi.fn(),
  pinNotebookPassage: vi.fn(),
  registerNotebookSource: vi.fn(),
  removeNotebookSource: vi.fn(),
  searchNotebookProvider: vi.fn(),
  updateNotebookSourcePolicy: vi.fn(),
  uploadNotebookFile: vi.fn(),
}));

import {
  addNotebookPastedText,
  addNotebookWebExtractSource,
  getNotebookFetchJob,
  getNotebookSourceContent,
  pinNotebookPassage,
  registerNotebookSource,
  removeNotebookSource,
  searchNotebookProvider,
  updateNotebookSourcePolicy,
  uploadNotebookFile,
} from "./notebookApi";

const mockPaste = vi.mocked(addNotebookPastedText);
const mockWeb = vi.mocked(addNotebookWebExtractSource);
const mockGetJob = vi.mocked(getNotebookFetchJob);
const mockGetContent = vi.mocked(getNotebookSourceContent);
const mockPin = vi.mocked(pinNotebookPassage);
const mockRegister = vi.mocked(registerNotebookSource);
const mockRemove = vi.mocked(removeNotebookSource);
const mockSearch = vi.mocked(searchNotebookProvider);
const mockUpdatePolicy = vi.mocked(updateNotebookSourcePolicy);
const mockUpload = vi.mocked(uploadNotebookFile);

const SOURCES: NotebookSourceItem[] = [
  {
    notebook_source_id: "nbs1",
    source: {
      source_id: "src1",
      provider_kind: "vectorsearch",
      canonical_key: "doc1",
      normalized_url: "https://example.com/doc1",
      title: "資料1",
      language: "ja",
    },
    representation: null,
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
  },
  {
    notebook_source_id: "nbs2",
    source: {
      source_id: "src2",
      provider_kind: "vectorsearch",
      canonical_key: "doc2",
      normalized_url: null,
      title: "資料2",
      language: "ja",
    },
    representation: { kind: "excerpt", status: "ready" },
    context_policy: "retrievable",
    added_at: "2026-01-02T00:00:00Z",
  },
  {
    notebook_source_id: "nbs3",
    source: {
      source_id: "src3",
      provider_kind: "vectorsearch",
      canonical_key: "doc3",
      normalized_url: null,
      title: "資料3",
      language: "ja",
    },
    representation: { kind: "full_text", status: "fetching" },
    context_policy: "manual",
    added_at: "2026-01-03T00:00:00Z",
  },
];

function renderTab(sources: NotebookSourceItem[] = SOURCES) {
  const onChanged = vi.fn().mockResolvedValue(undefined);
  const notify = vi.fn();
  render(
    <SourcesTab
      notebookId="nb1"
      sources={sources}
      onChanged={onChanged}
      notify={notify}
    />,
  );
  return { onChanged, notify };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockPaste.mockResolvedValue({});
  mockPin.mockResolvedValue({} as never);
  mockRegister.mockResolvedValue({});
  mockRemove.mockResolvedValue(undefined);
  mockUpdatePolicy.mockResolvedValue({});
  mockUpload.mockResolvedValue({});
  mockGetJob.mockResolvedValue({
    job_id: "job1",
    source_id: "src-web",
    state: "ready",
    in_progress: false,
    latest_representation: null,
    representations: [],
  });
  mockWeb.mockResolvedValue({
    source: {
      source_id: "src-web",
      provider_kind: WEB_EXTRACT_SOURCE_PROVIDER_KIND,
      canonical_key: "https://example.com/page",
      normalized_url: "https://example.com/page",
      title: "Web資料",
      language: null,
    },
    representation: {
      representation_id: "rep-web",
      kind: "full_text",
      status: "pending",
    },
    notebook_source: {
      notebook_source_id: "nbs-web",
      notebook_id: "nb1",
      source_id: "src-web",
      display_order: 0,
      context_policy: "retrievable",
      added_at: "2026-01-01T00:00:00Z",
      removed_at: null,
    },
    fetch_job: {
      job_id: "job1",
      source_id: "src-web",
      state: "pending",
    },
  });
});

describe("SourcesTab", () => {
  it("derives the representation state badge per source", () => {
    renderTab();
    const statuses = screen
      .getAllByTestId("source-status")
      .map((node) => node.dataset.status);
    expect(statuses).toEqual(["reference", "excerpt", "full_text:fetching"]);
  });

  it("updates the context policy of a registered source", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab();

    const rows = screen.getAllByTestId("source-row");
    await user.selectOptions(
      within(rows[0]!).getByTestId("source-policy"),
      "retrievable",
    );

    await waitFor(() => {
      expect(mockUpdatePolicy).toHaveBeenCalledWith(
        "nb1",
        "nbs1",
        "retrievable",
      );
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("removes a source membership", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab();

    const rows = screen.getAllByTestId("source-row");
    await user.click(within(rows[2]!).getByTestId("source-remove"));

    await waitFor(() => {
      expect(mockRemove).toHaveBeenCalledWith("nb1", "nbs3");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("registers a provider search result with the retrievable default", async () => {
    const user = userEvent.setup();
    const candidate: SourceCandidate = {
      provider_kind: "vectorsearch",
      canonical_key: "doc9",
      normalized_url: "https://example.com/doc9",
      title: "検索結果",
      excerpt: "抜粋",
      position_label: "p1",
    };
    mockSearch.mockResolvedValue({ items: [candidate], provider: "vectorsearch" });
    const { onChanged } = renderTab();

    await user.type(screen.getByTestId("provider-search-input"), "希望");
    await user.click(screen.getByTestId("provider-search-submit"));

    await waitFor(() => {
      expect(screen.getAllByTestId("provider-search-result")).toHaveLength(1);
    });
    expect(mockSearch).toHaveBeenCalledWith("nb1", "希望", 10);

    await user.click(screen.getByTestId("provider-search-add"));

    await waitFor(() => {
      expect(mockRegister).toHaveBeenCalledWith("nb1", {
        candidate,
        context_policy: "retrievable",
      });
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("adds a URL manually using the retrievable default", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);

    await user.click(screen.getByTestId("manual-form-toggle"));
    await user.type(
      screen.getByTestId("manual-url"),
      "https://example.com/manual",
    );
    await user.type(screen.getByTestId("manual-title"), "手入力資料");
    await user.click(screen.getByTestId("manual-submit"));

    await waitFor(() => {
      expect(mockRegister).toHaveBeenCalledWith(
        "nb1",
        expect.objectContaining({
          context_policy: "retrievable",
          candidate: expect.objectContaining({
            provider_kind: "manual",
            canonical_key: "https://example.com/manual",
            normalized_url: "https://example.com/manual",
            title: "手入力資料",
          }),
        }),
      );
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("adds pasted text through the dedicated pasted-text endpoint", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);

    await user.click(screen.getByTestId("pasted-form-toggle"));
    await user.type(screen.getByTestId("pasted-text-title"), "コピー資料");
    await user.type(
      screen.getByTestId("pasted-text-body"),
      "貼り付けた本文です。",
    );
    await user.selectOptions(screen.getByTestId("pasted-text-policy"), "retrievable");
    await user.click(screen.getByTestId("pasted-text-submit"));

    await waitFor(() => {
      expect(mockPaste).toHaveBeenCalledWith("nb1", {
        title: "コピー資料",
        text: "貼り付けた本文です。",
        context_policy: "retrievable",
      });
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("uploads a file through the upload endpoint with title and policy", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);
    const file = new File(["alpha-key body"], "talk.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });

    await user.click(screen.getByTestId("upload-form-toggle"));
    await user.upload(screen.getByTestId("upload-file-input"), file);
    await user.type(screen.getByTestId("upload-title"), "アップロード資料");
    await user.selectOptions(screen.getByTestId("upload-policy"), "retrievable");
    await user.click(screen.getByTestId("upload-submit"));

    await waitFor(() => {
      expect(mockUpload).toHaveBeenCalledWith("nb1", {
        file,
        title: "アップロード資料",
        context_policy: "retrievable",
      });
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("adds a Web URL with automatic full-text fetch and polls the job", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderTab([]);

    await user.click(screen.getByTestId("web-form-toggle"));
    await user.type(screen.getByTestId("web-url"), "https://example.com/page");
    await user.type(screen.getByTestId("web-title"), "Web資料");
    await user.selectOptions(screen.getByTestId("web-policy"), "retrievable");
    await user.click(screen.getByTestId("web-submit"));

    await waitFor(() => {
      expect(mockWeb).toHaveBeenCalledWith("nb1", {
        url: "https://example.com/page",
        title: "Web資料",
        context_policy: "retrievable",
      });
    });
    await waitFor(() => {
      expect(mockGetJob).toHaveBeenCalledWith("nb1", "job1");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("hides the full-text fetch action for non-fetchable sources", () => {
    expect(UPLOADED_FILE_SOURCE_PROVIDER_KIND).toBe("uploaded_file");
    renderTab([
      {
        notebook_source_id: "nbs-paste",
        source: {
          source_id: "src-paste",
          provider_kind: PASTED_TEXT_SOURCE_PROVIDER_KIND,
          canonical_key: "hash",
          normalized_url: null,
          title: "貼り付け資料",
          language: null,
        },
        representation: { kind: "full_text", status: "ready" },
        capabilities: { search: false, fetch: false, ingest: true },
        context_policy: "manual",
        added_at: "2026-01-01T00:00:00Z",
      },
    ]);
    const row = screen.getByTestId("source-row");
    expect(within(row).queryByTestId("source-fetch")).toBeNull();
  });
  it("opens one source inline at a time and shows its stored body", async () => {
    const user = userEvent.setup();
    mockGetContent.mockResolvedValue({
      notebook_source_id: "nbs2",
      representation: { kind: "excerpt", status: "ready" },
      body: "保存された抜粋です。",
      passages: [],
    });
    renderTab();

    const rows = screen.getAllByTestId("source-row");
    await user.click(within(rows[1]!).getByTestId("source-view-toggle"));

    expect(await screen.findByText("保存された抜粋です。")).toBeInTheDocument();
    expect(mockGetContent).toHaveBeenCalledWith("nb1", "nbs2");
    expect(rows[1]!.querySelector('[data-testid="source-content"]')).not.toBeNull();
    expect(rows[0]!.querySelector('[data-testid="source-content"]')).toBeNull();

    await user.click(within(rows[1]!).getByTestId("source-view-toggle"));
    expect(screen.queryByText("保存された抜粋です。")).not.toBeInTheDocument();
  });

  it("renders passages in pages and pins a passage from the viewer", async () => {
    const user = userEvent.setup();
    const source: NotebookSourceItem = {
      ...SOURCES[0]!,
      notebook_source_id: "nbs-passages",
      representation: {
        representation_id: "rep1",
        kind: "full_text",
        status: "ready",
      },
    };
    const passages = Array.from({ length: 21 }, (_, index) => ({
      passage_id: `psg${index + 1}`,
      ordinal: index,
      position_label: `passage ${index + 1}`,
      text: `段落${index + 1}の本文`,
    }));
    mockGetContent.mockResolvedValue({
      notebook_source_id: "nbs-passages",
      representation: { representation_id: "rep1", kind: "full_text", status: "ready" },
      body: null,
      passages,
    });
    const onChanged = vi.fn().mockResolvedValue(undefined);
    render(
      <SourcesTab
        notebookId="nb1"
        sources={[source]}
        pinnedPassages={[]}
        onChanged={onChanged}
        notify={vi.fn()}
      />,
    );

    const row = screen.getByTestId("source-row");
    await user.click(within(row).getByTestId("source-view-toggle"));
    expect(await screen.findByText("段落1の本文")).toBeInTheDocument();
    expect(screen.getAllByTestId("source-passage")).toHaveLength(20);
    await user.click(screen.getByTestId("source-content-more"));
    expect(screen.getAllByTestId("source-passage")).toHaveLength(21);

    await user.click(screen.getAllByTestId("source-passage-pin")[0]!);
    await waitFor(() => {
      expect(mockPin).toHaveBeenCalledWith("nb1", "psg1");
    });
    expect(onChanged).toHaveBeenCalled();
  });

  it("disables new pins from the viewer on an archived notebook", async () => {
    const user = userEvent.setup();
    mockGetContent.mockResolvedValue({
      notebook_source_id: "nbs1",
      representation: { kind: "full_text", status: "ready" },
      body: null,
      passages: [
        {
          passage_id: "psg1",
          ordinal: 0,
          position_label: "passage 1",
          text: "固定確認用の本文",
        },
      ],
    });
    render(
      <SourcesTab
        notebookId="nb1"
        sources={[SOURCES[0]!]}
        pinnedPassages={[]}
        archived
        onChanged={vi.fn().mockResolvedValue(undefined)}
        notify={vi.fn()}
      />,
    );

    await user.click(screen.getByTestId("source-view-toggle"));
    await screen.findByText("固定確認用の本文");
    expect(screen.getByTestId("source-passage-pin")).toBeDisabled();
  });
});
