import { useEffect, useState, type RefObject } from "react";
import { PanelLeftClose } from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";
import { listHitlRuns } from "../api/client";
import { HITL_DISPLAY_TYPE_DAILY_INTERVIEW, ROUTES } from "../constants/routes";

interface SidebarProps {
  open: boolean;
  onClose: () => void;
  desktopOpen: boolean;
  onDesktopClose: () => void;
  desktopCloseRef?: RefObject<HTMLButtonElement>;
  id?: string;
  unreadCount: number | null;
}

export default function Sidebar({
  open,
  onClose,
  desktopOpen,
  onDesktopClose,
  desktopCloseRef,
  id,
  unreadCount,
}: SidebarProps) {
  const location = useLocation();
  const [pendingCount, setPendingCount] = useState<number | null>(null);
  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `block rounded px-3 py-2 text-sm ${
      isActive ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-200"
    }`;

  const isExecutionLogsActive = location.pathname.startsWith("/execution-logs");
  const [logsMenuOpen, setLogsMenuOpen] = useState(() => isExecutionLogsActive);
  const isNewsActive =
    location.pathname.startsWith("/news") ||
    location.pathname.startsWith("/trends");
  const [newsMenuOpen, setNewsMenuOpen] = useState(() => isNewsActive);
  const isPeopleActive = location.pathname.startsWith(ROUTES.PEOPLE);
  const [peopleMenuOpen, setPeopleMenuOpen] = useState(() => isPeopleActive);

  useEffect(() => {
    if (location.pathname.startsWith("/execution-logs")) {
      setLogsMenuOpen(true);
    }
  }, [location.pathname]);

  useEffect(() => {
    if (
      location.pathname.startsWith("/news") ||
      location.pathname.startsWith("/trends")
    ) {
      setNewsMenuOpen(true);
    }
  }, [location.pathname]);

  useEffect(() => {
    if (location.pathname.startsWith(ROUTES.PEOPLE)) {
      setPeopleMenuOpen(true);
    }
  }, [location.pathname]);

  useEffect(() => {
    let cancelled = false;
    listHitlRuns({
      status: "pending_user",
      limit: 1,
      exclude_display_type: HITL_DISPLAY_TYPE_DAILY_INTERVIEW,
    })
      .then((res) => {
        if (!cancelled) setPendingCount(res.total);
      })
      .catch(() => {
        // Keep the current badge value; auth gating happens in App.
      });

    return () => {
      cancelled = true;
    };
  }, [location.pathname]);
  return (
    <aside
      id={id}
      className={`fixed inset-y-0 left-0 z-50 flex w-64 flex-col border-r border-slate-200 bg-white p-4 transition-transform duration-200 ease-in-out lg:static lg:w-56 lg:translate-x-0 ${
        desktopOpen ? "" : "lg:hidden"
      } ${open ? "translate-x-0" : "-translate-x-full"}`}
    >
      <div className="mb-4 flex shrink-0 items-center justify-between">
        <h2 className="text-base font-semibold">obsidian-ai-hub</h2>
        <div className="flex items-center gap-1">
          <button
            ref={desktopCloseRef}
            type="button"
            onClick={onDesktopClose}
            aria-label="サイドメニューを閉じる"
            title="サイドメニューを閉じる"
            className="hidden h-8 w-8 cursor-pointer items-center justify-center rounded text-slate-500 hover:bg-slate-200 lg:inline-flex"
          >
            <PanelLeftClose size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="メニューを閉じる"
            className="inline-flex h-8 w-8 items-center justify-center rounded text-slate-500 hover:bg-slate-200 lg:hidden"
          >
            ✕
          </button>
        </div>
      </div>
      <nav className="min-h-0 flex-1 space-y-1 overflow-y-auto">
        <NavLink to={ROUTES.HITL} className={linkClass} onClick={onClose}>
          <span className="flex items-center justify-between">
            <span>確認待ち</span>
            {pendingCount !== null && pendingCount > 0 && (
              <span
                data-testid="hitl-pending-badge"
                className="rounded-full bg-yellow-100 px-2 py-0.5 text-[10px] font-medium text-yellow-800"
              >
                {pendingCount}
              </span>
            )}
          </span>
        </NavLink>
        <NavLink
          to={ROUTES.DAILY_INTERVIEW}
          className={linkClass}
          onClick={onClose}
        >
          振り返り
        </NavLink>
        <NavLink to={ROUTES.NOTIFICATIONS} className={linkClass} onClick={onClose}>
          <span className="flex items-center justify-between">
            <span>通知</span>
            {unreadCount !== null && unreadCount > 0 && (
              <span
                data-testid="notification-unread-badge"
                className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-medium text-red-800"
              >
                {unreadCount}
              </span>
            )}
          </span>
        </NavLink>
        <hr className="my-2 border-slate-200" />

        <NavLink to={ROUTES.AGENTS} className={linkClass} onClick={onClose}>
          AIエージェント
        </NavLink>
        <NavLink to={ROUTES.CODING} className={linkClass} onClick={onClose}>
          コーディング
        </NavLink>
        <NavLink to={ROUTES.TASK_AGENT} className={linkClass} onClick={onClose} end>
          タスクエージェント
        </NavLink>
        <NavLink to={ROUTES.WORKFLOWS} className={linkClass} onClick={onClose}>
          ワークフロー
        </NavLink>
        <hr className="my-2 border-slate-200" />

        <NavLink to={ROUTES.MEMORIES} className={linkClass} onClick={onClose}>
          メモリ
        </NavLink>
        <div>
          <button
            type="button"
            onClick={() => setNewsMenuOpen((prev) => !prev)}
            aria-expanded={newsMenuOpen}
            className={`flex w-full items-center justify-between rounded px-3 py-2 text-sm text-slate-700 hover:bg-slate-200 ${
              isNewsActive ? "font-semibold text-slate-900" : ""
            }`}
          >
            <span>NEWS</span>
            <span className="text-xs text-slate-400">
              {newsMenuOpen ? "▼" : "▶"}
            </span>
          </button>
          {newsMenuOpen && (
            <div className="ml-3 mt-1 space-y-1 border-l-2 border-slate-200 pl-2">
              <NavLink to={ROUTES.NEWS} end className={linkClass} onClick={onClose}>
                ニュース
              </NavLink>
              <NavLink to={ROUTES.TRENDS} className={linkClass} onClick={onClose}>
                トレンド
              </NavLink>
            </div>
          )}
        </div>
        <NavLink to={ROUTES.RESEARCH} className={linkClass} onClick={onClose}>
          リサーチ
        </NavLink>
        <NavLink to={ROUTES.VAULT_SEARCH} className={linkClass} onClick={onClose}>
          Vault 検索
        </NavLink>
        <NavLink to={ROUTES.NOTEBOOKS} className={linkClass} onClick={onClose}>
          Notebook
        </NavLink>
        <NavLink to={ROUTES.SUMMARY_DASHBOARD} className={linkClass} onClick={onClose}>
          サマリダッシュボード
        </NavLink>
        <NavLink to={ROUTES.MEDIA} className={linkClass} onClick={onClose}>
          メディア
        </NavLink>
        <hr className="my-2 border-slate-200" />

        <NavLink to={ROUTES.PLANNER} className={linkClass} onClick={onClose}>
          プランナー
        </NavLink>
        <NavLink to={ROUTES.TODO} className={linkClass} onClick={onClose}>
          ToDo
        </NavLink>
        <NavLink to={ROUTES.HEALTHCARE} className={linkClass} onClick={onClose}>
          ヘルスケア
        </NavLink>
        <NavLink to={ROUTES.RECURRING_EVENTS} className={linkClass} onClick={onClose}>
          定期記録
        </NavLink>
        <hr className="my-2 border-slate-200" />

        <div>
          <div className="flex items-center gap-1">
            <NavLink
              to={ROUTES.PEOPLE}
              className={({ isActive }) => {
                if (isActive) {
                  return `${linkClass({ isActive: true })} flex-1`;
                }
                return `block flex-1 rounded px-3 py-2 text-sm hover:bg-slate-200 ${
                  isPeopleActive
                    ? "font-semibold text-slate-900"
                    : "text-slate-700"
                }`;
              }}
              onClick={onClose}
              end
            >
              人物管理
            </NavLink>
            <button
              type="button"
              data-testid="people-submenu-toggle"
              aria-label={
                peopleMenuOpen
                  ? "人物管理のサブメニューを閉じる"
                  : "人物管理のサブメニューを開く"
              }
              aria-expanded={peopleMenuOpen}
              aria-controls="people-submenu"
              onClick={() => setPeopleMenuOpen((prev) => !prev)}
              className="cursor-pointer rounded px-2 py-2 text-xs text-slate-400 hover:bg-slate-200"
            >
              {peopleMenuOpen ? "▼" : "▶"}
            </button>
          </div>
          {peopleMenuOpen && (
            <div
              id="people-submenu"
              className="ml-3 mt-1 space-y-1 border-l-2 border-slate-200 pl-2"
            >
              <NavLink
                to={ROUTES.RELATION_EXPLORER}
                className={linkClass}
                onClick={onClose}
              >
                関係エクスプローラー
              </NavLink>
            </div>
          )}
        </div>
        <NavLink to={ROUTES.PROJECTS} className={linkClass} onClick={onClose}>
          プロジェクト管理
        </NavLink>
        <NavLink to={ROUTES.COACH} className={linkClass} onClick={onClose}>
          長期目標コーチ
        </NavLink>
        <hr className="my-2 border-slate-200" />

        <NavLink to={ROUTES.JOBS} className={linkClass} onClick={onClose}>
          ジョブ管理
        </NavLink>
        <div>
          <button
            type="button"
            onClick={() => setLogsMenuOpen((prev) => !prev)}
            aria-expanded={logsMenuOpen}
            className={`flex w-full items-center justify-between rounded px-3 py-2 text-sm text-slate-700 hover:bg-slate-200 ${
              isExecutionLogsActive ? "font-semibold text-slate-900" : ""
            }`}
          >
            <span>実行ログ</span>
            <span className="text-xs text-slate-400">{logsMenuOpen ? "▼" : "▶"}</span>
          </button>
          {logsMenuOpen && (
            <div className="ml-3 mt-1 space-y-1 border-l-2 border-slate-200 pl-2">
              <NavLink
                to={ROUTES.EXECUTION_LOGS_LOGS}
                className={linkClass}
                onClick={onClose}
              >
                ログ
              </NavLink>
              <NavLink
                to={ROUTES.EXECUTION_LOGS_JOB_STATES}
                className={linkClass}
                onClick={onClose}
              >
                ジョブ状態
              </NavLink>
            </div>
          )}
        </div>
      </nav>
      <div className="shrink-0 border-t border-slate-200 pt-2">
        <NavLink to={ROUTES.SETTINGS} className={linkClass} onClick={onClose}>
          設定
        </NavLink>
      </div>
    </aside>
  );
}
