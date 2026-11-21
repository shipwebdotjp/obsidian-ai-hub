import { useCallback, useEffect, useState } from "react";
import { getApiErrorMessage } from "./utils/error";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import Sidebar from "./components/Sidebar";
import TokenPrompt from "./components/TokenPrompt";
import { useDocumentTitle } from "./hooks/useDocumentTitle";
import MemoryPage from "./features/memories/MemoryPage";
import NewsPage from "./features/news/NewsPage";
import TrendsPage from "./features/trends/TrendsPage";
import ResearchPage from "./features/research/ResearchPage";
import AgentsPage from "./features/agents/AgentsPage";
import AgentHandoffPage from "./features/agents/AgentHandoffPage";
import NewAgentChatPage from "./features/agents/NewAgentChatPage";
import CodingPage from "./features/coding/CodingPage";
import HitlPage from "./features/hitl/HitlPage";
import TaskAgentPage from "./features/task-agent/TaskAgentPage";
import WorkflowsPage from "./features/workflows/WorkflowsPage";
import WorkflowDetailPage from "./features/workflows/WorkflowDetailPage";
import WorkflowEditorPage from "./features/workflows/WorkflowEditorPage";
import WorkflowRunPage from "./features/workflows/WorkflowRunPage";
import CapabilitySettingsPage from "./features/task-agent/CapabilitySettingsPage";
import VaultSearchPage from "./features/vault-search/VaultSearchPage";
import SummaryDashboardPage from "./features/summary-dashboard/SummaryDashboardPage";
import HealthcarePage from "./features/healthcare/HealthcarePage";
import RecurringEventsPage from "./features/recurring-events/RecurringEventsPage";
import PeoplePage from "./features/people/PeoplePage";
import RelationsExplorerPage from "./features/people/RelationsExplorerPage";
import ProjectsPage from "./features/projects/ProjectsPage";
import CoachOverviewPage from "./features/coach/CoachOverviewPage";
import GoalDetailPage from "./features/coach/GoalDetailPage";
import JobPage from "./features/jobs/JobPage";
import ExecutionLogPage from "./features/execution-logs/ExecutionLogPage";
import JobStatePage from "./features/execution-logs/JobStatePage";
import MediaGalleryPage from "./features/media/MediaGalleryPage";
import { NotificationsPage } from "./features/notifications/NotificationsPage";
import PlannerPage from "./features/planner/PlannerPage";
import SettingsPage from "./features/settings/SettingsPage";
import {
  health,
  ApiError,
  AUTH_EXPIRED_EVENT,
  getToken,
  getUnreadNotificationCount,
  listMemories,
} from "./api/client";
import { ROUTES } from "./constants/routes";

