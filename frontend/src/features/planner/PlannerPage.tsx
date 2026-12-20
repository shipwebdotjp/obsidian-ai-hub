import { useEffect, useMemo, useState } from "react";
import {
  confirmPlannerActivityCandidate,
  confirmPlannerAppleEvent,
  confirmPlannerTimePlan,
  createPlannerTimeEntry,
  createPlannerTimePlan,
  createPlannerTimeTemplate,
  deletePlannerProposal,
  deletePlannerTimeEntry,
  deletePlannerTimePlan,
  deletePlannerTimeTemplate,
  dismissPlannerActivityCandidate,
  generatePlannerProposals,
  getPlannerTimeline,
  promotePlannerProposal,
  rejectPlannerProposal,
  restorePlannerTimeEntry,
  skipPlannerTimeEntry,
  skipPlannerTimePlan,
  updatePlannerProposal,
  updatePlannerTimeEntry,
  updatePlannerTimePlan,
  updatePlannerTimeTemplate,
} from "../../api/client";
import type {
  PlannerActivityCandidate,
  PlannerActivityCandidateConfirmPayload,
  PlannerAppleEventConfirmPayload,
  PlannerInboxPending,
  PlannerProposal,
  PlannerProposalUpdatePayload,
  PlannerTimeEntry,
  PlannerTimeEntryCreatePayload,
  PlannerTimeEntryUpdatePayload,
  PlannerTimelineResponse,
  PlannerTimePlan,
  PlannerTimePlanConfirmPayload,
  PlannerTimePlanCreatePayload,
  PlannerTimePlanUpdatePayload,
  PlannerTimeTemplate,
  PlannerTimeTemplateCreatePayload,
  PlannerTimeTemplateUpdatePayload,
} from "../../api/types";
import ProposalDetailPanel from "./ProposalDetailPanel";
import DayLogPanel from "./DayLogPanel";
import TemplatePalette from "./TemplatePalette";
import WeekTimeGrid from "./WeekTimeGrid";
import SplitHandle from "../../components/SplitHandle";
import { ToastStack, useToasts } from "../../components/Toast";
import { usePaneResize } from "../../hooks/usePaneResize";
import {
  addDays as addIsoDays,
  combineDateAndTime,
  futureToleranceMessage,
  getJstNow,
  isRecordEndTooFarInFuture,
  minutesToTimeInput,
  parseJstDateTime,
} from "./timeGrid";
import {
  getPlannerViewMode,
  setPlannerViewMode,
  type PlannerViewMode,
} from "./viewMode";

type ViewMode = PlannerViewMode;

const WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"];

function toISODate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function fromISODate(value: string): Date {
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function startOfWeek(d: Date): Date {
  const date = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const day = date.getDay();
  date.setDate(date.getDate() + (day === 0 ? -6 : 1 - day));
  return date;
}

function startOfMonth(d: Date): Date {
  return new Date(d.getFullYear(), d.getMonth(), 1);
}

function addMonths(d: Date, n: number): Date {
  return new Date(d.getFullYear(), d.getMonth() + n, 1);
}

function addDays(d: Date, n: number): Date {
  const date = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  date.setDate(date.getDate() + n);
  return date;
}

function monthGridDays(anchor: Date): Date[] {
  const first = startOfMonth(anchor);
  const last = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0);
  const gridStart = startOfWeek(first);
  const gridEnd = addDays(startOfWeek(last), 6);
  const days: Date[] = [];
  for (let d = new Date(gridStart); d <= gridEnd; d = addDays(d, 1)) {
    days.push(d);
  }
  return days;
}

function datePartOf(iso: string | null): string | null {
  if (!iso) return null;
  const match = iso.match(/^\d{4}-\d{2}-\d{2}/);
  return match ? match[0] : null;
}

function timePartOf(iso: string | null): string {
  if (!iso) return "";
  const match = iso.match(/T(\d{2}):(\d{2})/);
  return match ? `${match[1]}:${match[2]}` : "";
}

interface DayGroup {
  appleEvents: PlannerTimelineResponse["apple_events"];
  appleReminders: PlannerTimelineResponse["apple_reminders"];
  recurring: PlannerTimelineResponse["recurring_events"];
  inbox: PlannerInboxPending[];
  proposals: PlannerProposal[];
}

