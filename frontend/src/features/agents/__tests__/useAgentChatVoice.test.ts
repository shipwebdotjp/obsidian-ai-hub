import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";

vi.mock("../../../api/client", () => ({
  startAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
  subscribeAgentRunEvents: vi.fn(),
}));

vi.mock("../../../api/runSse", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../api/runSse")>();
  return {
    ...actual,
    loadLastAppliedId: vi.fn(() => 0),
    saveLastAppliedId: vi.fn(),
  };
});

import { startAgentRun, subscribeAgentRunEvents } from "../../../api/client";
import type { Agent, AgentRun } from "../../../api/types";
import { useAgentChat } from "../useAgentChat";
import { readAgentSendQueue } from "../agentSendQueue";

const mockStartRun = vi.mocked(startAgentRun);
const mockSubscribe = vi.mocked(subscribeAgentRunEvents);

const ACTIVE_AGENT = { agent_id: "a1", name: "A", model: "m" } as Agent;

function runningRun(): AgentRun {
  return {
    run_id: "arun_running",
    session_id: "asess_1",
    status: "running",
    created_at: new Date().toISOString(),
  } as unknown as AgentRun;
}

function setup(
  options: {
    initialText?: string;
    runs?: AgentRun[];
    onAssistantDone?: (info: {
      sessionId: string;
      messageId: string;
      voiceOrigin: boolean;
    }) => void;
    onAssistantStart?: (info: {
      sessionId: string;
      runId: string;
      voiceOrigin: boolean;
    }) => void;
    onAssistantDelta?: (delta: string) => void;
    onAssistantStopped?: (sessionId: string) => void;
  } = {},
) {
  const savePromptDraftFor = vi.fn();
  const removePromptDraftFor = vi.fn();
  const onChatError = vi.fn();
  const loadSessionDetail = vi.fn(async () => {});
  const cleared: string[] = [];

  const hook = renderHook(() => {
    const [text, setText] = useState(options.initialText ?? "");
    const chat = useAgentChat({
      selectedSessionId: "asess_1",
      selectedAgentId: "a1",
      activeAgent: ACTIVE_AGENT,
      onChatError,
      loadSessions: async () => {},
      loadSessionDetail,
      messages: [],
      setMessages: () => {},
      runs: options.runs ?? [],
      loadedSessionId: "asess_1",
      activeWaitingRun: null,
      setActiveWaitingRun: () => {},
      setSessions: () => {},
      inputText: text,
      savePromptDraftFor,
      setPromptInputLocal: (value: string) => {
        cleared.push(value);
        setText(value);
      },
      removePromptDraftFor,
      imageInputRef: { current: null },
      persistDrafts: false,
      onAssistantDone: options.onAssistantDone,
      onAssistantStart: options.onAssistantStart,
      onAssistantDelta: options.onAssistantDelta,
      onAssistantStopped: options.onAssistantStopped,
    });
    return chat;
  });

  return { ...hook, savePromptDraftFor, removePromptDraftFor, onChatError, cleared };
}

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
  mockSubscribe.mockResolvedValue(undefined);
  mockStartRun.mockResolvedValue({
    run: { run_id: "arun_1", session_id: "asess_1", status: "queued" } as AgentRun,
  });
});

