import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  getLiveHistoryRecord,
  type LiveHistoryDelegation,
  type LiveHistoryRecord,
  type LiveVoiceAnswer,
} from "../../api/client";
import { ROUTES, realtimeHistoryDetailPath, realtimeResumePath } from "../../constants/routes";
import { getApiErrorMessage } from "../../utils/error";
import {
  agentDisplayName,
  buildVideoTimelineMarkers,
  delegationStatusLabel,
  endReasonLabel,
  formatCallDuration,
  formatDuration,
  formatHistoryDateTime,
  groupTranscriptFragments,
  historyStatusLabel,
  resumeUnavailableLabel,
  roundedUsageSeconds,
  unfinishedStatusLabel,
  videoMarkerLabel,
  type TranscriptSegment,
  type VideoTimelineMarker,
} from "./realtimeFormat";
import { voiceAnsweredQuestionKeysFor } from "../../utils/hitl";

function finalizationLabel(value: string | null | undefined): string {
  switch (value) {
    case "pending": return "確認中";
    case "confirmed": return "確定済み";
    case "unconfirmed": return "未確定";
    default: return value || "—";
  }
}

function DelegationList({
  delegations,
  voiceAnswers = [],
}: {
  delegations: LiveHistoryDelegation[];
  voiceAnswers?: LiveVoiceAnswer[];
}) {
  if (delegations.length === 0) {
    return <p className="text-sm text-slate-400">委譲はありません。</p>;
  }
  return (
    <ul className="space-y-2">
      {delegations.map((d) => {
        const voiceQuestionKeys = voiceAnsweredQuestionKeysFor(d, voiceAnswers);
        return (
        <li key={d.delegation_id} className="rounded border border-slate-100 p-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{delegationStatusLabel(d.status)}</span>
            {d.cancel_reason && (
              <span className="text-xs text-slate-500">{d.cancel_reason}</span>
            )}
            {voiceQuestionKeys.length > 0 && (
              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800">
                音声で回答{voiceQuestionKeys.length > 1 ? `（${voiceQuestionKeys.length}件）` : ""}
              </span>
            )}
          </div>
          {d.task_text && (
            <p className="mt-1 whitespace-pre-wrap break-words text-slate-600">
              {d.task_text}
            </p>
          )}
          {d.error && (
            <p className="mt-1 break-words text-rose-600">{d.error}</p>
          )}
          <div className="mt-1 space-y-0.5 text-xs text-slate-500">
            <p>作成 {formatHistoryDateTime(d.created_at)}</p>
            {d.completed_at && <p>完了 {formatHistoryDateTime(d.completed_at)}</p>}
            {d.run_id && <p className="break-all">run {d.run_id}</p>}
          </div>
          <div className="mt-1 flex flex-wrap gap-3 text-xs">
            {d.hitl_run_id && (
              <Link
                className="underline"
                to={`${ROUTES.HITL}?run_id=${encodeURIComponent(d.hitl_run_id)}`}
              >
                HITL 画面へ
              </Link>
            )}
            {d.agent_session_id && (
              <Link
                className="underline"
                to={`${ROUTES.AGENTS}?session_id=${encodeURIComponent(d.agent_session_id)}`}
              >
                Agent 画面へ
              </Link>
            )}
          </div>
        </li>
        );
      })}
    </ul>
  );
}

type TimelineItem =
  | { kind: "segment"; key: string; startMs: number; order: number; segment: TranscriptSegment }
  | { kind: "video"; key: string; startMs: number; order: number; marker: VideoTimelineMarker };

