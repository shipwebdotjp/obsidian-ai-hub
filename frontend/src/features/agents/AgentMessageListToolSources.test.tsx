import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AgentMessageList } from "./AgentMessageList";
import type { AgentMessage, AgentRun } from "../../api/types";

const MESSAGES: AgentMessage[] = [
  {
    message_id: "m1",
    session_id: "s1",
    sequence: 1,
    role: "assistant",
    content: "根拠は次の段落です。",
    created_at: "2026-01-01T00:01:00Z",
  },
];

const RUNS: AgentRun[] = [
  {
    run_id: "run1",
    session_id: "s1",
    user_message_id: "u1",
    assistant_message_id: "m1",
    status: "succeeded",
    hitl_run_id: null,
    used_tools: ["notebook_search_sources"],
    created_hitl_run_ids: [],
    error_message: null,
    started_at: "2026-01-01T00:00:30Z",
    finished_at: "2026-01-01T00:01:00Z",
    tool_calls: [
      {
        id: "tc1",
        tool_name: "notebook_search_sources",
        args: { query: "祈り" },
        result: '{"sources": []}',
        status: "succeeded",
        iteration: 1,
        sources: [
          {
            passage_id: "psg1",
            source_id: "src1",
            title: "祈りを学ぶ",
            position_label: "15節",
          },
        ],
      },
    ],
  },
];

function renderList() {
  render(
    <MemoryRouter>
      <AgentMessageList
        messages={MESSAGES}
        isStreaming={false}
        runs={RUNS}
        answerHistory={[]}
        activeWaitingRun={null}
        streamingToolCalls={[]}
        displayedStreamingPhase={null}
        streamingIteration={null}
        streamingText=""
        hitlLinks={[]}
        chatError={null}
        copiedMessageId={null}
        onCopyMessage={vi.fn()}
        onSubmitWaitingAnswers={vi.fn()}
        onCancelWaitingRun={vi.fn()}
        queuedMessages={[]}
        onRemoveQueuedMessage={vi.fn()}
        onRetryQueuedMessage={vi.fn()}
        messageRefs={{ current: new Map() }}
        messagesEndRef={{ current: null }}
      />
    </MemoryRouter>,
  );
}

describe("AgentMessageList search-tool sources", () => {
  it("renders structured tool sources as cards without parsing the result text", () => {
    renderList();
    const cards = screen.getAllByTestId("tool-call-source-card");
    expect(cards).toHaveLength(1);
    expect(cards[0]).toHaveAttribute("data-passage-id", "psg1");
    expect(cards[0]).toHaveTextContent("祈りを学ぶ");
  });
});
