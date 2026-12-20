import { describe, expect, it } from "vitest";
import type { PlannerTimelineResponse } from "../../api/types";
import {
  addDays,
  combineDateAndTime,
  computeOverlapLayout,
  contrastText,
  computeVisibleRange,
  formatDuration,
  formatMinutes,
  getJstNow,
  isRecordEndTooFarInFuture,
  parseJstDateTime,
  snapMinutes,
  snapMinutesDown,
  toGridItems,
} from "./timeGrid";

function emptyTimeline(): PlannerTimelineResponse {
  return {
    categories: [],
    apple_events: [],
    apple_reminders: [],
    apple_error: null,
    recurring_events: [],
    inbox_pending: [],
    ai_proposals: [],
    activity_candidates: [],
    provisional_activities: [],
    time_entries: [],
    daily_totals: [],
    time_templates: [],
    time_plans: [],
  };
}

describe("timeGrid", () => {
  it("parses JST datetimes and date-only values", () => {
    expect(parseJstDateTime("2026-11-22T09:30:00+09:00")).toEqual({
      date: "2026-11-22",
      minutes: 570,
      dateOnly: false,
    });
    expect(parseJstDateTime("2026-11-22T09:30:00")).toEqual({
      date: "2026-11-22",
      minutes: 570,
      dateOnly: false,
    });
    expect(parseJstDateTime("2026-11-22")).toEqual({
      date: "2026-11-22",
      minutes: 0,
      dateOnly: true,
    });
    expect(parseJstDateTime(null)).toBeNull();
  });

  it("converts a UTC datetime to the JST wall clock", () => {
    expect(parseJstDateTime("2026-11-22T00:30:00Z")).toEqual({
      date: "2026-11-22",
      minutes: 570,
      dateOnly: false,
    });
  });

  it("selects readable text colour for category backgrounds", () => {
    expect(contrastText("#ffffff")).toBe("#111827");
    expect(contrastText("#000000")).toBe("#ffffff");
    expect(contrastText("#2563eb")).toBe("#ffffff");
  });

  it("adds days without local timezone drift", () => {
    expect(addDays("2026-03-08", 1)).toBe("2026-03-09");
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  });

  it("splits a cross-midnight block at JST 00:00", () => {
    const timeline = emptyTimeline();
    timeline.time_entries = [
      {
        entry_id: "pte_1",
        entry_date: "2026-11-22",
        start_at: "2026-11-22T23:30:00+09:00",
        end_at: "2026-11-23T00:30:00+09:00",
        title: "夜間作業",
        category: "開発",
        category_id: "c01",
        category_color: "#2563eb",
        note: null,
        source: "manual",
        source_ref: null,
        status: "recorded",
        created_at: "2026-11-22T23:30:00+09:00",
        updated_at: "2026-11-22T23:30:00+09:00",
      },
    ];
    const items = toGridItems(timeline).filter((item) => item.kind === "block");
    expect(items).toHaveLength(2);
    expect(items[0]).toMatchObject({
      date: "2026-11-22",
      startMinutes: 23 * 60 + 30,
      endMinutes: 24 * 60,
      continuesAfter: true,
    });
    expect(items[1]).toMatchObject({
      date: "2026-11-23",
      startMinutes: 0,
      endMinutes: 30,
      continuesBefore: true,
    });
  });

  it("uses a marker for an item without an end time", () => {
    const timeline = emptyTimeline();
    timeline.apple_events = [
      {
        title: "終了なし",
        start_time: "2026-11-22T14:00:00+09:00",
        end_time: null,
        location: null,
        all_day: false,
        source: "apple",
        source_ref: "apple:test",
        status: "planned",
        entry_id: null,
      },
    ];
    const items = toGridItems(timeline);
    expect(items[0]).toMatchObject({
      kind: "marker",
      startMinutes: 14 * 60,
      endMinutes: 14 * 60,
    });
  });

  it("skips Apple events that were already confirmed", () => {
    const timeline = emptyTimeline();
    timeline.apple_events = [
      {
        title: "記録済み",
        start_time: "2026-11-22T14:00:00+09:00",
        end_time: "2026-11-22T15:00:00+09:00",
        location: null,
        all_day: false,
        source: "apple",
        source_ref: "apple:recorded",
        status: "recorded",
        entry_id: "pte_recorded",
      },
    ];
    expect(toGridItems(timeline)).toHaveLength(0);
  });

  it("shows a multi-day all-day event on every date", () => {
    const timeline = emptyTimeline();
    timeline.apple_events = [
      {
        title: "旅行",
        start_time: "2026-11-22",
        end_time: "2026-11-24",
        location: null,
        all_day: true,
        source: "apple",
        source_ref: "apple:test",
        status: "planned",
        entry_id: null,
      },
    ];
    const items = toGridItems(timeline);
    expect(items.map((item) => item.date)).toEqual([
      "2026-11-22",
      "2026-11-23",
      "2026-11-24",
    ]);
    expect(items.every((item) => item.kind === "all_day")).toBe(true);
  });

  it("lays out overlapping blocks in columns and resets after a gap", () => {
    const timeline = emptyTimeline();
    const base = {
      entry_date: "2026-11-22",
      title: "作業",
      category: "開発",
      category_id: "c01",
      category_color: "#2563eb",
      note: null,
      source: "manual" as const,
      source_ref: null,
      status: "recorded" as const,
      created_at: "2026-11-22T00:00:00+09:00",
      updated_at: "2026-11-22T00:00:00+09:00",
    };
    timeline.time_entries = [
      {
        ...base,
        entry_id: "a",
        start_at: "2026-11-22T09:00:00+09:00",
        end_at: "2026-11-22T10:00:00+09:00",
      },
      {
        ...base,
        entry_id: "b",
        start_at: "2026-11-22T09:15:00+09:00",
        end_at: "2026-11-22T10:15:00+09:00",
      },
      {
        ...base,
        entry_id: "c",
        start_at: "2026-11-22T09:30:00+09:00",
        end_at: "2026-11-22T10:30:00+09:00",
      },
      {
        ...base,
        entry_id: "d",
        start_at: "2026-11-22T11:00:00+09:00",
        end_at: "2026-11-22T12:00:00+09:00",
      },
    ];
    const items = toGridItems(timeline);
    const layout = computeOverlapLayout(items);
    const byId = new Map(layout.map((item) => [item.entryId, item]));
    expect(byId.get("a")?.columnCount).toBe(3);
    expect(byId.get("b")?.columnCount).toBe(3);
    expect(byId.get("c")?.columnCount).toBe(3);
    expect(byId.get("d")?.columnCount).toBe(1);
  });

  it("expands the visible range for early or late items", () => {
    const timeline = emptyTimeline();
    timeline.apple_events = [
      {
        title: "早朝",
        start_time: "2026-11-22T07:15:00+09:00",
        end_time: "2026-11-22T08:15:00+09:00",
        location: null,
        all_day: false,
        source: "apple",
        source_ref: "apple:test",
        status: "planned",
        entry_id: null,
      },
    ];
    const range = computeVisibleRange(toGridItems(timeline));
    expect(range.startMinutes).toBe(7 * 60);
    expect(range.endMinutes).toBe(24 * 60);
    expect(range.expanded).toBe(true);
  });

  it("formats and snaps durations", () => {
    expect(snapMinutes(9 * 60 + 2)).toBe(9 * 60);
    expect(snapMinutes(9 * 60 + 3)).toBe(9 * 60 + 5);
    expect(snapMinutesDown(9 * 60 + 2)).toBe(9 * 60);
    expect(snapMinutesDown(9 * 60 + 3)).toBe(9 * 60);
    expect(snapMinutesDown(9 * 60 + 5)).toBe(9 * 60 + 5);
    expect(formatMinutes(9 * 60 + 5)).toBe("09:05");
    expect(formatMinutes(24 * 60)).toBe("24:00");
    expect(formatDuration(90)).toBe("1h30m");
    expect(formatDuration(45)).toBe("45m");
  });

  it("allows record ends inside the five-minute future tolerance", () => {
    const now = Date.parse("2026-11-24T12:00:00+09:00");
    expect(isRecordEndTooFarInFuture("2026-11-24T11:59:00+09:00", now)).toBe(
      false,
    );
    expect(isRecordEndTooFarInFuture("2026-11-24T12:04:59+09:00", now)).toBe(
      false,
    );
    expect(isRecordEndTooFarInFuture("2026-11-24T12:05:00+09:00", now)).toBe(
      false,
    );
    expect(isRecordEndTooFarInFuture("2026-11-24T12:05:01+09:00", now)).toBe(
      true,
    );
    expect(isRecordEndTooFarInFuture("2026-11-25T09:00:00+09:00", now)).toBe(
      true,
    );
  });

  it("uses the JST clock for the current time", () => {
    const now = getJstNow(new Date("2026-11-22T00:30:00Z"));
    expect(now).toEqual({ date: "2026-11-22", minutes: 9 * 60 + 30 });
  });

  it("combines a date and time with an optional end-of-day midnight", () => {
    expect(combineDateAndTime("2026-11-22", "09:30")).toBe(
      "2026-11-22T09:30:00+09:00",
    );
    expect(
      combineDateAndTime("2026-11-22", "00:00", {
        endOfDayIfMidnight: true,
      }),
    ).toBe("2026-11-23T00:00:00+09:00");
  });
});

