import { useEffect, useMemo, useState } from "react";
import type {
  PlannerActivityCandidate,
  PlannerActivityCandidateConfirmPayload,
  PlannerDailyTotal,
  PlannerTimeEntry,
  PlannerTimeEntryCreatePayload,
  PlannerTimeEntryUpdatePayload,
  PlannerTimePlan,
  PlannerTimePlanConfirmPayload,
  PlannerTimePlanCreatePayload,
  PlannerTimePlanUpdatePayload,
} from "../../api/types";
import { ACTIVITY_CATEGORIES } from "../../constants/activityCategories";
import { formatYmdWithDow } from "../../utils/date";
import {
  addDays,
  combineDateAndTime,
  formatDuration,
  formatMinutes,
  getJstNow,
  minutesToTimeInput,
  parseJstDateTime,
  snapMinutes,
  timeInputToMinutes,
} from "./timeGrid";

type Mode =
  | "list"
  | "create"
  | "edit"
  | "confirm"
  | "plan"
  | "plan-edit"
  | "plan-confirm";

interface FormState {
  title: string;
  category: string;
  startTime: string;
  endTime: string;
  note: string;
}

const FORM_TITLES: Record<Mode, string> = {
  list: "記録を追加",
  create: "記録を追加",
  edit: "記録を編集",
  confirm: "活動候補を記録にする",
  plan: "予定を追加",
  "plan-edit": "予定を編集",
  "plan-confirm": "予定を記録にする",
};

const EMPTY_FORM: FormState = {
  title: "",
  category: "",
  startTime: "09:00",
  endTime: "09:30",
  note: "",
};

function entryInterval(entry: PlannerTimeEntry): [number, number] | null {
  const start = parseJstDateTime(entry.start_at);
  const end = parseJstDateTime(entry.end_at);
  if (!start || !end) return null;
  let startMinutes: number | null = null;
  if (start.date === entry.entry_date) startMinutes = start.minutes;
  else if (start.date > entry.entry_date) startMinutes = 0;
  if (startMinutes === null) return null;
  let endMinutes: number;
  if (end.date === entry.entry_date) {
    endMinutes = end.minutes;
  } else if (end.date > entry.entry_date) {
    endMinutes = 24 * 60;
  } else {
    return null;
  }
  return endMinutes > startMinutes ? [startMinutes, endMinutes] : null;
}

function timeRangeLabel(entry: PlannerTimeEntry): string {
  const interval = entryInterval(entry);
  if (!interval) return "-";
  return `${formatMinutes(interval[0])}–${formatMinutes(interval[1])}`;
}

function sourceLabel(entry: PlannerTimeEntry): string {
  if (entry.source === "recurring") return "定期";
  if (entry.source === "activity") return "活動";
  if (entry.source === "plan") return "予定";
  return "手動";
}

function formForEntry(entry: PlannerTimeEntry): FormState {
  const start = parseJstDateTime(entry.start_at);
  const end = parseJstDateTime(entry.end_at);
  const startTime = start ? minutesToTimeInput(start.minutes) : "09:00";
  const endTime =
    end && end.date !== entry.entry_date
      ? "00:00"
      : end
        ? minutesToTimeInput(end.minutes)
        : "09:30";
  return {
    title: entry.title,
    category: entry.category ?? "",
    startTime,
    endTime,
    note: entry.note ?? "",
  };
}

function formForCandidate(candidate: PlannerActivityCandidate): FormState {
  const start = parseJstDateTime(candidate.start_at);
  const end = parseJstDateTime(candidate.end_at);
  return {
    title: candidate.title,
    category: candidate.category,
    startTime: start ? minutesToTimeInput(start.minutes) : "09:00",
    endTime: end ? minutesToTimeInput(Math.min(end.minutes, 23 * 60 + 55)) : "09:30",
    note: "",
  };
}

