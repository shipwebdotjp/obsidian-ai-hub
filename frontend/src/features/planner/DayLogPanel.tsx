import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import type {
  PlannerActivityCandidate,
  PlannerProvisionalActivity,
  PlannerActivityCandidateConfirmPayload,
  PlannerAppleEvent,
  PlannerAppleEventConfirmPayload,
  PlannerCategory,
  PlannerDailyTotal,
  PlannerTimeEntry,
  PlannerTimeEntryCreatePayload,
  PlannerTimeEntryUpdatePayload,
  PlannerTimePlan,
  PlannerTimePlanConfirmPayload,
  PlannerTimePlanCreatePayload,
  PlannerTimePlanUpdatePayload,
} from "../../api/types";
import { formatYmdWithDow } from "../../utils/date";
import { getSelectableCategories } from "./categorySelection";
import {
  SNAP_MINUTES,
  addDays,
  combineDateAndTime,
  formatDuration,
  formatMinutes,
  futureToleranceMessage,
  getJstNow,
  isRecordEndTooFarInFuture,
  minutesToTimeInput,
  parseJstDateTime,
  snapMinutes,
  snapMinutesDown,
  timeInputToMinutes,
} from "./timeGrid";

type Mode =
  | "list"
  | "create"
  | "edit"
  | "confirm"
  | "apple-confirm"
  | "plan"
  | "plan-edit"
  | "plan-confirm";

interface FormState {
  title: string;
  categoryId: string;
  startTime: string;
  endTime: string;
  note: string;
  endNextDay: boolean;
}

const FORM_TITLES: Record<Mode, string> = {
  list: "記録を追加",
  create: "記録を追加",
  edit: "記録を編集",
  confirm: "活動候補を記録にする",
  "apple-confirm": "Apple予定を記録にする",
  plan: "予定を追加",
  "plan-edit": "予定を編集",
  "plan-confirm": "予定を記録にする",
};

const EMPTY_FORM: FormState = {
  title: "",
  categoryId: "",
  startTime: "09:00",
  endTime: "09:30",
  note: "",
  endNextDay: false,
};

function entryInterval(
  entry: PlannerTimeEntry,
  date: string,
): [number, number] | null {
  const start = parseJstDateTime(entry.start_at);
  const end = parseJstDateTime(entry.end_at);
  if (!start || !end) return null;
  let startMinutes: number | null = null;
  if (start.date < date) startMinutes = 0;
  else if (start.date === date) startMinutes = start.minutes;
  if (startMinutes === null) return null;
  let endMinutes: number | null = null;
  if (end.date > date) endMinutes = 24 * 60;
  else if (end.date === date) endMinutes = end.minutes;
  if (endMinutes === null) return null;
  return endMinutes > startMinutes ? [startMinutes, endMinutes] : null;
}

function timeRangeLabel(entry: PlannerTimeEntry, date: string): string {
  const interval = entryInterval(entry, date);
  if (!interval) return "-";
  return `${formatMinutes(interval[0])}–${formatMinutes(interval[1])}`;
}

function entryContinuesBefore(entry: PlannerTimeEntry, date: string): boolean {
  const start = parseJstDateTime(entry.start_at);
  return Boolean(start && start.date < date);
}

function entryContinuesAfter(entry: PlannerTimeEntry, date: string): boolean {
  const end = parseJstDateTime(entry.end_at);
  return Boolean(end && end.date > date);
}

function sourceLabel(entry: PlannerTimeEntry): string {
  if (entry.source === "recurring") return "定期";
  if (entry.source === "activity") return "活動";
  if (entry.source === "plan") return "予定";
  if (entry.source === "apple") return "Apple";
  return "手動";
}

function formForEntry(entry: PlannerTimeEntry): FormState {
  const start = parseJstDateTime(entry.start_at);
  const end = parseJstDateTime(entry.end_at);
  const startTime = start ? minutesToTimeInput(start.minutes) : "09:00";
  const endNextDay = Boolean(
    end && end.date > entry.entry_date && end.minutes > 0,
  );
  const endTime =
    end && end.date > entry.entry_date && end.minutes === 0
      ? "00:00"
      : end
        ? minutesToTimeInput(end.minutes)
        : "09:30";
  return {
    title: entry.title,
    categoryId: entry.category_id ?? "",
    startTime,
    endTime,
    note: entry.note ?? "",
    endNextDay,
  };
}