export default function App() {
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [needsToken, setNeedsToken] = useState(false);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [navOpen, setNavOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState<number | null>(null);
  const location = useLocation();
  useDocumentTitle();

  const refreshUnreadCount = useCallback(async () => {
    try {
      const res = await getUnreadNotificationCount();
      setUnreadCount(res.unread_count);
    } catch {
      // Keep the current badge value; auth gating happens above.
    }
  }, []);

  useEffect(() => {
    if (!authed) return;
    void refreshUnreadCount();
  }, [authed, location.pathname, refreshUnreadCount]);

  useEffect(() => {
    let cancelled = false;
    health()
      .then(async (res) => {
        if (cancelled) return;
        if (!res.auth_required) {
          setNeedsToken(false);
          setAuthed(true);
          return;
        }
        // Auth is required: if a token is already stored (returning user /
        // pre-injected), validate it and skip the token prompt.
        if (getToken()) {
          try {
            await listMemories({ status: "candidate" });
            if (cancelled) return;
            setNeedsToken(true);
            setAuthed(true);
            return;
          } catch (e) {
            // request() already cleared the token on 401.
            if (e instanceof ApiError && e.status === 401) {
              // Invalid stored token: fall through to the token prompt.
            } else {
              // Server / connectivity problem is not an auth failure; surface
              // the connection error and keep the stored token.
              if (cancelled) return;
              setAuthed(false);
              setHealthError(
                getApiErrorMessage(e, "サーバーとの接続に失敗しました"),
              );
              return;
            }
          }
        }
        if (cancelled) return;
        setNeedsToken(true);
        setAuthed(false);
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 401) {
          setNeedsToken(true);
          setAuthed(false);
        } else {
          setAuthed(false);
          setHealthError(getApiErrorMessage(e, "サーバーとの接続に失敗しました"));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const onAuthExpired = () => {
      setAuthed((current) => (current ? false : current));
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, onAuthExpired);
  }, []);

  useEffect(() => {
    if (!navOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setNavOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navOpen]);

  if (authed === null) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-slate-500">
        起動中…
      </div>
    );
  }

  if (healthError) {
    return (
      <div className="flex h-full items-center justify-center bg-slate-50 p-6">
        <div className="max-w-md space-y-3 rounded-2xl bg-white p-6 text-center shadow">
          <h1 className="text-lg font-semibold text-red-600">接続エラー</h1>
          <p className="text-sm text-slate-600">{healthError}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded bg-slate-900 px-4 py-2 text-sm text-white"
          >
            再読み込み
          </button>
        </div>
      </div>
    );
  }

  if (needsToken && !authed) {
    return <TokenPrompt onAuthenticated={() => setAuthed(true)} />;
  }

  return (
    <div className="flex h-full flex-col lg:flex-row">
      <div className="flex shrink-0 items-center gap-2 border-b border-slate-200 bg-white p-3 lg:hidden">
        <button
          type="button"
          onClick={() => setNavOpen(true)}
          aria-label="メニューを開く"
          aria-expanded={navOpen}
          aria-controls="primary-nav"
          className="inline-flex h-9 w-9 items-center justify-center rounded hover:bg-slate-100"
        >
          <span className="sr-only">メニュー</span>
          <span aria-hidden="true" className="flex w-5 flex-col gap-1">
            <span className="block h-0.5 w-5 bg-slate-700" />
            <span className="block h-0.5 w-5 bg-slate-700" />
            <span className="block h-0.5 w-5 bg-slate-700" />
          </span>
        </button>
        <h1 className="text-sm font-semibold">obsidian-ai-hub</h1>
      </div>

      <Sidebar
        id="primary-nav"
        open={navOpen}
        onClose={() => setNavOpen(false)}
        unreadCount={unreadCount}
      />

      {navOpen && (
        <button
          type="button"
          aria-label="メニューを閉じる"
          onClick={() => setNavOpen(false)}
          className="fixed inset-0 z-40 bg-slate-900/40 lg:hidden"
        />
      )}

      <main className="min-h-0 min-w-0 flex-1 overflow-hidden">
        <Routes>
          <Route path="/" element={<Navigate to={ROUTES.MEMORIES} replace />} />
          <Route path={ROUTES.MEMORIES} element={<MemoryPage />} />
          <Route path={ROUTES.NEWS} element={<NewsPage />} />
          <Route path={ROUTES.TRENDS} element={<TrendsPage />} />
          <Route path={ROUTES.RESEARCH} element={<ResearchPage />} />
          <Route path={ROUTES.AGENT_HANDOFF} element={<AgentHandoffPage />} />
          <Route path={ROUTES.AGENTS} element={<AgentsPage />} />
          <Route path={ROUTES.AGENT_NEW} element={<NewAgentChatPage />} />
          <Route path={ROUTES.CODING} element={<CodingPage />} />
          <Route path={ROUTES.HITL} element={<HitlPage />} />
          <Route path={ROUTES.TASK_AGENT} element={<TaskAgentPage />} />
          <Route path={ROUTES.WORKFLOWS} element={<WorkflowsPage />} />
          <Route path={ROUTES.MEDIA} element={<MediaGalleryPage />} />
          <Route
            path={ROUTES.NOTIFICATIONS}
            element={<NotificationsPage onUnreadCountChanged={refreshUnreadCount} />}
          />
          <Route path={ROUTES.WORKFLOW_EDIT} element={<WorkflowEditorPage />} />
          <Route path={ROUTES.WORKFLOW_RUN} element={<WorkflowRunPage />} />
          <Route path={ROUTES.WORKFLOW_DETAIL} element={<WorkflowDetailPage />} />
          <Route
            path={ROUTES.TASK_AGENT_DETAIL}
            element={<TaskAgentPage />}
          />
          <Route
            path={ROUTES.TASK_AGENT_CAPABILITIES}
            element={<CapabilitySettingsPage />}
          />
          <Route path={ROUTES.VAULT_SEARCH} element={<VaultSearchPage />} />
          <Route path={ROUTES.SUMMARY_DASHBOARD} element={<SummaryDashboardPage />} />
          <Route path={ROUTES.HEALTHCARE} element={<HealthcarePage />} />
          <Route path={ROUTES.RECURRING_EVENTS} element={<RecurringEventsPage />} />
          <Route path={ROUTES.PEOPLE} element={<PeoplePage />} />
          <Route path={ROUTES.RELATION_EXPLORER} element={<RelationsExplorerPage />} />
          <Route path={ROUTES.PROJECTS} element={<ProjectsPage />} />
          <Route path={ROUTES.COACH} element={<CoachOverviewPage />} />
          <Route path={ROUTES.COACH_GOAL_DETAIL} element={<GoalDetailPage />} />
          <Route path={ROUTES.JOBS} element={<JobPage />} />
          <Route path={ROUTES.EXECUTION_LOGS} element={<Navigate to={ROUTES.EXECUTION_LOGS_LOGS} replace />} />
          <Route path={ROUTES.EXECUTION_LOGS_LOGS} element={<ExecutionLogPage />} />
          <Route path={ROUTES.EXECUTION_LOGS_JOB_STATES} element={<JobStatePage />} />
          <Route path={ROUTES.PLANNER} element={<PlannerPage />} />
          <Route path={ROUTES.SETTINGS} element={<SettingsPage />} />
          <Route path="*" element={<Navigate to={ROUTES.MEMORIES} replace />} />
        </Routes>
      </main>
    </div>
  );
}
