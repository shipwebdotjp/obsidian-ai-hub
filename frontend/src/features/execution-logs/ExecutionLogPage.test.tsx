import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import ExecutionLogPage from "./ExecutionLogPage";

vi.mock("../../api/client", () => ({
  apiGet: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import { apiGet } from "../../api/client";

const mockApiGet = vi.mocked(apiGet);

const renderPage = (initialEntry = "/execution-logs/logs") =>
  render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <ExecutionLogPage />
    </MemoryRouter>,
  );

const sampleCommandItem = {
  id: "cmd-1",
  kind: "command",
  status: "succeeded",
  name: "make_target",
  started_at: "2026-07-20T10:00:00Z",
  finished_at: "2026-07-20T10:01:00Z",
  summary: "Target generated successfully",
};

const sampleLLMItem = {
  id: "llm-1",
  kind: "llm",
  status: "succeeded",
  name: "gpt-4o-mini",
  started_at: "2026-07-20T10:00:30Z",
  finished_at: "2026-07-20T10:00:45Z",
  summary: "LLM call completed",
};

const sampleListResponse = {
  items: [sampleCommandItem, sampleLLMItem],
  total: 2,
};

const sampleCommandDetail = {
  run_id: "cmd-1",
  command: "make_target",
  started_at: "2026-07-20T10:00:00Z",
  finished_at: "2026-07-20T10:01:00Z",
  status: "succeeded",
  summary: "Target generated successfully",
  llm_calls: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  mockApiGet.mockImplementation((_path: string) => {
    return Promise.resolve(sampleListResponse);
  });
});

it("renders log items in the list and does not fetch job states", async () => {
  renderPage();

  await waitFor(() => {
    expect(screen.getByText("make_target")).toBeInTheDocument();
  });
  expect(screen.getByText("gpt-4o-mini")).toBeInTheDocument();
  expect(screen.queryByText("ジョブ状態")).not.toBeInTheDocument();
  expect(mockApiGet).not.toHaveBeenCalledWith("/api/v1/scheduler-jobs/job-states");
});

it("shows detail prompt on desktop when list says to select", async () => {
  renderPage();

  await waitFor(() => {
    expect(screen.getByText("左側の一覧からログを選択すると詳細が表示されます。")).toBeInTheDocument();
  });
});

it("opens mobile detail panel when a list row is clicked", async () => {
  renderPage();

  await waitFor(() => {
    expect(screen.getByText("make_target")).toBeInTheDocument();
  });

  mockApiGet.mockResolvedValueOnce(sampleCommandDetail);

  const row = screen.getAllByText("make_target")[0].closest("button")!;
  await userEvent.click(row);

  await waitFor(() => {
    expect(screen.getByText("← 一覧")).toBeInTheDocument();
  });
});

it("toggles mobile detail panel when multiple rows are clicked", async () => {
  renderPage();

  await waitFor(() => {
    expect(screen.getByText("make_target")).toBeInTheDocument();
    expect(screen.getByText("gpt-4o-mini")).toBeInTheDocument();
  });

  mockApiGet.mockResolvedValueOnce(sampleCommandDetail);

  await userEvent.click(screen.getAllByText("make_target")[0].closest("button")!);

  await waitFor(() => {
    expect(screen.getByText("← 一覧")).toBeInTheDocument();
  });

  const backButton = screen.getByRole("button", { name: "一覧に戻る" });
  await userEvent.click(backButton);

  mockApiGet.mockResolvedValueOnce(sampleCommandDetail);

  await userEvent.click(screen.getAllByText("make_target")[0].closest("button")!);

  await waitFor(() => {
    expect(screen.getByText("← 一覧")).toBeInTheDocument();
  });
});

const listCalls = () =>
  mockApiGet.mock.calls
    .map((c) => c[0] as string)
    .filter((p) => p.startsWith("/api/v1/execution-logs?"));

it("shows a full-text search box", async () => {
  renderPage();

  await waitFor(() => {
    expect(screen.getByText("make_target")).toBeInTheDocument();
  });
  expect(screen.getByText("全文検索")).toBeInTheDocument();
  expect(
    screen.getByPlaceholderText("e.g. プロンプト本文、引数、エラー文言")
  ).toBeInTheDocument();
});

it("sends q param and resets to the first page on input", async () => {
  mockApiGet.mockImplementation((_path: string) => {
    return Promise.resolve({ items: [sampleCommandItem], total: 120 });
  });
  renderPage();

  const input = await screen.findByPlaceholderText(
    "e.g. プロンプト本文、引数、エラー文言"
  );

  await userEvent.click(screen.getByRole("button", { name: "次へ" }));
  await waitFor(() => {
    const calls = listCalls();
    expect(calls.length).toBeGreaterThan(0);
    expect(calls[calls.length - 1]).toContain("offset=50");
  });

  mockApiGet.mockClear();
  await userEvent.type(input, "hello");

  await waitFor(() => {
    const calls = listCalls();
    expect(calls.length).toBeGreaterThan(0);
    const last = calls[calls.length - 1];
    expect(last).toContain("q=hello");
    expect(last).toContain("offset=0");
  });
  expect(screen.getByText("1 / 3")).toBeInTheDocument();
});

it("clear button removes the q param", async () => {
  renderPage();

  const input = await screen.findByPlaceholderText(
    "e.g. プロンプト本文、引数、エラー文言"
  );
  await userEvent.type(input, "hello");

  await waitFor(() => {
    const calls = listCalls();
    expect(calls.length).toBeGreaterThan(0);
    expect(calls[calls.length - 1]).toContain("q=hello");
  });

  mockApiGet.mockClear();
  await userEvent.click(screen.getByRole("button", { name: "クリア" }));

  await waitFor(() => {
    const calls = listCalls();
    expect(calls.length).toBeGreaterThan(0);
    expect(calls[calls.length - 1]).not.toContain("q=");
  });
});

it("sends date filters as bare JST calendar days", async () => {
  const { container } = renderPage();

  await waitFor(() => {
    expect(screen.getByText("make_target")).toBeInTheDocument();
  });

  const dateInputs = container.querySelectorAll('input[type="date"]');
  expect(dateInputs).toHaveLength(2);
  fireEvent.change(dateInputs[0]!, { target: { value: "2026-07-01" } });
  fireEvent.change(dateInputs[1]!, { target: { value: "2026-07-01" } });

  await waitFor(() => {
    const calls = listCalls();
    expect(calls.length).toBeGreaterThan(0);
    const last = calls[calls.length - 1]!;
    expect(last).toContain("from=2026-07-01");
    expect(last).toContain("to=2026-07-01");
    expect(last).not.toContain("T00%3A00");
  });
});

it("shows backup target completion in the list and splits target detail results", async () => {
  const backupSummary = "1/2 対象完了";
  const backupDetail = {
    run_id: "cmd-backup",
    command: "backup",
    started_at: "2026-07-20T10:00:00Z",
    finished_at: "2026-07-20T10:02:00Z",
    status: "failed",
    summary: backupSummary,
    exception_type: "BackupError",
    exception_message: "Backup failed",
    llm_calls: [],
    backup_targets: [
      {
        target_order: 1,
        source: "/source-failed",
        destination: "/dest-failed",
        status: "failed",
        error_message: "rsync failed: permission denied",
      },
      {
        target_order: 2,
        source: "/source-ok",
        destination: "/dest-ok",
        status: "succeeded",
        error_message: null,
      },
    ],
  };

  mockApiGet.mockImplementation((path: string) => {
    if (path === "/api/v1/execution-logs/commands/cmd-backup") {
      return Promise.resolve(backupDetail);
    }
    return Promise.resolve({
      items: [
        {
          ...sampleCommandItem,
          id: "cmd-backup",
          name: "backup",
          status: "failed",
          summary: backupSummary,
        },
      ],
      total: 1,
    });
  });

  renderPage();

  expect(await screen.findByText(backupSummary)).toBeInTheDocument();

  await userEvent.click(screen.getAllByText("backup")[0].closest("button")!);

  const succeeded = await screen.findByTestId("backup-target-succeeded");
  const failed = screen.getByTestId("backup-target-failed");
  expect(within(succeeded).getByText("/source-ok")).toBeInTheDocument();
  expect(within(succeeded).getByText("/dest-ok", { exact: false })).toBeInTheDocument();
  expect(within(failed).getByText("/source-failed")).toBeInTheDocument();
  expect(within(failed).getByText("/dest-failed", { exact: false })).toBeInTheDocument();
  expect(within(failed).getByTestId("backup-target-error")).toHaveTextContent(
    "permission denied",
  );
});

it("opens the LLM call named by llm_call_id even when it is not in the list page", async () => {
  mockApiGet.mockImplementation((path: string) => {
    if (path === "/api/v1/execution-logs/llm/call-deep") {
      return Promise.resolve({
        call_id: "call-deep",
        provider: "openai",
        model: "gpt-deep",
        status: "succeeded",
        started_at: "2026-07-20T10:00:00Z",
        finished_at: "2026-07-20T10:00:10Z",
        prompt: "deep prompt",
        tool_calls: [],
      });
    }
    return Promise.resolve({ items: [], total: 120 });
  });

  renderPage("/execution-logs/logs?llm_call_id=call-deep");

  expect(await screen.findByText("openai / gpt-deep")).toBeInTheDocument();
  expect(mockApiGet).toHaveBeenCalledWith(
    "/api/v1/execution-logs/llm/call-deep"
  );

  await userEvent.click(screen.getByRole("button", { name: "次へ" }));
  await waitFor(() => {
    const calls = listCalls();
    expect(calls[calls.length - 1]).toContain("offset=50");
  });
  expect(screen.getByText("openai / gpt-deep")).toBeInTheDocument();
});