export default function RealtimeHistoryDetailPage() {
  const { liveSessionId } = useParams();
  const [record, setRecord] = useState<LiveHistoryRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mobileTasksOpen, setMobileTasksOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      setError(null);
      if (!liveSessionId) {
        if (cancelled) return;
        setRecord(null);
        setError("ライブセッションが見つかりません。");
        setLoading(false);
        return;
      }
      try {
        const res = await getLiveHistoryRecord(liveSessionId);
        if (!cancelled) setRecord(res);
      } catch (e: unknown) {
        if (!cancelled) {
          setError(getApiErrorMessage(e, "履歴の取得に失敗しました。"));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [liveSessionId]);

  const segments = useMemo(
    () => (record ? groupTranscriptFragments(record.fragments) : []),
    [record],
  );
  const timeline = useMemo<TimelineItem[]>(() => {
    if (!record) return [];
    const markers = buildVideoTimelineMarkers(record.video_events ?? []);
    const items: TimelineItem[] = [
      ...segments.map((segment, index) => ({
        kind: "segment" as const,
        key: `segment-${segment.startMs}-${index}`,
        startMs: segment.startMs,
        order: index,
        segment,
      })),
      ...markers.map((marker, index) => ({
        kind: "video" as const,
        key: `video-${marker.id}`,
        startMs: marker.startMs,
        order: index,
        marker,
      })),
    ];
    const rank = { video: 0, segment: 1 } as const;
    items.sort((a, b) => (
      a.startMs - b.startMs
      || rank[a.kind] - rank[b.kind]
      || a.order - b.order
    ));
    return items;
  }, [record, segments]);

  if (loading) {
    return (
      <div className="flex h-full min-h-0 flex-col bg-slate-50 p-4">
        <p className="text-sm text-slate-400">読み込み中…</p>
      </div>
    );
  }

  if (error || !record) {
    return (
      <div className="flex h-full min-h-0 flex-col bg-slate-50 p-4">
        <p className="text-sm text-red-600" role="alert">
          {error || "履歴の取得に失敗しました。"}
        </p>
        <Link to={ROUTES.REALTIME_HISTORY} className="mt-2 text-sm underline">
          履歴一覧へ
        </Link>
      </div>
    );
  }

  const reason = endReasonLabel(record);
  const callDuration = formatCallDuration(record.started_at, record.ended_at);
  const usageSeconds = roundedUsageSeconds(record.usage_seconds);
  const overrides = record.settings.instructions_overrides;

  return (
    <div className="flex h-full min-h-0 flex-col bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold">音声会話の履歴</h1>
            <p className="break-all text-xs text-slate-500">{record.live_session_id}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {record.resume_eligible ? (
              <Link
                to={realtimeResumePath(record.live_session_id)}
                className="rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700"
              >
                会話を再開
              </Link>
            ) : (
              <span className="text-xs text-slate-500">
                {resumeUnavailableLabel(record.resume_unavailable_reason) || "再開できません"}
              </span>
            )}
            <Link
              to={ROUTES.REALTIME_HISTORY}
              className="rounded border px-3 py-1 text-sm text-slate-700 hover:bg-slate-50"
            >
              履歴一覧へ
            </Link>
          </div>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto p-3 lg:overflow-hidden">
        <div className="mx-auto flex h-full min-h-0 max-w-7xl flex-col gap-3 lg:flex-row">
          <div className="flex min-w-0 flex-1 flex-col gap-3 lg:min-h-0">
            <section className="shrink-0 rounded border border-slate-200 bg-white p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
                  {historyStatusLabel(record)}
                </span>
                {reason && <span className="text-sm text-slate-600">{reason}</span>}
                {record.error && (
                  <span className="text-sm text-rose-600">{record.error}</span>
                )}
              </div>
              {record.resumed_from_live_session_id && (
                <p className="mt-2 break-all text-sm text-slate-600">
                  再開元:{" "}
                  <Link
                    className="underline"
                    to={realtimeHistoryDetailPath(record.resumed_from_live_session_id)}
                  >
                    {record.resumed_from_live_session_id}
                  </Link>
                </p>
              )}
              <dl className="mt-2 grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2 lg:grid-cols-3">
                <div><dt className="inline text-slate-500">Agent: </dt><dd className="inline">{agentDisplayName(record)}</dd></div>
                <div><dt className="inline text-slate-500">作成: </dt><dd className="inline">{formatHistoryDateTime(record.created_at)}</dd></div>
                <div><dt className="inline text-slate-500">開始: </dt><dd className="inline">{formatHistoryDateTime(record.started_at)}</dd></div>
                <div><dt className="inline text-slate-500">終了: </dt><dd className="inline">{formatHistoryDateTime(record.ended_at)}</dd></div>
                <div><dt className="inline text-slate-500">通話時間: </dt><dd className="inline">{callDuration ?? "—"}</dd></div>
                <div><dt className="inline text-slate-500">利用秒数: </dt><dd className="inline">{usageSeconds} 秒</dd></div>
                <div><dt className="inline text-slate-500">委譲件数: </dt><dd className="inline">{record.delegation_count}</dd></div>
                <div><dt className="inline text-slate-500">確定状態: </dt><dd className="inline">{finalizationLabel(record.finalization_state)}</dd></div>
                <div><dt className="inline text-slate-500">会話 revision: </dt><dd className="inline">{record.conversation_revision ?? "—"}</dd></div>
              </dl>

              {record.seed && (
                <details className="mt-3 rounded border border-slate-100 p-2">
                  <summary className="cursor-pointer text-sm font-medium">
                    引き継いだ履歴（{record.seed.message_count} 件
                    {record.seed.truncated ? "・一部省略" : ""}）
                  </summary>
                  <div className="mt-2 max-h-[45vh] overflow-y-auto pr-1">
                    <p className="break-all text-xs text-slate-500">
                      元セッション:{" "}
                      <Link
                        className="underline"
                        to={realtimeHistoryDetailPath(record.seed.source_live_session_id)}
                      >
                        {record.seed.source_live_session_id}
                      </Link>
                      {" / "}概算 {record.seed.estimated_tokens} トークン
                    </p>
                    {record.seed.unfinished.length > 0 && (
                      <ul className="mt-2 space-y-1 text-xs text-amber-800">
                        {record.seed.unfinished.map((item, index) => (
                          <li key={`${item.kind}-${item.delegation_id || item.hitl_run_id || index}`}>
                            {item.label || item.delegation_id || item.hitl_run_id}
                            （{unfinishedStatusLabel(item)}）
                          </li>
                        ))}
                      </ul>
                    )}
                    <ul className="mt-2 space-y-2">
                      {record.seed.messages.map((message, index) => (
                        <li
                          key={`${message.item_id || message.kind}-${index}`}
                          className="rounded bg-slate-50 p-2 text-xs"
                        >
                          <p className="mb-1 text-[11px] text-slate-400">{message.role}</p>
                          <p className="whitespace-pre-wrap break-words text-slate-700">
                            {message.text}
                          </p>
                        </li>
                      ))}
                    </ul>
                  </div>
                </details>
              )}

              <details className="mt-3 rounded border border-slate-100 p-2">
                <summary className="cursor-pointer text-sm font-medium">会話設定</summary>
                <div className="mt-2 max-h-[45vh] overflow-y-auto pr-1">
                  <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
                    <div><dt className="inline text-slate-500">model: </dt><dd className="inline">{record.settings.model ?? "—"}</dd></div>
                    <div><dt className="inline text-slate-500">voice: </dt><dd className="inline">{record.settings.voice ?? "—"}</dd></div>
                    <div><dt className="inline text-slate-500">speech_eagerness: </dt><dd className="inline">{record.settings.speech_eagerness ?? "—"}</dd></div>
                    <div><dt className="inline text-slate-500">idle_timeout_s: </dt><dd className="inline">{record.settings.idle_timeout_s ?? "—"}</dd></div>
                  </dl>
                  <div className="mt-3">
                    <h3 className="text-xs font-medium text-slate-500">上書き設定</h3>
                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-2 text-xs text-slate-700">
                      {overrides ? JSON.stringify(overrides, null, 2) : "—"}
                    </pre>
                  </div>
                  <div className="mt-3">
                    <h3 className="text-xs font-medium text-slate-500">実効 instructions</h3>
                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-2 text-xs text-slate-700">
                      {record.settings.instructions || "—"}
                    </pre>
                  </div>
                </div>
              </details>
            </section>

            <section
              aria-label="会話"
              className="flex min-h-0 flex-1 flex-col rounded border border-slate-200 bg-white"
            >
              <h2 className="shrink-0 border-b border-slate-100 px-3 py-2 text-sm font-medium">
                会話
              </h2>
              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
                {timeline.length === 0 ? (
                  <p className="text-sm text-slate-400">文字起こしはありません。</p>
                ) : (
                  timeline.map((item) => {
                    if (item.kind === "video") {
                      const { marker } = item;
                      return (
                        <div
                          key={item.key}
                          data-video-marker
                          data-video-kind={marker.kind}
                          data-video-source={marker.source ?? "off"}
                          className="flex justify-center"
                        >
                          <p className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                            {formatDuration(Math.floor(marker.startMs / 1000))}
                            {" "}
                            {videoMarkerLabel(marker)}
                          </p>
                        </div>
                      );
                    }
                    const { segment } = item;
                    return (
                      <div
                        key={item.key}
                        className={`flex ${segment.speaker === "user" ? "justify-end" : "justify-start"}`}
                      >
                        <div className={`max-w-[85%] ${segment.speaker === "user" ? "text-right" : "text-left"}`}>
                          <p className="mb-1 text-[11px] text-slate-400">
                            {formatDuration(Math.floor(segment.startMs / 1000))}
                            {segment.source === "typed" && (
                              <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                                テキスト
                              </span>
                            )}
                          </p>
                          <p
                            className={`whitespace-pre-wrap break-words rounded-2xl px-3 py-2 text-sm ${
                              segment.speaker === "user"
                                ? "bg-blue-600 text-left text-white"
                                : "bg-slate-100 text-slate-900"
                            }`}
                          >
                            {segment.text}
                          </p>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </section>

            <div className="rounded border border-slate-200 bg-white lg:hidden">
              <button
                type="button"
                className="flex w-full cursor-pointer items-center justify-between px-3 py-2 text-sm"
                aria-expanded={mobileTasksOpen}
                onClick={() => setMobileTasksOpen((prev) => !prev)}
              >
                <span className="font-medium">委譲（{record.delegation_count}）</span>
                <span className="text-slate-500">{mobileTasksOpen ? "閉じる" : "開く"}</span>
              </button>
              {mobileTasksOpen && (
                <div className="border-t border-slate-100 p-3">
                  <DelegationList
                    delegations={record.delegations}
                    voiceAnswers={record.voice_answers ?? []}
                  />
                </div>
              )}
            </div>
          </div>

          <aside
            aria-label="委譲"
            className="hidden w-80 shrink-0 flex-col rounded border border-slate-200 bg-white lg:flex lg:min-h-0"
          >
            <h2 className="shrink-0 border-b border-slate-100 px-3 py-2 text-sm font-medium">
              委譲
            </h2>
            <div className="min-h-0 flex-1 overflow-y-auto p-3">
              <DelegationList
                delegations={record.delegations}
                voiceAnswers={record.voice_answers ?? []}
              />
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}