function formForCandidate(candidate: PlannerActivityCandidate): FormState {
  const start = parseJstDateTime(candidate.start_at);
  const end = parseJstDateTime(candidate.end_at);
  const needsExplicitTitle =
    candidate.status === "unknown" ||
    candidate.status === "unknown_conflict" ||
    candidate.title === "未確定";
  return {
    title: needsExplicitTitle ? "" : candidate.title,
    categoryId: candidate.category_id ?? "",
    startTime: start ? minutesToTimeInput(start.minutes) : "09:00",
    endTime: end ? minutesToTimeInput(Math.min(end.minutes, 23 * 60 + 55)) : "09:30",
    note: "",
    endNextDay: false,
  };
}

const CANDIDATE_STATUS_CLASSES: Record<string, string> = {
  known: "border-slate-400 bg-slate-50",
  unknown: "border-amber-400 bg-amber-50",
  unknown_conflict: "border-rose-400 bg-rose-50",
};

const CANDIDATE_STATUS_BADGES: Record<
  string,
  { label: string; className: string }
> = {
  unknown: { label: "未確定", className: "bg-amber-200 text-amber-900" },
  unknown_conflict: { label: "観測競合", className: "bg-rose-200 text-rose-800" },
};

const CANDIDATE_CONFIDENCE_META: Record<
  string,
  { label: string; className: string }
> = {
  high: {
    label: "確かさ 高",
    className: "bg-emerald-100 text-emerald-800",
  },
  medium: {
    label: "確かさ 中",
    className: "bg-sky-100 text-sky-800",
  },
  low: {
    label: "確かさ 低",
    className: "bg-orange-100 text-orange-800",
  },
};

const CANDIDATE_UNKNOWN_REASON_LABELS: Record<string, string> = {
  no_screen_annotation: "画面要約なし",
  camera_unused: "カメラ未使用",
  observation_conflict: "観測競合",
  camera_presence_unknown: "カメラ在席判別不能",
};

function formatSeconds(seconds: number): string {
  const rounded = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(rounded / 60);
  if (minutes > 0) return `${minutes}m`;
  return `${rounded}s`;
}

function formatScreenSource(
  appName: string | null | undefined,
  windowTitle: string | null | undefined,
): string {
  if (!appName) return "";
  return windowTitle ? `（${appName} / ${windowTitle}）` : `（${appName}）`;
}

function formForPlan(plan: PlannerTimePlan): FormState {
  const start = parseJstDateTime(plan.start_at);
  const end = parseJstDateTime(plan.end_at);
  return {
    title: plan.title,
    categoryId: plan.category_id ?? "",
    startTime: start ? minutesToTimeInput(start.minutes) : "09:00",
    endTime: end ? minutesToTimeInput(Math.min(end.minutes, 23 * 60 + 55)) : "09:30",
    note: plan.note ?? "",
    endNextDay: false,
  };
}

function formForAppleEvent(event: PlannerAppleEvent): FormState {
  const start = parseJstDateTime(event.start_time);
  const end = parseJstDateTime(event.end_time);
  return {
    title: event.title,
    categoryId: "",
    startTime: start ? minutesToTimeInput(start.minutes) : "09:00",
    endTime: end ? minutesToTimeInput(end.minutes) : "09:30",
    note: "",
    endNextDay: Boolean(
      start && end && end.date > start.date && end.minutes > 0,
    ),
  };
}

