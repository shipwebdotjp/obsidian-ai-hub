import { useState } from "react";
import {
  cancelHitlRun,
  submitHitlAnswer,
  submitHitlAnswers,
} from "../../api/client";
import type {
  HitlBatchAnswer,
  HitlQuestion,
  HitlRunDetail,
} from "../../api/types";
import { ROUTES } from "../../constants/routes";
import { getApiErrorMessage, getErrorMessage } from "../../utils/error";
import {
  WaitingRunQuestionCard,
  toQuestionItems,
} from "../../components/InConversationQuestionCard";
import ExplicitQuestionSetCard from "./ExplicitQuestionSetCard";
import WeeklyCheckinCard from "./WeeklyCheckinCard";
import {
  hitlChoiceLabelFor,
  hitlDisplayTypeLabel,
  hitlQuestionStatusLabel,
  hitlStatusLabel,
  parseHitlAnswer,
} from "../../utils/hitl";
import { formatDateTime, formatYmdWithDow } from "../../utils/date";

export interface InlineHitlPanelProps {
  run: HitlRunDetail;
  onRefresh: (runId: string) => Promise<void>;
  onRunsChanged?: () => Promise<void>;
  voiceAnsweredQuestionKeys?: string[];
  instanceId?: string;
}

type ContextRecord = Record<string, unknown>;
type StructuredChoice = { value: string | number | boolean; label: string; description?: string };
type MemoryItem = { memory_id?: unknown; content?: unknown };

function asContext(q: HitlQuestion): ContextRecord | null {
  return q.context && typeof q.context === "object"
    ? (q.context as ContextRecord)
    : null;
}

function asRecord(value: unknown): ContextRecord {
  return value && typeof value === "object" ? (value as ContextRecord) : {};
}

function textOf(value: unknown): string {
  return value === null || value === undefined ? "" : String(value);
}

function hasValue(value: unknown): boolean {
  return value !== null && value !== undefined;
}

function isAnswerEmpty(value: unknown): boolean {
  if (value === undefined || value === null) return true;
  if (typeof value === "string") return value.trim() === "";
  return false;
}

function isStructuredChoice(choice: unknown): choice is StructuredChoice {
  return Boolean(choice && typeof choice === "object" && "value" in choice && "label" in choice);
}

function getQuestionText(q: HitlQuestion): string {
  return q.display_text || q.prompt || q.title || q.question_key;
}

function StatusBadge({ status }: { status: string | null | undefined }) {
  const label = status ? hitlStatusLabel(status) : "—";
  return (
    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
      {label}
    </span>
  );
}

