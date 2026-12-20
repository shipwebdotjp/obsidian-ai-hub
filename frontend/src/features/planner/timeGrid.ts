import type { PlannerTimelineResponse } from "../../api/types";

export const JST_TIME_ZONE = "Asia/Tokyo";
export const DEFAULT_START_MINUTES = 8 * 60;
export const DEFAULT_END_MINUTES = 24 * 60;
export const HOUR_HEIGHT = 64;
export const SNAP_MINUTES = 5;
export const FUTURE_RECORD_TOLERANCE_MINUTES = 5;

export type GridLayer =
  | "context"
  | "provisional"
  | "candidate"
  | "plan"
  | "pending"
  | "proposal"
  | "record";
export type GridKind = "block" | "marker" | "all_day";

export interface JstMoment {
  date: string;
  minutes: number;
  dateOnly: boolean;
}

export interface GridItem {
  id: string;
  layer: GridLayer;
  kind: GridKind;
  title: string;
  date: string;
  startMinutes: number | null;
  endMinutes: number | null;
  continuesBefore: boolean;
  continuesAfter: boolean;
  source: string;
  status: string;
  category?: string | null;
  categoryId?: string | null;
  categoryColor?: string | null;
  entryId?: string;
  proposalId?: string;
  candidateId?: string;
  planId?: string;
  sourceRef?: string;
  ruleId?: string;
  autoRecord?: boolean;
  detail?: string;
}

export interface LayoutItem extends GridItem {
  column: number;
  columnCount: number;
}

export const CATEGORY_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

export function hasValidCategoryColor(item: GridItem): boolean {
  return Boolean(
    item.categoryColor && CATEGORY_COLOR_RE.test(item.categoryColor),
  );
}

const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DATE_TIME_RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/;
const OFFSET_RE = /(?:Z|[+-]\d{2}:?\d{2})$/;

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function addDays(date: string, days: number): string {
  const [year, month, day] = date.split("-").map(Number);
  const value = new Date(Date.UTC(year, month - 1, day));
  value.setUTCDate(value.getUTCDate() + days);
  return `${value.getUTCFullYear()}-${pad(value.getUTCMonth() + 1)}-${pad(
    value.getUTCDate(),
  )}`;
}

export function eachDateInclusive(start: string, end: string): string[] {
  if (!start || !end || end < start) return [start];
  const dates: string[] = [];
  let cursor = start;
  let guard = 0;
  while (cursor <= end && guard < 3700) {
    dates.push(cursor);
    cursor = addDays(cursor, 1);
    guard += 1;
  }
  return dates;
}

function partsToJst(parts: Intl.DateTimeFormatPart[]): {
  date: string;
  minutes: number;
} | null {
  const get = (type: string) =>
    parts.find((part) => part.type === type)?.value ?? "";
  const year = get("year");
  const month = get("month");
  const day = get("day");
  const hour = get("hour");
  const minute = get("minute");
  if (!year || !month || !day || !hour || !minute) return null;
  return {
    date: `${year}-${month}-${day}`,
    minutes: (Number(hour) % 24) * 60 + Number(minute),
  };
}

