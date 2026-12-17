import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import DailyInterviewPage from "./DailyInterviewPage";

vi.mock("../../api/client", () => ({
  getHitlRun: vi.fn(),
  getTodayDailyInterview: vi.fn(),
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
  getTodayDailyInterview,
  completeHitlRun,
  cancelHitlRun,
  ApiError,
} from "../../api/client";

const mockGetHitlRun = vi.mocked(getHitlRun);
const mockGetToday = vi.mocked(getTodayDailyInterview);
const mockComplete = vi.mocked(completeHitlRun);
const mockCancel = vi.mocked(cancelHitlRun);

const baseRun = {
  run_id: "dint_2026-12-17",
  handler: "daily_interview.apply_answers",
  status: "pending_user",
  created_at: "2026-12-17T12:00:00Z",
  updated_at: "2026-12-17T12:00:00Z",
  title: "今日の振り返り",
  description: "2026-12-17 の振り返り（任意）",
  display_type: "daily_interview",
  display_title: "今日の振り返り",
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
      expires_at: "2026-12-18T00:00:00+00:00",
      answered_at: null,
      created_at: "2026-12-17T12:00:00Z",
      updated_at: "2026-12-17T12:00:00Z",
      sequence: 1,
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
      expires_at: "2026-12-18T00:00:00+00:00",
      answered_at: null,
      created_at: "2026-12-17T12:00:00Z",
      updated_at: "2026-12-17T12:00:00Z",
      sequence: 2,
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
    {
      ...pendingRun.questions[0],
      status: "skipped",
      answer: null,
    },
    {
      ...pendingRun.questions[1],
      status: "skipped",
      answer: null,
    },
  ],
};

function renderPage(path = "/daily-interview") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <DailyInterviewPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockGetToday.mockResolvedValue({ run: null });
});

