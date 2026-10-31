import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const speechMock = vi.hoisted(() => ({
  state: {
    messageId: null,
    status: "idle" as const,
    error: null,
    rate: 1.5,
    blockedMessageId: null,
    mode: null,
  },
  toggle: vi.fn(),
  playIfIdle: vi.fn(),
  startStreaming: vi.fn(() => true),
  enqueueSegment: vi.fn(),
  finishStreaming: vi.fn(),
  stop: vi.fn(),
  setRate: vi.fn(),
  cycleRate: vi.fn(),
}));

vi.mock("../useMessageSpeech", () => ({
  useMessageSpeech: () => speechMock,
}));

vi.mock("../../../api/client", () => ({
  listAgents: vi.fn(),
  listAgentTools: vi.fn(),
  createAgent: vi.fn(),
  updateAgent: vi.fn(),
  deleteAgent: vi.fn(),
  listAgentSessions: vi.fn(),
  searchAgentMessages: vi.fn(),
  createAgentSession: vi.fn(),
  getAgentSessionDetail: vi.fn(),
  deleteAgentSession: vi.fn(),
  listPromptTemplates: vi.fn(),
  createPromptTemplate: vi.fn(),
  updatePromptTemplate: vi.fn(),
  deletePromptTemplate: vi.fn(),
  updateAgentSession: vi.fn(),
  startAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
  subscribeAgentRunEvents: vi.fn(),
  openMessageSpeech: vi.fn(),
  openTtsSpeech: vi.fn(),
  getSttStatus: vi.fn().mockResolvedValue({
    enabled: false,
    provider: "local_whisper",
    max_upload_bytes: 26214400,
    max_duration_seconds: 300,
  }),
  transcribeAudio: vi.fn(),
  warmUpStt: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

vi.mock("../../../api/runSse", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../api/runSse")>();
  return {
    ...actual,
    loadLastAppliedId: vi.fn(() => 0),
    saveLastAppliedId: vi.fn(),
  };
});

import {
  listAgents,
  listAgentTools,
  listAgentSessions,
  searchAgentMessages,
  getAgentSessionDetail,
  listPromptTemplates,
  startAgentRun,
  subscribeAgentRunEvents,
} from "../../../api/client";
import AgentsPage from "../AgentsPage";

const agent = {
  agent_id: "agent_123",
  name: "A",
  system_prompt: "P",
  provider: null,
  model: null,
  tool_ids: [],
  created_at: "",
  updated_at: "",
};
const session = {
  session_id: "asess_456",
  agent_id: "agent_123",
  title: "S",
  created_at: "",
  updated_at: "",
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  speechMock.startStreaming.mockReset().mockReturnValue(true);
  speechMock.enqueueSegment.mockReset();
  speechMock.finishStreaming.mockReset();
  speechMock.playIfIdle.mockReset();
  speechMock.stop.mockReset();
  vi.mocked(listAgents).mockResolvedValue({ agents: [agent] });
  vi.mocked(listAgentTools).mockResolvedValue({ tools: [] });
  vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [session] });
  vi.mocked(searchAgentMessages).mockResolvedValue({ results: [] });
  vi.mocked(listPromptTemplates).mockResolvedValue({ templates: [] });
  vi.mocked(getAgentSessionDetail).mockResolvedValue({
    session,
    agent,
    messages: [],
    runs: [],
  });
  vi.mocked(startAgentRun).mockResolvedValue({
    run: {
      run_id: "arun_new",
      session_id: session.session_id,
      user_message_id: "u1",
      assistant_message_id: null,
      status: "queued",
      hitl_run_id: null,
      used_tools: [],
      created_hitl_run_ids: [],
      error_message: null,
      started_at: "",
      finished_at: null,
    },
  });
});

function subscribeWithText(delta: string) {
  vi.mocked(subscribeAgentRunEvents).mockImplementationOnce(async (_rid, opts) => {
    const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
    onEnvelope({ eventId: 1, data: { type: "text_append", delta } });
    onEnvelope({
      eventId: 2,
      data: { type: "done", message: { message_id: "m1" }, run: {} },
    });
  });
}

async function sendMessage() {
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <AgentsPage />
    </MemoryRouter>,
  );
  const input = await screen.findByPlaceholderText(/^メッセージを入力/);
  await user.type(input, "hi");
  await user.click(screen.getByRole("button", { name: "送信" }));
}

describe("AgentsPage progressive speech wiring", () => {
  it("queues sentence candidates and suppresses done-time playback", async () => {
    window.localStorage.setItem(
      "agent-auto-speak-sessions:v1",
      JSON.stringify({ [session.session_id]: Date.now() }),
    );
    subscribeWithText("こんにちは。元気です。");

    await sendMessage();

    await waitFor(() =>
      expect(speechMock.finishStreaming).toHaveBeenCalledWith("m1"),
    );
    expect(speechMock.startStreaming).toHaveBeenCalledWith(session.session_id);
    expect(speechMock.enqueueSegment).toHaveBeenCalledWith("こんにちは。");
    expect(speechMock.enqueueSegment).toHaveBeenCalledWith("元気です。");
    expect(speechMock.playIfIdle).not.toHaveBeenCalled();
  });

  it("does not read typed replies when auto-speak is off", async () => {
    subscribeWithText("こんにちは。");

    await sendMessage();

    await waitFor(() =>
      expect(speechMock.startStreaming).not.toHaveBeenCalled(),
    );
    expect(speechMock.playIfIdle).not.toHaveBeenCalled();
  });

  it("falls back to done-time playback when progressive cannot start", async () => {
    window.localStorage.setItem(
      "agent-auto-speak-sessions:v1",
      JSON.stringify({ [session.session_id]: Date.now() }),
    );
    speechMock.startStreaming.mockReturnValue(false);
    subscribeWithText("こんにちは。");

    await sendMessage();

    await waitFor(() =>
      expect(speechMock.playIfIdle).toHaveBeenCalledWith(
        session.session_id,
        "m1",
      ),
    );
    expect(speechMock.enqueueSegment).not.toHaveBeenCalled();
  });
});
