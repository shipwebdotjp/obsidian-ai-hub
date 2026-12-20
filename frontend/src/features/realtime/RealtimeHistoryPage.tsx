import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { listLiveHistory, type LiveHistorySession } from "../../api/client";
import PaginationBar from "../../components/PaginationBar";
import { ROUTES, realtimeHistoryDetailPath } from "../../constants/routes";
import { useListResource } from "../../hooks/useListResource";
import { usePagination } from "../../hooks/usePagination";
import {
  agentDisplayName,
  endReasonLabel,
  formatCallDuration,
  formatHistoryDateTime,
  historyStatusLabel,
  roundedUsageSeconds,
} from "./realtimeFormat";

export default function RealtimeHistoryPage() {
  const { page, limit, offset, total, totalPages, setTotal, setPage } =
    usePagination("realtime-history", 20);
  const { items: sessions, loading, error, reload } = useListResource<LiveHistorySession>({
    fetcher: async () => {
      const res = await listLiveHistory({ limit, offset });
      return { items: res.sessions, total: res.total };
    },
    deps: [limit, offset],
    fallbackError: "履歴の取得に失敗しました。",
    onSuccess: (res) => setTotal(res.total ?? 0),
  });

  let body: ReactNode;
  if (error) {
    body = (
      <div className="space-y-2">
        <p className="text-sm text-red-600" role="alert">{error}</p>
        <button
          type="button"
          className="cursor-pointer rounded border border-slate-300 bg-white px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          onClick={() => void reload()}
        >
          再読み込み
        </button>
      </div>
    );
  } else if (loading && sessions.length === 0) {
    body = <p className="text-sm text-slate-400">読み込み中…</p>;
  } else if (sessions.length === 0) {
    body = <p className="text-sm text-slate-400">履歴はありません。</p>;
  } else {
    body = (
      <ul className="space-y-2">
        {sessions.map((session) => {
          const reason = endReasonLabel(session);
          const callDuration = formatCallDuration(session.started_at, session.ended_at);
          const usageSeconds = roundedUsageSeconds(session.usage_seconds);
          return (
            <li key={session.live_session_id}>
              <Link
                to={realtimeHistoryDetailPath(session.live_session_id)}
                className="block rounded border border-slate-200 bg-white p-3 hover:bg-slate-50"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-slate-900">
                    {formatHistoryDateTime(session.created_at)}
                  </span>
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
                    {historyStatusLabel(session)}
                  </span>
                  {reason && (
                    <span className="text-xs text-slate-500">{reason}</span>
                  )}
                  {session.resumed_from_live_session_id && (
                    <span className="rounded bg-blue-50 px-2 py-0.5 text-xs text-blue-700">
                      再開
                    </span>
                  )}
                </div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-600">
                  <span>{agentDisplayName(session)}</span>
                  <span>通話 {callDuration ?? "—"}</span>
                  <span>利用 {usageSeconds} 秒</span>
                  <span>委譲 {session.delegation_count}</span>
                </div>
                {session.error && (
                  <p className="mt-1 text-xs text-rose-600">{session.error}</p>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h1 className="text-lg font-semibold">音声会話の履歴</h1>
          <Link
            to={ROUTES.REALTIME}
            className="rounded border px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
          >
            音声会話へ
          </Link>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {body}
      </div>

      <PaginationBar
        page={page}
        totalPages={totalPages}
        total={total}
        limit={limit}
        onPageChange={setPage}
      />
    </div>
  );
}