describe("DailyInterviewPage", () => {
  it("disables submit until a select has a chosen value and sends select answer with comment", async () => {
    const user = userEvent.setup();
    mockGetToday.mockResolvedValue({ run: pendingRun } as any);
    mockComplete.mockResolvedValue({ success: true, status: "ready_to_resume" });
    mockGetHitlRun.mockResolvedValue(completedRun as any);

    renderPage();

    expect(await screen.findByTestId("daily-interview-page")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getAllByTestId("daily-question")).toHaveLength(2);
    });
    expect(screen.getByTestId("daily-interview-status")).toHaveAttribute(
      "data-status",
      "pending_user",
    );

    const submit = screen.getByTestId("daily-interview-submit");
    expect(submit).toBeDisabled();

    // Comment alone for a select question is not a valid answer.
    await user.type(screen.getByTestId("comment-q1"), "selected memo");
    expect(submit).toBeDisabled();

    await user.click(screen.getByTestId("choice-q1-c1"));
    expect(screen.getByTestId("choice-q1-c1")).toHaveAttribute("aria-pressed", "true");
    expect(submit).toBeEnabled();

    await user.click(submit);

    await waitFor(() => {
      expect(mockComplete).toHaveBeenCalledTimes(1);
    });
    expect(mockComplete).toHaveBeenCalledWith("dint_2026-12-17", [
      { question_key: "q1", answer: "c1", comment: "selected memo" },
    ]);

    await waitFor(() => {
      expect(screen.getByTestId("daily-interview-completed")).toBeInTheDocument();
    });
  });

  it("sends only a text answer when no choice is selected and ignores comment-only select input", async () => {
    const user = userEvent.setup();
    mockGetToday.mockResolvedValue({ run: pendingRun } as any);
    mockComplete.mockResolvedValue({ success: true, status: "ready_to_resume" });
    mockGetHitlRun.mockResolvedValue(completedRun as any);

    renderPage();

    await screen.findByTestId("daily-interview-page");
    await waitFor(() => {
      expect(screen.getAllByTestId("daily-question")).toHaveLength(2);
    });

    await user.type(screen.getByTestId("comment-q1"), "orphan comment");
    await user.type(screen.getByTestId("text-q2"), "  free text answer  ");
    await user.click(screen.getByTestId("daily-interview-submit"));

    await waitFor(() => {
      expect(mockComplete).toHaveBeenCalledTimes(1);
    });
    expect(mockComplete).toHaveBeenCalledWith("dint_2026-12-17", [
      { question_key: "q2", answer: "free text answer" },
    ]);
  });

  it("loads a deep-linked run via getHitlRun and renders completed answers using choice labels", async () => {
    mockGetHitlRun.mockResolvedValue(completedRun as any);

    renderPage("/daily-interview?run_id=dint_2026-12-17");

    expect(await screen.findByTestId("daily-interview-completed")).toBeInTheDocument();
    expect(mockGetHitlRun).toHaveBeenCalledWith("dint_2026-12-17");
    expect(mockGetToday).not.toHaveBeenCalled();

    const answers = screen.getAllByTestId("daily-interview-answer");
    expect(answers).toHaveLength(1);
    expect(answers[0]).toHaveAttribute("data-question-key", "q1");
    expect(answers[0]).toHaveTextContent("Choice One");
    expect(answers[0]).toHaveTextContent("selected memo");
    expect(screen.queryByTestId("daily-interview-no-answers")).not.toBeInTheDocument();
  });

  it("shows the no-answers state for a completed run whose questions were all skipped", async () => {
    mockGetToday.mockResolvedValue({ run: allSkippedRun } as any);

    renderPage();

    expect(await screen.findByTestId("daily-interview-completed")).toBeInTheDocument();
    expect(screen.getByTestId("daily-interview-no-answers")).toBeInTheDocument();
    expect(screen.queryAllByTestId("daily-interview-answer")).toHaveLength(0);
  });

  it("treats missing today run as an empty state", async () => {
    mockGetToday.mockResolvedValue({ run: null });

    renderPage();

    expect(await screen.findByTestId("daily-interview-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("daily-interview-load-error")).not.toBeInTheDocument();
  });

  it("shows a load error when a run_id deep link returns 404", async () => {
    mockGetHitlRun.mockRejectedValue(new ApiError(404, "Not Found"));

    renderPage("/daily-interview?run_id=dint_missing");

    expect(await screen.findByTestId("daily-interview-load-error")).toBeInTheDocument();
    expect(screen.queryByTestId("daily-interview-empty")).not.toBeInTheDocument();
  });

  it("rejects a deep link to a non daily-interview run", async () => {
    mockGetHitlRun.mockResolvedValue({
      ...baseRun,
      display_type: "other_confirmation",
    } as any);

    renderPage("/daily-interview?run_id=some_other_run");

    expect(await screen.findByTestId("daily-interview-load-error")).toBeInTheDocument();
    expect(screen.queryByTestId("daily-interview-skip")).not.toBeInTheDocument();
  });

  it("shows a load error for non-404 failures", async () => {
    mockGetToday.mockRejectedValue(new ApiError(500, "server exploded"));

    renderPage();

    expect(await screen.findByTestId("daily-interview-load-error")).toBeInTheDocument();
    expect(screen.getByTestId("daily-interview-load-error")).toHaveTextContent(
      "server exploded",
    );
  });

  it("cancels the run when skipping and refreshes to the cancelled state", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    mockGetToday.mockResolvedValue({ run: pendingRun } as any);
    mockCancel.mockResolvedValue({ success: true });
    mockGetHitlRun.mockResolvedValue({ ...baseRun, status: "cancelled" } as any);

    renderPage();

    await waitFor(() => {
      expect(screen.getByTestId("daily-interview-skip")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("daily-interview-skip"));

    await waitFor(() => {
      expect(mockCancel).toHaveBeenCalledWith("dint_2026-12-17");
    });
    await waitFor(() => {
      expect(screen.getByTestId("daily-interview-status")).toHaveAttribute(
        "data-status",
        "cancelled",
      );
    });
    expect(screen.getByTestId("daily-interview-cancelled")).toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("does not cancel when the skip confirmation is dismissed", async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    mockGetToday.mockResolvedValue({ run: pendingRun } as any);

    renderPage();

    await waitFor(() => {
      expect(screen.getByTestId("daily-interview-skip")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("daily-interview-skip"));

    expect(mockCancel).not.toHaveBeenCalled();
    expect(screen.getByTestId("daily-interview-status")).toHaveAttribute(
      "data-status",
      "pending_user",
    );
    confirmSpy.mockRestore();
  });

  it("shows failed status with error message, run id, and saved answers", async () => {
    mockGetToday.mockResolvedValue({
      run: {
        ...completedRun,
        status: "failed",
        error_message: "vault append failed",
      },
    } as any);

    renderPage();

    expect(await screen.findByTestId("daily-interview-failed")).toBeInTheDocument();
    expect(screen.getByTestId("daily-interview-failed-message")).toHaveTextContent(
      "vault append failed",
    );
    expect(screen.getByTestId("daily-interview-failed-run-id")).toHaveTextContent(
      "dint_2026-12-17",
    );
    expect(screen.getAllByTestId("daily-interview-answer")).toHaveLength(1);
  });
});