describe("recurring grid items", () => {
  const occurrence = {
    title: "礼拝",
    date: "2026-11-22",
    category: 2,
    source: "recurring",
    rule_id: "worship",
    source_ref: "worship:2026-11-22",
    status: "planned" as const,
    start_time: "2026-11-22T14:00:00+09:00",
    end_time: "2026-11-22T15:00:00+09:00",
    all_day: false,
  };

  it("renders a planned occurrence as context", () => {
    const timeline = emptyTimeline();
    timeline.recurring_events = [occurrence];
    const items = toGridItems(timeline);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      layer: "context",
      source: "recurring",
      status: "planned",
      kind: "block",
    });
  });

  it("does not duplicate a recorded occurrence that has a time entry", () => {
    const timeline = emptyTimeline();
    timeline.recurring_events = [{ ...occurrence, status: "recorded" }];
    timeline.time_entries = [
      {
        entry_id: "pte_r",
        entry_date: "2026-11-22",
        start_at: "2026-11-22T14:00:00+09:00",
        end_at: "2026-11-22T15:00:00+09:00",
        title: "礼拝",
        category: null,
        category_id: null,
        category_color: null,
        note: null,
        source: "recurring",
        source_ref: "worship:2026-11-22",
        status: "recorded",
        created_at: "2026-11-22T14:00:00+09:00",
        updated_at: "2026-11-22T14:00:00+09:00",
      },
    ];
    const items = toGridItems(timeline);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ layer: "record", entryId: "pte_r" });
  });

  it("keeps a recorded occurrence visible when its entry is missing", () => {
    const timeline = emptyTimeline();
    timeline.recurring_events = [{ ...occurrence, status: "recorded" }];
    const items = toGridItems(timeline);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      layer: "context",
      source: "recurring",
      status: "planned",
    });
  });

  it("hides a skipped occurrence", () => {
    const timeline = emptyTimeline();
    timeline.recurring_events = [{ ...occurrence, status: "skipped" }];
    expect(toGridItems(timeline)).toEqual([]);
  });
});