const JST_FORMATTER = new Intl.DateTimeFormat("en-CA", {
  timeZone: JST_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export function parseJstDateTime(value?: string | null): JstMoment | null {
  if (!value || !value.trim()) return null;
  const text = value.trim();

  const dateOnly = DATE_ONLY_RE.exec(text);
  if (dateOnly) {
    return { date: text, minutes: 0, dateOnly: true };
  }

  if (!OFFSET_RE.test(text)) {
    const match = DATE_TIME_RE.exec(text);
    if (!match) return null;
    return {
      date: `${match[1]}-${match[2]}-${match[3]}`,
      minutes: Number(match[4]) * 60 + Number(match[5]),
      dateOnly: false,
    };
  }

  const parsed = new Date(text.includes(" ") ? text.replace(" ", "T") : text);
  if (Number.isNaN(parsed.getTime())) return null;
  const parts = partsToJst(JST_FORMATTER.formatToParts(parsed));
  return parts ? { ...parts, dateOnly: false } : null;
}

export function getJstNow(now: Date = new Date()): { date: string; minutes: number } {
  const parts = partsToJst(JST_FORMATTER.formatToParts(now));
  if (parts) return parts;
  return { date: "1970-01-01", minutes: 0 };
}

export function formatMinutes(minutes: number): string {
  const normalized = Math.max(0, Math.min(24 * 60, minutes));
  if (normalized === 24 * 60) return "24:00";
  const hours = Math.floor(normalized / 60);
  const mins = normalized % 60;
  return `${pad(hours)}:${pad(mins)}`;
}

export function formatDuration(minutes: number): string {
  const total = Math.max(0, Math.round(minutes));
  if (total < 60) return `${total}m`;
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  return mins === 0 ? `${hours}h` : `${hours}h${mins}m`;
}

export function contrastText(hex: string): string {
  const match = CATEGORY_COLOR_RE.exec(hex);
  if (!match) return "#ffffff";
  const value = parseInt(hex.slice(1), 16);
  const red = (value >> 16) & 0xff;
  const green = (value >> 8) & 0xff;
  const blue = value & 0xff;
  const luminance =
    (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255;
  return luminance > 0.6 ? "#111827" : "#ffffff";
}

export function snapMinutes(minutes: number): number {
  return Math.round(minutes / SNAP_MINUTES) * SNAP_MINUTES;
}

/**
 * 現在時刻の初期値用に、5分単位の手前側へ切り捨てる。
 * 丸め上げすると未来の終了時刻になり、記録の保存が弾かれるため。
 */
export function snapMinutesDown(minutes: number): number {
  return Math.floor(minutes / SNAP_MINUTES) * SNAP_MINUTES;
}

/**
 * 記録の終了が「現在時刻 + 許容幅」を超えて未来か。
 * 5分単位のグリッドに合わせて、現在のバケット内の終了は許容する。
 */
export function isRecordEndTooFarInFuture(
  endIso: string,
  nowMs: number = Date.now(),
): boolean {
  const endMs = Date.parse(endIso);
  if (Number.isNaN(endMs)) return false;
  return endMs > nowMs + FUTURE_RECORD_TOLERANCE_MINUTES * 60_000;
}

export function futureToleranceMessage(): string {
  return `記録の終了は現在時刻の${FUTURE_RECORD_TOLERANCE_MINUTES}分先までにしてください`;
}

export function minutesToTimeInput(minutes: number): string {
  return formatMinutes(Math.max(0, Math.min(23 * 60 + 59, minutes)));
}

export function timeInputToMinutes(value: string): number | null {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59) return null;
  return hours * 60 + minutes;
}

export function combineDateAndTime(
  date: string,
  time: string,
  options: { endOfDayIfMidnight?: boolean } = {},
): string | null {
  const minutes = timeInputToMinutes(time);
  if (minutes === null) return null;
  if (options.endOfDayIfMidnight && minutes === 0) {
    return `${addDays(date, 1)}T00:00:00+09:00`;
  }
  return `${date}T${time}:00+09:00`;
}

function blockBase(
  id: string,
  layer: GridLayer,
  source: string,
  status: string,
  title: string,
  extra: Partial<GridItem> = {},
): Omit<GridItem, "date" | "kind" | "startMinutes" | "endMinutes"> {
  return {
    id,
    layer,
    source,
    status,
    title,
    continuesBefore: false,
    continuesAfter: false,
    ...extra,
  };
}

function pushTimedItem(
  items: GridItem[],
  base: Omit<GridItem, "date" | "kind" | "startMinutes" | "endMinutes">,
  start: JstMoment,
  end: JstMoment | null,
): void {
  if (!end || end.date < start.date) {
    items.push({
      ...base,
      kind: "marker",
      date: start.date,
      startMinutes: start.minutes,
      endMinutes: start.minutes,
    });
    return;
  }

  let effectiveEnd = end;
  if (end.date > start.date && end.minutes === 0) {
    effectiveEnd = {
      date: addDays(end.date, -1),
      minutes: 24 * 60,
      dateOnly: false,
    };
  }

  if (effectiveEnd.date === start.date) {
    if (effectiveEnd.minutes <= start.minutes) {
      items.push({
        ...base,
        kind: "marker",
        date: start.date,
        startMinutes: start.minutes,
        endMinutes: start.minutes,
      });
      return;
    }
    items.push({
      ...base,
      kind: "block",
      date: start.date,
      startMinutes: start.minutes,
      endMinutes: effectiveEnd.minutes,
    });
    return;
  }

  if (effectiveEnd.date < start.date) {
    items.push({
      ...base,
      kind: "marker",
      date: start.date,
      startMinutes: start.minutes,
      endMinutes: start.minutes,
    });
    return;
  }

  let cursor = start.date;
  let guard = 0;
  while (cursor <= effectiveEnd.date && guard < 3700) {
    const isFirst = cursor === start.date;
    const isLast = cursor === effectiveEnd.date;
    const segmentStart = isFirst ? start.minutes : 0;
    const segmentEnd = isLast ? effectiveEnd.minutes : 24 * 60;
    if (segmentEnd > segmentStart) {
      items.push({
        ...base,
        id: `${base.id}@${cursor}`,
        kind: "block",
        date: cursor,
        startMinutes: segmentStart,
        endMinutes: segmentEnd,
        continuesBefore: !isFirst,
        continuesAfter: !isLast,
      });
    }
    cursor = addDays(cursor, 1);
    guard += 1;
  }
}

function pushAllDayItems(
  items: GridItem[],
  base: Omit<GridItem, "date" | "kind" | "startMinutes" | "endMinutes">,
  start: JstMoment | null,
  end: JstMoment | null,
): void {
  if (!start) return;
  const endDate = end && end.date >= start.date ? end.date : start.date;
  for (const date of eachDateInclusive(start.date, endDate)) {
    items.push({
      ...base,
      id: `${base.id}@${date}`,
      kind: "all_day",
      date,
      startMinutes: null,
      endMinutes: null,
    });
  }
}

export function toGridItems(timeline: PlannerTimelineResponse): GridItem[] {
  const items: GridItem[] = [];

  (timeline.apple_events ?? []).forEach((event, index) => {
    if (event.status === "recorded") return;
    const start = parseJstDateTime(event.start_time);
    const end = parseJstDateTime(event.end_time);
    const base = blockBase(
      event.source_ref || `apple-event-${index}`,
      "context",
      "apple",
      "context",
      event.title,
      { sourceRef: event.source_ref || undefined },
    );
    if (event.all_day || !start || start.dateOnly) {
      pushAllDayItems(items, base, start, end);
      return;
    }
    pushTimedItem(items, base, start, end);
  });

  (timeline.apple_reminders ?? []).forEach((reminder, index) => {
    const due = parseJstDateTime(reminder.due_date);
    const base = blockBase(
      `apple-reminder-${index}`,
      "context",
      "apple_reminder",
      "context",
      reminder.title,
    );
    if (!due) return;
    if (due.dateOnly) {
      pushAllDayItems(items, base, due, null);
      return;
    }
    items.push({
      ...base,
      kind: "marker",
      date: due.date,
      startMinutes: due.minutes,
      endMinutes: due.minutes,
    });
  });

  const entrySourceRefs = new Set(
    (timeline.time_entries ?? [])
      .map((entry) => entry.source_ref)
      .filter((value): value is string => Boolean(value)),
  );

  (timeline.recurring_events ?? []).forEach((event, index) => {
    if (event.status === "skipped") return;
    if (
      event.status === "recorded" &&
      event.source_ref &&
      entrySourceRefs.has(event.source_ref)
    ) {
      return;
    }
    const status =
      event.status === "recorded" ? "planned" : event.status ?? "planned";
    const start = parseJstDateTime(event.start_time ?? `${event.date}T00:00:00+09:00`);
    const end = parseJstDateTime(event.end_time);
    const base = blockBase(
      `recurring-${event.source_ref || index}`,
      "context",
      "recurring",
      status,
      event.title,
      {
        sourceRef: event.source_ref,
        ruleId: event.rule_id,
        autoRecord: event.auto_record,
        category: null,
      },
    );
    if (event.all_day || !start || start.dateOnly) {
      const allDayStart =
        start ?? { date: event.date, minutes: 0, dateOnly: true };
      pushAllDayItems(items, base, allDayStart, end);
      return;
    }
    pushTimedItem(items, base, start, end);
  });

  (timeline.inbox_pending ?? []).forEach((pending, index) => {
    const start = parseJstDateTime(pending.start_time);
    const end = parseJstDateTime(pending.end_time);
    const due = parseJstDateTime(pending.due_date);
    const base = blockBase(
      `inbox-${pending.run_id || index}`,
      "pending",
      "inbox",
      "pending",
      pending.title,
    );
    if (pending.kind === "calendar" && start && !start.dateOnly) {
      pushTimedItem(items, base, start, end);
      return;
    }
    const dateMoment = start ?? due;
    if (dateMoment) pushAllDayItems(items, base, dateMoment, null);
  });

  (timeline.ai_proposals ?? []).forEach((proposal) => {
    const start = parseJstDateTime(proposal.start_time);
    const end = parseJstDateTime(proposal.end_time);
    const due = parseJstDateTime(proposal.due_date);
    const base = blockBase(
      `proposal-${proposal.proposal_id}`,
      "proposal",
      "proposal",
      proposal.status,
      proposal.title,
      { proposalId: proposal.proposal_id },
    );
    if (proposal.kind === "calendar" && start && !start.dateOnly) {
      pushTimedItem(items, base, start, end);
      return;
    }
    const dateMoment = start ?? due;
    if (dateMoment) pushAllDayItems(items, base, dateMoment, null);
  });

  (timeline.provisional_activities ?? []).forEach((provisional) => {
    const start = parseJstDateTime(provisional.start_at);
    const end = parseJstDateTime(provisional.end_at);
    if (!start || start.dateOnly) return;
    const base = blockBase(
      `provisional-${provisional.segment_id}`,
      "provisional",
      "activity",
      "provisional",
      `進行中: ${provisional.label}${
        provisional.app_name ? `（${provisional.app_name}）` : ""
      }`,
    );
    pushTimedItem(items, base, start, end);
  });

  (timeline.activity_candidates ?? []).forEach((candidate) => {
    const start = parseJstDateTime(candidate.start_at);
    const end = parseJstDateTime(candidate.end_at);
    if (!start || start.dateOnly) return;
    const base = blockBase(
      `candidate-${candidate.candidate_id}`,
      "candidate",
      "activity",
      "candidate",
      candidate.title,
      {
        candidateId: candidate.candidate_id,
        category: candidate.category,
        categoryId: candidate.category_id,
        categoryColor: candidate.category_color,
        detail: candidate.summary ?? undefined,
      },
    );
    pushTimedItem(items, base, start, end);
  });

  (timeline.time_plans ?? [])
    .filter((plan) => plan.status === "planned")
    .forEach((plan) => {
      const start = parseJstDateTime(plan.start_at);
      const end = parseJstDateTime(plan.end_at);
      if (!start || start.dateOnly) return;
      const base = blockBase(
        `plan-${plan.plan_id}`,
        "plan",
        "plan",
        plan.status,
        plan.title,
        {
          planId: plan.plan_id,
          category: plan.category,
          categoryId: plan.category_id,
          categoryColor: plan.category_color,
          detail: plan.note ?? undefined,
        },
      );
      pushTimedItem(items, base, start, end);
    });

  (timeline.time_entries ?? []).forEach((entry) => {
    const start = parseJstDateTime(entry.start_at);
    const end = parseJstDateTime(entry.end_at);
    if (!start || start.dateOnly) return;
    const base = blockBase(
      `entry-${entry.entry_id}`,
      "record",
      entry.source,
      entry.status,
      entry.title,
      {
        entryId: entry.entry_id,
        category: entry.category,
        categoryId: entry.category_id,
        categoryColor: entry.category_color,
        sourceRef: entry.source_ref ?? undefined,
        detail: entry.note ?? undefined,
      },
    );
    pushTimedItem(items, base, start, end);
  });

  return items;
}

export function computeVisibleRange(items: GridItem[]): {
  startMinutes: number;
  endMinutes: number;
  expanded: boolean;
} {
  let min = DEFAULT_START_MINUTES;
  let max = DEFAULT_END_MINUTES;
  for (const item of items) {
    if (item.kind === "all_day" || item.startMinutes === null) continue;
    if (item.startMinutes < min) min = item.startMinutes;
    const end = item.endMinutes ?? item.startMinutes;
    if (end > max) max = end;
  }
  const startMinutes = Math.max(0, Math.floor(min / 60) * 60);
  const endMinutes = Math.min(24 * 60, Math.ceil(max / 60) * 60);
  return {
    startMinutes,
    endMinutes,
    expanded:
      startMinutes !== DEFAULT_START_MINUTES || endMinutes !== DEFAULT_END_MINUTES,
  };
}

export function itemsForDate(items: GridItem[], date: string): GridItem[] {
  return items.filter((item) => item.date === date);
}

export function itemsForLayer(items: GridItem[], layer: GridLayer): GridItem[] {
  return items.filter((item) => item.layer === layer);
}

export function computeOverlapLayout(items: GridItem[]): LayoutItem[] {
  const blocks = items.filter(
    (item) =>
      item.kind === "block" &&
      item.startMinutes !== null &&
      item.endMinutes !== null &&
      item.endMinutes > item.startMinutes,
  );
  const sorted = [...blocks].sort(
    (a, b) =>
      (a.startMinutes ?? 0) - (b.startMinutes ?? 0) ||
      (b.endMinutes ?? 0) - (a.endMinutes ?? 0),
  );

  const groups: GridItem[][] = [];
  let current: GridItem[] = [];
  let groupEnd = -1;
  for (const item of sorted) {
    const start = item.startMinutes ?? 0;
    if (current.length > 0 && start >= groupEnd) {
      groups.push(current);
      current = [];
      groupEnd = -1;
    }
    current.push(item);
    groupEnd = Math.max(groupEnd, item.endMinutes ?? 0);
  }
  if (current.length > 0) groups.push(current);

  const placed: LayoutItem[] = [];
  for (const group of groups) {
    const columnEnds: number[] = [];
    const groupPlaced: Array<{ item: GridItem; column: number }> = [];
    for (const item of group) {
      const start = item.startMinutes ?? 0;
      const end = item.endMinutes ?? start;
      let column = columnEnds.findIndex((columnEnd) => columnEnd <= start);
      if (column === -1) {
        column = columnEnds.length;
        columnEnds.push(end);
      } else {
        columnEnds[column] = end;
      }
      groupPlaced.push({ item, column });
    }
    const columnCount = Math.max(1, columnEnds.length);
    for (const { item, column } of groupPlaced) {
      placed.push({ ...item, column, columnCount });
    }
  }
  return placed;
}
