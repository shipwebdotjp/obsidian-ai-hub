import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import type { PlannerCategory, PlannerTimeEntry } from "../../api/types";
import DayLogPanel from "./DayLogPanel";

const CATEGORIES: PlannerCategory[] = [
  {
    category_id: "c01",
    name: "開発",
    color: "#2563eb",
    description: null,
    sort_order: 10,
    activity_enabled: true,
    is_fallback: false,
    archived: false,
    created_at: "2020-01-01T00:00:00+09:00",
    updated_at: "2020-01-01T00:00:00+09:00",
  },
  {
    category_id: "c02",
    name: "調査・リサーチ",
    color: "#0891b2",
    description: null,
    sort_order: 20,
    activity_enabled: true,
    is_fallback: false,
    archived: false,
    created_at: "2020-01-01T00:00:00+09:00",
    updated_at: "2020-01-01T00:00:00+09:00",
  },
  {
    category_id: "c09",
    name: "睡眠・昼寝",
    color: "#0369a1",
    description: null,
    sort_order: 90,
    activity_enabled: false,
    is_fallback: false,
    archived: false,
    created_at: "2020-01-01T00:00:00+09:00",
    updated_at: "2020-01-01T00:00:00+09:00",
  },
];

function makeEntry(overrides: Partial<PlannerTimeEntry> = {}): PlannerTimeEntry {
  return {
    entry_id: "pte_1",
    entry_date: "2020-01-01",
    start_at: "2020-01-01T09:00:00+09:00",
    end_at: "2020-01-01T10:00:00+09:00",
    title: "開発",
    category_id: "c01",
    category: "開発",
    category_color: "#2563eb",
    note: null,
    source: "manual",
    source_ref: null,
    status: "recorded",
    created_at: "2020-01-01T09:00:00+09:00",
    updated_at: "2020-01-01T09:00:00+09:00",
    ...overrides,
  };
}

