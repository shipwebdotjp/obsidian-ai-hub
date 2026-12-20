import { useEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import type { PlannerTimelineResponse } from "../../api/types";
import {
  HOUR_HEIGHT,
  type GridItem,
  type LayoutItem,
  addDays,
  combineDateAndTime,
  computeOverlapLayout,
  computeVisibleRange,
  contrastText,
  formatDuration,
  formatMinutes,
  getJstNow,
  hasValidCategoryColor,
  itemsForDate,
  snapMinutes,
  toGridItems,
} from "./timeGrid";

const WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"];
const AXIS_WIDTH = 56;

function isoDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function blockClass(item: GridItem): string {
  if (item.layer === "record") {
    if (item.source === "plan") {
      return "border-2 border-dashed border-slate-400 bg-white text-slate-900";
    }
    if (item.source === "recurring") {
      return "bg-slate-600 text-white";
    }
    if (hasValidCategoryColor(item)) {
      return "border border-black/10";
    }
    return "bg-slate-500 text-white";
  }
  if (item.layer === "plan") {
    return "border-2 border-dashed border-indigo-400 bg-indigo-50 text-indigo-900";
  }
  if (item.layer === "provisional") {
    return "border border-dotted border-slate-300 bg-white text-slate-500";
  }
  if (item.layer === "candidate") {
    return "border border-dashed border-slate-500 bg-slate-100 text-slate-700";
  }
  if (item.layer === "proposal") {
    return "border border-dashed border-purple-400 bg-purple-50 text-purple-900";
  }
  if (item.layer === "pending") {
    return "border border-dashed border-amber-400 bg-amber-50 text-amber-900";
  }
  if (item.source === "recurring") {
    return "border border-dashed border-slate-400 bg-slate-50 text-slate-700";
  }
  return "border border-blue-300 bg-blue-50 text-blue-900";
}

function categoryStyle(item: GridItem): {
  backgroundColor?: string;
  color?: string;
  borderColor?: string;
} {
  // Category colours belong to timed records. Plans, candidates, proposals,
  // and all-day chips keep their own layer styles.
  if (
    item.layer !== "record" ||
    item.source === "plan" ||
    item.source === "recurring" ||
    !hasValidCategoryColor(item)
  ) {
    return {};
  }
  const color = item.categoryColor as string;
  return {
    backgroundColor: color,
    color: contrastText(color),
    borderColor: color,
  };
}

function chipClass(item: GridItem): string {
  if (item.layer === "proposal") {
    return "border border-dashed border-purple-300 bg-purple-50 text-purple-900";
  }
  if (item.layer === "pending") {
    return "border border-dashed border-amber-300 bg-amber-50 text-amber-900";
  }
  if (item.source === "recurring") {
    return "border border-dashed border-slate-300 bg-slate-50 text-slate-700";
  }
  return "border border-blue-200 bg-blue-50 text-blue-900";
}

function itemLabel(item: GridItem): string {
  if (item.kind === "all_day") return item.title;
  const start = item.startMinutes ?? 0;
  const end = item.endMinutes ?? start;
  return `${formatMinutes(start)}-${formatMinutes(end)} ${item.title}`;
}

function TimeBlock({
  item,
  rangeStart,
  containerHeight,
  nowDate,
  nowMinutes,
  selected,
  onSelectDay,
  onSelectEntry,
  onSelectProposal,
  onSelectAppleEvent,
  onSkipRecurring,
  onMoveEntry,
  onResizeEntry,
}: {
  item: LayoutItem;
  rangeStart: number;
  containerHeight: number;
  nowDate: string;
  nowMinutes: number;
  selected: boolean;
  onSelectDay: (date: string) => void;
  onSelectEntry: (entryId: string, date: string) => void;
  onSelectProposal: (proposalId: string) => void;
  onSelectAppleEvent?: (sourceRef: string, date: string) => void;
  onSkipRecurring?: (sourceRef: string) => void;
  onMoveEntry?: (
    entryId: string,
    date: string,
    startMinutes: number,
    endMinutes: number,
  ) => void;
  onResizeEntry?: (
    entryId: string,
    date: string,
    startMinutes: number,
    endMinutes: number,
  ) => void;
}) {
  const start = item.startMinutes ?? rangeStart;
  const end = item.endMinutes ?? start;
  const width = 100 / item.columnCount;
  const left = item.column * width;
  const dragEnabled =
    item.layer === "record" &&
    item.status === "recorded" &&
    Boolean(item.entryId) &&
    !item.continuesBefore &&
    !item.continuesAfter &&
    Boolean(onMoveEntry) &&
    Boolean(onResizeEntry);
  const [drag, setDrag] = useState<{
    mode: "move" | "resize";
    delta: number;
  } | null>(null);
  const dragMovedRef = useRef(false);
  const dragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
    };
  }, []);

  const previewDelta =
    drag?.mode === "move" ? drag.delta : 0;
  const previewEnd =
    drag?.mode === "resize" ? end + drag.delta : end;
  const top = ((start - rangeStart) / 60) * HOUR_HEIGHT + (previewDelta / 60) * HOUR_HEIGHT;
  const rawHeight = ((previewEnd - start) / 60) * HOUR_HEIGHT;
  const blockHeight = Math.max(8, Math.min(rawHeight, containerHeight - top));
  const compact = blockHeight < 20;
  const planUnconfirmed =
    item.layer === "plan" &&
    item.status === "planned" &&
    (item.date < nowDate ||
      (item.date === nowDate && (item.endMinutes ?? 0) <= nowMinutes));
  const autoRecordPending =
    item.layer === "context" &&
    item.source === "recurring" &&
    item.status === "planned" &&
    item.autoRecord !== false &&
    (item.date < nowDate ||
      (item.date === nowDate && (item.endMinutes ?? 0) <= nowMinutes));
  const clickable =
    item.layer === "record" ||
    item.layer === "proposal" ||
    item.layer === "candidate" ||
    item.layer === "plan" ||
    (item.layer === "context" && item.source === "apple" && Boolean(item.sourceRef));
  const canSkip =
    item.layer === "context" &&
    item.source === "recurring" &&
    item.status === "planned" &&
    item.autoRecord !== false &&
    Boolean(item.sourceRef) &&
    Boolean(onSkipRecurring);

  const handleClick = () => {
    if (dragMovedRef.current) {
      dragMovedRef.current = false;
      return;
    }
    if (item.layer === "record" && item.entryId) {
      onSelectEntry(item.entryId, item.date);
    } else if (item.layer === "proposal" && item.proposalId) {
      onSelectProposal(item.proposalId);
    } else if (
      item.layer === "context" &&
      item.source === "apple" &&
      item.sourceRef &&
      onSelectAppleEvent
    ) {
      onSelectAppleEvent(item.sourceRef, item.date);
    } else {
      onSelectDay(item.date);
    }
  };

  const beginDrag = (
    event: ReactPointerEvent,
    mode: "move" | "resize",
  ) => {
    if (!dragEnabled || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    dragCleanupRef.current?.();
    const startY = event.clientY;
    let delta = 0;
    dragMovedRef.current = false;

    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      dragCleanupRef.current = null;
    };
    const onMove = (moveEvent: PointerEvent) => {
      delta = snapMinutes(((moveEvent.clientY - startY) / HOUR_HEIGHT) * 60);
      if (Math.abs(moveEvent.clientY - startY) > 3) {
        dragMovedRef.current = true;
      }
      setDrag({ mode, delta });
    };
    const onCancel = () => {
      cleanup();
      dragMovedRef.current = false;
      setDrag(null);
    };
    const onUp = () => {
      cleanup();
      setDrag(null);
      if (!dragMovedRef.current || delta === 0) {
        dragMovedRef.current = false;
        return;
      }
      if (mode === "resize") {
        // The resize handle stops click propagation, so no click needs
        // suppressing. Reset immediately to avoid swallowing the next click.
        dragMovedRef.current = false;
      }
      if (mode === "move") {
        const duration = end - start;
        const nextStart = Math.max(
          0,
          Math.min(24 * 60 - duration, start + delta),
        );
        onMoveEntry?.(item.entryId!, item.date, nextStart, nextStart + duration);
      } else {
        const nextEnd = Math.max(
          start + 5,
          Math.min(24 * 60, end + delta),
        );
        onResizeEntry?.(item.entryId!, item.date, start, nextEnd);
      }
    };
    dragCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
  };

  return (
    <div
      className={`group absolute overflow-hidden rounded px-1 py-0.5 text-[10px] leading-tight shadow-sm ${
        dragEnabled
          ? "cursor-move"
          : clickable
            ? "cursor-pointer"
            : "cursor-default"
      } ${blockClass(item)} ${
        selected ? "ring-2 ring-slate-900 ring-offset-1" : ""
      } ${drag ? "z-30 opacity-80" : ""}`}
      style={{
        top,
        height: blockHeight,
        left: `calc(${left}% + 2px)`,
        width: `calc(${width}% - 4px)`,
        ...categoryStyle(item),
      }}
      role={clickable ? "button" : undefined}
      tabIndex={clickable ? 0 : undefined}
      aria-label={`${item.title} ${formatMinutes(start)}-${formatMinutes(end)}`}
      title={`${itemLabel(item)}${autoRecordPending ? "（自動記録待ち）" : ""}${
        planUnconfirmed ? "（未確認）" : ""
      }`}
      data-testid="planner-time-block"
      data-layer={item.layer}
      data-source={item.source}
      onPointerDown={(event) => {
        if (
          (event.target as HTMLElement).closest(
            'button,[role="separator"]',
          )
        ) {
          return;
        }
        beginDrag(event, "move");
      }}
      onClick={(event) => {
        event.stopPropagation();
        handleClick();
      }}
      onKeyDown={(event) => {
        if (!clickable) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          handleClick();
        }
      }}
    >
      {compact ? null : (
        <div className="flex items-start gap-1">
          <span className="truncate font-medium">{item.title}</span>
          {item.source === "recurring" && item.layer === "record" ? (
            <span className="ml-auto shrink-0 rounded bg-white/20 px-1 text-[9px]">
              定期
            </span>
          ) : null}
          {item.source === "apple" && item.layer === "record" ? (
            <span className="ml-auto shrink-0 rounded bg-white/20 px-1 text-[9px]">
              Apple
            </span>
          ) : null}
        </div>
      )}
      {!compact ? (
        <div className="truncate opacity-80">
          {formatMinutes(start)}
          {item.continuesBefore ? " ←" : ""}–{formatMinutes(end)}
          {item.continuesAfter ? " →" : ""}
        </div>
      ) : null}
      {planUnconfirmed ? (
        <span
          className="absolute bottom-0 right-0 rounded bg-amber-200 px-1 text-[8px] leading-tight text-amber-900"
          title="未確認の予定"
          data-testid="planner-plan-unconfirmed"
        >
          未確認
        </span>
      ) : null}
      {autoRecordPending ? (
        <span
          className="absolute bottom-0 right-0 rounded bg-amber-200 px-1 text-[8px] leading-tight text-amber-900"
          title="自動記録待ち"
          data-testid="planner-auto-record-pending"
        >
          待
        </span>
      ) : null}
      {canSkip ? (
        <button
          type="button"
          aria-label="やらなかった"
          className="absolute right-0 top-0 flex h-4 w-4 cursor-pointer items-center justify-center rounded bg-slate-900/70 text-[10px] text-white opacity-60 hover:opacity-100"
          onClick={(event) => {
            event.stopPropagation();
            onSkipRecurring?.(item.sourceRef!);
          }}
        >
          ×
        </button>
      ) : null}
      {dragEnabled ? (
        <div
          role="separator"
          aria-label="終了時刻を変更"
          data-testid="planner-resize-handle"
          className="absolute inset-x-0 bottom-0 h-1.5 cursor-ns-resize bg-slate-900/20 opacity-0 group-hover:opacity-100"
          onPointerDown={(event) => beginDrag(event, "resize")}
          onClick={(event) => event.stopPropagation()}
        />
      ) : null}
    </div>
  );
}