describe("submitVoiceTranscript", () => {
  it("下書きと文字起こしを結合し、選択中の添付・参照・スキルと一緒に送る", async () => {
    const { result, savePromptDraftFor } = setup({ initialText: "補足: 明日も" });

    act(() => {
      result.current.setSelectedSkill({ kind: "skill", name: "pdf" });
    });
    act(() => {
      result.current.handleToggleContextRef("note-a.md");
    });
    const image = new File([new Uint8Array([137, 80, 78, 71])], "shot.png", {
      type: "image/png",
    });
    await act(async () => {
      await result.current.handleFilesSelected([image]);
    });
    await waitFor(() => expect(result.current.pendingAttachments).toHaveLength(1));

    await act(async () => {
      await result.current.submitVoiceTranscript("今日の予定を教えて", "asess_1");
    });

    expect(mockStartRun).toHaveBeenCalledTimes(1);
    const [sessionId, payload, idempotencyKey] = mockStartRun.mock.calls[0];
    expect(sessionId).toBe("asess_1");
    expect(payload.content).toBe("補足: 明日も\n今日の予定を教えて");
    expect(payload.attachments).toHaveLength(1);
    expect(payload.attachments?.[0].name).toBe("shot.png");
    expect(payload.context_refs).toEqual([
      { kind: "vault_file", vault_id: "main", path: "note-a.md" },
    ]);
    expect(payload.slash_invocation).toEqual({ kind: "skill", name: "pdf" });
    expect(idempotencyKey).toBeTruthy();
    expect(savePromptDraftFor).toHaveBeenCalledWith(
      "asess_1",
      "補足: 明日も\n今日の予定を教えて",
    );
  });

  it("送信に成功すると composer を空にする", async () => {
    const { result, cleared } = setup({ initialText: "下書き" });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(cleared).toContain("");
  });

  it("送信失敗時は composer の内容を復元する", async () => {
    mockStartRun.mockRejectedValueOnce(new Error("network down"));
    const { result, cleared, onChatError, savePromptDraftFor } = setup({
      initialText: "下書き",
    });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(onChatError).toHaveBeenCalled();
    // 最後に復元されたテキストが、結合済みの内容であること。
    expect(cleared[cleared.length - 1]).toBe("下書き\n話した内容");
    expect(savePromptDraftFor).toHaveBeenLastCalledWith(
      "asess_1",
      "下書き\n話した内容",
    );
  });

  it("実行中は送信キューへ積み、二重 Run を作らない", async () => {
    const { result } = setup({
      initialText: "",
      runs: [runningRun()],
    });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(mockStartRun).not.toHaveBeenCalled();
    const queue = readAgentSendQueue("asess_1");
    expect(queue).toHaveLength(1);
    expect(queue[0].content).toBe("話した内容");
  });

  it("録音したセッションと選択中が違えば送信しない", async () => {
    const { result } = setup({ initialText: "下書き" });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_other");
    });

    expect(mockStartRun).not.toHaveBeenCalled();
  });

  it("下書きも文字起こしも空なら送信しない", async () => {
    const { result } = setup({ initialText: "" });

    await act(async () => {
      await result.current.submitVoiceTranscript("   ", "asess_1");
    });

    expect(mockStartRun).not.toHaveBeenCalled();
  });

  it("実行中は送信キューへ積み、音声起点も保持する", async () => {
    const { result } = setup({
      initialText: "",
      runs: [runningRun()],
    });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    const queue = readAgentSendQueue("asess_1");
    expect(queue).toHaveLength(1);
    expect(queue[0].voice_origin).toBe(true);
  });

  it("音声から始まったRunの完了をvoiceOrigin付きで通知する", async () => {
    const onAssistantDone = vi.fn();
    mockSubscribe.mockImplementationOnce(async (_runId, opts) => {
      const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
      onEnvelope({
        eventId: 1,
        data: { type: "done", message: { message_id: "amsg_voice" }, run: {} },
      });
    });
    const { result } = setup({ initialText: "", onAssistantDone });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(onAssistantDone).toHaveBeenCalledWith({
      sessionId: "asess_1",
      messageId: "amsg_voice",
      runId: "arun_1",
      voiceOrigin: true,
    });
  });

  it("文字入力のRunの完了はvoiceOrigin=falseで通知する", async () => {
    const onAssistantDone = vi.fn();
    mockSubscribe.mockImplementationOnce(async (_runId, opts) => {
      const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
      onEnvelope({
        eventId: 1,
        data: { type: "done", message: { message_id: "amsg_typed" }, run: {} },
      });
    });
    const { result } = setup({ initialText: "入力した内容", onAssistantDone });

    await act(async () => {
      await result.current.submitMessageViaRun();
    });

    expect(onAssistantDone).toHaveBeenCalledWith({
      sessionId: "asess_1",
      messageId: "amsg_typed",
      runId: "arun_1",
      voiceOrigin: false,
    });
  });

  it("逐次再生用にRun開始・差分・停止を通知する", async () => {
    const onAssistantStart = vi.fn();
    const onAssistantDelta = vi.fn();
    const onAssistantStopped = vi.fn();
    mockSubscribe.mockImplementationOnce(async (_runId, opts) => {
      const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
      onEnvelope({
        eventId: 1,
        data: { type: "text_append", delta: "こんにちは。" },
      });
      onEnvelope({
        eventId: 2,
        data: { type: "done", message: { message_id: "amsg_stream" }, run: {} },
      });
    });
    const { result } = setup({
      initialText: "",
      onAssistantStart,
      onAssistantDelta,
      onAssistantStopped,
    });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(onAssistantStart).toHaveBeenCalledWith({
      sessionId: "asess_1",
      runId: "arun_1",
      voiceOrigin: true,
    });
    expect(onAssistantDelta).toHaveBeenCalledWith(
      "こんにちは。",
      "asess_1",
      "arun_1",
    );
    expect(onAssistantStopped).not.toHaveBeenCalled();
  });

  it("Runがエラーになったら逐次再生を停止する", async () => {
    const onAssistantStopped = vi.fn();
    mockSubscribe.mockImplementationOnce(async (_runId, opts) => {
      const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
      onEnvelope({ eventId: 1, data: { type: "error", error: "boom" } });
    });
    const { result } = setup({ initialText: "", onAssistantStopped });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(onAssistantStopped).toHaveBeenCalledWith("asess_1");
  });

  it("完了イベントにメッセージが無ければ逐次再生を止める", async () => {
    const onAssistantStopped = vi.fn();
    mockSubscribe.mockImplementationOnce(async (_runId, opts) => {
      const onEnvelope = (opts as { onEnvelope: (e: unknown) => void }).onEnvelope;
      onEnvelope({
        eventId: 1,
        data: { type: "done", message: null, run: {} },
      });
    });
    const { result } = setup({ initialText: "", onAssistantStopped });

    await act(async () => {
      await result.current.submitVoiceTranscript("話した内容", "asess_1");
    });

    expect(onAssistantStopped).toHaveBeenCalledWith("asess_1");
  });
});