function formForPlan(plan: PlannerTimePlan): FormState {
  const start = parseJstDateTime(plan.start_at);
  const end = parseJstDateTime(plan.end_at);
  return {
    title: plan.title,
    category: plan.category ?? "",
    startTime: start ? minutesToTimeInput(start.minutes) : "09:00",
    endTime: end ? minutesToTimeInput(Math.min(end.minutes, 23 * 60 + 55)) : "09:30",
    note: plan.note ?? "",
  };
}

export default function DayLogPanel({
  date,
  entries,
  candidates,
  plans,
  total,
  busy,
  initialCreateMinutes,
  initialPlanMinutes,
  createRequestKey,
  planRequestKey,
  selectedEntryId,
  onCreate,
  onUpdate,
  onDelete,
  onSkip,
  onConfirmCandidate,
  onDismissCandidate,
  onCreatePlan,
  onUpdatePlan,
  onConfirmPlan,
  onSkipPlan,
  onDeletePlan,
  onSelectEntry,
  onClose,
}: {
  date: string;
  entries: PlannerTimeEntry[];
  candidates: PlannerActivityCandidate[];
  plans: PlannerTimePlan[];
  total: PlannerDailyTotal | null;
  busy: boolean;
  initialCreateMinutes: number | null;
  initialPlanMinutes: number | null;
  createRequestKey: number;
  planRequestKey: number;
  selectedEntryId: string | null;
  onCreate: (payload: PlannerTimeEntryCreatePayload) => Promise<void>;
  onUpdate: (
    entryId: string,
    payload: PlannerTimeEntryUpdatePayload,
  ) => Promise<void>;
  onDelete: (entry: PlannerTimeEntry) => Promise<void>;
  onSkip: (entry: PlannerTimeEntry) => Promise<void>;
  onConfirmCandidate: (
    candidateId: string,
    payload: PlannerActivityCandidateConfirmPayload,
  ) => Promise<void>;
  onDismissCandidate: (candidate: PlannerActivityCandidate) => Promise<void>;
  onCreatePlan: (payload: PlannerTimePlanCreatePayload) => Promise<void>;
  onUpdatePlan: (
    planId: string,
    payload: PlannerTimePlanUpdatePayload,
  ) => Promise<void>;
  onConfirmPlan: (
    planId: string,
    payload: PlannerTimePlanConfirmPayload,
  ) => Promise<void>;
  onSkipPlan: (plan: PlannerTimePlan) => Promise<void>;
  onDeletePlan: (plan: PlannerTimePlan) => Promise<void>;
  onSelectEntry: (entryId: string) => void;
  onClose: () => void;
}) {
  const [mode, setMode] = useState<Mode>("list");
  const [editing, setEditing] = useState<PlannerTimeEntry | null>(null);
  const [confirming, setConfirming] = useState<PlannerActivityCandidate | null>(
    null,
  );
  const [editingPlan, setEditingPlan] = useState<PlannerTimePlan | null>(null);
  const [confirmingPlan, setConfirmingPlan] = useState<PlannerTimePlan | null>(
    null,
  );
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);

  const now = getJstNow();
  const isFutureDate = date > now.date;

  const sortedEntries = useMemo(
    () =>
      [...entries]
        .filter((entry) => entry.entry_date === date)
        .sort((a, b) => a.start_at.localeCompare(b.start_at)),
    [entries, date],
  );

  const openCreate = (minutes?: number | null) => {
    const current = getJstNow();
    if (date > current.date) {
      setError("未来の日付には記録を作成できません");
      return;
    }
    let startMinutes: number;
    let endMinutes: number;
    if (date === current.date) {
      endMinutes = current.minutes;
      startMinutes = minutes ?? Math.max(0, endMinutes - 30);
      if (startMinutes >= endMinutes) {
        startMinutes = Math.max(0, endMinutes - 30);
      }
      if (endMinutes - startMinutes < 5) {
        if (endMinutes >= 5) {
          startMinutes = endMinutes - 5;
        } else {
          setError("まだ記録できる時間がありません");
          return;
        }
      }
    } else {
      startMinutes = minutes ?? 9 * 60;
      endMinutes = Math.min(24 * 60, startMinutes + 30);
      if (endMinutes - startMinutes < 5) {
        startMinutes = Math.max(0, endMinutes - 5);
      }
    }
    startMinutes = Math.max(0, Math.min(23 * 60 + 55, snapMinutes(startMinutes)));
    endMinutes = Math.max(0, Math.min(24 * 60, snapMinutes(endMinutes)));
    setForm({
      ...EMPTY_FORM,
      startTime: minutesToTimeInput(startMinutes),
      endTime: endMinutes >= 24 * 60 ? "00:00" : minutesToTimeInput(endMinutes),
    });
    setEditing(null);
    setError(null);
    setMode("create");
  };

  const openPlanCreate = (minutes?: number | null) => {
    const current = getJstNow();
    const startMinutes = Math.max(
      0,
      Math.min(
        23 * 60 + 55,
        snapMinutes(
          minutes ??
            (date === current.date ? current.minutes : 9 * 60),
        ),
      ),
    );
    const endMinutes = Math.min(24 * 60, startMinutes + 30);
    setForm({
      ...EMPTY_FORM,
      startTime: minutesToTimeInput(startMinutes),
      endTime: endMinutes >= 24 * 60 ? "00:00" : minutesToTimeInput(endMinutes),
    });
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setError(null);
    setMode("plan");
  };

  const openPlanEdit = (plan: PlannerTimePlan) => {
    setEditing(null);
    setConfirming(null);
    setEditingPlan(plan);
    setConfirmingPlan(null);
    setForm(formForPlan(plan));
    setError(null);
    setMode("plan-edit");
  };

  const openPlanConfirm = (plan: PlannerTimePlan) => {
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(plan);
    setForm(formForPlan(plan));
    setError(null);
    setMode("plan-confirm");
  };

  useEffect(() => {
    setMode("list");
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setError(null);
    setForm(EMPTY_FORM);
  }, [date]);

  useEffect(() => {
    if (initialCreateMinutes === null) return;
    openCreate(initialCreateMinutes);
    // The parent increments createRequestKey for every click so the same
    // minute can reopen the form.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, initialCreateMinutes, createRequestKey]);

  useEffect(() => {
    if (initialPlanMinutes === null) return;
    openPlanCreate(initialPlanMinutes);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, initialPlanMinutes, planRequestKey]);

  const openEdit = (entry: PlannerTimeEntry) => {
    setEditing(entry);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setForm(formForEntry(entry));
    setError(null);
    setMode("edit");
  };

  const openConfirm = (candidate: PlannerActivityCandidate) => {
    setEditing(null);
    setConfirming(candidate);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setForm(formForCandidate(candidate));
    setError(null);
    setMode("confirm");
  };

  const closeForm = () => {
    setMode("list");
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setError(null);
  };

  const startIso = combineDateAndTime(date, form.startTime);
  const endIso = combineDateAndTime(date, form.endTime, {
    endOfDayIfMidnight: true,
  });

  const overlap = useMemo(() => {
    if (!startIso || !endIso) return null;
    const start = parseJstDateTime(startIso);
    const end = parseJstDateTime(endIso);
    if (!start || !end) return null;
    const startMinutes = start.minutes;
    const endMinutes =
      end.date > date ? 24 * 60 : end.date === date ? end.minutes : -1;
    if (endMinutes <= startMinutes) return null;
    for (const entry of sortedEntries) {
      if (editing && entry.entry_id === editing.entry_id) continue;
      const interval = entryInterval(entry);
      if (!interval) continue;
      if (startMinutes < interval[1] && endMinutes > interval[0]) {
        return entry;
      }
    }
    return null;
  }, [startIso, endIso, date, sortedEntries, editing]);

  const validateAndBuild = (): PlannerTimeEntryCreatePayload | null => {
    const current = getJstNow();
    if (!form.title.trim()) {
      setError("タイトルを入力してください");
      return null;
    }
    const start = timeInputToMinutes(form.startTime);
    const end = timeInputToMinutes(form.endTime);
    if (start === null || end === null) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    if (!startIso || !endIso) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    const startMoment = parseJstDateTime(startIso);
    const endMoment = parseJstDateTime(endIso);
    if (!startMoment || !endMoment) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    const startMinutes =
      startMoment.date === date ? startMoment.minutes : -1;
    const endMinutes =
      endMoment.date === date
        ? endMoment.minutes
        : endMoment.date > date
          ? 24 * 60
          : -1;
    if (
      endMoment.date !== date &&
      !(endMoment.date === addDays(date, 1) && endMoment.minutes === 0)
    ) {
      setError("日をまたぐ記録は翌日0時までにしてください");
      return null;
    }
    if (startMinutes < 0 || endMinutes <= startMinutes) {
      setError("終了は開始より後にしてください");
      return null;
    }
    if (endMinutes - startMinutes < 5) {
      setError("5分以上の記録にしてください");
      return null;
    }
    if (
      endMoment.date > current.date ||
      (endMoment.date === current.date && endMoment.minutes > current.minutes)
    ) {
      setError("未来の記録は作成できません");
      return null;
    }
    return {
      title: form.title.trim(),
      category: form.category || null,
      start_at: startIso,
      end_at: endIso,
      note: form.note.trim() || null,
    };
  };

  const validatePlan = (): PlannerTimePlanCreatePayload | null => {
    if (!form.title.trim()) {
      setError("タイトルを入力してください");
      return null;
    }
    if (timeInputToMinutes(form.startTime) === null || timeInputToMinutes(form.endTime) === null) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    if (!startIso || !endIso) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    const startMoment = parseJstDateTime(startIso);
    const endMoment = parseJstDateTime(endIso);
    if (!startMoment || !endMoment) {
      setError("時刻の形式が正しくありません");
      return null;
    }
    const startMinutes = startMoment.date === date ? startMoment.minutes : -1;
    const endMinutes =
      endMoment.date === date
        ? endMoment.minutes
        : endMoment.date > date
          ? 24 * 60
          : -1;
    if (
      endMoment.date !== date &&
      !(endMoment.date === addDays(date, 1) && endMoment.minutes === 0)
    ) {
      setError("日をまたぐ予定は翌日0時までにしてください");
      return null;
    }
    if (startMinutes < 0 || endMinutes <= startMinutes) {
      setError("終了は開始より後にしてください");
      return null;
    }
    if (endMinutes - startMinutes < 5) {
      setError("5分以上の予定にしてください");
      return null;
    }
    return {
      title: form.title.trim(),
      category: form.category || null,
      start_at: startIso,
      end_at: endIso,
      note: form.note.trim() || null,
    };
  };

  const handleSave = async () => {
    if (mode === "plan" || mode === "plan-edit") {
      const planPayload = validatePlan();
      if (!planPayload) return;
      setError(null);
      try {
        if (mode === "plan-edit" && editingPlan) {
          await onUpdatePlan(editingPlan.plan_id, planPayload);
        } else {
          await onCreatePlan(planPayload);
        }
        closeForm();
      } catch (e) {
        setError(e instanceof Error ? e.message : "保存に失敗しました");
      }
      return;
    }

    const payload = validateAndBuild();
    if (!payload) return;
    setError(null);
    try {
      if (mode === "plan-confirm" && confirmingPlan) {
        await onConfirmPlan(confirmingPlan.plan_id, {
          title: payload.title,
          category: payload.category,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        });
      } else if (mode === "confirm" && confirming) {
        await onConfirmCandidate(confirming.candidate_id, {
          title: payload.title,
          category: payload.category,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        });
      } else if (mode === "edit" && editing) {
        const update: PlannerTimeEntryUpdatePayload = {
          title: payload.title,
          category: payload.category,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        };
        await onUpdate(editing.entry_id, update);
      } else {
        await onCreate(payload);
      }
      closeForm();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存に失敗しました");
    }
  };

  const handleQuickDuration = (minutes: number) => {
    const start = timeInputToMinutes(form.startTime);
    if (start === null) return;
    const current = getJstNow();
    let end = start + minutes;
    if (
      date === current.date &&
      mode !== "plan" &&
      mode !== "plan-edit"
    ) {
      end = Math.min(end, current.minutes);
    }
    end = Math.min(end, 24 * 60);
    setForm((prev) => ({
      ...prev,
      endTime: end >= 24 * 60 ? "00:00" : minutesToTimeInput(end),
    }));
  };

  const setNowEnd = () => {
    const current = getJstNow();
    if (date !== current.date) return;
    const end = Math.min(24 * 60, snapMinutes(current.minutes));
    const start = Math.max(0, end - 30);
    setForm((prev) => ({
      ...prev,
      startTime: minutesToTimeInput(start),
      endTime: end >= 24 * 60 ? "00:00" : minutesToTimeInput(end),
    }));
  };

  const formTitle = FORM_TITLES[mode];

  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      <div className="flex items-start justify-between border-b border-slate-200 px-3 py-2">
        <div>
          <div className="text-sm font-semibold text-slate-800">
            {formatYmdWithDow(date)}
          </div>
          <div className="mt-0.5 text-xs text-slate-500">
            {total ? `記録 ${formatDuration(total.recorded_minutes)}` : "記録 0m"}
            {total && total.overlap_minutes > 0 ? (
              <span className="ml-2 rounded bg-rose-100 px-1 text-rose-700">
                重複 {formatDuration(total.overlap_minutes)}
              </span>
            ) : null}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-600"
        >
          閉じる
        </button>
      </div>

      {mode === "list" ? (
        <>
          <div className="border-b border-slate-200 p-2">
            <div className="flex gap-1">
              <button
                type="button"
                disabled={busy || isFutureDate}
                onClick={() => openCreate(null)}
                data-testid="planner-add-entry"
                className="flex-1 cursor-pointer rounded bg-blue-600 px-3 py-1.5 text-sm text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                記録を追加
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => openPlanCreate(null)}
                data-testid="planner-add-plan"
                className="flex-1 cursor-pointer rounded border border-indigo-400 bg-indigo-50 px-3 py-1.5 text-sm text-indigo-800 hover:bg-indigo-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                予定を追加
              </button>
            </div>
            {isFutureDate ? (
              <div className="mt-1 text-[10px] text-slate-500">
                未来の日付には記録を作成できません。予定は作成できます。
              </div>
            ) : null}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {plans.length > 0 ? (
              <div className="mb-3">
                <div className="mb-1 text-[10px] font-semibold text-slate-500">
                  予定
                </div>
                <div className="flex flex-col gap-1">
                  {plans.map((plan) => {
                    const start = parseJstDateTime(plan.start_at);
                    const end = parseJstDateTime(plan.end_at);
                    const ended = end
                      ? end.date < now.date ||
                        (end.date === now.date && end.minutes <= now.minutes)
                      : plan.plan_date < now.date;
                    return (
                      <div
                        key={plan.plan_id}
                        data-testid="planner-plan-row"
                        className="rounded border border-dashed border-indigo-300 bg-indigo-50 p-2 text-xs"
                      >
                        <div className="flex items-center gap-1">
                          <span className="font-medium text-indigo-900">
                            {start
                              ? `${formatMinutes(start.minutes)}–${
                                  end ? formatMinutes(end.minutes) : ""
                                }`
                              : "-"}
                          </span>
                          {plan.category ? (
                            <span className="rounded bg-indigo-100 px-1 text-[10px] text-indigo-700">
                              {plan.category}
                            </span>
                          ) : null}
                          <span className="ml-auto rounded bg-white px-1 text-[10px] text-indigo-700">
                            {ended ? "未確認" : "予定"}
                          </span>
                        </div>
                        <div className="mt-0.5 truncate text-indigo-900">
                          {plan.title}
                        </div>
                        {plan.note ? (
                          <div className="mt-0.5 line-clamp-2 text-[10px] text-indigo-700">
                            {plan.note}
                          </div>
                        ) : null}
                        <div className="mt-1 flex justify-end gap-1">
                          {ended ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openPlanConfirm(plan)}
                              className="cursor-pointer rounded bg-blue-600 px-2 py-0.5 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              記録にする
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openPlanEdit(plan)}
                              className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              編集
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onSkipPlan(plan)}
                            className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            やらなかった
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onDeletePlan(plan)}
                            className="cursor-pointer rounded bg-rose-800 px-2 py-0.5 text-xs text-white hover:bg-rose-900 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            削除
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}
            {candidates.length > 0 ? (
              <div className="mb-3">
                <div className="mb-1 text-[10px] font-semibold text-slate-500">
                  活動ログ候補
                </div>
                <div className="flex flex-col gap-1">
                  {candidates.map((candidate) => {
                    const start = parseJstDateTime(candidate.start_at);
                    const end = parseJstDateTime(candidate.end_at);
                    return (
                      <div
                        key={candidate.candidate_id}
                        data-testid="planner-candidate-row"
                        className="rounded border border-dashed border-slate-400 bg-slate-50 p-2 text-xs"
                      >
                        <div className="flex items-center gap-1">
                          <span className="font-medium text-slate-700">
                            {start
                              ? `${formatMinutes(start.minutes)}–${
                                  end ? formatMinutes(end.minutes) : ""
                                }`
                              : "-"}
                          </span>
                          <span className="rounded bg-slate-200 px-1 text-[10px] text-slate-600">
                            {candidate.category}
                          </span>
                          <span className="ml-auto text-[10px] text-slate-500">
                            {formatDuration(candidate.duration_minutes)}
                          </span>
                        </div>
                        {candidate.summary ? (
                          <div className="mt-0.5 line-clamp-2 text-[10px] text-slate-500">
                            {candidate.summary}
                          </div>
                        ) : null}
                        <div className="mt-1 flex justify-end gap-1">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => openConfirm(candidate)}
                            className="cursor-pointer rounded bg-blue-600 px-2 py-0.5 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            記録する
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onDismissCandidate(candidate)}
                            className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            違う
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}
            {sortedEntries.length === 0 && candidates.length === 0 && plans.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400">
                この日の記録はありません
              </div>
            ) : (
              <div className="flex flex-col gap-1">
                {sortedEntries.map((entry) => {
                  const interval = entryInterval(entry);
                  const duration = interval
                    ? interval[1] - interval[0]
                    : null;
                  const canDelete =
                    entry.source === "manual" || entry.source === "plan";
                  const canSkip =
                    entry.source === "recurring" || entry.source === "activity";
                  return (
                    <div
                      key={entry.entry_id}
                      data-testid="planner-log-row"
                      data-selected={entry.entry_id === selectedEntryId}
                      className={`rounded border p-2 text-xs ${
                        entry.entry_id === selectedEntryId
                          ? "border border-l-4 border-slate-800 bg-slate-200"
                          : "border border-slate-200 bg-white hover:bg-slate-50"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => onSelectEntry(entry.entry_id)}
                        className="w-full cursor-pointer text-left"
                      >
                        <div className="flex items-center gap-1">
                          <span className="font-medium text-slate-800">
                            {timeRangeLabel(entry)}
                          </span>
                          <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-600">
                            {sourceLabel(entry)}
                          </span>
                          {entry.category ? (
                            <span className="rounded bg-blue-50 px-1 text-[10px] text-blue-700">
                              {entry.category}
                            </span>
                          ) : null}
                          {duration !== null ? (
                            <span className="ml-auto text-[10px] text-slate-500">
                              {formatDuration(duration)}
                            </span>
                          ) : null}
                        </div>
                        <div className="mt-0.5 truncate text-slate-700">
                          {entry.title}
                        </div>
                        {entry.note ? (
                          <div className="mt-0.5 line-clamp-2 text-[10px] text-slate-500">
                            {entry.note}
                          </div>
                        ) : null}
                      </button>
                      <div className="mt-1 flex justify-end gap-1">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => openEdit(entry)}
                          className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          編集
                        </button>
                        {canDelete ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onDelete(entry)}
                            className="cursor-pointer rounded bg-rose-800 px-2 py-0.5 text-xs text-white hover:bg-rose-900 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            削除
                          </button>
                        ) : null}
                        {canSkip ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onSkip(entry)}
                            className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            やらなかった
                          </button>
                        ) : null}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          <div className="mb-2 text-sm font-semibold text-slate-800">
            {formTitle}
          </div>
          <div className="flex flex-col gap-2">
            <label className="flex flex-col gap-0.5 text-xs text-slate-600">
              タイトル
              <input
                value={form.title}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, title: event.target.value }))
                }
                className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                placeholder="例: 開発"
                aria-label="タイトル"
              />
            </label>
            <label className="flex flex-col gap-0.5 text-xs text-slate-600">
              カテゴリ
              <select
                value={form.category}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, category: event.target.value }))
                }
                className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                aria-label="カテゴリ"
              >
                <option value="">未設定</option>
                {ACTIVITY_CATEGORIES.map((category) => (
                  <option key={category} value={category}>
                    {category}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex gap-2">
              <label className="flex flex-1 flex-col gap-0.5 text-xs text-slate-600">
                開始
                <input
                  type="time"
                  step={300}
                  value={form.startTime}
                  onChange={(event) =>
                    setForm((prev) => ({
                      ...prev,
                      startTime: event.target.value,
                    }))
                  }
                  className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                  aria-label="開始時刻"
                />
              </label>
              <label className="flex flex-1 flex-col gap-0.5 text-xs text-slate-600">
                終了
                <input
                  type="time"
                  step={300}
                  value={form.endTime}
                  onChange={(event) =>
                    setForm((prev) => ({
                      ...prev,
                      endTime: event.target.value,
                    }))
                  }
                  className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                  aria-label="終了時刻"
                />
              </label>
            </div>
            <div className="text-[10px] text-slate-400">
              終了が 00:00 の場合は、この日の終わり（翌日0時）として扱います。
            </div>
            <div className="flex flex-wrap gap-1">
              {[15, 30, 60, 90].map((minutes) => (
                <button
                  key={minutes}
                  type="button"
                  onClick={() => handleQuickDuration(minutes)}
                  className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-[10px] text-slate-600"
                >
                  {minutes}分
                </button>
              ))}
              {date === now.date && mode !== "plan" && mode !== "plan-edit" ? (
                <button
                  type="button"
                  onClick={setNowEnd}
                  className="cursor-pointer rounded border border-blue-300 px-2 py-0.5 text-[10px] text-blue-700"
                >
                  現在時刻
                </button>
              ) : null}
            </div>
            <label className="flex flex-col gap-0.5 text-xs text-slate-600">
              メモ
              <textarea
                value={form.note}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, note: event.target.value }))
                }
                rows={3}
                className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                aria-label="メモ"
              />
            </label>
            {overlap ? (
              <div
                data-testid="planner-overlap-warning"
                className="rounded border border-amber-300 bg-amber-50 px-2 py-1 text-[10px] text-amber-800"
              >
                重複: {timeRangeLabel(overlap)} {overlap.title}
              </div>
            ) : null}
            {error ? (
              <div className="rounded border border-rose-300 bg-rose-50 px-2 py-1 text-[10px] text-rose-700">
                {error}
              </div>
            ) : null}
            <div className="mt-1 flex justify-end gap-2">
              <button
                type="button"
                onClick={closeForm}
                className="cursor-pointer rounded bg-slate-900 px-3 py-1 text-xs text-white hover:bg-slate-800"
              >
                キャンセル
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleSave()}
                data-testid="planner-save-entry"
                className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                保存
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
