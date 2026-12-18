import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelHitlRun,
  completeHitlRun,
} from "../../api/client";
import type {
  HitlCompleteAnswer,
  HitlQuestion,
  HitlRunDetail,
} from "../../api/types";
import { getApiErrorMessage } from "../../utils/error";
import { formatDateTime } from "../../utils/date";
import {
  hitlChoiceLabelFor,
  normalizeHitlChoices,
  parseHitlAnswer,
} from "../../utils/hitl";
import { waitForHitlSettled } from "../../components/InConversationQuestionCard";

export interface ExplicitQuestionSetCardProps {
  run: HitlRunDetail;
  onRefresh: (runId: string) => Promise<void>;
  onRunsChanged: () => Promise<void>;
}

function getQuestionText(q: HitlQuestion): string {
  return q.display_text || q.prompt || q.title || q.question_key;
}

function isSelectQuestion(q: HitlQuestion): boolean {
  if (q.question_type === "boolean") return false;
  return normalizeHitlChoices(q.choices).length > 0;
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(
      () => reject(new Error("timeout")),
      ms,
    );
    promise.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (err) => {
        window.clearTimeout(timer);
        reject(err);
      },
    );
  });
}

function AnsweredList({ questions }: { questions: HitlQuestion[] }) {
  const answered = questions.filter((q) => q.status === "answered");
  if (answered.length === 0) {
    return (
      <p
        data-testid="hitl-explicit-no-answers"
        className="text-sm text-slate-500"
      >
        回答はありません
      </p>
    );
  }
  return (
    <div className="space-y-3">
      {answered.map((q) => {
        const { value, comment } = parseHitlAnswer(q.answer);
        const displayValue = isSelectQuestion(q)
          ? hitlChoiceLabelFor(q.choices, value)
          : value;
        return (
          <div
            key={q.question_id || q.question_key}
            data-testid="hitl-explicit-answer"
            data-question-key={q.question_key}
            className="rounded border border-slate-200 bg-slate-50 p-3 sm:p-4"
          >
            <p className="text-sm font-medium text-slate-800 break-words">
              {getQuestionText(q)}
            </p>
            <p className="mt-1.5 text-sm text-slate-700 whitespace-pre-wrap break-words">
              {displayValue}
            </p>
            {comment && (
              <p
                data-testid="hitl-explicit-answer-comment"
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

export default function ExplicitQuestionSetCard({
  run,
  onRefresh,
  onRunsChanged,
}: ExplicitQuestionSetCardProps) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [comments, setComments] = useState<Record<string, string>>({});
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const activeRunIdRef = useRef<string>(run.run_id);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    activeRunIdRef.current = run.run_id;
    setAnswers({});
    setComments({});
    setTexts({});
    setSubmitting(false);
    setProcessing(false);
    setCancelling(false);
    setActionError(null);
  }, [run.run_id]);

  const isActiveRun = useCallback(
    (runId: string) =>
      mountedRef.current && activeRunIdRef.current === runId,
    [],
  );

  const pendingQuestions = useMemo(
    () => run.questions.filter((q) => q.status === "pending"),
    [run.questions],
  );

  const payload = useMemo<HitlCompleteAnswer[]>(() => {
    if (run.status !== "pending_user") return [];
    const out: HitlCompleteAnswer[] = [];
    for (const q of pendingQuestions) {
      const key = q.question_key;
      if (isSelectQuestion(q)) {
        const chosen = answers[key];
        if (!chosen) continue;
        const comment = (comments[key] ?? "").trim();
        out.push(
          comment
            ? { question_key: key, answer: chosen, comment }
            : { question_key: key, answer: chosen },
        );
      } else {
        const text = (texts[key] ?? "").trim();
        if (!text) continue;
        out.push({ question_key: key, answer: text });
      }
    }
    return out;
  }, [run.status, pendingQuestions, answers, comments, texts]);

  const missingRequired = useMemo(
    () =>
      pendingQuestions.some((q) => {
        if (q.is_required !== 1) return false;
        if (isSelectQuestion(q)) return !answers[q.question_key];
        return !(texts[q.question_key] ?? "").trim();
      }),
    [pendingQuestions, answers, texts],
  );

  const hasUnusedSelectComment = useMemo(
    () =>
      pendingQuestions.some(
        (q) =>
          isSelectQuestion(q) &&
          (comments[q.question_key] ?? "").trim().length > 0 &&
          !answers[q.question_key],
      ),
    [pendingQuestions, comments, answers],
  );

  const busy = submitting || processing || cancelling;

  const handleSubmit = useCallback(async () => {
    if (!run || busy) return;
    if (missingRequired) {
      setActionError("必須の質問に回答してください。");
      return;
    }
    if (hasUnusedSelectComment) {
      setActionError(
        "選択肢を選んでいない補足があります。選択肢を選ぶか、補足を消してから送信してください。",
      );
      return;
    }
    if (payload.length === 0) return;

    const runId = run.run_id;
    setSubmitting(true);
    setActionError(null);
    let accepted = false;
    try {
      await completeHitlRun(runId, payload);
      accepted = true;
      if (isActiveRun(runId)) {
        setProcessing(true);
      }
    } catch (e) {
      if (isActiveRun(runId)) {
        setActionError(getApiErrorMessage(e, "回答の送信に失敗しました"));
      }
      await onRefresh(runId);
    } finally {
      if (isActiveRun(runId)) setSubmitting(false);
    }

    if (!accepted || !isActiveRun(runId)) return;

    try {
      await withTimeout(onRefresh(runId), 15000);
      await onRunsChanged();
      const settled = await waitForHitlSettled(runId);
      if (!isActiveRun(runId)) return;
      if (settled === null) {
        setActionError(
          "処理状況の確認がタイムアウトしました。再読み込みしてください。",
        );
        return;
      }
      await withTimeout(onRefresh(runId), 15000);
      await onRunsChanged();
    } catch (e) {
      if (isActiveRun(runId)) {
        setActionError(
          getApiErrorMessage(e, "処理状況の確認に失敗しました"),
        );
      }
    } finally {
      if (isActiveRun(runId)) setProcessing(false);
    }
  }, [
    run,
    busy,
    payload,
    pendingQuestions,
    answers,
    comments,
    missingRequired,
    hasUnusedSelectComment,
    onRefresh,
    onRunsChanged,
    isActiveRun,
  ]);

  const handleSkip = useCallback(async () => {
    if (!run || busy) return;
    if (
      !window.confirm(
        "この確認タスクをスキップしますか？（回答は保存されません）",
      )
    ) {
      return;
    }
    const runId = run.run_id;
    setCancelling(true);
    setActionError(null);
    try {
      await cancelHitlRun(runId);
      await onRefresh(runId);
      await onRunsChanged();
    } catch (e) {
      if (isActiveRun(runId)) {
        setActionError(getApiErrorMessage(e, "スキップに失敗しました"));
      }
      await onRefresh(runId);
    } finally {
      if (isActiveRun(runId)) setCancelling(false);
    }
  }, [run, busy, onRefresh, onRunsChanged, isActiveRun]);

  const lastRunStatusRef = useRef({ runId: run.run_id, status: run.status });
  useEffect(() => {
    const previous = lastRunStatusRef.current;
    lastRunStatusRef.current = { runId: run.run_id, status: run.status };
    if (previous.runId === run.run_id && previous.status !== run.status) {
      void onRunsChanged();
    }
  }, [run.run_id, run.status, onRunsChanged]);

  const pollRunId = run.run_id;
  const pollStatus = run.status;
  useEffect(() => {
    if (pollStatus !== "ready_to_resume" && pollStatus !== "running") return;
    if (processing) return;
    let cancelled = false;
    let inFlight = false;
    let attempts = 0;
    const MAX_ATTEMPTS = 30;
    const timer = window.setInterval(async () => {
      if (cancelled || inFlight) return;
      if (attempts >= MAX_ATTEMPTS) {
        window.clearInterval(timer);
        if (!cancelled) {
          setActionError(
            "処理状況の確認がタイムアウトしました。再読み込みしてください。",
          );
        }
        return;
      }
      attempts += 1;
      inFlight = true;
      try {
        await withTimeout(onRefresh(pollRunId), 15000);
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
  }, [pollRunId, pollStatus, processing, onRefresh]);

  const earliestExpiresAt = useMemo(() => {
    if (run.status !== "pending_user") return null;
    let earliest: string | null = null;
    let earliestMs = Number.POSITIVE_INFINITY;
    for (const q of pendingQuestions) {
      if (!q.expires_at) continue;
      const ms = Date.parse(q.expires_at);
      if (!Number.isNaN(ms) && ms < earliestMs) {
        earliestMs = ms;
        earliest = q.expires_at;
      }
    }
    return earliest;
  }, [run.status, pendingQuestions]);

  if (run.status === "pending_user") {
    return (
      <div
        data-testid="hitl-explicit-card"
        className="mt-6 space-y-4 rounded-lg border border-slate-200 bg-white p-4 sm:p-5"
      >
        {earliestExpiresAt && (
          <p className="text-xs text-slate-500">
            期限: {formatDateTime(earliestExpiresAt)}
          </p>
        )}
        {actionError && (
          <div
            data-testid="hitl-explicit-error"
            role="alert"
            className="rounded border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700"
          >
            {actionError}
          </div>
        )}
        {pendingQuestions.length === 0 ? (
          <p
            data-testid="hitl-explicit-no-pending"
            className="text-sm text-slate-500"
          >
            回答できる質問はありません。
          </p>
        ) : (
          <div className="space-y-5">
            {pendingQuestions.map((q) => {
              const key = q.question_key;
              const questionText = getQuestionText(q);
              if (isSelectQuestion(q)) {
                const choices = normalizeHitlChoices(q.choices);
                const selected = answers[key] ?? "";
                return (
                  <div
                    key={q.question_id || key}
                    data-testid="hitl-explicit-question"
                    data-question-key={key}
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
                            data-testid={`hitl-choice-${key}-${choice.value}`}
                            aria-pressed={isSelected}
                            disabled={busy}
                            onClick={() =>
                              setAnswers((prev) => ({
                                ...prev,
                                [key]: choice.value,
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
                      value={comments[key] ?? ""}
                      disabled={busy}
                      onChange={(e) =>
                        setComments((prev) => ({
                          ...prev,
                          [key]: e.target.value,
                        }))
                      }
                      placeholder="補足があれば（任意）"
                      aria-label={`${questionText} の補足`}
                      data-testid={`hitl-comment-${key}`}
                      className="w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100 disabled:opacity-50"
                    />
                  </div>
                );
              }
              return (
                <div
                  key={q.question_id || key}
                  data-testid="hitl-explicit-question"
                  data-question-key={key}
                  data-question-type={q.question_type}
                  className="space-y-2"
                >
                  <p className="text-sm font-medium text-slate-800 break-words">
                    {questionText}
                  </p>
                  <textarea
                    rows={3}
                    maxLength={300}
                    value={texts[key] ?? ""}
                    disabled={busy}
                    onChange={(e) =>
                      setTexts((prev) => ({
                        ...prev,
                        [key]: e.target.value,
                      }))
                    }
                    placeholder="回答を入力（任意）"
                    aria-label={`${questionText} の回答`}
                    data-testid={`hitl-text-${key}`}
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
            data-testid="hitl-explicit-skip"
            onClick={() => void handleSkip()}
            disabled={busy}
            className="cursor-pointer rounded bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {cancelling ? "スキップ中…" : "スキップ"}
          </button>
          <button
            type="button"
            data-testid="hitl-explicit-submit"
            onClick={() => void handleSubmit()}
            disabled={
              busy ||
              (payload.length === 0 &&
                !missingRequired &&
                !hasUnusedSelectComment)
            }
            className="cursor-pointer rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? "送信中…" : "回答を送る"}
          </button>
        </div>
      </div>
    );
  }

  if (run.status === "ready_to_resume" || run.status === "running") {
    return (
      <div
        data-testid="hitl-explicit-processing"
        className="mt-6 space-y-1 rounded-lg border border-blue-200 bg-white p-5 text-sm text-slate-700"
      >
        {actionError && (
          <div
            data-testid="hitl-explicit-error"
            role="alert"
            className="mb-3 rounded border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700"
          >
            {actionError}
          </div>
        )}
        <p className="font-medium text-slate-800">
          {run.status === "running"
            ? "回答を処理しています…"
            : "回答を受け付けました。処理を待っています…"}
        </p>
        <p className="text-xs text-slate-500">
          自動で状態を更新します。この画面を開いたままお待ちください。
        </p>
      </div>
    );
  }

  if (run.status === "completed") {
    return (
      <div
        data-testid="hitl-explicit-completed"
        className="mt-6 space-y-3 rounded-lg border border-slate-200 bg-white p-4 sm:p-5"
      >
        <AnsweredList questions={run.questions} />
      </div>
    );
  }

  if (run.status === "cancelled") {
    return (
      <div
        data-testid="hitl-explicit-cancelled"
        className="mt-6 rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-600"
      >
        この確認タスクはスキップされました。
      </div>
    );
  }

  if (run.status === "failed") {
    return (
      <div data-testid="hitl-explicit-failed" className="mt-6 space-y-4">
        <div className="space-y-1.5 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
          <p className="font-semibold">回答の反映に失敗しました</p>
          {run.error_message && (
            <p
              data-testid="hitl-explicit-failed-message"
              className="text-xs whitespace-pre-wrap break-words"
            >
              {run.error_message}
            </p>
          )}
          <p className="text-xs">
            Run ID:{" "}
            <code
              data-testid="hitl-explicit-failed-run-id"
              className="rounded bg-white/70 px-1 py-0.5 font-mono break-all"
            >
              {run.run_id}
            </code>
          </p>
          <p className="text-xs">回答は保存されています。</p>
        </div>
        {(run.questions ?? []).some((q) => q.status === "answered") && (
          <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
            <AnsweredList questions={run.questions} />
          </div>
        )}
      </div>
    );
  }

  return null;
}
