import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import type { PlannerTimelineResponse } from "../../api/types";
import WeekTimeGrid from "./WeekTimeGrid";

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
        category_id: "c01",
        category_color: "#2563eb",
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
        onCreatePlanAt={vi.fn()}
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
        onCreatePlanAt={vi.fn()}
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
        onCreatePlanAt={vi.fn()}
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

describe("WeekTimeGrid plans and dragging", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-11-22T00:30:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("creates a plan when a future slot is clicked", () => {
    const onCreateAt = vi.fn();
    const onCreatePlanAt = vi.fn();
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
        onCreatePlanAt={onCreatePlanAt}
      />,
    );

    const column = screen
      .getAllByTestId("planner-day-column")
      .find((element) => element.getAttribute("data-date") === "2026-11-22");
    expect(column).toBeDefined();
    fireEvent.click(column!, { clientY: 192 });

    expect(onCreatePlanAt).toHaveBeenCalledWith("2026-11-22", 11 * 60);
    expect(onCreateAt).not.toHaveBeenCalled();
  });

  it("renders an ended plan with an unconfirmed badge", () => {
    const timeline = emptyTimeline();
    timeline.time_plans = [
      {
        plan_id: "ptp_1",
        plan_date: "2026-11-21",
        start_at: "2026-11-21T14:00:00+09:00",
        end_at: "2026-11-21T15:00:00+09:00",
        title: "開発予定",
        category: "開発",
        category_id: "c01",
        category_color: "#2563eb",
        note: null,
        status: "planned",
        record_entry_id: null,
        created_at: "2026-11-21T09:00:00+09:00",
        updated_at: "2026-11-21T09:00:00+09:00",
      },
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
        onCreatePlanAt={vi.fn()}
      />,
    );
    expect(screen.getByTestId("planner-plan-unconfirmed")).toBeInTheDocument();
  });

  it("moves a recorded block by a 5-minute snapped drag", () => {
    const timeline = emptyTimeline();
    timeline.time_entries = [
      {
        entry_id: "pte_1",
        entry_date: "2026-11-21",
        start_at: "2026-11-21T09:00:00+09:00",
        end_at: "2026-11-21T10:00:00+09:00",
        title: "開発",
        category: "開発",
        category_id: "c01",
        category_color: "#2563eb",
        note: null,
        source: "manual",
        source_ref: null,
        status: "recorded",
        created_at: "2026-11-21T09:00:00+09:00",
        updated_at: "2026-11-21T09:00:00+09:00",
      },
    ];
    const onMoveEntry = vi.fn();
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
        onCreatePlanAt={vi.fn()}
        onMoveEntry={onMoveEntry}
        onResizeEntry={vi.fn()}
      />,
    );

    const block = screen.getByTestId("planner-time-block");
    fireEvent.pointerDown(block, { button: 0, clientY: 100 });
    fireEvent.pointerMove(window, { clientY: 132 });
    fireEvent.pointerUp(window, { clientY: 132 });

    expect(onMoveEntry).toHaveBeenCalledWith(
      "pte_1",
      "2026-11-21",
      9 * 60 + 30,
      10 * 60 + 30,
    );
  });
});