function ContextDetails({ question }: { question: HitlQuestion }) {
  const ctx = asContext(question);
  if (!ctx) return null;
  const type = String(ctx.type || "");
  if (type === "memory_maintenance") {
    const memories: MemoryItem[] = Array.isArray(ctx.target_memories)
      ? (ctx.target_memories as MemoryItem[])
      : [];
    return (
      <div className="mt-2 space-y-2 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
        <p><span className="font-semibold">操作:</span> {textOf(ctx.action)}</p>
        {hasValue(ctx.reason) && <p><span className="font-semibold">理由:</span> {textOf(ctx.reason)}</p>}
        {hasValue(ctx.integrated_content) && (
          <p className="whitespace-pre-wrap"><span className="font-semibold">適用後:</span> {textOf(ctx.integrated_content)}</p>
        )}
        {memories.length > 0 && (
          <ul className="space-y-1">
            {memories.map((m, idx) => (
              <li key={textOf(m.memory_id) || idx} className="rounded border border-slate-200 bg-white p-1.5">
                <span className="font-mono text-[10px] text-slate-400">{textOf(m.memory_id)}</span>
                <p className="whitespace-pre-wrap">{textOf(m.content)}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  if (type === "research_suggestion") {
    return (
      <div className="mt-2 space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
        {hasValue(ctx.theme) && <p><span className="font-semibold">テーマ:</span> {textOf(ctx.theme)}</p>}
        {hasValue(ctx.direction) && <p><span className="font-semibold">方向:</span> {textOf(ctx.direction)}</p>}
        {hasValue(ctx.why_now) && <p className="whitespace-pre-wrap"><span className="font-semibold">理由:</span> {textOf(ctx.why_now)}</p>}
      </div>
    );
  }
  if (type === "calendar_event") {
    const ev = asRecord(ctx.event);
    return (
      <div className="mt-2 space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
        {hasValue(ev.title) && <p><span className="font-semibold">タイトル:</span> {textOf(ev.title)}</p>}
        {hasValue(ev.start_time) && <p><span className="font-semibold">開始:</span> {formatDateTime(textOf(ev.start_time)) || textOf(ev.start_time)}</p>}
        {hasValue(ev.end_time) && <p><span className="font-semibold">終了:</span> {formatDateTime(textOf(ev.end_time)) || textOf(ev.end_time)}</p>}
        {hasValue(ev.location) && <p><span className="font-semibold">場所:</span> {textOf(ev.location)}</p>}
        {hasValue(ctx.content) && <p className="whitespace-pre-wrap"><span className="font-semibold">元の内容:</span> {textOf(ctx.content)}</p>}
      </div>
    );
  }
  if (type === "reminder") {
    const rem = asRecord(ctx.reminder);
    return (
      <div className="mt-2 space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
        {hasValue(rem.title) && <p><span className="font-semibold">タイトル:</span> {textOf(rem.title)}</p>}
        {hasValue(rem.due_date) && (
          <p>
            <span className="font-semibold">期限:</span>{" "}
            {formatYmdWithDow(textOf(rem.due_date)) || textOf(rem.due_date)}
          </p>
        )}
        {hasValue(ctx.content) && <p className="whitespace-pre-wrap"><span className="font-semibold">元の内容:</span> {textOf(ctx.content)}</p>}
      </div>
    );
  }
  return (
    <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-2 text-[10px] text-slate-600">
      {JSON.stringify(ctx, null, 2)}
    </pre>
  );
}

export default function InlineHitlPanel({
  run,
  onRefresh,
  onRunsChanged,
  voiceAnsweredQuestionKeys = [],
  instanceId = "default",
}: InlineHitlPanelProps) {
  const [answers, setAnswers] = useState<Record<string, unknown>>({});
  const [comments, setComments] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const pendingQuestions = run.questions.filter((q) => q.status === "pending");
  const answeredQuestions = run.questions.filter((q) => q.status === "answered");
  const isPendingRun = ["pending_user", "ready_to_resume"].includes(run.status);
  const canCancel = isPendingRun
    && (run.completion_mode !== "explicit" || run.status === "ready_to_resume");

  const notifyRunsChanged = async () => {
    if (onRunsChanged) await onRunsChanged();
  };

  const validateAnswer = (
    q: HitlQuestion,
    value: unknown,
    comment: string | null,
  ): string | null => {
    if (q.is_required && isAnswerEmpty(value)) {
      return `${getQuestionText(q)} の回答は必須です。`;
    }
    const ctx = asContext(q);
    if (
      ctx?.type === "memory_maintenance"
      && value === "feedback"
      && (!comment || !comment.trim())
    ) {
      return "フィードバックして再提案を選択した場合は、コメントを入力してください。";
    }
    return null;
  };

  const handleSubmitAnswer = async (q: HitlQuestion) => {
    if (!isPendingRun || cancelling || submitting || batchSubmitting) return;
    const value = answers[q.question_key];
    const comment = comments[q.question_key]?.trim() || null;
    const validation = validateAnswer(q, value, comment);
    if (validation) {
      setActionError(validation);
      setSuccessMessage(null);
      return;
    }
    setSubmitting(q.question_id);
    setActionError(null);
    setSuccessMessage(null);
    try {
      await submitHitlAnswer(run.run_id, q.question_key, value, comment);
      setSuccessMessage("回答を送信しました。");
      await onRefresh(run.run_id);
      await notifyRunsChanged();
    } catch (e) {
      setActionError(getApiErrorMessage(e, "回答の送信に失敗しました"));
    } finally {
      setSubmitting(null);
    }
  };

  const handleSubmitAllAnswers = async () => {
    if (!isPendingRun || cancelling || submitting || batchSubmitting) return;
    const pending = run.questions.filter((q) => q.status === "pending");
    const payload: HitlBatchAnswer[] = [];
    for (const q of pending) {
      const value = answers[q.question_key];
      const comment = comments[q.question_key]?.trim() || null;
      const validation = validateAnswer(q, value, comment);
      if (validation) {
        setActionError(validation);
        setSuccessMessage(null);
        return;
      }
      if (!q.is_required && isAnswerEmpty(value)) continue;
      payload.push({ question_key: q.question_key, answer: value, comment });
    }
    if (payload.length === 0) {
      setActionError("送信する回答がありません。");
      return;
    }
    setBatchSubmitting(true);
    setActionError(null);
    setSuccessMessage(null);
    try {
      await submitHitlAnswers(run.run_id, payload);
      setSuccessMessage("回答を送信しました。");
      await onRefresh(run.run_id);
      await notifyRunsChanged();
    } catch (e) {
      setActionError(getApiErrorMessage(e, "回答の送信に失敗しました"));
    } finally {
      setBatchSubmitting(false);
    }
  };

  const handleCancelRun = async () => {
    if (!isPendingRun || cancelling || submitting || batchSubmitting) return;
    if (!window.confirm("この確認タスクの実行全体をキャンセルしますか？")) return;
    setCancelling(true);
    setActionError(null);
    setSuccessMessage(null);
    try {
      await cancelHitlRun(run.run_id);
      setSuccessMessage("タスク全体をキャンセルしました。");
      await onRefresh(run.run_id);
      await notifyRunsChanged();
    } catch (e) {
      setActionError(getApiErrorMessage(e, "キャンセルの実行に失敗しました"));
    } finally {
      setCancelling(false);
    }
  };

  return (
    <div
      data-testid={`inline-hitl-${instanceId}-${run.run_id}`}
      className="rounded border border-amber-200 bg-amber-50/30 p-2 text-xs"
    >
      <div className="flex items-start justify-between gap-2 border-b border-amber-200/70 pb-1.5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            {run.display_type && (
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
                {hitlDisplayTypeLabel(run.display_type)}
              </span>
            )}
            <span className="break-words text-xs font-semibold text-slate-800">
              {run.display_title || run.title || "確認待ちタスク"}
            </span>
            <StatusBadge status={run.status} />
          </div>
          {run.description && (
            <p className="mt-1 whitespace-pre-wrap break-words text-[11px] text-slate-600">
              {run.description}
            </p>
          )}
        </div>
        <a
          href={`${ROUTES.HITL}?run_id=${encodeURIComponent(run.run_id)}`}
          target="_blank"
          rel="noreferrer"
          className="shrink-0 text-[11px] underline"
        >
          別タブで開く
        </a>
      </div>

      {actionError && (
        <p role="alert" className="mt-1.5 rounded bg-rose-50 px-2 py-1 text-[11px] text-rose-700">
          {actionError}
        </p>
      )}
      {successMessage && (
        <p className="mt-1.5 rounded bg-emerald-50 px-2 py-1 text-[11px] text-emerald-700">
          {successMessage}
        </p>
      )}
      {run.error_message && (
        <p className="mt-1.5 break-words text-[11px] text-rose-700">{run.error_message}</p>
      )}

      {canCancel && (
        <div className="mt-2 flex justify-end">
          <button
            type="button"
            onClick={() => void handleCancelRun()}
            disabled={cancelling || submitting !== null || batchSubmitting}
            className="cursor-pointer rounded border border-rose-200 px-2 py-0.5 text-[10px] text-rose-700 hover:bg-rose-50 disabled:opacity-50"
          >
            実行全体をキャンセル
          </button>
        </div>
      )}

      {run.display_type === "in_conversation_question" && (
        <div className="mt-2 space-y-2">
          {answeredQuestions.length > 0 && (
            <div className="space-y-1 rounded border border-emerald-200 bg-emerald-50/40 p-2">
              {answeredQuestions.map((q) => {
                const { value, comment } = parseHitlAnswer(q.answer);
                const displayValue = hitlChoiceLabelFor(q.choices, value);
                const voiceAnswered = voiceAnsweredQuestionKeys.includes(q.question_key);
                return (
                  <div key={q.question_key} className="rounded border border-emerald-200 bg-white p-1.5">
                    <p className="font-medium text-slate-800">{getQuestionText(q)}</p>
                    <p className="mt-0.5 text-slate-700">
                      {displayValue}
                      {voiceAnswered && (
                        <span className="ml-1.5 rounded bg-emerald-100 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-800">
                          音声で回答
                        </span>
                      )}
                    </p>
                    {value === "other" && comment && (
                      <p className="mt-0.5 whitespace-pre-wrap text-slate-700">{comment}</p>
                    )}
                    {value !== "other" && comment && (
                      <p className="mt-0.5 whitespace-pre-wrap text-slate-500">{comment}</p>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {pendingQuestions.length > 0 && (
            <WaitingRunQuestionCard
              key={run.run_id}
              hitlRunId={run.run_id}
              questions={toQuestionItems(pendingQuestions)}
              disabled={!isPendingRun || cancelling || submitting !== null || batchSubmitting}
              onSubmit={async (payload) => {
                if (!isPendingRun || cancelling) return;
                setActionError(null);
                setSuccessMessage(null);
                const entries = Object.entries(payload);
                const results = await Promise.allSettled(
                  entries.map(([key, ans]) =>
                    submitHitlAnswer(run.run_id, key, ans.value, ans.comment),
                  ),
                );
                await onRefresh(run.run_id);
                await notifyRunsChanged();
                const rejected = results.filter((r): r is PromiseRejectedResult => r.status === "rejected");
                if (rejected.length > 0) {
                  const msg = getErrorMessage(rejected[0].reason, "一部の回答の送信に失敗しました");
                  setActionError(msg);
                  throw new Error(msg);
                }
                setSuccessMessage("回答を送信しました。");
              }}
              onCancel={async () => {
                if (!isPendingRun || cancelling) return;
                await cancelHitlRun(run.run_id);
                await onRefresh(run.run_id);
                await notifyRunsChanged();
              }}
            />
          )}
        </div>
      )}

      {run.display_type === "weekly_checkin" && (
        <div className="mt-2">
          <WeeklyCheckinCard
            runId={run.run_id}
            questions={run.questions}
            disabled={!isPendingRun || cancelling || submitting !== null || batchSubmitting}
            onSubmitAnswer={async (qKey, value) => {
              if (!isPendingRun || cancelling) return;
              setActionError(null);
              setSuccessMessage(null);
              await submitHitlAnswer(run.run_id, qKey, value, null);
            }}
            onSubmitted={async () => {
              setActionError(null);
              setSuccessMessage("回答を送信しました。");
              await onRefresh(run.run_id);
              await notifyRunsChanged();
            }}
          />
        </div>
      )}

      {run.display_type !== "in_conversation_question"
        && run.display_type !== "weekly_checkin"
        && run.completion_mode === "explicit" && (
          <div className={`mt-2 ${cancelling ? "pointer-events-none opacity-60" : ""}`}>
            <ExplicitQuestionSetCard
              key={run.run_id}
              run={run}
              onRefresh={onRefresh}
              onRunsChanged={async () => { await notifyRunsChanged(); }}
            />
          </div>
        )}

      {run.display_type !== "in_conversation_question"
        && run.display_type !== "weekly_checkin"
        && run.completion_mode !== "explicit" && (
          <div className="mt-2 space-y-2">
            {run.questions.map((q) => {
              const pending = q.status === "pending";
              const answerValue = answers[q.question_key];
              const hasChoices = Array.isArray(q.choices) && q.choices.length > 0;
              return (
                <div key={q.question_id || q.question_key} className="rounded border border-slate-200 bg-white p-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="whitespace-pre-wrap break-words font-medium text-slate-800">
                        {q.prompt || getQuestionText(q)}
                      </p>
                      <ContextDetails question={q} />
                    </div>
                    <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[9px] text-slate-600">
                      {hitlQuestionStatusLabel(q.status)}
                    </span>
                  </div>
                  {pending ? (
                    <div className="mt-2 space-y-2">
                      {q.question_type === "boolean" ? (
                        <div className="flex items-center gap-3 text-slate-700">
                          <label className="flex items-center gap-1">
                            <input
                              type="radio"
                              name={`inline-${instanceId}-${run.run_id}-${q.question_key}`}
                              checked={answerValue === true}
                              disabled={!isPendingRun}
                              onChange={() => setAnswers({ ...answers, [q.question_key]: true })}
                            />
                            はい
                          </label>
                          <label className="flex items-center gap-1">
                            <input
                              type="radio"
                              name={`inline-${instanceId}-${run.run_id}-${q.question_key}`}
                              checked={answerValue === false}
                              disabled={!isPendingRun}
                              onChange={() => setAnswers({ ...answers, [q.question_key]: false })}
                            />
                            いいえ
                          </label>
                        </div>
                      ) : hasChoices ? (
                        <div className="space-y-1">
                          {q.choices!.map((choice: unknown, idx: number) => {
                            const val = isStructuredChoice(choice) ? choice.value : textOf(choice);
                            const label = isStructuredChoice(choice) ? choice.label : textOf(choice);
                            const desc = isStructuredChoice(choice) ? choice.description : undefined;
                            const selected = answerValue === val;
                            return (
                              <button
                                key={`${String(val)}-${idx}`}
                                type="button"
                                aria-pressed={selected}
                                disabled={!isPendingRun}
                                onClick={() => setAnswers({ ...answers, [q.question_key]: val })}
                                className={`block w-full rounded border p-1.5 text-left disabled:cursor-not-allowed disabled:opacity-60 ${
                                  selected
                                    ? "border-blue-500 bg-blue-50 text-blue-900"
                                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                                }`}
                              >
                                <span className="font-medium">{label}</span>
                                {desc && <span className="mt-0.5 block text-[10px] text-slate-500">{desc}</span>}
                              </button>
                            );
                          })}
                        </div>
                      ) : (
                        <textarea
                          rows={2}
                          value={typeof answerValue === "string" ? answerValue : ""}
                          disabled={!isPendingRun}
                          onChange={(e) => setAnswers({ ...answers, [q.question_key]: e.target.value })}
                          placeholder="回答を入力してください…"
                          className="w-full rounded border border-slate-200 p-1.5 text-xs text-slate-800 outline-none focus:border-slate-400"
                        />
                      )}
                      <textarea
                        rows={1}
                        value={comments[q.question_key] || ""}
                        disabled={!isPendingRun}
                        onChange={(e) => setComments({ ...comments, [q.question_key]: e.target.value })}
                        placeholder="コメント（任意）"
                        className="w-full rounded border border-slate-200 p-1.5 text-[11px] text-slate-600 outline-none focus:border-slate-400"
                      />
                      <div className="flex justify-end">
                        <button
                          type="button"
                          onClick={() => void handleSubmitAnswer(q)}
                          disabled={!isPendingRun || cancelling || submitting !== null || batchSubmitting}
                          className="cursor-pointer rounded bg-blue-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                        >
                          {submitting === q.question_id ? "送信中…" : "回答を送信"}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="mt-1.5 space-y-1 text-slate-600">
                      <p className="whitespace-pre-wrap">
                        {hasValue(parseHitlAnswer(q.answer).value)
                          ? hitlChoiceLabelFor(q.choices, parseHitlAnswer(q.answer).value)
                          : ""}
                      </p>
                      {parseHitlAnswer(q.answer).comment && (
                        <p className="whitespace-pre-wrap text-[10px] text-slate-500">
                          {parseHitlAnswer(q.answer).comment}
                        </p>
                      )}
                      {q.answered_at && (
                        <p className="text-[10px] text-slate-400">
                          回答日時: {formatDateTime(q.answered_at)}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
            {pendingQuestions.length > 1 && (
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => void handleSubmitAllAnswers()}
                  disabled={!isPendingRun || cancelling || submitting !== null || batchSubmitting}
                  className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-[11px] font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {batchSubmitting ? "一括送信中…" : "回答を一括送信"}
                </button>
              </div>
            )}
          </div>
        )}
    </div>
  );
}
