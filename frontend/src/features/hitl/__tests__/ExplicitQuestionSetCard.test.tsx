import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";
import ExplicitQuestionSetCard from "../ExplicitQuestionSetCard";

vi.mock("../../../api/client", () => ({
  getHitlRun: vi.fn(),
  completeHitlRun: vi.fn(),
  cancelHitlRun: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

import {
  getHitlRun,
  completeHitlRun,
  cancelHitlRun,
  ApiError,
} from "../../../api/client";

const mockGetHitlRun = vi.mocked(getHitlRun);
const mockComplete = vi.mocked(completeHitlRun);
const mockCancel = vi.mocked(cancelHitlRun);

const baseRun = {
  run_id: "dint_2026-12-17",
  handler: "daily_interview.apply_answers",
  status: "pending_user",
  checkpoint: null,
  active_question_set_id: "daily",
  lease_owner: null,
  lease_expires_at: null,
  retry_count: 0,
  error_message: null,
  created_at: "2026-12-17T12:00:00Z",
  updated_at: "2026-12-17T12:00:00Z",
  title: "今日の振り返り",
  description: "2026-12-17 の振り返り（任意）",
  display_type: "daily_interview",
  display_title: "今日の振り返り",
  completion_mode: "explicit",
};

const pendingRun = {
  ...baseRun,
  questions: [
    {
      question_id: "qid-1",
      run_id: baseRun.run_id,
      question_set_id: "daily",
      question_key: "q1",
      status: "pending",
      question_type: "select",
      display_text: "Question one?",
      choices: [
        { value: "c1", label: "Choice One" },
        { value: "c2", label: "Choice Two" },
      ],
      answer: null,
      is_required: 0,
      expires_at: "2099-12-18T00:00:00+00:00",
      answered_at: null,
      created_at: "2026-12-17T12:00:00Z",
      updated_at: "2026-12-17T12:00:00Z",
      sequence: 0,
      title: null,
      prompt: "Question one?",
      context: null,
    },
    {
      question_id: "qid-2",
      run_id: baseRun.run_id,
      question_set_id: "daily",
      question_key: "q2",
      status: "pending",
      question_type: "text",
      display_text: "Question two?",
      choices: null,
      answer: null,
      is_required: 0,
      expires_at: "2099-12-18T00:00:00+00:00",
      answered_at: null,
      created_at: "2026-12-17T12:00:00Z",
      updated_at: "2026-12-17T12:00:00Z",
      sequence: 1,
      title: null,
      prompt: "Question two?",
      context: null,
    },
  ],
};

const completedRun = {
  ...baseRun,
  status: "completed",
  questions: [
    {
      ...pendingRun.questions[0],
      status: "answered",
      answer: { value: "c1", comment: "selected memo" },
    },
    {
      ...pendingRun.questions[1],
      status: "skipped",
      answer: null,
    },
  ],
};

const allSkippedRun = {
  ...baseRun,
  status: "completed",
  questions: [
    { ...pendingRun.questions[0], status: "skipped", answer: null },
    { ...pendingRun.questions[1], status: "skipped", answer: null },
  ],
};

function renderCard(run: any) {
  const onRefresh = vi.fn().mockResolvedValue(undefined);
  const onRunsChanged = vi.fn().mockResolvedValue(undefined);
  render(
    <ExplicitQuestionSetCard
      run={run}
      onRefresh={onRefresh}
      onRunsChanged={onRunsChanged}
    />,
  );
  return { onRefresh, onRunsChanged };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockGetHitlRun.mockResolvedValue(completedRun as any);
});

describe("ExplicitQuestionSetCard", () => {
  it("disables submit until a select has a chosen value and sends select answer with comment", async () => {
    const user = userEvent.setup();
    mockComplete.mockResolvedValue({ success: true, status: "ready_to_resume" });
    renderCard(pendingRun);

    expect(screen.getAllByTestId("hitl-explicit-question")).toHaveLength(2);
    const submit = screen.getByTestId("hitl-explicit-submit");
    expect(submit).toBeDisabled();

    await user.type(screen.getByTestId("hitl-comment-q1"), "selected memo");
    expect(submit).toBeEnabled();

    await user.click(screen.getByTestId("hitl-choice-q1-c1"));
    expect(screen.getByTestId("hitl-choice-q1-c1")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(submit).toBeEnabled();

    await user.click(submit);

    await waitFor(() => {
      expect(mockComplete).toHaveBeenCalledWith("dint_2026-12-17", [
        { question_key: "q1", answer: "c1", comment: "selected memo" },
      ]);
    });
  });

  it("blocks submitting a select comment that has no chosen value instead of dropping it", async () => {
    const user = userEvent.setup();
    renderCard(pendingRun);

    await user.type(screen.getByTestId("hitl-comment-q1"), "orphan comment");
    await user.type(screen.getByTestId("hitl-text-q2"), "  free text answer  ");
    await user.click(screen.getByTestId("hitl-explicit-submit"));

    expect(await screen.findByTestId("hitl-explicit-error")).toBeInTheDocument();
    expect(mockComplete).not.toHaveBeenCalled();
  });

  it("sends only a text answer when no select value is chosen and no select comment exists", async () => {
    const user = userEvent.setup();
    mockComplete.mockResolvedValue({ success: true, status: "ready_to_resume" });
    renderCard(pendingRun);

    await user.type(screen.getByTestId("hitl-text-q2"), "  free text answer  ");
    await user.click(screen.getByTestId("hitl-explicit-submit"));

    await waitFor(() => {
      expect(mockComplete).toHaveBeenCalledWith("dint_2026-12-17", [
        { question_key: "q2", answer: "free text answer" },
      ]);
    });
  });

  it("renders completed answers using choice labels and comments", () => {
    renderCard(completedRun);

    expect(screen.getByTestId("hitl-explicit-completed")).toBeInTheDocument();
    const answers = screen.getAllByTestId("hitl-explicit-answer");
    expect(answers).toHaveLength(1);
    expect(answers[0]).toHaveAttribute("data-question-key", "q1");
    expect(answers[0]).toHaveTextContent("Choice One");
    expect(answers[0]).toHaveTextContent("selected memo");
  });

  it("shows the no-answers state for a completed run whose questions were all skipped", () => {
    renderCard(allSkippedRun);

    expect(screen.getByTestId("hitl-explicit-completed")).toBeInTheDocument();
    expect(screen.getByTestId("hitl-explicit-no-answers")).toBeInTheDocument();
    expect(screen.queryAllByTestId("hitl-explicit-answer")).toHaveLength(0);
  });

  it("cancels the run when skipping and refreshes", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    mockCancel.mockResolvedValue({ success: true });
    const { onRefresh, onRunsChanged } = renderCard(pendingRun);

    await user.click(screen.getByTestId("hitl-explicit-skip"));

    await waitFor(() => {
      expect(mockCancel).toHaveBeenCalledWith("dint_2026-12-17");
    });
    expect(onRefresh).toHaveBeenCalledWith("dint_2026-12-17");
    expect(onRunsChanged).toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it("does not cancel when the skip confirmation is dismissed", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderCard(pendingRun);

    await user.click(screen.getByTestId("hitl-explicit-skip"));

    expect(mockCancel).not.toHaveBeenCalled();
    expect(screen.getByTestId("hitl-explicit-card")).toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("shows failed status with error message, run id, and saved answers", () => {
    renderCard({
      ...completedRun,
      status: "failed",
      error_message: "vault append failed",
    });

    expect(screen.getByTestId("hitl-explicit-failed")).toBeInTheDocument();
    expect(screen.getByTestId("hitl-explicit-failed-message")).toHaveTextContent(
      "vault append failed",
    );
    expect(screen.getByTestId("hitl-explicit-failed-run-id")).toHaveTextContent(
      "dint_2026-12-17",
    );
    expect(screen.getAllByTestId("hitl-explicit-answer")).toHaveLength(1);
  });

  it("shows an action error when complete fails", async () => {
    const user = userEvent.setup();
    mockComplete.mockRejectedValue(new ApiError(400, "bad answer"));
    renderCard(pendingRun);

    await user.click(screen.getByTestId("hitl-choice-q1-c1"));
    await user.click(screen.getByTestId("hitl-explicit-submit"));

    expect(await screen.findByTestId("hitl-explicit-error")).toHaveTextContent(
      "bad answer",
    );
  });
});