function groupByDay(timeline: PlannerTimelineResponse, dayKey: string): DayGroup {
  const appleEvents = timeline.apple_events.filter((e) => {
    if (e.all_day) {
      const s = datePartOf(e.start_time);
      const en = datePartOf(e.end_time);
      if (!s) return false;
      if (en) return dayKey >= s && dayKey <= en;
      return dayKey === s;
    }
    return datePartOf(e.start_time) === dayKey;
  });
  const appleReminders = timeline.apple_reminders.filter(
    (r) => datePartOf(r.due_date) === dayKey,
  );
  const recurring = timeline.recurring_events.filter((r) => r.date === dayKey);
  const inbox = timeline.inbox_pending.filter(
    (i) =>
      datePartOf(i.kind === "calendar" ? i.start_time : i.due_date) === dayKey,
  );
  const proposals = timeline.ai_proposals.filter(
    (p) =>
      datePartOf(p.kind === "calendar" ? p.start_time : p.due_date) === dayKey,
  );
  return { appleEvents, appleReminders, recurring, inbox, proposals };
}

function errorMessage(e: unknown): string {
  if (e instanceof Error && e.message) return e.message;
  return "エラーが発生しました";
}

function DayItems({
  group,
  date,
  selectedId,
  onSelect,
  onSelectAppleEvent,
}: {
  group: DayGroup;
  date: string;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onSelectAppleEvent: (sourceRef: string, date: string) => void;
}) {
  return (
    <>
      {group.appleEvents
        .filter((e) => e.all_day)
        .map((e, i) => (
          <div
            key={`ae-all-${i}`}
            className="rounded bg-blue-200 px-2 py-1 text-xs font-medium text-blue-900"
          >
            ◐ {e.title}
            {e.status === "recorded" ? " ✓" : ""}
          </div>
        ))}
      {group.appleEvents
        .filter((e) => !e.all_day)
        .map((e, i) => {
          const recorded = e.status === "recorded";
          const content = (
            <>
              <span className="font-medium">{timePartOf(e.start_time)}</span>{" "}
              {e.title}
              {recorded ? " ✓" : ""}
            </>
          );
          if (recorded || !e.source_ref) {
            return (
              <div
                key={`ae-${e.source_ref || i}`}
                className={`rounded px-2 py-1 text-xs ${
                  recorded
                    ? "bg-slate-100 text-slate-400"
                    : "bg-blue-100 text-blue-900"
                }`}
              >
                {content}
              </div>
            );
          }
          return (
            <button
              type="button"
              key={`ae-${e.source_ref}`}
              onClick={(event) => {
                event.stopPropagation();
                onSelectAppleEvent(e.source_ref, date);
              }}
              className="cursor-pointer rounded bg-blue-100 px-2 py-1 text-left text-xs text-blue-900 hover:bg-blue-200"
            >
              {content}
            </button>
          );
        })}
      {group.appleReminders.map((r, i) => (
        <div
          key={`ar-${i}`}
          className="rounded bg-blue-50 px-2 py-1 text-xs text-blue-800"
        >
          ⏰ {r.title}
        </div>
      ))}
      {group.recurring
        .filter((r) => r.status !== "skipped")
        .map((r, i) => {
          const timeLabel =
            !r.all_day && r.start_time
              ? `${timePartOf(r.start_time)}${r.end_time ? `~${timePartOf(r.end_time)}` : ""} `
              : "";
          return (
            <div
              key={`rc-${i}`}
              className="rounded bg-slate-100 px-2 py-1 text-xs text-slate-700"
            >
              🔁 {timeLabel}
              {r.title}
            </div>
          );
        })}
      {group.inbox.map((i) => (
        <div
          key={`in-${i.run_id}`}
          className="rounded bg-amber-100 px-2 py-1 text-xs text-amber-900"
        >
          ⏳ {i.title}
        </div>
      ))}
      {group.proposals.map((p) => (
        <button
          type="button"
          key={p.proposal_id}
          onClick={() => onSelect(p.proposal_id)}
          data-testid="planner-proposal-chip"
          className={`cursor-pointer rounded px-2 py-1 text-left text-xs text-purple-900 ${
            selectedId === p.proposal_id
              ? "bg-purple-700 text-white"
              : "bg-purple-100 hover:bg-purple-200"
          }`}
        >
          ✨ {p.title}
        </button>
      ))}
    </>
  );
}

