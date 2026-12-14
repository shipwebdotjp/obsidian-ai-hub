import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AgentMessageList } from "./AgentMessageList";
import type { AgentMessage } from "../../api/types";
import type { NotebookSourceItem } from "../notebooks/types";

const SOURCES: NotebookSourceItem[] = [
  {
    notebook_source_id: "nsrc_1",
    source: {
      source_id: "src_1",
      provider_kind: "vectorsearch",
      canonical_key: "doc-1",
      normalized_url: null,
      title: "講演の抜粋",
      language: "ja",
    },
    representation: { kind: "excerpt", status: "ready" },
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
  },
];

const MESSAGES: AgentMessage[] = [
  {
    message_id: "m1",
    session_id: "s1",
    sequence: 1,
    role: "user",
    content: "この抜粋を踏まえて",
    context_refs: [
      { kind: "notebook_source", notebook_source_id: "nsrc_1" },
      { kind: "vault_file", vault_id: "work", path: "下書き/筋書き.md" },
    ],
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    message_id: "m2",
    session_id: "s1",
    sequence: 2,
    role: "assistant",
    content: "構成の提案です。",
    created_at: "2026-01-01T00:01:00Z",
  },
];

function renderList(
  props: Partial<React.ComponentProps<typeof AgentMessageList>> = {},
) {
  render(
    <MemoryRouter>
      <AgentMessageList
        messages={MESSAGES}
        isStreaming={false}
        runs={[]}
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
        notebookSources={SOURCES}
        {...props}
      />
    </MemoryRouter>,
  );
}

describe("AgentMessageList notebook sources", () => {
  it("renders answer source cards matched by notebook_source_id", () => {
    renderList();
    const cards = screen.getAllByTestId("answer-source-card");
    expect(cards).toHaveLength(2);
    const notebookCard = cards.find(
      (card) => card.getAttribute("data-kind") === "notebook_source",
    );
    expect(notebookCard).toHaveAttribute("data-notebook-source-id", "nsrc_1");
    expect(notebookCard).toHaveTextContent("講演の抜粋");
  });

  it("renders the vault path for vault refs", () => {
    renderList();
    const vaultCard = screen
      .getAllByTestId("answer-source-card")
      .find((card) => card.getAttribute("data-kind") === "vault_file");
    expect(vaultCard).toHaveTextContent("下書き/筋書き.md");
    expect(vaultCard).toHaveAttribute("data-missing", "false");
  });

  it("does not render answer cards for non-notebook sessions", () => {
    renderList({ notebookSources: undefined });
    expect(screen.queryAllByTestId("answer-source-card")).toHaveLength(0);
  });

  it("marks a ref whose source was removed from the notebook", () => {
    renderList({ notebookSources: [] });
    const notebookCard = screen
      .getAllByTestId("answer-source-card")
      .find((card) => card.getAttribute("data-kind") === "notebook_source");
    expect(notebookCard).toHaveAttribute("data-missing", "true");
  });
});