function renderPanel(
  overrides: Partial<ComponentProps<typeof DayLogPanel>> = {},
) {
  const props = {
    date: "2020-01-01",
    entries: [],
    candidates: [],
    plans: [],
    categories: CATEGORIES,
    total: null,
    busy: false,
    initialCreateMinutes: null,
    initialPlanMinutes: null,
    createRequestKey: 0,
    planRequestKey: 0,
    appleEvent: null,
    appleRequestKey: 0,
    selectedEntryId: null,
    onCreate: vi.fn().mockResolvedValue(undefined),
    onUpdate: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
    onSkip: vi.fn().mockResolvedValue(undefined),
    onConfirmCandidate: vi.fn().mockResolvedValue(undefined),
    onDismissCandidate: vi.fn().mockResolvedValue(undefined),
    onConfirmApple: vi.fn().mockResolvedValue(undefined),
    onCreatePlan: vi.fn().mockResolvedValue(undefined),
    onUpdatePlan: vi.fn().mockResolvedValue(undefined),
    onConfirmPlan: vi.fn().mockResolvedValue(undefined),
    onSkipPlan: vi.fn().mockResolvedValue(undefined),
    onDeletePlan: vi.fn().mockResolvedValue(undefined),
    onSelectEntry: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  const view = render(<DayLogPanel {...props} />);
  return { ...view, props };
}

describe("DayLogPanel", () => {
  it("renders entries and marks the selected row", () => {
    renderPanel({
      entries: [makeEntry()],
      selectedEntryId: "pte_1",
      total: { date: "2020-01-01", recorded_minutes: 60, overlap_minutes: 0 },
    });
    const rows = screen.getAllByTestId("planner-log-row");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute("data-selected", "true");
  });

  it("creates a manual entry from the form", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel();

    await user.click(screen.getByTestId("planner-add-entry"));
    await user.type(screen.getByLabelText("タイトル"), "調査");
    await user.selectOptions(screen.getByLabelText("カテゴリ"), "調査・リサーチ");
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onCreate).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreate).toHaveBeenCalledWith({
      title: "調査",
      category_id: "c02",
      start_at: "2020-01-01T09:00:00+09:00",
      end_at: "2020-01-01T09:30:00+09:00",
      note: null,
    });
  });

  it("updates an existing entry", async () => {
    const user = userEvent.setup();
    const entry = makeEntry();
    const { props } = renderPanel({ entries: [entry] });

    await user.click(screen.getByRole("button", { name: "編集" }));
    const title = screen.getByLabelText("タイトル");
    await user.clear(title);
    await user.type(title, "開発2");
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onUpdate).toHaveBeenCalledTimes(1);
    });
    expect(props.onUpdate).toHaveBeenCalledWith(
      entry.entry_id,
      expect.objectContaining({
        title: "開発2",
        start_at: entry.start_at,
        end_at: entry.end_at,
      }),
    );
  });

  it("saves a record ending a few minutes in the future", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2099-01-01T09:00:00+09:00"));
    try {
      const user = userEvent.setup();
      const { props } = renderPanel({ date: "2099-01-01" });
      await user.click(screen.getByTestId("planner-add-entry"));
      await user.type(screen.getByLabelText("タイトル"), "直後の記録");
      const end = screen.getByLabelText("終了時刻");
      await user.clear(end);
      await user.type(end, "09:04");
      await user.click(screen.getByTestId("planner-save-entry"));

      await waitFor(() => {
        expect(props.onCreate).toHaveBeenCalledTimes(1);
      });
      expect(props.onCreate).toHaveBeenCalledWith(
        expect.objectContaining({
          title: "直後の記録",
          end_at: "2099-01-01T09:04:00+09:00",
        }),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("saves with Cmd+Enter from the memo field and ignores plain Enter or IME", async () => {
    const user = userEvent.setup();
    const entry = makeEntry();
    const { props } = renderPanel({ entries: [entry] });

    await user.click(screen.getByRole("button", { name: "編集" }));
    const title = screen.getByLabelText("タイトル");
    await user.clear(title);
    await user.type(title, "ショートカット");

    const memo = screen.getByLabelText("メモ");
    fireEvent.keyDown(memo, { key: "Enter" });
    fireEvent.keyDown(memo, { key: "Enter", metaKey: true, keyCode: 229 });
    expect(props.onUpdate).not.toHaveBeenCalled();

    fireEvent.keyDown(memo, { key: "Enter", metaKey: true });
    await waitFor(() => {
      expect(props.onUpdate).toHaveBeenCalledTimes(1);
    });
    expect(props.onUpdate).toHaveBeenCalledWith(
      entry.entry_id,
      expect.objectContaining({ title: "ショートカット" }),
    );
  });

  it("deletes a manual entry and skips a recurring entry", async () => {
    const user = userEvent.setup();
    const manual = makeEntry();
    const first = renderPanel({ entries: [manual] });
    await user.click(screen.getByRole("button", { name: "削除" }));
    expect(first.props.onDelete).toHaveBeenCalledWith(manual);
    first.unmount();

    const recurring = makeEntry({
      entry_id: "pte_2",
      source: "recurring",
      source_ref: "weekly:2020-01-01",
      title: "定例",
    });
    const second = renderPanel({ entries: [recurring] });
    await user.click(screen.getByRole("button", { name: "やらなかった" }));
    expect(second.props.onSkip).toHaveBeenCalledWith(recurring);
  });

  it("shows an overlap warning before saving", async () => {
    const user = userEvent.setup();
    renderPanel({
      entries: [
        makeEntry({
          entry_id: "pte_existing",
          start_at: "2020-01-01T09:00:00+09:00",
          end_at: "2020-01-01T10:00:00+09:00",
        }),
      ],
    });
    await user.click(screen.getByTestId("planner-add-entry"));
    expect(screen.getByTestId("planner-overlap-warning")).toBeInTheDocument();
  });

  it("disables creation for a future date", () => {
    renderPanel({ date: "2099-01-01" });
    expect(screen.getByTestId("planner-add-entry")).toBeDisabled();
  });

  it("does not show a row for another day", () => {
    renderPanel({
      entries: [
        makeEntry({
          entry_date: "2020-01-02",
          start_at: "2020-01-02T09:00:00+09:00",
          end_at: "2020-01-02T10:00:00+09:00",
        }),
      ],
    });
    expect(screen.queryByTestId("planner-log-row")).not.toBeInTheDocument();
  });

  it("saves a cross-midnight record when the next-day box is checked", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel();

    await user.click(screen.getByTestId("planner-add-entry"));
    await user.type(screen.getByLabelText("タイトル"), "睡眠・昼寝");
    const start = screen.getByLabelText("開始時刻");
    await user.clear(start);
    await user.type(start, "23:00");
    const end = screen.getByLabelText("終了時刻");
    await user.clear(end);
    await user.type(end, "07:00");
    await user.click(screen.getByLabelText("終了は翌日"));
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onCreate).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "睡眠・昼寝",
        start_at: "2020-01-01T23:00:00+09:00",
        end_at: "2020-01-02T07:00:00+09:00",
      }),
    );
  });

  it("keeps an exact-midnight quick duration as the end of the day", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel();
    await user.click(screen.getByTestId("planner-add-entry"));
    await user.type(screen.getByLabelText("タイトル"), "深夜");
    const start = screen.getByLabelText("開始時刻");
    await user.clear(start);
    await user.type(start, "23:30");
    await user.click(screen.getByRole("button", { name: "30分" }));
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onCreate).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        start_at: "2020-01-01T23:30:00+09:00",
        end_at: "2020-01-02T00:00:00+09:00",
      }),
    );
  });

  it("shows the next-day segment of a cross-midnight record", () => {
    renderPanel({
      date: "2020-01-02",
      entries: [
        makeEntry({
          entry_date: "2020-01-01",
          start_at: "2020-01-01T23:00:00+09:00",
          end_at: "2020-01-02T07:00:00+09:00",
          title: "睡眠・昼寝",
          category: "睡眠・昼寝",
        }),
      ],
    });
    expect(screen.getByText("00:00–07:00")).toBeInTheDocument();
    expect(screen.getByText("前日から")).toBeInTheDocument();
  });

  it("edits the full cross-midnight record from the next-day row", async () => {
    const user = userEvent.setup();
    const entry = makeEntry({
      entry_date: "2020-01-01",
      start_at: "2020-01-01T23:00:00+09:00",
      end_at: "2020-01-02T07:00:00+09:00",
      title: "睡眠・昼寝",
      category: "睡眠・昼寝",
    });
    const { props } = renderPanel({ date: "2020-01-02", entries: [entry] });
    await user.click(screen.getByRole("button", { name: "編集" }));
    expect(props.onSelectEntry).toHaveBeenCalledWith(entry.entry_id);
    expect(screen.getByLabelText("タイトル")).toHaveValue("睡眠・昼寝");
    expect(screen.getByLabelText("終了は翌日")).toBeChecked();

    await user.click(screen.getByTestId("planner-save-entry"));
    await waitFor(() => {
      expect(props.onUpdate).toHaveBeenCalledTimes(1);
    });
    expect(props.onUpdate).toHaveBeenCalledWith(
      entry.entry_id,
      expect.objectContaining({
        start_at: "2020-01-01T23:00:00+09:00",
        end_at: "2020-01-02T07:00:00+09:00",
      }),
    );
  });

  it("confirms an Apple event with an editable cross-midnight range", async () => {
    const user = userEvent.setup();
    const appleEvent = {
      title: "夜の予定",
      start_time: "2020-01-01T23:00:00+09:00",
      end_time: "2020-01-02T07:00:00+09:00",
      location: null,
      all_day: false,
      source: "apple",
      source_ref: "apple:event-1",
      status: "planned" as const,
      entry_id: null,
    };
    const { props } = renderPanel({
      appleEvent,
      appleRequestKey: 1,
    });

    expect(screen.getByDisplayValue("夜の予定")).toBeInTheDocument();
    expect(screen.getByLabelText("終了は翌日")).toBeChecked();
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onConfirmApple).toHaveBeenCalledTimes(1);
    });
    expect(props.onConfirmApple).toHaveBeenCalledWith(
      "apple:event-1",
      expect.objectContaining({
        source_ref: "apple:event-1",
        title: "夜の予定",
        start_at: "2020-01-01T23:00:00+09:00",
        end_at: "2020-01-02T07:00:00+09:00",
      }),
    );
  });
});

