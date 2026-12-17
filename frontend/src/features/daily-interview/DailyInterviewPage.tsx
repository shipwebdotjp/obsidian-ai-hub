import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  cancelHitlRun,
  completeHitlRun,
  getHitlRun,
  getTodayDailyInterview,
} from "../../api/client";
import type { HitlCompleteAnswer, HitlQuestion, HitlRunDetail } from "../../api/types";
import { getApiErrorMessage } from "../../utils/error";
import { formatDateTime } from "../../utils/date";
import { waitForHitlSettled } from "../../components/InConversationQuestionCard";
import { HITL_DISPLAY_TYPE_DAILY_INTERVIEW } from "../../constants/routes";

interface ChoiceView {
  value: string;
  label: string;
  description?: string;
}

function isNotFoundError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "status" in error &&
    (error as { status?: unknown }).status === 404
  );
}

function normalizeChoices(raw: unknown): ChoiceView[] {
  if (!Array.isArray(raw)) return [];
  const out: ChoiceView[] = [];
  for (const item of raw) {
    if (typeof item === "string") {
      out.push({ value: item, label: item });
      continue;
    }
    if (
      item &&
      typeof item === "object" &&
      "value" in item &&
      "label" in item
    ) {
      const obj = item as {
        value: unknown;
        label: unknown;
        description?: unknown;
      };
      out.push({
        value: String(obj.value),
        label: String(obj.label),
        description:
          typeof obj.description === "string" && obj.description
            ? obj.description
            : undefined,
      });
    }
  }
  return out;
}

function getQuestionText(q: HitlQuestion): string {
  return q.display_text || q.prompt || q.title || q.question_key;
}

function parseAnswer(raw: unknown): { value: string; comment: string } {
  if (raw === null || raw === undefined) return { value: "", comment: "" };
  if (typeof raw === "object") {
    const obj = raw as { value?: unknown; comment?: unknown };
    return {
      value: obj.value === null || obj.value === undefined ? "" : String(obj.value),
      comment: typeof obj.comment === "string" ? obj.comment.trim() : "",
    };
  }
  return { value: String(raw), comment: "" };
}

function choiceLabelFor(q: HitlQuestion, value: string): string {
  for (const choice of normalizeChoices(q.choices)) {
    if (choice.value === value) return choice.label;
  }
  return value;
}

const STATUS_META: Record<string, { label: string; badgeClass: string }> = {
  pending_user: {
    label: "回答待ち",
    badgeClass: "bg-yellow-100 text-yellow-800",
  },
  ready_to_resume: {
    label: "送信済み",
    badgeClass: "bg-emerald-100 text-emerald-800",
  },
  running: { label: "処理中", badgeClass: "bg-blue-100 text-blue-800" },
  completed: { label: "完了", badgeClass: "bg-slate-100 text-slate-800" },
  failed: { label: "失敗", badgeClass: "bg-rose-100 text-rose-800" },
  cancelled: { label: "スキップ済み", badgeClass: "bg-slate-100 text-slate-600" },
};

function statusLabel(status: string): string {
  return STATUS_META[status]?.label ?? status;
}

function statusBadgeClass(status: string): string {
  return STATUS_META[status]?.badgeClass ?? "bg-slate-100 text-slate-800";
}

