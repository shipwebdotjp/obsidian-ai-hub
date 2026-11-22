import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import type { PlannerTimelineResponse } from "../../api/types";
import WeekTimeGrid from "./WeekTimeGrid";

function emptyTimeline(): PlannerTimelineResponse {
  return {
    apple_events: [],
    apple_reminders: [],
    apple_error: null,
    recurring_events: [],
    inbox_pending: [],
    ai_proposals: [],
    time_entries: [],
    daily_totals: [],
  };
}

function weekStart(): Date {
  return new Date(2026, 10, 16);
}

describe("WeekTimeGrid", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-11-22T00:30:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("positions a block from its JST time and draws the now line", () => {
    const timeline = emptyTimeline();
    timeline.time_entries = [
      {
        entry_id: "pte_1",
        entry_date: "2026-11-22",
        start_at: "2026-11-22T09:00:00+09:00",
        end_at: "2026-11-22T10:00:00+09:00",
        title: "開発",
        category: "開発",
        note: null,
        source: "manual",
        source_ref: null,
        status: "recorded",
        created_at: "2026-11-22T09:00:00+09:00",
        updated_at: "2026-11-22T09:00:00+09:00",
      },
    ];
    timeline.daily_totals = [
      { date: "2026-11-22", recorded_minutes: 60, overlap_minutes: 0 },
    ];
    render(
      <WeekTimeGrid
        timeline={timeline}
        weekStart={weekStart()}
        selectedDay={null}
        selectedEntryId={null}
        onSelectDay={vi.fn()}
        onSelectEntry={vi.fn()}
        onSelectProposal={vi.fn()}
        onCreateAt={vi.fn()}
      />,
    );

    const block = screen.getByTestId("planner-time-block");
    expect(block.style.top).toBe("64px");
    expect(block.style.height).toBe("64px");
    expect(screen.getByTestId("planner-now-line")).toBeInTheDocument();
  });

  it("calls onCreateAt with a 5-minute snapped time", () => {
    const onCreateAt = vi.fn();
    render(
      <WeekTimeGrid
        timeline={emptyTimeline()}
        weekStart={weekStart()}
        selectedDay={null}
        selectedEntryId={null}
        onSelectDay={vi.fn()}
        onSelectEntry={vi.fn()}
        onSelectProposal={vi.fn()}
        onCreateAt={onCreateAt}
      />,
    );

    const column = screen
      .getAllByTestId("planner-day-column")
      .find((element) => element.getAttribute("data-date") === "2026-11-18");
    expect(column).toBeDefined();
    fireEvent.click(column!, { clientY: 67 });

    expect(onCreateAt).toHaveBeenCalledWith("2026-11-18", 9 * 60 + 5);
  });
});

describe("WeekTimeGrid recurring auto-record badge", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-11-22T00:30:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  const occurrence = {
    title: "定例",
    date: "2026-11-21",
    category: 2,
    source: "recurring",
    rule_id: "rule",
    source_ref: "rule:2026-11-21",
    status: "planned" as const,
    start_time: "2026-11-21T14:00:00+09:00",
    end_time: "2026-11-21T15:00:00+09:00",
    all_day: false,
  };

  function renderWith(autoRecord: boolean) {
    const timeline = emptyTimeline();
    timeline.recurring_events = [{ ...occurrence, auto_record: autoRecord }];
    return render(
      <WeekTimeGrid
        timeline={timeline}
        weekStart={weekStart()}
        selectedDay={null}
        selectedEntryId={null}
        onSelectDay={vi.fn()}
        onSelectEntry={vi.fn()}
        onSelectProposal={vi.fn()}
        onCreateAt={vi.fn()}
      />,
    );
  }

  it("shows the pending badge for an auto-recordable past occurrence", () => {
    renderWith(true);
    expect(
      screen.getByTestId("planner-auto-record-pending"),
    ).toBeInTheDocument();
  });

  it("does not show the pending badge when auto-record is disabled", () => {
    renderWith(false);
    expect(
      screen.queryByTestId("planner-auto-record-pending"),
    ).not.toBeInTheDocument();
  });
});