describe("DayLogPanel activity candidates", () => {
  it("renders an in-progress provisional activity without confirm controls", () => {
    renderPanel({
      provisionalActivities: [
        {
          segment_id: "seg_provisional_1",
          date: "2020-01-01",
          start_at: "2020-01-01T09:00:00+09:00",
          end_at: "2020-01-01T09:20:00+09:00",
          duration_minutes: 20,
          label: "Editor",
          app_name: "CuriousApp",
        },
      ],
    });
    expect(screen.getByTestId("planner-provisional-row")).toBeInTheDocument();
    expect(screen.getByText(/CuriousApp/)).toBeInTheDocument();
    expect(screen.queryByTestId("planner-candidate-row")).not.toBeInTheDocument();
  });

  const candidate = {
    candidate_id: "act_2020-01-01_0900_abcd1234",
    date: "2020-01-01",
    title: "開発",
    category_id: "c01",
    category: "開発",
    category_color: "#2563eb",
    start_at: "2020-01-01T09:00:00+09:00",
    end_at: "2020-01-01T10:00:00+09:00",
    duration_minutes: 60,
    sample_count: 4,
    summary: "エディタで実装",
    keywords: [],
  };

  it("shows candidates and dismisses one", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ candidates: [candidate] });
    expect(screen.getByTestId("planner-candidate-row")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "違う" }));
    expect(props.onDismissCandidate).toHaveBeenCalledWith(candidate);
  });

  it("shows candidate status, concurrent activities and evidence", () => {
    renderPanel({
      candidates: [
        {
          ...candidate,
          status: "unknown_conflict",
          confidence: "low",
          concurrent_activities: [
            {
              object: "tablet",
              label: "タブレット操作",
              state: "in_use",
              source: "camera_facts",
              observed_at: "2020-01-01T09:10:00+09:00",
            },
          ],
          background_info: [{ label: "YouTube（BGM）", source: "screen_summary" }],
          evidence: {
            screen: [
              {
                observed_at: "2020-01-01T09:05:00+09:00",
                category: "開発",
                summary: "実装中",
              },
            ],
            pc: {
              state_seconds: { active_input: 300 },
              short_switch_count: 2,
            },
            camera: [
              {
                observed_at: "2020-01-01T09:10:00+09:00",
                frame_id: "2020-01-01T09:10",
                person_present: "absent",
                in_use_objects: [],
              },
            ],
            unknown_reasons: ["observation_conflict", "camera_unused"],
          },
        },
      ],
    });
    expect(screen.getByTestId("planner-candidate-row")).toHaveAttribute(
      "data-candidate-status",
      "unknown_conflict",
    );
    expect(screen.getByTestId("planner-candidate-concurrent")).toBeInTheDocument();
    expect(screen.getByTestId("planner-candidate-evidence")).toBeInTheDocument();
  });

  it("confirms a candidate with editable values", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ candidates: [candidate] });
    await user.click(screen.getByRole("button", { name: "記録する" }));
    const title = screen.getByLabelText("タイトル");
    await user.clear(title);
    await user.type(title, "開発（確定）");
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onConfirmCandidate).toHaveBeenCalledTimes(1);
    });
    expect(props.onConfirmCandidate).toHaveBeenCalledWith(
      candidate.candidate_id,
      expect.objectContaining({
        title: "開発（確定）",
        category_id: "c01",
        start_at: "2020-01-01T09:00:00+09:00",
        end_at: "2020-01-01T10:00:00+09:00",
      }),
    );
  });
});

