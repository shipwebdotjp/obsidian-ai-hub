import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import InlineHitlPanel from "./InlineHitlPanel";
import { submitHitlAnswer } from "../../api/client";
import type { HitlRunDetail } from "../../api/types";

vi.mock("../../api/client", () => ({
  submitHitlAnswer: vi.fn(),
  submitHitlAnswers: vi.fn(),
  cancelHitlRun: vi.fn(),
  completeHitlRun: vi.fn(),
}));

const submitMock = vi.mocked(submitHitlAnswer);

const baseRun = (overrides: Partial<HitlRunDetail> = {}): HitlRunDetail => ({
  run_id: "hrun_inline_1",
  handler: "test",
  status: "pending_user",
  checkpoint: null,
  active_question_set_id: "qset_1",
  lease_owner: null,
  lease_expires_at: null,
  retry_count: 0,
  error_message: null,
  created_at: "2026-12-21T10:00:00+00:00",
  updated_at: "2026-12-21T10:00:00+00:00",
  title: "確認",
  description: "確認の説明",
  display_type: "カレンダー登録",
  completion_mode: "required",
  display_title: "確認",
  questions: [{
    question_id: "q1",
    run_id: "hrun_inline_1",
    question_set_id: "qset_1",
    question_key: "action",
    status: "pending",
    question_type: "select",
    display_text: "登録しますか？",
    choices: [
      { value: "approve", label: "登録する" },
      { value: "decline", label: "登録しない" },
    ],
    answer: null,
    is_required: 1,
    expires_at: null,
    answered_at: null,
    created_at: "2026-12-21T10:00:00+00:00",
    updated_at: "2026-12-21T10:00:00+00:00",
    sequence: 0,
    title: null,
    prompt: null,
    context: null,
  }],
  ...overrides,
});

describe("InlineHitlPanel", () => {
  beforeEach(() => {
    submitMock.mockReset();
    submitMock.mockResolvedValue({ success: true } as any);
  });

  it("submits a standard approval choice inline and refreshes", async () => {
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const onRunsChanged = vi.fn().mockResolvedValue(undefined);
    render(
      <MemoryRouter>
        <InlineHitlPanel run={baseRun()} onRefresh={onRefresh} onRunsChanged={onRunsChanged} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByText("登録する"));
    fireEvent.click(screen.getByText("回答を送信"));
    await waitFor(() => expect(submitMock).toHaveBeenCalledWith(
      "hrun_inline_1", "action", "approve", null,
    ));
    expect(onRefresh).toHaveBeenCalledWith("hrun_inline_1");
    expect(onRunsChanged).toHaveBeenCalled();
  });

  it("shows a voice-answer marker and submits pending ask_user questions", async () => {
    const run = baseRun({
      run_id: "hrun_inline_2",
      display_type: "in_conversation_question",
      title: "要件確認",
      questions: [
        {
          ...baseRun().questions[0],
          question_id: "q1",
          run_id: "hrun_inline_2",
          question_key: "q1",
          status: "answered",
          display_text: "以前の質問",
          answer: { value: "approve", comment: null },
        },
        {
          ...baseRun().questions[0],
          question_id: "q2",
          run_id: "hrun_inline_2",
          question_key: "q2",
          question_type: "single_choice",
          display_text: "次の質問",
          choices: [
            { value: "a", label: "選択A" },
            { value: "b", label: "選択B" },
            { value: "other", label: "その他（自由入力）" },
          ],
        },
      ],
    });
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    render(
      <MemoryRouter>
        <InlineHitlPanel
          run={run}
          onRefresh={onRefresh}
          onRunsChanged={vi.fn().mockResolvedValue(undefined)}
          voiceAnsweredQuestionKeys={["q1"]}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText("音声で回答")).toBeInTheDocument();
    fireEvent.click(screen.getByText("選択B"));
    fireEvent.click(screen.getByText("回答を送信"));
    await waitFor(() => expect(submitMock).toHaveBeenCalledWith(
      "hrun_inline_2", "q2", "b", undefined,
    ));
    expect(onRefresh).toHaveBeenCalledWith("hrun_inline_2");
  });
});