function Marker({
  item,
  rangeStart,
  index,
  onSelectProposal,
}: {
  item: GridItem;
  rangeStart: number;
  index: number;
  onSelectProposal: (proposalId: string) => void;
}) {
  const top = (((item.startMinutes ?? rangeStart) - rangeStart) / 60) * HOUR_HEIGHT;
  const isProposal = item.layer === "proposal" && item.proposalId;
  return (
    <button
      type="button"
      className={`absolute z-20 h-2.5 w-2.5 rotate-45 border ${
        isProposal
          ? "cursor-pointer border-purple-600 bg-purple-200"
          : "cursor-default border-slate-500 bg-white"
      }`}
      style={{ top: top - 5, left: 6 + index * 12 }}
      title={itemLabel(item)}
      aria-label={itemLabel(item)}
      data-testid="planner-time-marker"
      onClick={(event) => {
        event.stopPropagation();
        if (isProposal) onSelectProposal(item.proposalId!);
      }}
    />
  );
}

export default function WeekTimeGrid({
  timeline,
  weekStart,
  selectedDay,
  selectedEntryId,
  onSelectDay,
  onSelectEntry,
  onSelectProposal,
  onSelectAppleEvent,
  onCreateAt,
  onCreatePlanAt,
  onSkipRecurring,
  onMoveEntry,
  onResizeEntry,
  onDropTemplate,
}: {
  timeline: PlannerTimelineResponse;
  weekStart: Date;
  selectedDay: string | null;
  selectedEntryId: string | null;
  onSelectDay: (date: string) => void;
  onSelectEntry: (entryId: string, date: string) => void;
  onSelectProposal: (proposalId: string) => void;
  onSelectAppleEvent?: (sourceRef: string, date: string) => void;
  onCreateAt: (date: string, minutes: number) => void;
  onCreatePlanAt: (date: string, minutes: number) => void;
  onSkipRecurring?: (sourceRef: string) => void;
  onMoveEntry?: (
    entryId: string,
    date: string,
    startMinutes: number,
    endMinutes: number,
  ) => void;
  onResizeEntry?: (
    entryId: string,
    date: string,
    startMinutes: number,
    endMinutes: number,
  ) => void;
  onDropTemplate?: (
    date: string,
    minutes: number,
    templateId: string,
  ) => void;
}) {
  const [now, setNow] = useState(getJstNow);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(getJstNow()), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const days = useMemo(
    () => Array.from({ length: 7 }, (_, index) => addDays(isoDate(weekStart), index)),
    [weekStart],
  );
  const items = useMemo(() => toGridItems(timeline), [timeline]);
  const range = useMemo(() => computeVisibleRange(items), [items]);
  const totalsByDate = useMemo(() => {
    const map = new Map<string, { recorded: number; overlap: number }>();
    for (const total of timeline.daily_totals ?? []) {
      map.set(total.date, {
        recorded: total.recorded_minutes,
        overlap: total.overlap_minutes,
      });
    }
    return map;
  }, [timeline.daily_totals]);

  const height = ((range.endMinutes - range.startMinutes) / 60) * HOUR_HEIGHT;
  const weekKey = days[0];

  useEffect(() => {
    const container = scrollRef.current;
    if (!container) return;
    const todayIndex = days.indexOf(now.date);
    const target =
      todayIndex >= 0
        ? Math.max(range.startMinutes, now.minutes - 60)
        : range.startMinutes;
    const top = ((target - range.startMinutes) / 60) * HOUR_HEIGHT;
    container.scrollTop = Math.max(0, top);
    // Only re-scroll when the displayed week changes; the now line updates
    // independently every minute.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [weekKey, range.startMinutes]);

  const todayInWeek = days.includes(now.date);
  const nowInRange =
    now.minutes >= range.startMinutes && now.minutes <= range.endMinutes;

  const hourLabels = useMemo(() => {
    const labels: number[] = [];
    for (
      let minute = range.startMinutes;
      minute <= range.endMinutes;
      minute += 60
    ) {
      labels.push(minute);
    }
    return labels;
  }, [range.startMinutes, range.endMinutes]);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-x-auto bg-white">
      <div className="flex shrink-0 border-b border-slate-200" style={{ minWidth: 900 }}>
        <div
          className="shrink-0 border-r border-slate-200 bg-white"
          style={{ width: AXIS_WIDTH }}
        />
        {days.map((date, index) => {
          const total = totalsByDate.get(date);
          const isToday = date === now.date;
          const isSelected = date === selectedDay;
          return (
            <button
              type="button"
              key={date}
              onClick={() => onSelectDay(date)}
              aria-pressed={isSelected}
              className={`min-w-0 flex-1 cursor-pointer border-r border-slate-100 px-1 py-1 text-center text-xs last:border-r-0 ${
                isSelected ? "bg-slate-100" : "bg-white hover:bg-slate-50"
              }`}
            >
              <div
                className={`flex items-center justify-center gap-1 font-semibold ${
                  isToday ? "text-blue-700" : "text-slate-600"
                }`}
              >
                <span>{WEEKDAYS[index]}</span>
                <span
                  className={
                    isToday
                      ? "flex h-5 w-5 items-center justify-center rounded-full bg-blue-600 text-white"
                      : ""
                  }
                >
                  {Number(date.slice(8, 10))}
                </span>
              </div>
              <div className="mt-0.5 flex items-center justify-center gap-1 text-[10px] text-slate-500">
                {total && total.recorded > 0 ? (
                  <span>記録 {formatDuration(total.recorded)}</span>
                ) : (
                  <span className="text-slate-300">-</span>
                )}
                {total && total.overlap > 0 ? (
                  <span className="rounded bg-rose-100 px-1 text-rose-700">
                    重複
                  </span>
                ) : null}
              </div>
              {isToday && !nowInRange ? (
                <div className="text-[10px] text-rose-600">
                  現在 {formatMinutes(now.minutes)}
                </div>
              ) : null}
            </button>
          );
        })}
      </div>

      <div className="flex shrink-0 border-b border-slate-200" style={{ minWidth: 900 }}>
        <div
          className="flex shrink-0 items-start justify-end border-r border-slate-200 bg-white px-1 py-1 text-[10px] text-slate-400"
          style={{ width: AXIS_WIDTH }}
        >
          終日
        </div>
        {days.map((date) => {
          const allDay = itemsForDate(items, date).filter(
            (item) => item.kind === "all_day",
          );
          return (
            <div
              key={date}
              className={`min-h-[30px] max-h-24 min-w-0 flex-1 overflow-y-auto border-r border-slate-100 p-1 last:border-r-0 ${
                date === selectedDay ? "bg-slate-50" : "bg-white"
              }`}
            >
              <div className="flex flex-col gap-0.5">
                {allDay.map((item) => {
                  const isProposal = item.layer === "proposal" && item.proposalId;
                  return (
                    <button
                      type="button"
                      key={item.id}
                      className={`truncate rounded px-1 py-0.5 text-left text-[10px] ${chipClass(
                        item,
                      )} ${isProposal ? "cursor-pointer" : "cursor-default"}`}
                      title={item.title}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (isProposal) onSelectProposal(item.proposalId!);
                        else onSelectDay(date);
                      }}
                    >
                      {item.source === "recurring" ? "🔁 " : ""}
                      {item.title}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        <div className="relative flex" style={{ minWidth: 900 }}>
          <div
            className="sticky left-0 z-30 shrink-0 border-r border-slate-200 bg-white"
            style={{ width: AXIS_WIDTH, height }}
          >
            {hourLabels.map((minute) => (
              <div
                key={minute}
                className="absolute right-1 -translate-y-1/2 text-[10px] text-slate-400"
                style={{
                  top: ((minute - range.startMinutes) / 60) * HOUR_HEIGHT,
                }}
              >
                {formatMinutes(minute)}
              </div>
            ))}
          </div>
          {days.map((date) => {
            const dayItems = itemsForDate(items, date);
            const layers = [
              "context",
              "candidate",
              "plan",
              "pending",
              "proposal",
              "provisional",
              "record",
            ] as const;
            const markers = dayItems.filter((item) => item.kind === "marker");
            const isToday = date === now.date;
            const nowTop =
              ((now.minutes - range.startMinutes) / 60) * HOUR_HEIGHT;
            return (
              <div
                key={date}
                role="presentation"
                data-testid="planner-day-column"
                data-date={date}
                className={`relative min-w-0 flex-1 cursor-pointer border-r border-slate-100 last:border-r-0 ${
                  date === selectedDay ? "bg-slate-50/50" : "bg-white"
                }`}
                style={{
                  height,
                  backgroundImage:
                    "repeating-linear-gradient(to bottom, rgba(148,163,184,0.28) 0px, rgba(148,163,184,0.28) 1px, transparent 1px, transparent 16px), repeating-linear-gradient(to bottom, rgba(100,116,139,0.28) 0px, rgba(100,116,139,0.28) 1px, transparent 1px, transparent 64px)",
                }}
                onClick={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  const y = event.clientY - rect.top;
                  const minutes = snapMinutes(
                    range.startMinutes + (y / HOUR_HEIGHT) * 60,
                  );
                  const bounded = Math.max(
                    range.startMinutes,
                    Math.min(range.endMinutes, minutes),
                  );
                  const isFuture =
                    date > now.date ||
                    (date === now.date && bounded > now.minutes);
                  if (isFuture) onCreatePlanAt(date, bounded);
                  else onCreateAt(date, bounded);
                }}
                onDragOver={(event) => {
                  if (
                    event.dataTransfer.types.includes(
                      "application/x-planner-template",
                    )
                  ) {
                    event.preventDefault();
                  }
                }}
                onDrop={(event) => {
                  const templateId = event.dataTransfer.getData(
                    "application/x-planner-template",
                  );
                  if (!templateId) return;
                  event.preventDefault();
                  const rect = event.currentTarget.getBoundingClientRect();
                  const y = event.clientY - rect.top;
                  const minutes = snapMinutes(
                    range.startMinutes + (y / HOUR_HEIGHT) * 60,
                  );
                  const bounded = Math.max(
                    range.startMinutes,
                    Math.min(range.endMinutes, minutes),
                  );
                  onDropTemplate?.(date, bounded, templateId);
                }}
              >
                {layers.map((layer) => {
                  const blocks = computeOverlapLayout(
                    dayItems.filter(
                      (item) => item.layer === layer && item.kind === "block",
                    ),
                  );
                  return blocks.map((item) => (
                    <TimeBlock
                      key={`${item.id}-${item.column}`}
                      item={item}
                      rangeStart={range.startMinutes}
                      containerHeight={height}
                      nowDate={now.date}
                      nowMinutes={now.minutes}
                      selected={Boolean(
                        item.entryId && item.entryId === selectedEntryId,
                      )}
                      onSelectDay={onSelectDay}
                      onSelectEntry={onSelectEntry}
                      onSelectProposal={onSelectProposal}
                      onSelectAppleEvent={onSelectAppleEvent}
                      onSkipRecurring={onSkipRecurring}
                      onMoveEntry={onMoveEntry}
                      onResizeEntry={onResizeEntry}
                    />
                  ));
                })}
                {markers.map((item, index) => (
                  <Marker
                    key={item.id}
                    item={item}
                    rangeStart={range.startMinutes}
                    index={index}
                    onSelectProposal={onSelectProposal}
                  />
                ))}
                {isToday && nowInRange ? (
                  <div
                    className="pointer-events-none absolute inset-x-0 z-40 border-t-2 border-rose-600"
                    style={{ top: nowTop }}
                    data-testid="planner-now-line"
                  >
                    <span className="absolute -left-0 -top-2 h-3 w-3 rounded-full bg-rose-600" />
                    <span className="absolute -top-4 left-1 rounded bg-rose-600 px-1 text-[9px] font-medium text-white">
                      {formatMinutes(now.minutes)}
                    </span>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      {range.expanded ? (
        <div className="shrink-0 border-t border-slate-200 bg-slate-50 px-2 py-1 text-[10px] text-slate-500">
          表示範囲: {formatMinutes(range.startMinutes)}–{formatMinutes(range.endMinutes)}
        </div>
      ) : null}
    </div>
  );
}