function UnscheduledProposals({
  proposals,
  selectedId,
  onSelect,
}: {
  proposals: PlannerProposal[];
  selectedId: string | null;
  onSelect: (proposalId: string) => void;
}) {
  if (proposals.length === 0) return null;
  return (
    <div className="shrink-0 rounded border border-slate-200 bg-white p-2">
      <div className="mb-1 text-xs font-semibold text-slate-500">
        日付未定のAI提案
      </div>
      <div className="flex max-h-24 flex-wrap gap-1 overflow-y-auto">
        {proposals.map((proposal) => (
          <button
            type="button"
            key={proposal.proposal_id}
            onClick={() => onSelect(proposal.proposal_id)}
            className={`cursor-pointer rounded px-2 py-0.5 text-xs ${
              selectedId === proposal.proposal_id
                ? "bg-purple-700 text-white"
                : "bg-purple-100 text-purple-900 hover:bg-purple-200"
            }`}
          >
            ✨ {proposal.title}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function PlannerPage() {
  const [view, setView] = useState<ViewMode>(getPlannerViewMode);
  const [anchor, setAnchor] = useState(() =>
    view === "month" ? startOfMonth(new Date()) : startOfWeek(new Date()),
  );
  const [timeline, setTimeline] = useState<PlannerTimelineResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedDay, setSelectedDay] = useState<string | null>(null);
  const [selectedEntryId, setSelectedEntryId] = useState<string | null>(null);
  const [createRequest, setCreateRequest] = useState<{
    date: string;
    minutes: number;
    key: number;
  } | null>(null);
  const [createPlanRequest, setCreatePlanRequest] = useState<{
    date: string;
    minutes: number;
    key: number;
  } | null>(null);
  const [appleConfirmRequest, setAppleConfirmRequest] = useState<{
    sourceRef: string;
    date: string;
    key: number;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const { toasts, notify, dismiss } = useToasts();

  const isMonthView = view === "month";

  const gridDays = useMemo(
    () =>
      isMonthView
        ? monthGridDays(anchor)
        : Array.from({ length: 7 }, (_, i) => addDays(anchor, i)),
    [isMonthView, anchor],
  );
  const rangeStart = gridDays[0];
  const rangeEnd = gridDays[gridDays.length - 1];

  // Select a day and, when it falls outside the current grid, move the anchor
  // so an edited plan stays visible after its date changes.
  const focusDate = (ymd: string) => {
    setSelectedDay(ymd);
    if (ymd < toISODate(rangeStart) || ymd > toISODate(rangeEnd)) {
      const target = fromISODate(ymd);
      setAnchor(isMonthView ? startOfMonth(target) : startOfWeek(target));
    }
  };

  const monthRows = useMemo(() => {
    const rows: Date[][] = [];
    for (let i = 0; i < gridDays.length; i += 7) {
      rows.push(gridDays.slice(i, i + 7));
    }
    return rows;
  }, [gridDays]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getPlannerTimeline(toISODate(rangeStart), toISODate(rangeEnd))
      .then((data) => {
        if (!cancelled) setTimeline(data);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [rangeStart, rangeEnd, refreshKey]);

  const closePanels = () => {
    setSelectedId(null);
    setSelectedDay(null);
    setSelectedEntryId(null);
    setCreateRequest(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest(null);
  };

  const handleViewChange = (next: ViewMode) => {
    if (next === view) return;
    closePanels();
    setView(next);
    setPlannerViewMode(next);
    setAnchor(
      next === "month" ? startOfMonth(new Date()) : startOfWeek(new Date()),
    );
  };

  const handlePrev = () => {
    closePanels();
    setAnchor(isMonthView ? addMonths(anchor, -1) : addDays(anchor, -7));
  };
  const handleNext = () => {
    closePanels();
    setAnchor(isMonthView ? addMonths(anchor, 1) : addDays(anchor, 7));
  };
  const handleToday = () => {
    closePanels();
    setAnchor(isMonthView ? startOfMonth(new Date()) : startOfWeek(new Date()));
  };

  const selectedProposal = useMemo(
    () => timeline?.ai_proposals.find((p) => p.proposal_id === selectedId) ?? null,
    [timeline, selectedId],
  );

  const unscheduledProposals =
    timeline?.ai_proposals.filter(
      (p) => !datePartOf(p.kind === "calendar" ? p.start_time : p.due_date),
    ) ?? [];

  const selectedDayTotal = useMemo(() => {
    if (!timeline || !selectedDay) return null;
    return (
      (timeline.daily_totals ?? []).find((total) => total.date === selectedDay) ?? null
    );
  }, [timeline, selectedDay]);

  const selectedDayCandidates = useMemo(() => {
    if (!timeline || !selectedDay) return [];
    return (timeline.activity_candidates ?? []).filter(
      (candidate) => candidate.date === selectedDay,
    );
  }, [timeline, selectedDay]);

  const selectedDayProvisional = useMemo(() => {
    if (!timeline || !selectedDay) return [];
    return (timeline.provisional_activities ?? []).filter(
      (item) => item.date === selectedDay,
    );
  }, [timeline, selectedDay]);

  const selectedDayPlans = useMemo(() => {
    if (!timeline || !selectedDay) return [];
    return (timeline.time_plans ?? []).filter(
      (plan) => plan.plan_date === selectedDay && plan.status === "planned",
    );
  }, [timeline, selectedDay]);

  const selectedAppleEvent = useMemo(() => {
    if (!timeline || !appleConfirmRequest) return null;
    return (
      timeline.apple_events.find(
        (event) =>
          event.source_ref === appleConfirmRequest.sourceRef &&
          (parseJstDateTime(event.start_time)?.date ??
            appleConfirmRequest.date) === appleConfirmRequest.date,
      ) ?? null
    );
  }, [timeline, appleConfirmRequest]);

  const handleSelectProposal = (proposalId: string) => {
    setSelectedId(proposalId);
    setSelectedDay(null);
    setSelectedEntryId(null);
    setCreateRequest(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest(null);
  };

  const handleSelectDay = (date: string) => {
    setSelectedId(null);
    setSelectedDay(date);
    setSelectedEntryId(null);
    setCreateRequest(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest(null);
  };

  const handleSelectEntry = (entryId: string, date?: string) => {
    const entry = timeline?.time_entries?.find(
      (candidate) => candidate.entry_id === entryId,
    );
    setSelectedId(null);
    setSelectedDay(
      date ?? selectedDay ?? entry?.entry_date ?? null,
    );
    setSelectedEntryId(entryId);
    setCreateRequest(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest(null);
  };

  const handleSelectAppleEvent = (sourceRef: string, date: string) => {
    const event = timeline?.apple_events.find(
      (candidate) => candidate.source_ref === sourceRef,
    );
    if (!event) return;
    const start = parseJstDateTime(event.start_time);
    const end = parseJstDateTime(event.end_time);
    const now = getJstNow();
    const ended = Boolean(
      end &&
        (end.date < now.date ||
          (end.date === now.date && end.minutes <= now.minutes)),
    );
    const eventDate = start?.date ?? date;
    if (event.status === "recorded") {
      handleSelectDay(date);
      return;
    }
    if (event.all_day || !ended) {
      notify("終了した時刻付きのApple予定のみ記録できます", "info");
      handleSelectDay(date);
      return;
    }
    setSelectedId(null);
    setSelectedDay(date);
    setSelectedEntryId(null);
    setCreateRequest(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest((previous) => ({
      sourceRef,
      date: eventDate,
      key: (previous?.key ?? 0) + 1,
    }));
  };

  const handleCreateAt = (date: string, minutes: number) => {
    setSelectedId(null);
    setSelectedDay(date);
    setSelectedEntryId(null);
    setCreatePlanRequest(null);
    setAppleConfirmRequest(null);
    setCreateRequest((previous) => ({
      date,
      minutes,
      key: (previous?.key ?? 0) + 1,
    }));
  };

  const handleCreatePlanAt = (date: string, minutes: number) => {
    setSelectedId(null);
    setSelectedDay(date);
    setSelectedEntryId(null);
    setCreateRequest(null);
    setAppleConfirmRequest(null);
    setCreatePlanRequest((previous) => ({
      date,
      minutes,
      key: (previous?.key ?? 0) + 1,
    }));
  };

  const handleSave = async (payload: PlannerProposalUpdatePayload) => {
    if (!selectedProposal) return;
    setBusy(true);
    try {
      await updatePlannerProposal(selectedProposal.proposal_id, payload);
      notify("保存しました");
      setRefreshKey((v) => v + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handlePromote = async () => {
    if (!selectedProposal) return;
    setBusy(true);
    try {
      await promotePlannerProposal(selectedProposal.proposal_id);
      notify("Appleに登録しました");
      setSelectedId(null);
      setRefreshKey((v) => v + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async (reason: string | null, comment: string | null) => {
    if (!selectedProposal) return;
    setBusy(true);
    try {
      await rejectPlannerProposal(selectedProposal.proposal_id, { reason, comment });
      notify("却下しました");
      setSelectedId(null);
      setRefreshKey((v) => v + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteProposal = async () => {
    if (!selectedProposal) return;
    setBusy(true);
    try {
      await deletePlannerProposal(selectedProposal.proposal_id);
      notify("完全に削除しました");
      setSelectedId(null);
      setRefreshKey((v) => v + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateEntry = async (payload: PlannerTimeEntryCreatePayload) => {
    setBusy(true);
    try {
      const response = await createPlannerTimeEntry(payload);
      if (response.overlaps.length > 0) {
        notify(
          `重複する記録があります: ${response.overlaps
            .map((overlap) => overlap.title)
            .join("、")}`,
        );
      } else {
        notify("記録しました");
      }
      focusDate(response.entry.entry_date);
      setSelectedEntryId(response.entry.entry_id);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmCandidate = async (
    candidateId: string,
    payload: PlannerActivityCandidateConfirmPayload,
  ) => {
    setBusy(true);
    try {
      const response = await confirmPlannerActivityCandidate(
        candidateId,
        payload,
      );
      if (response.overlaps.length > 0) {
        notify(
          `記録しました（重複: ${response.overlaps
            .map((overlap) => overlap.title)
            .join("、")}）`,
        );
      } else {
        notify("活動ログから記録しました");
      }
      setSelectedEntryId(response.entry.entry_id);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleDismissCandidate = async (candidate: PlannerActivityCandidate) => {
    setBusy(true);
    try {
      const skipped = await dismissPlannerActivityCandidate(
        candidate.candidate_id,
      );
      notify("候補を非表示にしました", "info", {
        label: "元に戻す",
        onClick: async () => {
          try {
            await restorePlannerTimeEntry(skipped.entry_id);
            notify("元に戻しました");
            setRefreshKey((value) => value + 1);
          } catch (e) {
            notify(errorMessage(e), "error");
          }
        },
      });
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleCreatePlan = async (payload: PlannerTimePlanCreatePayload) => {
    setBusy(true);
    try {
      const plan = await createPlannerTimePlan(payload);
      notify("予定を追加しました");
      focusDate(plan.plan_date);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleUpdatePlan = async (
    planId: string,
    payload: PlannerTimePlanUpdatePayload,
  ) => {
    setBusy(true);
    try {
      const plan = await updatePlannerTimePlan(planId, payload);
      notify("予定を保存しました");
      focusDate(plan.plan_date);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmPlan = async (
    planId: string,
    payload: PlannerTimePlanConfirmPayload,
  ) => {
    setBusy(true);
    try {
      const response = await confirmPlannerTimePlan(planId, payload);
      if (response.overlaps.length > 0) {
        notify(
          `記録しました（重複: ${response.overlaps
            .map((overlap) => overlap.title)
            .join("、")}）`,
        );
      } else {
        notify("予定を記録にしました");
      }
      setSelectedEntryId(response.entry.entry_id);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmApple = async (
    sourceRef: string,
    payload: PlannerAppleEventConfirmPayload,
  ) => {
    setBusy(true);
    try {
      const response = await confirmPlannerAppleEvent({
        ...payload,
        source_ref: sourceRef,
      });
      if (response.overlaps.length > 0) {
        notify(
          `記録しました（重複: ${response.overlaps
            .map((overlap) => overlap.title)
            .join("、")}）`,
        );
      } else {
        notify("Apple予定を記録にしました");
      }
      setSelectedEntryId(response.entry.entry_id);
      setAppleConfirmRequest(null);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleSkipPlan = async (plan: PlannerTimePlan) => {
    setBusy(true);
    try {
      await skipPlannerTimePlan(plan.plan_id);
      notify("予定をやらなかったにしました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleDeletePlan = async (plan: PlannerTimePlan) => {
    setBusy(true);
    try {
      await deletePlannerTimePlan(plan.plan_id);
      notify("予定を削除しました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateTemplate = async (
    payload: PlannerTimeTemplateCreatePayload,
  ) => {
    setBusy(true);
    try {
      await createPlannerTimeTemplate(payload);
      notify("テンプレートを追加しました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateTemplate = async (
    templateId: string,
    payload: PlannerTimeTemplateUpdatePayload,
  ) => {
    setBusy(true);
    try {
      await updatePlannerTimeTemplate(templateId, payload);
      notify("テンプレートを保存しました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteTemplate = async (templateId: string) => {
    setBusy(true);
    try {
      await deletePlannerTimeTemplate(templateId);
      notify("テンプレートを削除しました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const createFromTemplate = async (
    template: PlannerTimeTemplate,
    date: string,
    startMinutes: number,
  ) => {
    if (busy) return;
    const current = getJstNow();
    const duration = template.default_duration_min;
    let start = Math.max(0, Math.min(24 * 60 - 5, startMinutes));
    let end = Math.min(24 * 60, start + duration);
    const isFuture =
      date > current.date ||
      (date === current.date && start > current.minutes);
    if (date === current.date && !isFuture) {
      end = Math.min(end, current.minutes);
    }
    if (end - start < 5) {
      notify("記録できる時間がありません", "error");
      return;
    }
    const startAt = combineDateAndTime(date, minutesToTimeInput(start));
    const endAt =
      end >= 24 * 60
        ? `${addIsoDays(date, 1)}T00:00:00+09:00`
        : combineDateAndTime(date, minutesToTimeInput(end));
    if (!startAt || !endAt) {
      notify("時刻の形式が正しくありません", "error");
      return;
    }
    setSelectedDay(date);
    try {
      if (isFuture) {
        await handleCreatePlan({
          title: template.title,
          category_id: template.category_id,
          start_at: startAt,
          end_at: endAt,
        });
      } else {
        await handleCreateEntry({
          title: template.title,
          category_id: template.category_id,
          start_at: startAt,
          end_at: endAt,
        });
      }
    } catch {
      // The API error was already surfaced by the create handler.
    }
  };

  const handleAddTemplate = (template: PlannerTimeTemplate) => {
    if (busy) return;
    const current = getJstNow();
    const date = selectedDay ?? current.date;
    const requested =
      createRequest?.date === date
        ? createRequest.minutes
        : createPlanRequest?.date === date
          ? createPlanRequest.minutes
          : null;
    const start =
      requested ??
      (date === current.date
        ? Math.max(0, current.minutes - template.default_duration_min)
        : 9 * 60);
    void createFromTemplate(template, date, start);
  };

  const handleDropTemplate = (
    date: string,
    minutes: number,
    templateId: string,
  ) => {
    if (busy) return;
    const template = timeline?.time_templates.find(
      (item) => item.template_id === templateId,
    );
    if (!template) return;
    void createFromTemplate(template, date, minutes);
  };

  const moveOrResizeEntry = async (
    entryId: string,
    date: string,
    startMinutes: number,
    endMinutes: number,
  ) => {
    if (busy) return;
    const startAt = combineDateAndTime(date, minutesToTimeInput(startMinutes));
    const endAt =
      endMinutes >= 24 * 60
        ? `${addIsoDays(date, 1)}T00:00:00+09:00`
        : combineDateAndTime(date, minutesToTimeInput(endMinutes));
    if (!startAt || !endAt) return;
    if (isRecordEndTooFarInFuture(endAt)) {
      notify(futureToleranceMessage(), "error");
      return;
    }
    try {
      await handleUpdateEntry(
        entryId,
        { start_at: startAt, end_at: endAt },
        { focusDate: false },
      );
    } catch {
      // handleUpdateEntry already surfaced the error.
    }
  };

  const handleUpdateEntry = async (
    entryId: string,
    payload: PlannerTimeEntryUpdatePayload,
    options: { focusDate?: boolean } = {},
  ) => {
    setBusy(true);
    try {
      const response = await updatePlannerTimeEntry(entryId, payload);
      if (response.overlaps.length > 0) {
        notify(
          `保存しました（重複: ${response.overlaps
            .map((overlap) => overlap.title)
            .join("、")}）`,
        );
      } else {
        notify("保存しました");
      }
      // Drag/resize keeps the current day selected; form edits follow the
      // saved date so the record does not disappear from the open panel.
      if (options.focusDate !== false) {
        focusDate(response.entry.entry_date);
      }
      setSelectedEntryId(entryId);
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
      throw e;
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteEntry = async (entry: PlannerTimeEntry) => {
    setBusy(true);
    try {
      await deletePlannerTimeEntry(entry.entry_id);
      if (selectedEntryId === entry.entry_id) {
        setSelectedEntryId(null);
      }
      if (entry.source === "plan") {
        notify("記録を削除し、予定に戻しました");
        setRefreshKey((value) => value + 1);
        return;
      }
      notify("削除しました", "info", {
        label: "元に戻す",
        onClick: async () => {
          try {
            await restorePlannerTimeEntry(entry.entry_id);
            notify("元に戻しました");
            setRefreshKey((value) => value + 1);
          } catch (e) {
            notify(errorMessage(e), "error");
          }
        },
      });
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const undoSkip = async (entryId: string) => {
    try {
      await restorePlannerTimeEntry(entryId);
      notify("元に戻しました");
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    }
  };

  const handleSkipEntry = async (entry: PlannerTimeEntry) => {
    if (!entry.source_ref) {
      notify("この記録は非表示にできません", "error");
      return;
    }
    if (entry.source !== "recurring" && entry.source !== "activity") {
      notify("この記録は非表示にできません", "error");
      return;
    }
    setBusy(true);
    try {
      const skipped = await skipPlannerTimeEntry({
        source: entry.source,
        source_ref: entry.source_ref,
      });
      if (selectedEntryId === entry.entry_id) {
        setSelectedEntryId(null);
      }
      notify("やらなかったにしました", "info", {
        label: "元に戻す",
        onClick: () => undoSkip(skipped.entry_id),
      });
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleSkipRecurring = async (sourceRef: string) => {
    setBusy(true);
    try {
      const skipped = await skipPlannerTimeEntry({
        source: "recurring",
        source_ref: sourceRef,
      });
      notify("やらなかったにしました", "info", {
        label: "元に戻す",
        onClick: () => undoSkip(skipped.entry_id),
      });
      setRefreshKey((value) => value + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleGenerate = async () => {
    setBusy(true);
    try {
      const res = await generatePlannerProposals();
      notify(
        res.generated > 0
          ? `AI提案を${res.generated}件生成しました`
          : "新しい提案はありませんでした",
      );
      setRefreshKey((v) => v + 1);
    } catch (e) {
      notify(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const isToday = (d: Date) => toISODate(d) === toISODate(new Date());

  const { containerRef, paneRef, containerStyle, isDragging, handleProps } = usePaneResize({
    defaultSize: "20rem",
    side: "right",
    minSize: 260,
    minOther: 480,
    storageKey: "planner",
  });

  return (
    <div className="flex h-full flex-col bg-slate-50">
      <header className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-white p-3 sm:gap-3 sm:p-4">
        <h1 className="text-base font-semibold">プランナー</h1>
        <div className="flex items-center overflow-hidden rounded border border-slate-300 text-sm">
          <button
            type="button"
            onClick={() => handleViewChange("month")}
            aria-pressed={isMonthView}
            className={`cursor-pointer px-3 py-1 ${
              isMonthView
                ? "bg-slate-900 text-white"
                : "bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            月
          </button>
          <button
            type="button"
            onClick={() => handleViewChange("week")}
            aria-pressed={!isMonthView}
            className={`cursor-pointer px-3 py-1 ${
              !isMonthView
                ? "bg-slate-900 text-white"
                : "bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            週
          </button>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={handlePrev}
            aria-label={isMonthView ? "前の月" : "前の週"}
            className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm"
          >
            ‹
          </button>
          <button
            type="button"
            onClick={handleToday}
            className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm"
          >
            {isMonthView ? "今日" : "今週"}
          </button>
          <button
            type="button"
            onClick={handleNext}
            aria-label={isMonthView ? "次の月" : "次の週"}
            className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm"
          >
            ›
          </button>
        </div>
        <span className="text-sm text-slate-600">
          {isMonthView
            ? `${anchor.getFullYear()}/${anchor.getMonth() + 1}`
            : `${toISODate(rangeStart).replace(/-/g, "/")} 〜 ${toISODate(
                rangeEnd,
              ).replace(/-/g, "/")}`}
        </span>
        <div className="ml-auto flex gap-2">
          <button
            type="button"
            onClick={() => setRefreshKey((v) => v + 1)}
            className="cursor-pointer rounded border border-slate-300 px-3 py-1 text-sm"
          >
            再読み込み
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={handleGenerate}
            className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700 disabled:opacity-50"
          >
            AI提案を生成
          </button>
        </div>
      </header>

      {timeline?.apple_error && (
        <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
          Apple連携でエラーが発生しました: {timeline.apple_error}
        </div>
      )}

      {error && (
        <div className="border-b border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-700">
          {error}
        </div>
      )}

      <div
        ref={containerRef}
        style={containerStyle}
        className="flex min-h-0 flex-1 overflow-hidden"
      >
        <div
          className={`min-h-0 min-w-0 flex-1 ${
            isMonthView ? "overflow-auto" : "overflow-hidden"
          }`}
        >
          {loading && timeline === null ? (
            <div className="flex h-full items-center justify-center text-sm text-slate-500">
              読み込み中…
            </div>
          ) : timeline ? (
            isMonthView ? (
              <div className="min-w-[720px] p-3">
                <div className="flex flex-col gap-2">
                  <div className="grid grid-cols-7 gap-2">
                    {WEEKDAYS.map((w) => (
                      <div
                        key={w}
                        className="py-1 text-center text-xs font-semibold text-slate-500"
                      >
                        {w}
                      </div>
                    ))}
                  </div>
                  {monthRows.map((row, ri) => (
                    <div key={ri} className="grid grid-cols-7 gap-2">
                      {row.map((day) => {
                        const key = toISODate(day);
                        const group = groupByDay(timeline, key);
                        const inMonth = day.getMonth() === anchor.getMonth();
                        const today = isToday(day);
                        return (
                          <div
                            key={key}
                            className={`flex min-h-24 flex-col rounded border ${
                              today ? "border-blue-400" : "border-slate-200"
                            } ${inMonth ? "bg-white" : "bg-slate-100"}`}
                          >
                            <div
                              className={`border-b border-slate-100 px-2 py-1 text-right text-xs ${
                                today
                                  ? "bg-blue-50 font-bold text-blue-700"
                                  : inMonth
                                    ? "text-slate-600"
                                    : "text-slate-400"
                              }`}
                            >
                              {day.getDate()}
                            </div>
                            <div className="flex max-h-32 flex-col gap-1 overflow-hidden p-1">
                              <DayItems
                                group={group}
                                date={toISODate(day)}
                                selectedId={selectedId}
                                onSelect={handleSelectProposal}
                                onSelectAppleEvent={handleSelectAppleEvent}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ))}
                </div>
                <div className="mt-2">
                  <UnscheduledProposals
                    proposals={unscheduledProposals}
                    selectedId={selectedId}
                    onSelect={handleSelectProposal}
                  />
                </div>
              </div>
            ) : (
              <div className="flex h-full min-h-0 flex-col gap-2 p-3">
                <div className="min-h-0 flex-1 overflow-hidden rounded border border-slate-200 bg-white">
                  <WeekTimeGrid
                    timeline={timeline}
                    weekStart={anchor}
                    selectedDay={selectedDay}
                    selectedEntryId={selectedEntryId}
                    onSelectDay={handleSelectDay}
                    onSelectEntry={handleSelectEntry}
                    onSelectProposal={handleSelectProposal}
                    onSelectAppleEvent={handleSelectAppleEvent}
                    onCreateAt={handleCreateAt}
                    onCreatePlanAt={handleCreatePlanAt}
                    onSkipRecurring={(sourceRef) =>
                      void handleSkipRecurring(sourceRef)
                    }
                    onMoveEntry={(entryId, date, startMinutes, endMinutes) =>
                      void moveOrResizeEntry(
                        entryId,
                        date,
                        startMinutes,
                        endMinutes,
                      )
                    }
                    onResizeEntry={(entryId, date, startMinutes, endMinutes) =>
                      void moveOrResizeEntry(
                        entryId,
                        date,
                        startMinutes,
                        endMinutes,
                      )
                    }
                    onDropTemplate={handleDropTemplate}
                  />
                </div>
                <TemplatePalette
                  templates={timeline.time_templates ?? []}
                  categories={timeline.categories ?? []}
                  busy={busy}
                  onAdd={handleAddTemplate}
                  onCreate={handleCreateTemplate}
                  onUpdate={handleUpdateTemplate}
                  onDelete={handleDeleteTemplate}
                />
                <UnscheduledProposals
                  proposals={unscheduledProposals}
                  selectedId={selectedId}
                  onSelect={handleSelectProposal}
                />
              </div>
            )
          ) : null}
        </div>

        {(selectedProposal || selectedDay) && (
          <>
            <SplitHandle handleProps={handleProps} isDragging={isDragging} />
            <div
              ref={paneRef}
              className="hidden w-[var(--pane-size)] min-w-0 shrink-0 lg:block"
            >
              {selectedProposal ? (
                <ProposalDetailPanel
                  proposal={selectedProposal}
                  busy={busy}
                  onSave={handleSave}
                  onPromote={handlePromote}
                  onReject={handleReject}
                  onDelete={handleDeleteProposal}
                  onClose={() => setSelectedId(null)}
                />
              ) : selectedDay ? (
                <DayLogPanel
                  date={selectedDay}
                  entries={timeline?.time_entries ?? []}
                  candidates={selectedDayCandidates}
                  provisionalActivities={selectedDayProvisional}
                  plans={selectedDayPlans}
                  categories={timeline?.categories ?? []}
                  total={selectedDayTotal}
                  busy={busy}
                  initialCreateMinutes={
                    createRequest?.date === selectedDay
                      ? createRequest.minutes
                      : null
                  }
                  initialPlanMinutes={
                    createPlanRequest?.date === selectedDay
                      ? createPlanRequest.minutes
                      : null
                  }
                  createRequestKey={createRequest?.key ?? 0}
                  planRequestKey={createPlanRequest?.key ?? 0}
                  appleEvent={selectedAppleEvent}
                  appleRequestKey={appleConfirmRequest?.key ?? 0}
                  selectedEntryId={selectedEntryId}
                  onCreate={handleCreateEntry}
                  onUpdate={handleUpdateEntry}
                  onDelete={handleDeleteEntry}
                  onSkip={handleSkipEntry}
                  onConfirmCandidate={handleConfirmCandidate}
                  onDismissCandidate={handleDismissCandidate}
                  onConfirmApple={handleConfirmApple}
                  onCreatePlan={handleCreatePlan}
                  onUpdatePlan={handleUpdatePlan}
                  onConfirmPlan={handleConfirmPlan}
                  onSkipPlan={handleSkipPlan}
                  onDeletePlan={handleDeletePlan}
                  onSelectEntry={handleSelectEntry}
                  onClose={() => {
                    setSelectedDay(null);
                    setSelectedEntryId(null);
                    setCreateRequest(null);
                    setCreatePlanRequest(null);
                    setAppleConfirmRequest(null);
                  }}
                />
              ) : null}
            </div>
          </>
        )}
      </div>

      <ToastStack toasts={toasts} onDismiss={dismiss} />
    </div>
  );
}