export default function DayLogPanel({
  date,
  entries,
  candidates,
  provisionalActivities = [],
  plans,
  categories,
  total,
  busy,
  initialCreateMinutes,
  initialPlanMinutes,
  createRequestKey,
  planRequestKey,
  appleEvent,
  appleRequestKey,
  selectedEntryId,
  onCreate,
  onUpdate,
  onDelete,
  onSkip,
  onConfirmCandidate,
  onDismissCandidate,
  onConfirmApple,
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
  provisionalActivities?: PlannerProvisionalActivity[];
  plans: PlannerTimePlan[];
  categories: PlannerCategory[];
  total: PlannerDailyTotal | null;
  busy: boolean;
  initialCreateMinutes: number | null;
  initialPlanMinutes: number | null;
  createRequestKey: number;
  planRequestKey: number;
  appleEvent: PlannerAppleEvent | null;
  appleRequestKey: number;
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
  onConfirmApple: (
    sourceRef: string,
    payload: PlannerAppleEventConfirmPayload,
  ) => Promise<void>;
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
  onSelectEntry: (entryId: string, date?: string) => void;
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
  const [confirmingApple, setConfirmingApple] =
    useState<PlannerAppleEvent | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [formDate, setFormDate] = useState(date);
  const [error, setError] = useState<string | null>(null);
  const previousDateRef = useRef(date);
  const lastCreateRequestKeyRef = useRef<number | null>(null);
  const lastPlanRequestKeyRef = useRef<number | null>(null);

  const now = getJstNow();
  const isFutureDate = date > now.date;
  const isPlanForm = mode === "plan" || mode === "plan-edit";
  const showNextDay =
    mode === "create" || mode === "edit" || mode === "apple-confirm";
  const canChangeDate =
    isPlanForm ||
    mode === "create" ||
    (mode === "edit" &&
      (editing?.source === "manual" || editing?.source === "apple"));

  const sortedEntries = useMemo(
    () =>
      [...entries]
        .filter((entry) => entryInterval(entry, date) !== null)
        .sort((a, b) => {
          const aInterval = entryInterval(a, date);
          const bInterval = entryInterval(b, date);
          if (!aInterval || !bInterval) return 0;
          return aInterval[0] - bInterval[0];
        }),
    [entries, date],
  );

  const selectableCategories = useMemo(
    () => getSelectableCategories(categories, form.categoryId),
    [categories, form.categoryId],
  );

  const openCreate = (minutes?: number | null) => {
    const current = getJstNow();
    if (date > current.date) {
      setError("未来の日付には記録を作成できません");
      return;
    }
    const clickedStart =
      minutes === null || minutes === undefined ? null : snapMinutes(minutes);
    let startMinutes: number;
    let endMinutes: number;
    if (date === current.date) {
      // Round down so the default end never overshoots the allowed grace, and
      // keep at least one 5-minute bucket when the current bucket was clicked.
      // The upper bound also keeps an unexpected future click inside the grace.
      const nowEnd = Math.max(SNAP_MINUTES, snapMinutesDown(current.minutes));
      endMinutes =
        clickedStart === null
          ? nowEnd
          : Math.min(
              nowEnd + SNAP_MINUTES,
              Math.max(nowEnd, clickedStart + SNAP_MINUTES),
            );
      startMinutes = clickedStart ?? Math.max(0, endMinutes - 30);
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
    setFormDate(date);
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
    setFormDate(date);
    setForm({
      ...EMPTY_FORM,
      startTime: minutesToTimeInput(startMinutes),
      endTime: endMinutes >= 24 * 60 ? "00:00" : minutesToTimeInput(endMinutes),
    });
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setConfirmingApple(null);
    setError(null);
    setMode("plan");
  };

  const openPlanEdit = (plan: PlannerTimePlan) => {
    setEditing(null);
    setConfirming(null);
    setEditingPlan(plan);
    setConfirmingPlan(null);
    setConfirmingApple(null);
    setFormDate(plan.plan_date);
    setForm(formForPlan(plan));
    setError(null);
    setMode("plan-edit");
  };

  const openPlanConfirm = (plan: PlannerTimePlan) => {
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(plan);
    setConfirmingApple(null);
    setFormDate(plan.plan_date);
    setForm(formForPlan(plan));
    setError(null);
    setMode("plan-confirm");
  };

  useEffect(() => {
    if (previousDateRef.current === date) return;
    previousDateRef.current = date;
    if (mode === "edit" && editing && editing.entry_date === date) {
      return;
    }
    setMode("list");
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setConfirmingApple(null);
    setError(null);
    setForm(EMPTY_FORM);
    setFormDate(date);
  }, [date, mode, editing]);

  useEffect(() => {
    if (initialCreateMinutes === null) return;
    if (lastCreateRequestKeyRef.current === createRequestKey) return;
    lastCreateRequestKeyRef.current = createRequestKey;
    openCreate(initialCreateMinutes);
    // The parent increments createRequestKey for every click so the same
    // minute can reopen the form. A date change alone must not reopen it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, initialCreateMinutes, createRequestKey]);

  useEffect(() => {
    if (initialPlanMinutes === null) return;
    if (lastPlanRequestKeyRef.current === planRequestKey) return;
    lastPlanRequestKeyRef.current = planRequestKey;
    openPlanCreate(initialPlanMinutes);
    // A date change alone must not reopen a previously consumed request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, initialPlanMinutes, planRequestKey]);

  const openAppleConfirm = (event: PlannerAppleEvent) => {
    setEditing(null);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setConfirmingApple(event);
    const eventStart = parseJstDateTime(event.start_time);
    setFormDate(eventStart?.date ?? date);
    setForm(formForAppleEvent(event));
    setError(null);
    setMode("apple-confirm");
  };

  useEffect(() => {
    if (!appleEvent || appleEvent.status === "recorded") return;
    openAppleConfirm(appleEvent);
    // The parent increments appleRequestKey for every click so the same event
    // can reopen the form after an error or cancellation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appleRequestKey]);

  useEffect(() => {
    if (mode !== "apple-confirm") return;
    if (!appleEvent || appleEvent.status === "recorded") {
      setMode("list");
      setConfirmingApple(null);
      setError(null);
    }
  }, [appleEvent, mode]);

  const openEdit = (entry: PlannerTimeEntry) => {
    onSelectEntry(entry.entry_id);
    setEditing(entry);
    setConfirming(null);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setConfirmingApple(null);
    setFormDate(entry.entry_date);
    setForm(formForEntry(entry));
    setError(null);
    setMode("edit");
  };

  const openConfirm = (candidate: PlannerActivityCandidate) => {
    setEditing(null);
    setConfirming(candidate);
    setEditingPlan(null);
    setConfirmingPlan(null);
    setConfirmingApple(null);
    setFormDate(candidate.date);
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
    setConfirmingApple(null);
    setError(null);
  };

  const startIso = combineDateAndTime(formDate, form.startTime);
  const endDate = form.endNextDay ? addDays(formDate, 1) : formDate;
  const endIso = combineDateAndTime(endDate, form.endTime, {
    endOfDayIfMidnight: !form.endNextDay,
  });

  const overlap = useMemo(() => {
    if (!startIso || !endIso) return null;
    const startMs = Date.parse(startIso);
    const endMs = Date.parse(endIso);
    if (Number.isNaN(startMs) || Number.isNaN(endMs)) return null;
    for (const entry of entries) {
      if (editing && entry.entry_id === editing.entry_id) continue;
      const candidateStart = Date.parse(entry.start_at);
      const candidateEnd = Date.parse(entry.end_at);
      if (Number.isNaN(candidateStart) || Number.isNaN(candidateEnd)) continue;
      if (candidateStart < endMs && candidateEnd > startMs) {
        return entry;
      }
    }
    return null;
  }, [startIso, endIso, entries, editing]);

  const validateAndBuild = (): PlannerTimeEntryCreatePayload | null => {
    if (!form.title.trim()) {
      setError("タイトルを入力してください");
      return null;
    }
    if (
      mode === "confirm" &&
      confirming &&
      confirming.category_id === null &&
      !form.categoryId
    ) {
      setError("カテゴリを選択してください");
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
    const startMs = Date.parse(startIso);
    const endMs = Date.parse(endIso);
    if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
      setError("終了は開始より後にしてください");
      return null;
    }
    if (startMoment.date !== formDate) {
      setError("開始日が正しくありません");
      return null;
    }
    const nextDay = addDays(formDate, 1);
    const endDateOk = form.endNextDay
      ? endMoment.date === nextDay
      : endMoment.date === formDate ||
        (endMoment.date === nextDay && endMoment.minutes === 0);
    if (!endDateOk) {
      setError("終了日が正しくありません");
      return null;
    }
    if (endMs - startMs < 5 * 60 * 1000) {
      setError("5分以上の記録にしてください");
      return null;
    }
    if (endMs - startMs > 24 * 60 * 60 * 1000) {
      setError("記録は24時間以内にしてください");
      return null;
    }
    if (isRecordEndTooFarInFuture(endIso)) {
      setError(futureToleranceMessage());
      return null;
    }
    return {
      title: form.title.trim(),
      category_id: form.categoryId || null,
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
    const startMinutes = startMoment.date === formDate ? startMoment.minutes : -1;
    const endMinutes =
      endMoment.date === formDate
        ? endMoment.minutes
        : endMoment.date > formDate
          ? 24 * 60
          : -1;
    if (
      endMoment.date !== formDate &&
      !(endMoment.date === addDays(formDate, 1) && endMoment.minutes === 0)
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
      category_id: form.categoryId || null,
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
          category_id: payload.category_id,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        });
      } else if (mode === "confirm" && confirming) {
        await onConfirmCandidate(confirming.candidate_id, {
          title: payload.title,
          category_id: payload.category_id,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        });
      } else if (mode === "apple-confirm" && confirmingApple) {
        await onConfirmApple(confirmingApple.source_ref, {
          source_ref: confirmingApple.source_ref,
          title: payload.title,
          category_id: payload.category_id,
          start_at: payload.start_at,
          end_at: payload.end_at,
          note: payload.note,
        });
      } else if (mode === "edit" && editing) {
        const update: PlannerTimeEntryUpdatePayload = {
          title: payload.title,
          category_id: payload.category_id,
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

  const handleFormKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Enter") return;
    if (!(event.metaKey || event.ctrlKey)) return;
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) {
      return;
    }
    event.preventDefault();
    if (busy) return;
    void handleSave();
  };

  const handleQuickDuration = (minutes: number) => {
    const start = timeInputToMinutes(form.startTime);
    if (start === null) return;
    const current = getJstNow();
    let rawEnd = start + minutes;
    const isPlan = mode === "plan" || mode === "plan-edit";
    if (formDate === current.date && !isPlan) {
      rawEnd = Math.min(rawEnd, current.minutes);
    }
    if (isPlan) {
      const capped = Math.min(rawEnd, 24 * 60);
      setForm((prev) => ({
        ...prev,
        endNextDay: false,
        endTime:
          capped >= 24 * 60 ? "00:00" : minutesToTimeInput(capped),
      }));
      return;
    }
    if (rawEnd === 24 * 60) {
      setForm((prev) => ({
        ...prev,
        endNextDay: false,
        endTime: "00:00",
      }));
      return;
    }
    const crosses = rawEnd > 24 * 60;
    const end = crosses ? rawEnd - 24 * 60 : rawEnd;
    setForm((prev) => ({
      ...prev,
      endNextDay: crosses,
      endTime: minutesToTimeInput(end),
    }));
  };

  const setNowEnd = () => {
    const current = getJstNow();
    if (formDate !== current.date || form.endNextDay) return;
    const end = Math.min(
      24 * 60,
      Math.max(SNAP_MINUTES, snapMinutesDown(current.minutes)),
    );
    const start = Math.max(0, end - 30);
    setForm((prev) => ({
      ...prev,
      endNextDay: false,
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
                        <div className="mt-1 flex flex-wrap justify-end gap-1">
                          {ended ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openPlanConfirm(plan)}
                              className="cursor-pointer rounded bg-blue-600 px-2 py-0.5 text-xs text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              記録にする
                            </button>
                          ) : null}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => openPlanEdit(plan)}
                            className="cursor-pointer rounded bg-slate-900 px-2 py-0.5 text-xs text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            編集
                          </button>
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
            {provisionalActivities.length > 0 ? (
              <div className="mb-3">
                <div className="mb-1 text-[10px] font-semibold text-slate-500">
                  進行中（未確定）
                </div>
                <div className="flex flex-col gap-1">
                  {provisionalActivities.map((item) => {
                    const start = parseJstDateTime(item.start_at);
                    const end = parseJstDateTime(item.end_at);
                    return (
                      <div
                        key={item.segment_id}
                        data-testid="planner-provisional-row"
                        className="rounded border border-dotted border-slate-300 bg-slate-50/70 p-2 text-xs text-slate-500"
                      >
                        <div className="flex flex-wrap items-center gap-1">
                          <span className="font-medium">
                            {start ? formatMinutes(start.minutes) : "-"}–
                            {end ? formatMinutes(end.minutes) : ""}
                          </span>
                          <span className="rounded bg-slate-200 px-1 text-[10px] text-slate-600">
                            {item.label}
                          </span>
                          <span className="ml-auto text-[10px]">
                            {formatDuration(item.duration_minutes)}
                          </span>
                        </div>
                        {item.app_name ? (
                          <div className="mt-0.5 truncate text-[10px] text-slate-500">
                            {item.app_name}
                          </div>
                        ) : null}
                        <div className="mt-0.5 text-[10px] text-slate-400">
                          進行中・LLM解釈待ち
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
                    const status = candidate.status ?? "known";
                    const confidence = candidate.confidence;
                    const evidence = candidate.evidence;
                    const concurrent = candidate.concurrent_activities ?? [];
                    const background = candidate.background_info ?? [];
                    const screenEvidence = evidence?.screen ?? [];
                    const cameraEvidence = evidence?.camera ?? [];
                    const unknownReasons = evidence?.unknown_reasons ?? [];
                    const statusBadge = CANDIDATE_STATUS_BADGES[status];
                    const confidenceMeta = confidence
                      ? CANDIDATE_CONFIDENCE_META[confidence]
                      : null;
                    const pcParts: string[] = [];
                    const stateParts = Object.entries(
                      evidence?.pc?.state_seconds ?? {},
                    )
                      .filter(([, seconds]) => seconds > 0)
                      .map(([state, seconds]) => `${state}=${formatSeconds(seconds)}`);
                    if (stateParts.length > 0) pcParts.push(stateParts.join(", "));
                    const topParts = (evidence?.pc?.top_foreground ?? [])
                      .filter((item) => item.seconds > 0)
                      .map(
                        (item) => `${item.label}=${formatSeconds(item.seconds)}`,
                      );
                    if (topParts.length > 0) pcParts.push(`上位 ${topParts.join(", ")}`);
                    if (
                      typeof evidence?.pc?.short_switch_count === "number"
                    ) {
                      pcParts.push(
                        `短い切替 ${evidence.pc.short_switch_count}件`,
                      );
                    }
                    return (
                      <div
                        key={candidate.candidate_id}
                        data-testid="planner-candidate-row"
                        data-candidate-status={status}
                        className={`rounded border border-dashed p-2 text-xs ${
                          CANDIDATE_STATUS_CLASSES[status] ??
                          "border-slate-400 bg-slate-50"
                        }`}
                      >
                        <div className="flex flex-wrap items-center gap-1">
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
                          {statusBadge ? (
                            <span
                              data-testid="planner-candidate-status"
                              className={`rounded px-1 text-[10px] ${statusBadge.className}`}
                            >
                              {statusBadge.label}
                            </span>
                          ) : null}
                          {confidenceMeta ? (
                            <span
                              className={`rounded px-1 text-[10px] ${confidenceMeta.className}`}
                            >
                              {confidenceMeta.label}
                            </span>
                          ) : null}
                          <span className="ml-auto text-[10px] text-slate-500">
                            {formatDuration(candidate.duration_minutes)}
                          </span>
                        </div>
                        {candidate.summary ? (
                          <div className="mt-0.5 line-clamp-2 text-[10px] text-slate-500">
                            {candidate.summary}
                          </div>
                        ) : null}
                        {concurrent.length > 0 ? (
                          <div className="mt-1 flex flex-wrap items-center gap-1">
                            <span className="text-[10px] text-slate-500">並行:</span>
                            {concurrent.map((item, index) => (
                              <span
                                key={`${item.object ?? item.label}-${index}`}
                                data-testid="planner-candidate-concurrent"
                                className="rounded bg-indigo-100 px-1 text-[10px] text-indigo-800"
                              >
                                {item.label}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {background.length > 0 ? (
                          <div className="mt-1 flex flex-wrap items-center gap-1">
                            <span className="text-[10px] text-slate-500">背景:</span>
                            {background.map((item, index) => (
                              <span
                                key={`${item.label}-${index}`}
                                className="rounded bg-slate-200 px-1 text-[10px] text-slate-700"
                              >
                                {item.label}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {unknownReasons.length > 0 ? (
                          <div className="mt-1 text-[10px] text-slate-600">
                            不明・注意:{" "}
                            {unknownReasons
                              .map(
                                (reason) =>
                                  CANDIDATE_UNKNOWN_REASON_LABELS[reason] ?? reason,
                              )
                              .join(" / ")}
                          </div>
                        ) : null}
                        {(screenEvidence.length > 0 ||
                          cameraEvidence.length > 0 ||
                          pcParts.length > 0) && (
                          <details
                            className="mt-1 text-[10px] text-slate-600"
                            data-testid="planner-candidate-evidence"
                          >
                            <summary className="cursor-pointer text-slate-500">
                              根拠を表示
                            </summary>
                            <div className="mt-1 flex flex-col gap-0.5">
                              {screenEvidence.map((item, index) => (
                                <div key={`screen-${index}`}>
                                  画面 {item.observed_at?.slice(11, 16) ?? ""}:{" "}
                                  {item.category ?? "不明"}
                                  {formatScreenSource(
                                    item.app_name,
                                    item.window_title,
                                  )}
                                  {item.summary ? ` / ${item.summary}` : ""}
                                </div>
                              ))}
                              {pcParts.length > 0 ? (
                                <div>PC: {pcParts.join(" / ")}</div>
                              ) : null}
                              {cameraEvidence.map((item, index) => (
                                <div key={`camera-${index}`}>
                                  カメラ {item.observed_at?.slice(11, 16) ?? ""}:
                                  在席={item.person_present ?? "不明"}
                                  {item.in_use_objects &&
                                  item.in_use_objects.length > 0
                                    ? ` / 使用中=${item.in_use_objects.join("、")}`
                                    : ""}
                                </div>
                              ))}
                            </div>
                          </details>
                        )}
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
                  const interval = entryInterval(entry, date);
                  const duration = interval
                    ? interval[1] - interval[0]
                    : null;
                  const canDelete =
                    entry.source === "manual" ||
                    entry.source === "plan" ||
                    entry.source === "apple";
                  const canSkip =
                    entry.source === "recurring" || entry.source === "activity";
                  const continuesBefore = entryContinuesBefore(entry, date);
                  const continuesAfter = entryContinuesAfter(entry, date);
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
                            {timeRangeLabel(entry, date)}
                          </span>
                          {continuesBefore ? (
                            <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-500">
                              前日から
                            </span>
                          ) : null}
                          {continuesAfter ? (
                            <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-500">
                              翌日へ
                            </span>
                          ) : null}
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
        <div
          className="min-h-0 flex-1 overflow-y-auto p-3"
          onKeyDown={handleFormKeyDown}
        >
          <div className="mb-2 text-sm font-semibold text-slate-800">
            {formTitle}
          </div>
          {formDate !== date && !canChangeDate ? (
            <div className="mb-2 text-[10px] text-slate-500">
              開始日: {formatYmdWithDow(formDate)}
            </div>
          ) : null}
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
            {canChangeDate ? (
              <label className="flex flex-col gap-0.5 text-xs text-slate-600">
                日付
                <input
                  type="date"
                  value={formDate}
                  max={isPlanForm ? undefined : now.date}
                  onChange={(event) => {
                    const next = event.target.value;
                    if (!next) return;
                    setFormDate(next);
                    setError(null);
                  }}
                  className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                  aria-label="日付"
                />
              </label>
            ) : null}
            <label className="flex flex-col gap-0.5 text-xs text-slate-600">
              カテゴリ
              <select
                value={form.categoryId}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    categoryId: event.target.value,
                  }))
                }
                className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-900"
                aria-label="カテゴリ"
              >
                <option value="">未設定</option>
                {selectableCategories.map((category) => (
                  <option
                    key={category.category_id}
                    value={category.category_id}
                  >
                    {category.name}
                    {category.archived ? "（非表示）" : ""}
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
            {showNextDay ? (
              <label className="flex items-center gap-1 text-xs text-slate-600">
                <input
                  type="checkbox"
                  checked={form.endNextDay}
                  onChange={(event) =>
                    setForm((prev) => ({
                      ...prev,
                      endNextDay: event.target.checked,
                    }))
                  }
                  aria-label="終了は翌日"
                  className="cursor-pointer"
                />
                終了は翌日
              </label>
            ) : null}
            <div className="text-[10px] text-slate-400">
              {showNextDay
                ? "終了が 00:00 の場合は、この日の終わりとして扱います。翌日まで続く記録は「終了は翌日」をチェックしてください。"
                : "終了が 00:00 の場合は、この日の終わり（翌日0時）として扱います。"}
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
              {formDate === now.date &&
              !form.endNextDay &&
              mode !== "plan" &&
              mode !== "plan-edit" ? (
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
                重複:{" "}
                {timeRangeLabel(overlap, date) !== "-"
                  ? timeRangeLabel(overlap, date)
                  : `${formatYmdWithDow(overlap.entry_date)} ${timeRangeLabel(
                      overlap,
                      overlap.entry_date,
                    )}`}{" "}
                {overlap.title}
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