describe("activity candidate grid items", () => {
  it("renders a provisional activity as a non-confirmable provisional block", () => {
    const timeline = emptyTimeline();
    timeline.provisional_activities = [
      {
        segment_id: "seg_provisional_1",
        date: "2026-11-22",
        start_at: "2026-11-22T09:00:00+09:00",
        end_at: "2026-11-22T09:20:00+09:00",
        duration_minutes: 20,
        label: "Editor",
        app_name: "CuriousApp",
      },
    ];
    const items = toGridItems(timeline);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      id: "provisional-seg_provisional_1",
      layer: "provisional",
      source: "activity",
      status: "provisional",
      kind: "block",
      startMinutes: 9 * 60,
      endMinutes: 9 * 60 + 20,
    });
    expect(items[0].candidateId).toBeUndefined();
  });


  it("renders a candidate as a dashed candidate block", () => {
    const timeline = emptyTimeline();
    timeline.activity_candidates = [
      {
        candidate_id: "act_2026-11-22_0900_abcd1234",
        date: "2026-11-22",
        title: "開発",
        category: "開発",
        category_id: "c01",
        category_color: "#2563eb",
        start_at: "2026-11-22T09:00:00+09:00",
        end_at: "2026-11-22T10:00:00+09:00",
        duration_minutes: 60,
        sample_count: 4,
        summary: "実装",
        keywords: [],
      },
    ];
    const items = toGridItems(timeline);
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      layer: "candidate",
      source: "activity",
      kind: "block",
      startMinutes: 9 * 60,
      endMinutes: 10 * 60,
      candidateId: "act_2026-11-22_0900_abcd1234",
    });
  });
});
