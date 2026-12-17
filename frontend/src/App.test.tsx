import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import App from "./App";
import {
  health,
  ApiError,
  listHitlRuns,
  getToken,
  getUnreadNotificationCount,
  listMemories,
  listTaskAgentCapabilities,
  markNotificationAsRead,
} from "./api/client";

// Mock the API client
vi.mock("./api/client", () => ({
  health: vi.fn(),
  listHitlRuns: vi.fn(),
  getToken: vi.fn(),
  listMemories: vi.fn(),
  listTaskAgentCapabilities: vi.fn(),
  updateTaskAgentCapability: vi.fn(),
  getUnreadNotificationCount: vi.fn().mockResolvedValue({ unread_count: 0 }),
  markNotificationAsRead: vi.fn().mockResolvedValue({}),
  NOTIFICATION_ID_PATTERN: /^ntf_[A-Za-z0-9_-]+$/,
  AUTH_EXPIRED_EVENT: "auth:expired",
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

// Mock the individual feature pages to keep App routing tests fast and isolated
vi.mock("./features/memories/MemoryPage", () => ({ default: () => <div data-testid="page-memories">MemoryPage</div> }));
vi.mock("./features/research/ResearchPage", () => ({ default: () => <div data-testid="page-research">ResearchPage</div> }));
vi.mock("./features/hitl/HitlPage", () => ({ default: () => <div data-testid="page-hitl">HitlPage</div> }));
vi.mock("./features/vault-search/VaultSearchPage", () => ({ default: () => <div data-testid="page-vault-search">VaultSearchPage</div> }));
vi.mock("./features/summary-dashboard/SummaryDashboardPage", () => ({ default: () => <div data-testid="page-summary-dashboard">SummaryDashboardPage</div> }));
vi.mock("./features/people/PeoplePage", () => ({ default: () => <div data-testid="page-people">PeoplePage</div> }));
vi.mock("./features/people/RelationsExplorerPage", () => ({ default: () => <div data-testid="page-relations">RelationsExplorerPage</div> }));
vi.mock("./features/projects/ProjectsPage", () => ({ default: () => <div data-testid="page-projects">ProjectsPage</div> }));
vi.mock("./features/jobs/JobPage", () => ({ default: () => <div data-testid="page-jobs">JobPage</div> }));
vi.mock("./features/execution-logs/ExecutionLogPage", () => ({ default: () => <div data-testid="page-execution-logs">ExecutionLogPage</div> }));
vi.mock("./features/execution-logs/JobStatePage", () => ({ default: () => <div data-testid="page-job-states">JobStatePage</div> }));
vi.mock("./features/notifications/NotificationsPage", () => ({ NotificationsPage: () => <div data-testid="page-notifications">NotificationsPage</div> }));
vi.mock("./features/planner/PlannerPage", () => ({ default: () => <div data-testid="page-planner">PlannerPage</div> }));
vi.mock("./features/settings/SettingsPage", () => ({ default: () => <div data-testid="page-settings">SettingsPage</div> }));

// Mock TokenPrompt to avoid token input rendering complexities
vi.mock("./components/TokenPrompt", () => ({
  default: ({ onAuthenticated }: { onAuthenticated: () => void }) => (
    <div data-testid="token-prompt">
      TokenPrompt
      <button onClick={onAuthenticated}>Authenticate</button>
    </div>
  ),
}));

const mockHealth = vi.mocked(health);
const mockListHitlRuns = vi.mocked(listHitlRuns);
const mockGetToken = vi.mocked(getToken);
const mockListMemories = vi.mocked(listMemories);
const mockListCapabilities = vi.mocked(listTaskAgentCapabilities);

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mockListHitlRuns.mockResolvedValue({ items: [], total: 0 });
  mockGetToken.mockReturnValue("");
  mockListMemories.mockResolvedValue({ items: [], total: 0 } as any);
  mockListCapabilities.mockResolvedValue([] as any);
});

describe("App", () => {
  it("renders 起動中… initially", () => {
    // Return a promise that does not resolve immediately
    mockHealth.mockReturnValue(new Promise(() => {}));
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );
    expect(screen.getByText("起動中…")).toBeInTheDocument();
  });

  it("renders sidebar and page content when health check succeeds and auth is not required", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("token-prompt")).not.toBeInTheDocument();
  });

  it("renders TokenPrompt when health check succeeds but auth is required and no token is stored", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: true });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument();
    });

    // Authenticate should switch view to main app
    const authButton = screen.getByRole("button", { name: "Authenticate" });
    await userEvent.click(authButton);

    expect(screen.getByTestId("page-memories")).toBeInTheDocument();
  });

  it("auto-authenticates with a stored valid token and skips TokenPrompt", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: true });
    mockGetToken.mockReturnValue("test-api-token");
    mockListMemories.mockResolvedValue({ items: [], total: 0 } as any);
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("token-prompt")).not.toBeInTheDocument();
    expect(mockListMemories).toHaveBeenCalledWith({ status: "candidate" });
  });

  it("shows TokenPrompt when the stored token is rejected", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: true });
    mockGetToken.mockReturnValue("stale-token");
    mockListMemories.mockRejectedValue(new ApiError(401, "Unauthorized"));
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument();
    });
  });

  it("shows the connection error screen (not TokenPrompt) when token validation fails with a non-401 error", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: true });
    mockGetToken.mockReturnValue("valid-but-server-down");
    mockListMemories.mockRejectedValue(new ApiError(500, "Server Error"));
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("接続エラー")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("token-prompt")).not.toBeInTheDocument();
  });

  it("renders TokenPrompt when health check fails with 401", async () => {
    mockHealth.mockRejectedValue(new ApiError(401, "Unauthorized"));
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument();
    });
  });

  it("returns to TokenPrompt when auth:expired is dispatched after authentication", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: true });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument();
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Authenticate" }),
    );
    expect(screen.getByTestId("page-memories")).toBeInTheDocument();

    fireEvent(window, new Event("auth:expired"));
    await waitFor(() => {
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("page-memories")).not.toBeInTheDocument();
  });

  it("renders Connection Error screen when health check fails with non-401 error", async () => {
    mockHealth.mockRejectedValue(new ApiError(500, "Internal Server Error"));
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("接続エラー")).toBeInTheDocument();
    });
    expect(screen.getByText("Internal Server Error")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "再読み込み" })).toBeInTheDocument();
  });

  it("sets a non-empty document title when the app is displayed", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/research"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-research")).toBeInTheDocument();
    });
    expect(document.title.length).toBeGreaterThan(0);
  });

  it("redirects root path / to /memories", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
  });

  it("redirects legacy /execution-logs to /execution-logs/logs", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/execution-logs"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-execution-logs")).toBeInTheDocument();
    });
  });

  it("renders /execution-logs/job-states", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/execution-logs/job-states"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-job-states")).toBeInTheDocument();
    });
  });

  it("expands execution logs sidebar menu and allows navigating to child routes", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });

    // Parent "実行ログ" button
    const toggleBtn = screen.getByRole("button", { name: /実行ログ/ });
    expect(screen.queryByRole("link", { name: "ログ" })).not.toBeInTheDocument();

    // Click to expand
    await userEvent.click(toggleBtn);
    expect(screen.getByRole("link", { name: "ログ" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ジョブ状態" })).toBeInTheDocument();

    // Click ジョブ状態
    await userEvent.click(screen.getByRole("link", { name: "ジョブ状態" }));
    await waitFor(() => {
      expect(screen.getByTestId("page-job-states")).toBeInTheDocument();
    });

    // Click ログ
    await userEvent.click(screen.getByRole("link", { name: "ログ" }));
    await waitFor(() => {
      expect(screen.getByTestId("page-execution-logs")).toBeInTheDocument();
    });
  });

  it("manages mobile navigation menu (open/close and Esc key)", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });

    // Initially menu is closed: only the sidebar close button is in DOM
    expect(screen.getAllByRole("button", { name: "メニューを閉じる" })).toHaveLength(1);

    const openMenuBtn = screen.getByRole("button", { name: "メニューを開く" });
    expect(openMenuBtn).toBeInTheDocument();

    // Click to open menu
    await userEvent.click(openMenuBtn);

    // Verify it's open: both overlay and sidebar buttons are in DOM
    expect(screen.getAllByRole("button", { name: "メニューを閉じる" })).toHaveLength(2);

    // Press Esc key to close
    fireEvent.keyDown(window, { key: "Escape", code: "Escape" });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: "メニューを閉じる" })).toHaveLength(1);
    });

    // Open again to test click to close
    await userEvent.click(openMenuBtn);
    expect(screen.getAllByRole("button", { name: "メニューを閉じる" })).toHaveLength(2);

    const closeMenuBtnAgain = screen.getAllByRole("button", { name: "メニューを閉じる" })[0];
    await userEvent.click(closeMenuBtnAgain);
    expect(screen.getAllByRole("button", { name: "メニューを閉じる" })).toHaveLength(1);
  });

  it("collapses the desktop sidebar and reopens it from the left rail", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });

    await userEvent.click(
      screen.getByRole("button", { name: "サイドメニューを閉じる" })
    );
    expect(screen.getByRole("button", { name: "サイドメニューを開く" })).toBeInTheDocument();
    expect(document.getElementById("primary-nav")?.className).toContain("lg:hidden");
    expect(document.getElementById("primary-nav")?.className).toContain("-translate-x-full");
    expect(localStorage.getItem("obsidian-ai-hub:desktop-nav-open")).toBe("false");

    await userEvent.click(screen.getByRole("button", { name: "サイドメニューを開く" }));
    await waitFor(() => {
      expect(
        screen.queryByRole("button", { name: "サイドメニューを開く" })
      ).not.toBeInTheDocument();
    });
    expect(document.getElementById("primary-nav")?.className).not.toContain("lg:hidden");
    expect(screen.getByRole("button", { name: "サイドメニューを閉じる" })).toHaveFocus();
    expect(localStorage.getItem("obsidian-ai-hub:desktop-nav-open")).toBe("true");
  });

  it("starts with the desktop sidebar collapsed when the saved preference says so", async () => {
    localStorage.setItem("obsidian-ai-hub:desktop-nav-open", "false");
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "サイドメニューを開く" })).toBeInTheDocument();
  });

  it("navigates to different sidebar routes correctly", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });

    // Sidebar should be loaded. Let's find all sidebar nav links and click them.
    const links = [
      { name: "メモリ", testId: "page-memories" },
      { name: "リサーチ", testId: "page-research" },
      { name: "確認待ち", testId: "page-hitl" },
      { name: "Vault 検索", testId: "page-vault-search" },
      { name: "サマリダッシュボード", testId: "page-summary-dashboard" },
      { name: "人物管理", testId: "page-people" },
      { name: "プロジェクト管理", testId: "page-projects" },
      { name: "ジョブ管理", testId: "page-jobs" },
      { name: "プランナー", testId: "page-planner" },
      { name: "設定", testId: "page-settings" },
    ];

    for (const link of links) {
      const element = screen.getByRole("link", { name: link.name });
      await userEvent.click(element);
      await waitFor(() => {
        expect(screen.getByTestId(link.testId)).toBeInTheDocument();
      });
    }
  });

  it("navigates to the relation explorer from the people submenu", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("link", { name: "関係エクスプローラー" }),
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByTestId("people-submenu-toggle"));
    const relationLink = await screen.findByRole("link", {
      name: "関係エクスプローラー",
    });
    await userEvent.click(relationLink);

    await waitFor(() => {
      expect(screen.getByTestId("page-relations")).toBeInTheDocument();
    });
    expect(screen.getByTestId("people-submenu-toggle")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("shows a pending count badge on the 確認待ち link when pending runs exist", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    mockListHitlRuns.mockResolvedValue({ items: [], total: 3 });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    const badge = await screen.findByTestId("hitl-pending-badge");
    expect(badge).toHaveTextContent("3");
  });

  it("marks a notification as read when opened from a notification deep link", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    const mockMarkRead = vi.mocked(markNotificationAsRead);
    mockMarkRead.mockResolvedValue({} as any);

    render(
      <MemoryRouter
        initialEntries={["/hitl?run_id=hrun-1&notification_id=ntf_abc123"]}
      >
        <App />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(mockMarkRead).toHaveBeenCalledWith("ntf_abc123");
    });
    expect(screen.getByTestId("page-hitl")).toBeInTheDocument();
  });

  it("refetches the unread notification count when navigating between routes", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    const mockGetUnread = vi.mocked(getUnreadNotificationCount);
    mockGetUnread.mockResolvedValue({ unread_count: 2 });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(mockGetUnread).toHaveBeenCalledTimes(1);
    });

    await userEvent.click(screen.getByRole("link", { name: /通知/ }));

    await waitFor(() => {
      expect(mockGetUnread).toHaveBeenCalledTimes(2);
    });
  });

  it("hides the pending count badge when there are no pending runs", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    mockListHitlRuns.mockResolvedValue({ items: [], total: 0 });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(mockListHitlRuns).toHaveBeenCalled();
    });
    expect(screen.queryByTestId("hitl-pending-badge")).not.toBeInTheDocument();
  });

  it("does not show Task Capability設定 in the sidebar", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/memories"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("page-memories")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("link", { name: "Task Capability設定" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "タスクエージェント" })).toBeInTheDocument();
  });

  it("renders the capabilities settings page on direct navigation (legacy URL compat)", async () => {
    mockHealth.mockResolvedValue({ status: "ok", auth_required: false });
    render(
      <MemoryRouter initialEntries={["/task-agent/capabilities"]}>
        <App />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(mockListCapabilities).toHaveBeenCalled();
    });
    expect(
      screen.getByRole("heading", { name: "Task Capability設定" }),
    ).toBeInTheDocument();
  });
});