function AnsweredList({ questions }: { questions: HitlQuestion[] }) {
  const answered = questions.filter((q) => q.status === "answered");
  if (answered.length === 0) {
    return (
      <p
        data-testid="daily-interview-no-answers"
        className="text-sm text-slate-500"
      >
        回答なし（期限切れ）
      </p>
    );
  }
  return (
    <div className="space-y-3">
      {answered.map((q) => {
        const { value, comment } = parseAnswer(q.answer);
        const isSelect =
          q.question_type === "select" || normalizeChoices(q.choices).length > 0;
        const displayValue = isSelect ? choiceLabelFor(q, value) : value;
        return (
          <div
            key={q.question_id || q.question_key}
            data-testid="daily-interview-answer"
            data-question-key={q.question_key}
            className="rounded-lg border border-slate-200 bg-slate-50 p-3 sm:p-4"
          >
            <p className="text-sm font-medium text-slate-800 break-words">
              {getQuestionText(q)}
            </p>
            <p className="mt-1.5 text-sm text-slate-700 whitespace-pre-wrap break-words">
              {displayValue}
            </p>
            {comment && (
              <p
                data-testid="daily-interview-answer-comment"
                className="mt-1.5 border-l-2 border-slate-300 pl-2 text-xs text-slate-600 whitespace-pre-wrap break-words"
              >
                {comment}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

export default function DailyInterviewPage() {
  const [searchParams] = useSearchParams();
  const runIdParam = searchParams.get("run_id");

  const [run, setRun] = useState<HitlRunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [comments, setComments] = useState<Record<string, string>>({});
  const [texts, setTexts] = useState<Record<string, string>>({});

  const mountedRef = useRef(true);
  const activeRunIdRef = useRef<string | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const isActiveRun = useCallback(
    (runId: string) =>
      mountedRef.current && activeRunIdRef.current === runId,
    [],
  );

  const refreshDetail = useCallback(async (runId: string) => {
    try {
      const detail = await getHitlRun(runId);
      if (mountedRef.current && activeRunIdRef.current === runId) {
        setRun(detail);
      }
    } catch {
      // Keep the current detail when refreshing fails.
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setActionError(null);
    setRun(null);
    setAnswers({});
    setComments({});
    setTexts({});
    setSubmitting(false);
    setProcessing(false);
    setCancelling(false);
    activeRunIdRef.current = runIdParam ?? null;

    const load = async () => {
      try {
        if (runIdParam) {
          try {
            const detail = await getHitlRun(runIdParam);
            if (!cancelled) {
              if (detail.display_type !== HITL_DISPLAY_TYPE_DAILY_INTERVIEW) {
                activeRunIdRef.current = null;
                setRun(null);
                setLoadError("この画面ではこのタスクは操作できません。");
              } else {
                activeRunIdRef.current = detail.run_id;
                setRun(detail);
              }
            }
          } catch (e) {
            if (isNotFoundError(e)) {
              if (!cancelled) {
                activeRunIdRef.current = null;
                setRun(null);
                setLoadError("指定された振り返りは見つかりませんでした。");
              }
            } else {
              throw e;
            }
          }
        } else {
          const res = await getTodayDailyInterview();
          if (!cancelled) {
            const todayRun = res?.run ?? null;
            if (
              todayRun &&
              todayRun.display_type !== HITL_DISPLAY_TYPE_DAILY_INTERVIEW
            ) {
              activeRunIdRef.current = null;
              setRun(null);
              setLoadError("この画面ではこのタスクは操作できません。");
            } else {
              activeRunIdRef.current = todayRun?.run_id ?? null;
              setRun(todayRun);
            }
          }
        }
      } catch (e) {
        if (!cancelled) {
          activeRunIdRef.current = null;
          setLoadError(getApiErrorMessage(e, "振り返りの取得に失敗しました"));
          setRun(null);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [runIdParam, reloadKey]);

  const pendingQuestions = useMemo(
    () => (run?.questions ?? []).filter((q) => q.status === "pending"),
    [run],
  );

  const payload = useMemo<HitlCompleteAnswer[]>(() => {
    if (!run || run.status !== "pending_user") return [];
    const out: HitlCompleteAnswer[] = [];
    for (const q of pendingQuestions) {
      if (q.question_type === "select") {
        const chosen = answers[q.question_key];
        if (!chosen) continue;
        const comment = (comments[q.question_key] ?? "").trim();
        out.push(
          comment
            ? { question_key: q.question_key, answer: chosen, comment }
            : { question_key: q.question_key, answer: chosen },
        );
      } else {
        const text = (texts[q.question_key] ?? "").trim();
        if (!text) continue;
        out.push({ question_key: q.question_key, answer: text });
      }
    }
    return out;
  }, [run, pendingQuestions, answers, comments, texts]);

  const busy = submitting || processing || cancelling;

  const handleSubmit = useCallback(async () => {
    if (!run || busy) return;
    if (payload.length === 0) return;

    const runId = run.run_id;
    setSubmitting(true);
    setActionError(null);
    let accepted = false;
    try {
      const res = await completeHitlRun(runId, payload);
      accepted = true;
      if (isActiveRun(runId)) {
        setRun((prev) =>
          prev
            ? { ...prev, status: res?.status || "ready_to_resume" }
            : prev,
        );
        setProcessing(true);
      }
    } catch (e) {
      if (isActiveRun(runId)) {
        setActionError(getApiErrorMessage(e, "回答の送信に失敗しました"));
      }
      await refreshDetail(runId);
    } finally {
      if (isActiveRun(runId)) setSubmitting(false);
    }

    if (!accepted || !isActiveRun(runId)) return;

    await waitForHitlSettled(runId);
    if (!isActiveRun(runId)) return;
    await refreshDetail(runId);
    if (isActiveRun(runId)) setProcessing(false);
  }, [run, busy, payload, refreshDetail, isActiveRun]);

  const handleSkip = useCallback(async () => {
    if (!run || busy) return;
    if (
      !window.confirm(
        "今日の振り返りをスキップしますか？（回答は保存されません）",
      )
    ) {
      return;
    }
    const runId = run.run_id;
    setCancelling(true);
    setActionError(null);
    try {
      await cancelHitlRun(runId);
      if (isActiveRun(runId)) {
        setRun((prev) => (prev ? { ...prev, status: "cancelled" } : prev));
      }
      await refreshDetail(runId);
    } catch (e) {
      if (isActiveRun(runId)) {
        setActionError(getApiErrorMessage(e, "スキップに失敗しました"));
      }
      await refreshDetail(runId);
    } finally {
      if (isActiveRun(runId)) setCancelling(false);
    }
  }, [run, busy, refreshDetail, isActiveRun]);

  // Continue polling when the page is opened on an already-submitted run, or
  // when the bounded post-submit wait timed out with the worker still pending.
  const pollRunId = run?.run_id ?? null;
  const pollStatus = run?.status ?? null;
  useEffect(() => {
    if (!pollRunId) return;
    if (pollStatus !== "ready_to_resume" && pollStatus !== "running") return;
    if (processing) return;
    let cancelled = false;
    let inFlight = false;
    let attempts = 0;
    const MAX_ATTEMPTS = 30;
    let timer = 0;
    timer = window.setInterval(async () => {
      if (cancelled || inFlight) return;
      if (attempts >= MAX_ATTEMPTS) {
        window.clearInterval(timer);
        setActionError(
          "処理状況の確認がタイムアウトしました。再読み込みしてください。",
        );
        return;
      }
      attempts += 1;
      inFlight = true;
      try {
        const detail = await getHitlRun(pollRunId);
        if (!cancelled) setRun(detail);
      } catch {
        // Transient failure: keep polling until the attempt cap.
      } finally {
        inFlight = false;
      }
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [pollRunId, pollStatus, processing]);

  const earliestExpiresAt = useMemo(() => {
    if (!run || run.status !== "pending_user") return null;
    for (const q of pendingQuestions) {
      if (q.expires_at) return q.expires_at;
    }
    return null;
  }, [run, pendingQuestions]);

  return (
    <div
      data-testid="daily-interview-page"
      className="h-full overflow-y-auto bg-slate-50"
    >
      <div className="mx-auto w-full max-w-2xl space-y-4 p-4 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold text-slate-800">
              {run?.title || "今日の振り返り"}
            </h1>
            {run?.description && (
              <p className="mt-1 text-xs text-slate-500 break-words">
                {run.description}
              </p>
            )}
          </div>
          {run && (
            <span
              data-testid="daily-interview-status"
              data-status={run.status}
              className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${statusBadgeClass(run.status)}`}
            >
              {statusLabel(run.status)}
            </span>
          )}
        </div>

        {loading && (
          <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
            読み込み中…
          </div>
        )}

        {!loading && loadError && (
          <div
            data-testid="daily-interview-load-error"
            className="space-y-3 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700"
          >
            <p className="break-words">{loadError}</p>
            <button
              type="button"
              data-testid="daily-interview-reload"
              onClick={() => setReloadKey((k) => k + 1)}
              className="cursor-pointer rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              再読み込み
            </button>
          </div>
        )}

        {actionError && (
          <div
            data-testid="daily-interview-error"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700"
          >
            <span className="break-words">{actionError}</span>
            <button
              type="button"
              data-testid="daily-interview-action-reload"
              onClick={() => setReloadKey((k) => k + 1)}
              className="shrink-0 cursor-pointer rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              再読み込み
            </button>
          </div>
        )}

        {!loading && !loadError && !run && (
          <div
            data-testid="daily-interview-empty"
            className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600"
          >
            今日の振り返りはありません。
          </div>
        )}

        {!loading && run && run.status === "pending_user" && (
          <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
            {earliestExpiresAt && (
              <p className="text-xs text-slate-500">
                期限: {formatDateTime(earliestExpiresAt)}
              </p>
            )}
            {pendingQuestions.length === 0 ? (
              <p
                data-testid="daily-interview-no-pending"
                className="text-sm text-slate-500"
              >
                回答できる質問はありません。
              </p>
            ) : (
              <div className="space-y-5">
                {pendingQuestions.map((q) => {
                  const isSelect = q.question_type === "select";
                  const questionText = getQuestionText(q);
                  if (isSelect) {
                    const choices = normalizeChoices(q.choices);
                    const selected = answers[q.question_key] ?? "";
                    return (
                      <div
                        key={q.question_id || q.question_key}
                        data-testid="daily-question"
                        data-question-key={q.question_key}
                        data-question-type={q.question_type}
                        className="space-y-2"
                      >
                        <p className="text-sm font-medium text-slate-800 break-words">
                          {questionText}
                        </p>
                        <div className="flex flex-col gap-2">
                          {choices.map((choice) => {
                            const isSelected = selected === choice.value;
                            return (
                              <button
                                key={choice.value}
                                type="button"
                                data-testid={`choice-${q.question_key}-${choice.value}`}
                                aria-pressed={isSelected}
                                disabled={busy}
                                onClick={() =>
                                  setAnswers((prev) => ({
                                    ...prev,
                                    [q.question_key]: choice.value,
                                  }))
                                }
                                className={`w-full cursor-pointer rounded border px-3 py-2 text-left text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                                  isSelected
                                    ? "border-blue-500 bg-blue-50 text-blue-900"
                                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                                }`}
                              >
                                <span className="block font-medium break-words">
                                  {choice.label}
                                </span>
                                {choice.description && (
                                  <span className="mt-0.5 block text-xs text-slate-500 break-words">
                                    {choice.description}
                                  </span>
                                )}
                              </button>
                            );
                          })}
                        </div>
                        <input
                          type="text"
                          maxLength={300}
                          value={comments[q.question_key] ?? ""}
                          disabled={busy}
                          onChange={(e) =>
                            setComments((prev) => ({
                              ...prev,
                              [q.question_key]: e.target.value,
                            }))
                          }
                          placeholder="補足があれば（任意）"
                          aria-label={`${questionText} の補足`}
                          data-testid={`comment-${q.question_key}`}
                          className="w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100 disabled:opacity-50"
                        />
                      </div>
                    );
                  }
                  return (
                    <div
                      key={q.question_id || q.question_key}
                      data-testid="daily-question"
                      data-question-key={q.question_key}
                      data-question-type={q.question_type}
                      className="space-y-2"
                    >
                      <p className="text-sm font-medium text-slate-800 break-words">
                        {questionText}
                      </p>
                      <textarea
                        rows={3}
                        maxLength={300}
                        value={texts[q.question_key] ?? ""}
                        disabled={busy}
                        onChange={(e) =>
                          setTexts((prev) => ({
                            ...prev,
                            [q.question_key]: e.target.value,
                          }))
                        }
                        placeholder="回答を入力（任意）"
                        aria-label={`${questionText} の回答`}
                        data-testid={`text-${q.question_key}`}
                        className="w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100 disabled:opacity-50"
                      />
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex flex-col-reverse gap-2 border-t border-slate-200 pt-4 sm:flex-row sm:items-center sm:justify-between">
              <button
                type="button"
                data-testid="daily-interview-skip"
                onClick={() => void handleSkip()}
                disabled={busy}
                className="cursor-pointer rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {cancelling ? "スキップ中…" : "今日はスキップ"}
              </button>
              <button
                type="button"
                data-testid="daily-interview-submit"
                onClick={() => void handleSubmit()}
                disabled={busy || payload.length === 0}
                className="cursor-pointer rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submitting ? "送信中…" : "回答を送る"}
              </button>
            </div>
          </div>
        )}

        {!loading && run && (run.status === "ready_to_resume" || run.status === "running") && (
          <div
            data-testid="daily-interview-processing"
            className="space-y-1 rounded-lg border border-blue-200 bg-white p-6 text-sm text-slate-700"
          >
            <p className="font-medium text-slate-800">
              {run.status === "running"
                ? "回答を日記に反映しています…"
                : "回答を受け付けました。反映を待っています…"}
            </p>
            <p className="text-xs text-slate-500">
              自動で状態を更新します。この画面を開いたままお待ちください。
            </p>
          </div>
        )}

        {!loading && run && run.status === "completed" && (
          <div
            data-testid="daily-interview-completed"
            className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-sm sm:p-6"
          >
            <AnsweredList questions={run.questions ?? []} />
          </div>
        )}

        {!loading && run && run.status === "cancelled" && (
          <div
            data-testid="daily-interview-cancelled"
            className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600"
          >
            今日の振り返りはスキップしました。
          </div>
        )}

        {!loading && run && run.status === "failed" && (
          <div data-testid="daily-interview-failed" className="space-y-4">
            <div className="space-y-1.5 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
              <p className="font-semibold">回答の反映に失敗しました</p>
              {run.error_message && (
                <p
                  data-testid="daily-interview-failed-message"
                  className="text-xs whitespace-pre-wrap break-words"
                >
                  {run.error_message}
                </p>
              )}
              <p className="text-xs">
                Run ID:{" "}
                <code
                  data-testid="daily-interview-failed-run-id"
                  className="rounded bg-white/70 px-1 py-0.5 font-mono break-all"
                >
                  {run.run_id}
                </code>
              </p>
              <p className="text-xs">
                回答は保存されています。復旧は運用手順で行えます。
              </p>
            </div>
            {(run.questions ?? []).some((q) => q.status === "answered") && (
              <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm sm:p-6">
                <AnsweredList questions={run.questions ?? []} />
              </div>
            )}
          </div>
        )}

        {!loading &&
          run &&
          !Object.prototype.hasOwnProperty.call(STATUS_META, run.status) && (
            <div
              data-testid="daily-interview-other-status"
              className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600"
            >
              状態: {run.status}
            </div>
          )}
      </div>
    </div>
  );
}