describe("DayLogPanel future plans", () => {
  const plan = {
    plan_id: "ptp_1",
    plan_date: "2020-01-01",
    start_at: "2020-01-01T09:00:00+09:00",
    end_at: "2020-01-01T10:00:00+09:00",
    title: "開発予定",
    category_id: "c01",
    category: "開発",
    category_color: "#2563eb",
    note: null,
    status: "planned" as const,
    record_entry_id: null,
    created_at: "2020-01-01T09:00:00+09:00",
    updated_at: "2020-01-01T09:00:00+09:00",
  };

  it("confirms an ended plan into a record", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ plans: [plan] });
    expect(screen.getByTestId("planner-plan-row")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "記録にする" }));
    await user.click(screen.getByTestId("planner-save-entry"));
    await waitFor(() => {
      expect(props.onConfirmPlan).toHaveBeenCalledTimes(1);
    });
    expect(props.onConfirmPlan).toHaveBeenCalledWith(
      "ptp_1",
      expect.objectContaining({
        title: "開発予定",
        start_at: "2020-01-01T09:00:00+09:00",
        end_at: "2020-01-01T10:00:00+09:00",
      }),
    );
  });

  it("skips and deletes a plan", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ plans: [plan] });
    await user.click(screen.getByRole("button", { name: "やらなかった" }));
    expect(props.onSkipPlan).toHaveBeenCalledWith(plan);
    await user.click(screen.getByRole("button", { name: "削除" }));
    expect(props.onDeletePlan).toHaveBeenCalledWith(plan);
  });

  it("clamps a plan quick duration to the end of the day", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel();
    await user.click(screen.getByTestId("planner-add-plan"));
    await user.type(screen.getByLabelText("タイトル"), "夜の予定");
    const start = screen.getByLabelText("開始時刻");
    await user.clear(start);
    await user.type(start, "23:30");
    await user.click(screen.getByRole("button", { name: "90分" }));
    await user.click(screen.getByTestId("planner-save-entry"));

    await waitFor(() => {
      expect(props.onCreatePlan).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreatePlan).toHaveBeenCalledWith(
      expect.objectContaining({
        start_at: "2020-01-01T23:30:00+09:00",
        end_at: "2020-01-02T00:00:00+09:00",
      }),
    );
  });

  it("creates a future plan from the plan form", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ date: "2099-01-01" });
    await user.click(screen.getByTestId("planner-add-plan"));
    await user.type(screen.getByLabelText("タイトル"), "未来の予定");
    await user.click(screen.getByTestId("planner-save-entry"));
    await waitFor(() => {
      expect(props.onCreatePlan).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreatePlan).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "未来の予定",
        start_at: expect.stringContaining("2099-01-01T"),
      }),
    );
  });

  it("creates a plan on the date entered in the form", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ date: "2099-01-01" });
    await user.click(screen.getByTestId("planner-add-plan"));
    await user.type(screen.getByLabelText("タイトル"), "日にち変更");
    fireEvent.change(screen.getByLabelText("日付"), {
      target: { value: "2099-01-02" },
    });
    await user.click(screen.getByTestId("planner-save-entry"));
    await waitFor(() => {
      expect(props.onCreatePlan).toHaveBeenCalledTimes(1);
    });
    expect(props.onCreatePlan).toHaveBeenCalledWith(
      expect.objectContaining({
        start_at: "2099-01-02T09:00:00+09:00",
        end_at: "2099-01-02T09:30:00+09:00",
      }),
    );
  });

  it("moves an ended plan to another day from the edit form", async () => {
    const user = userEvent.setup();
    const { props } = renderPanel({ plans: [plan] });
    await user.click(screen.getByRole("button", { name: "編集" }));
    fireEvent.change(screen.getByLabelText("日付"), {
      target: { value: "2020-01-03" },
    });
    await user.click(screen.getByTestId("planner-save-entry"));
    await waitFor(() => {
      expect(props.onUpdatePlan).toHaveBeenCalledTimes(1);
    });
    expect(props.onUpdatePlan).toHaveBeenCalledWith(
      "ptp_1",
      expect.objectContaining({
        start_at: "2020-01-03T09:00:00+09:00",
        end_at: "2020-01-03T10:00:00+09:00",
      }),
    );
  });

  it("does not reopen a consumed plan request when the date changes", async () => {
    const user = userEvent.setup();
    const { rerender, props } = renderPanel({
      date: "2099-01-01",
      initialPlanMinutes: 600,
      planRequestKey: 1,
    });
    expect(screen.getByLabelText("日付")).toHaveValue("2099-01-01");

    await user.click(screen.getByRole("button", { name: "キャンセル" }));
    rerender(
      <DayLogPanel
        {...props}
        date="2099-01-02"
        initialPlanMinutes={600}
        planRequestKey={1}
      />,
    );

    expect(screen.queryByLabelText("日付")).not.toBeInTheDocument();
  });
});
