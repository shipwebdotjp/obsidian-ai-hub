import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import RealtimePage from "./RealtimePage";
import {
  ApiError,
  getLiveResumePreview,
  getLiveStatus,
  listAgents,
  createLiveSession,
  getLiveSession,
  closeLiveSession,
  reportLiveVideoState,
  submitLiveTypedInput,
  retryLiveTypedInputAppend,
} from "../../api/client";

vi.mock("../../api/client", () => ({
  getLiveStatus: vi.fn(),
  getLiveResumePreview: vi.fn(),
  listAgents: vi.fn(),
  createLiveSession: vi.fn(),
  getLiveSession: vi.fn(),
  closeLiveSession: vi.fn(),
  closeLiveSessionKeepalive: vi.fn(),
  reportLiveVideoState: vi.fn(),
  cancelLiveDelegation: vi.fn(),
  submitLiveTypedInput: vi.fn(),
  retryLiveTypedInputAppend: vi.fn(),
  getToken: vi.fn(() => "token"),
  ApiError: class ApiError extends Error {
    status: number;
    body: any;
    constructor(status: number, message: string, body?: any) {
      super(message);
      this.status = status;
      this.body = body;
    }
  },
}));

const agent = { agent_id: "agent_1", name: "Agent One" } as any;

const baseStatus = {
  enabled: true,
  model: "gpt-live-1.2",
  voice: "harema",
  speech_eagerness: "medium",
  idle_timeout_s: 60,
  max_session_minutes: 60,
  max_queued_delegations: 4,
  typed_input_max_chars: 400,
  video_enabled: true,
  api_key_configured: true,
  voices: ["harema", "shida"],
  instructions: {
    assistant_name: "",
    user_name: "",
    tone: "簡潔で自然に話す。",
    speech_pace: "normal",
    backchannel_policy: "moderate",
    interruption_policy: "",
    patience: "",
    in_progress_speech: "",
    extra: "",
  },
};

beforeEach(() => {
  vi.mocked(listAgents).mockResolvedValue({ agents: [agent] } as any);
  vi.mocked(submitLiveTypedInput).mockReset();
  vi.mocked(retryLiveTypedInputAppend).mockReset();
  vi.mocked(reportLiveVideoState).mockReset();
  vi.mocked(getLiveResumePreview).mockReset();
  vi.mocked(createLiveSession).mockReset();
  vi.mocked(getLiveSession).mockReset();
  vi.mocked(closeLiveSession).mockReset();
  localStorage.clear();
  sessionStorage.clear();
});

const activeSnapshot = {
  live_session_id: "rts_1",
  agent_id: "agent_1",
  agent_session_id: "asess_1",
  status: "active",
  inference_state: "active",
  finalization_state: "pending",
  usage_seconds: 0,
  close_reason: null,
  error: null,
  conversation_revision: 0,
  created_at: null,
  started_at: null,
  ended_at: null,
  delegations: [],
};

function installFakeMedia() {
  const track = { stop: vi.fn(), enabled: true };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue(stream) },
  });
  class FakePeerConnection {
    iceGatheringState = "complete";
    connectionState = "new";
    localDescription = { sdp: "v=0 offer" };
    createDataChannel() {
      return { close: vi.fn(), onmessage: null, readyState: "open", send: vi.fn() };
    }
    addTrack() { /* noop */ }
    async createOffer() { return { type: "offer", sdp: "v=0 offer" }; }
    async setLocalDescription() { /* noop */ }
    async setRemoteDescription() { /* noop */ }
    addEventListener() { /* noop */ }
    removeEventListener() { /* noop */ }
    close() { /* noop */ }
  }
  vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
}

function installFakeVideoMedia() {
  const makeTrack = (kind: "audio" | "video") => {
    const listeners = new Map<string, Set<() => void>>();
    return {
      kind,
      enabled: true,
      stop: vi.fn(),
      addEventListener: vi.fn((type: string, fn: () => void) => {
        const set = listeners.get(type) ?? new Set<() => void>();
        set.add(fn);
        listeners.set(type, set);
      }),
      removeEventListener: vi.fn((type: string, fn: () => void) => {
        listeners.get(type)?.delete(fn);
      }),
      emitEnded: () => {
        for (const fn of [...(listeners.get("ended") ?? [])]) fn();
      },
    };
  };
  const audioTrack = makeTrack("audio");
  const cameraTrack = makeTrack("video");
  const screenTrack = makeTrack("video");
  const streamFor = (tracks: ReturnType<typeof makeTrack>[]) => ({
    getTracks: () => tracks,
    getAudioTracks: () => tracks.filter((t) => t.kind === "audio"),
    getVideoTracks: () => tracks.filter((t) => t.kind === "video"),
  });
  const handles: {
    denyCamera?: boolean;
    sender?: { replaceTrack: ReturnType<typeof vi.fn> };
    transceiver?: { direction: string; sender: { replaceTrack: ReturnType<typeof vi.fn> } };
    audioTrack: ReturnType<typeof makeTrack>;
    cameraTrack: ReturnType<typeof makeTrack>;
    screenTrack: ReturnType<typeof makeTrack>;
    getUserMedia: ReturnType<typeof vi.fn>;
    getDisplayMedia: ReturnType<typeof vi.fn>;
  } = {
    audioTrack,
    cameraTrack,
    screenTrack,
    getUserMedia: vi.fn(),
    getDisplayMedia: vi.fn(),
  };
  handles.getUserMedia = vi.fn(async (constraints?: { audio?: boolean; video?: boolean }) => {
    if (constraints?.video) {
      if (handles.denyCamera) throw new Error("NotAllowedError");
      return streamFor([cameraTrack]);
    }
    return streamFor([audioTrack]);
  });
  handles.getDisplayMedia = vi.fn(async () => streamFor([screenTrack]));
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: {
      getUserMedia: handles.getUserMedia,
      getDisplayMedia: handles.getDisplayMedia,
    },
  });
  class FakePeerConnection {
    iceGatheringState = "complete";
    connectionState = "new";
    localDescription = { sdp: "v=0 offer" };
    transceivers: unknown[] = [];
    createDataChannel() {
      return { close: vi.fn(), onmessage: null, readyState: "open", send: vi.fn() };
    }
    addTrack() { /* noop */ }
    addTransceiver(kind: string, init?: { direction?: string }) {
      const sender = { replaceTrack: vi.fn().mockResolvedValue(undefined) };
      const transceiver = {
        kind,
        direction: init?.direction ?? "sendrecv",
        currentDirection: init?.direction ?? "sendrecv",
        sender,
      };
      handles.sender = sender;
      handles.transceiver = transceiver;
      this.transceivers.push(transceiver);
      return transceiver;
    }
    async createOffer() { return { type: "offer", sdp: "v=0 offer" }; }
    async setLocalDescription() { /* noop */ }
    async setRemoteDescription() { /* noop */ }
    addEventListener() { /* noop */ }
    removeEventListener() { /* noop */ }
    close() { /* noop */ }
  }
  vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
  return handles;
}

async function startActiveSession() {
  vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
  vi.mocked(createLiveSession).mockResolvedValue({
    live_session_id: "rts_1",
    agent_id: "agent_1",
    agent_session_id: "asess_1",
    openai_session_id: "live_1",
    sdp_answer: "v=0 answer",
    status: "active",
  } as any);
  vi.mocked(getLiveSession).mockResolvedValue(activeSnapshot as any);
  vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
  installFakeMedia();
  const rendered = render(<MemoryRouter><RealtimePage /></MemoryRouter>);
  await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "開始" }));
  const textarea = screen.getByLabelText("テキスト入力") as HTMLTextAreaElement;
  await waitFor(() => expect(textarea).not.toBeDisabled());
  return { ...rendered, textarea };
}

describe("RealtimePage", () => {
  it("disables start and shows reason when api key is missing", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue({ ...baseStatus, api_key_configured: false });
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/API キーが設定されていません/)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "開始" })).toBeDisabled();
  });

  it("remembers last selected agent", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    localStorage.setItem("obsidian-ai-hub:realtime-agent-id", "agent_1");
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect(select.value).toBe("agent_1");
  });

  it("falls back to configured settings for corrupted stored values", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    localStorage.setItem("obsidian-ai-hub:realtime-settings", JSON.stringify({
      voice: "",
      speech_eagerness: "bogus",
      idle_timeout_s: null,
      instructions: { speech_pace: "warp", backchannel_policy: "loud" },
    }));
    const { sanitizeSettings } = await import("./RealtimePage");
    const sanitized = sanitizeSettings(
      JSON.parse(localStorage.getItem("obsidian-ai-hub:realtime-settings") || "{}"),
      {
        voice: "harema",
        speech_eagerness: "medium",
        idle_timeout_s: 60,
        instructions: baseStatus.instructions,
      },
    );
    expect(sanitized.voice).toBe("harema");
    expect(sanitized.speech_eagerness).toBe("medium");
    expect(sanitized.idle_timeout_s).toBe(60);
    expect(sanitized.instructions.speech_pace).toBe("normal");
    expect(sanitized.instructions.backchannel_policy).toBe("moderate");
  });

  it("sends saved session settings to createLiveSession", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      status: "active",
      inference_state: "active",
      finalization_state: "pending",
      usage_seconds: 0,
      close_reason: null,
      error: null,
      conversation_revision: 0,
      created_at: null,
      started_at: null,
      ended_at: null,
      delegations: [],
    } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    localStorage.setItem("obsidian-ai-hub:realtime-settings", JSON.stringify({
      voice: "shida",
      speech_eagerness: "high",
      idle_timeout_s: 25,
      instructions: { ...baseStatus.instructions, assistant_name: "ハル" },
    }));
    const track = { stop: vi.fn(), enabled: true };
    const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue(stream) },
    });
    class FakePeerConnection {
      iceGatheringState = "complete";
      connectionState = "new";
      localDescription = { sdp: "v=0 offer" };
      createDataChannel() {
        return { close: vi.fn(), onmessage: null, readyState: "open", send: vi.fn() };
      }
      addTrack() { /* noop */ }
      async createOffer() { return { type: "offer", sdp: "v=0 offer" }; }
      async setLocalDescription() { /* noop */ }
      async setRemoteDescription() { /* noop */ }
      addEventListener() { /* noop */ }
      removeEventListener() { /* noop */ }
      close() { /* noop */ }
    }
    vi.stubGlobal("RTCPeerConnection", FakePeerConnection);

    const { container, unmount } = render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    const startButton = screen.getByRole("button", { name: "開始" });
    startButton.click();
    await waitFor(() => expect(createLiveSession).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createLiveSession).mock.calls[0][0]).toMatchObject({
      agent_id: "agent_1",
      voice: "shida",
      speech_eagerness: "high",
      idle_timeout_s: 25,
      instructions: expect.objectContaining({ assistant_name: "ハル" }),
    });
    expect(container).toBeTruthy();
    unmount();
    vi.unstubAllGlobals();
  });

  it("keeps the typed composer disabled until the session is active and sends with Enter", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    const idle = render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    const idleTextarea = screen.getByLabelText("テキスト入力") as HTMLTextAreaElement;
    expect(idleTextarea).toBeDisabled();
    expect(screen.getByRole("button", { name: "送信" })).toBeDisabled();
    idle.unmount();
    vi.unstubAllGlobals();

    vi.mocked(submitLiveTypedInput).mockResolvedValue({
      fragment: {
        id: 7, speaker: "user", source: "typed", delta: "taro@example.com",
        start_ms: 1000, end_ms: 1000, created_at: "2026-01-01T00:00:00+00:00",
      },
      append_status: "sent",
    });
    const { container, textarea, unmount } = await startActiveSession();
    fireEvent.change(textarea, { target: { value: "  taro@example.com  " } });
    expect(container.textContent).toContain("16/400");
    fireEvent.keyDown(textarea, { key: "Enter" });
    await waitFor(() => expect(submitLiveTypedInput).toHaveBeenCalledTimes(1));
    expect(vi.mocked(submitLiveTypedInput).mock.calls[0].slice(0, 2))
      .toEqual(["rts_1", "taro@example.com"]);
    await waitFor(() => expect(textarea.value).toBe(""));
    expect(container.textContent).toContain("taro@example.com");
    unmount();
    vi.unstubAllGlobals();
  });

  it("uses the chat send-mode setting for the typed composer shortcut", async () => {
    localStorage.setItem("obsidian-ai-hub:chat-send-mode", "newline");
    vi.mocked(submitLiveTypedInput).mockResolvedValue({
      fragment: {
        id: 8, speaker: "user", source: "typed", delta: "改行モード",
        start_ms: 1000, end_ms: 1000, created_at: "2026-01-01T00:00:00+00:00",
      },
      append_status: "sent",
    });
    const { textarea, unmount } = await startActiveSession();
    fireEvent.change(textarea, { target: { value: "改行モード" } });
    fireEvent.keyDown(textarea, { key: "Enter" });
    expect(submitLiveTypedInput).not.toHaveBeenCalled();
    fireEvent.keyDown(textarea, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(submitLiveTypedInput).toHaveBeenCalledTimes(1));
    unmount();
    vi.unstubAllGlobals();
  });

  it("keeps saved typed input and offers append retry on failure", async () => {
    const savedFragment = {
      id: 9, speaker: "user", source: "typed", delta: "mail@example.com",
      start_ms: 1000, end_ms: 1000, created_at: "2026-01-01T00:00:00+00:00",
    };
    vi.mocked(submitLiveTypedInput).mockRejectedValue(new ApiError(502, "append_failed", {
      error: "append_failed",
      append_status: "failed",
      fragment: savedFragment,
    }));
    vi.mocked(retryLiveTypedInputAppend).mockResolvedValue({
      fragment: savedFragment,
      append_status: "sent",
    });
    const { container, textarea, unmount } = await startActiveSession();
    fireEvent.change(textarea, { target: { value: "mail@example.com" } });
    fireEvent.keyDown(textarea, { key: "Enter" });
    await waitFor(() => expect(screen.getByRole("button", { name: "再送" })).toBeInTheDocument());
    expect(textarea.value).toBe("");
    expect(container.textContent).toContain("mail@example.com");
    fireEvent.click(screen.getByRole("button", { name: "再送" }));
    await waitFor(() => expect(retryLiveTypedInputAppend).toHaveBeenCalledWith("rts_1", 9));
    await waitFor(() => expect(screen.queryByRole("button", { name: "再送" })).toBeNull());
    unmount();
    vi.unstubAllGlobals();
  });

  it("keeps the client_event_id for retrying an ambiguous network failure", async () => {
    vi.mocked(submitLiveTypedInput)
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce({
        fragment: {
          id: 10, speaker: "user", source: "typed", delta: "再送テキスト",
          start_ms: 1000, end_ms: 1000, created_at: "2026-01-01T00:00:00+00:00",
        },
        append_status: "sent",
      });
    const { container, textarea, unmount } = await startActiveSession();
    fireEvent.change(textarea, { target: { value: "再送テキスト" } });
    fireEvent.keyDown(textarea, { key: "Enter" });
    await waitFor(() => expect(screen.getByRole("button", { name: "再送" })).toBeInTheDocument());
    expect(textarea).toBeDisabled();
    expect(container.textContent).not.toContain("Failed to fetch");
    fireEvent.click(screen.getByRole("button", { name: "再送" }));
    await waitFor(() => expect(submitLiveTypedInput).toHaveBeenCalledTimes(2));
    const firstId = vi.mocked(submitLiveTypedInput).mock.calls[0][2];
    const secondId = vi.mocked(submitLiveTypedInput).mock.calls[1][2];
    expect(secondId).toBe(firstId);
    await waitFor(() => expect(textarea.value).toBe(""));
    expect(container.textContent).toContain("再送テキスト");
    unmount();
    vi.unstubAllGlobals();
  });

  it("loads a resume preview, applies source settings, and sends the resume source", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(getLiveResumePreview).mockResolvedValue({
      source_live_session_id: "rts_src",
      source_created_at: "2026-01-01T09:00:00+00:00",
      source_started_at: "2026-01-01T09:00:01+00:00",
      source_ended_at: "2026-01-01T09:01:00+00:00",
      agent_id: "agent_1",
      agent_name: "Agent One",
      settings: {
        voice: "shida",
        speech_eagerness: "high",
        idle_timeout_s: 25,
        instructions_overrides: { assistant_name: "引き継ぎ" },
      },
      eligible: true,
      reason: null,
      messages: [
        { role: "developer", kind: "history_instruction", text: "履歴" },
        { role: "user", kind: "turn", text: "前回の発話", item_id: "t1" },
      ],
      message_count: 2,
      estimated_tokens: 20,
      truncated: true,
      content_hash: "hash",
      unfinished: [{
        kind: "hitl",
        delegation_id: "item_1",
        status: "pending_user",
        hitl_run_id: "hrun_1",
        agent_session_id: "asess_1",
        label: "確認待ちの依頼",
        created_at: null,
      }],
    } as any);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      resumed_from_live_session_id: "rts_src",
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue(activeSnapshot as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    installFakeMedia();

    const { container, unmount } = render(
      <MemoryRouter initialEntries={["/realtime?resume_from=rts_src"]}>
        <RealtimePage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(getLiveResumePreview).toHaveBeenCalledWith("rts_src"));
    await waitFor(() => expect(screen.getByRole("button", { name: "会話を再開" })).not.toBeDisabled());
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect(select.value).toBe("agent_1");
    expect(select).toBeDisabled();
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toContain("/hitl?run_id=hrun_1");
    expect(hrefs).toContain("/agents?session_id=asess_1");
    expect(container.textContent).toContain("前回の発話");

    fireEvent.click(screen.getByRole("button", { name: "会話を再開" }));
    await waitFor(() => expect(createLiveSession).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createLiveSession).mock.calls[0][0]).toMatchObject({
      agent_id: "agent_1",
      resume_from_live_session_id: "rts_src",
      voice: "shida",
      speech_eagerness: "high",
      idle_timeout_s: 25,
      instructions: expect.objectContaining({ assistant_name: "引き継ぎ" }),
    });
    unmount();
    vi.unstubAllGlobals();
  });

  it("disables resume start when the preview is not eligible", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(getLiveResumePreview).mockResolvedValue({
      source_live_session_id: "rts_src",
      source_created_at: null,
      source_started_at: null,
      source_ended_at: null,
      agent_id: "agent_1",
      agent_name: "Agent One",
      settings: { voice: "harema", speech_eagerness: "medium", idle_timeout_s: 60, instructions_overrides: null },
      eligible: false,
      reason: "resume_source_empty",
      messages: [],
      message_count: 0,
      estimated_tokens: 0,
      truncated: false,
      content_hash: "",
      unfinished: [],
    } as any);
    render(
      <MemoryRouter initialEntries={["/realtime?resume_from=rts_src"]}>
        <RealtimePage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(getLiveResumePreview).toHaveBeenCalledWith("rts_src"));
    await waitFor(() => expect(screen.getByRole("button", { name: "会話を再開" })).toBeDisabled());
    expect(createLiveSession).not.toHaveBeenCalled();
  });

  it("negotiates video and sends camera/screen state with replaceTrack", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState).mockResolvedValue({
      video_event: { id: 1, state: "screen", start_ms: 0, append_state: "sent", created_at: null },
      append_status: "sent",
    });
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "画面共有" })).toBeInTheDocument());
    expect(media.transceiver?.direction).toBe("sendonly");

    fireEvent.click(screen.getByRole("button", { name: "画面共有" }));
    await waitFor(() => expect(media.getDisplayMedia).toHaveBeenCalledWith({ video: true, audio: false }));
    await waitFor(() => expect(media.sender?.replaceTrack).toHaveBeenCalledWith(media.screenTrack));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledWith(
      "rts_1", "screen", expect.any(String)));
    await waitFor(() => expect(screen.getByRole("button", { name: "映像を停止" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "映像を停止" }));
    await waitFor(() => expect(media.sender?.replaceTrack).toHaveBeenCalledWith(null));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledWith(
      "rts_1", "off", expect.any(String)));
    expect(media.screenTrack.stop).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("button", { name: "映像を停止" })).toBeNull());
  });

  it("records a stop before starting a different video source", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState).mockResolvedValue({
      video_event: { id: 1, state: "screen", start_ms: 0, append_state: "sent", created_at: null },
      append_status: "sent",
    });
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "カメラ共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "カメラ共有" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "画面共有" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(3));
    expect(vi.mocked(reportLiveVideoState).mock.calls.map((call) => call[1])).toEqual([
      "camera", "off", "screen",
    ]);
    expect(media.cameraTrack.stop).toHaveBeenCalled();
    expect(media.screenTrack.stop).not.toHaveBeenCalled();
  });

  it("keeps audio running when camera permission is denied", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    const media = installFakeVideoMedia();
    media.denyCamera = true;
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "カメラ共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "カメラ共有" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(reportLiveVideoState).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "映像を停止" })).toBeNull();
    expect(screen.getByLabelText("テキスト入力")).not.toBeDisabled();
  });

  it("falls back to audio-only UI when the answer rejects video", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: false,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: false } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByLabelText("テキスト入力")).not.toBeDisabled());
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "カメラ共有" })).toBeNull();
    expect(screen.queryByRole("button", { name: "画面共有" })).toBeNull();
  });

  it("stops sharing when the browser ends the track and retries failed state reports", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState)
      .mockRejectedValueOnce(new ApiError(502, "append_failed", { error: "append_failed" }))
      .mockResolvedValue({
        video_event: { id: 1, state: "off", start_ms: 0, append_state: "sent", created_at: null },
        append_status: "sent",
      });
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "カメラ共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "カメラ共有" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "映像状態を再送" })).toBeInTheDocument());
    const firstEventId = vi.mocked(reportLiveVideoState).mock.calls[0][2];
    fireEvent.click(screen.getByRole("button", { name: "映像状態を再送" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(2));
    expect(vi.mocked(reportLiveVideoState).mock.calls[1][2]).toBe(firstEventId);
    expect(vi.mocked(reportLiveVideoState).mock.calls[1][1]).toBe("camera");

    media.cameraTrack.emitEnded();
    await waitFor(() => expect(media.sender?.replaceTrack).toHaveBeenCalledWith(null));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledWith(
      "rts_1", "off", expect.any(String)));
    await waitFor(() => expect(screen.queryByRole("button", { name: "映像を停止" })).toBeNull());
  });

  it("supersedes a failed state report with a newer transition instead of blocking it", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState)
      .mockRejectedValueOnce(new ApiError(502, "append_failed", { error: "append_failed" }))
      .mockResolvedValue({
        video_event: { id: 2, state: "off", start_ms: 0, append_state: "sent", created_at: null },
        append_status: "sent",
      });
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "カメラ共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "カメラ共有" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "映像を停止" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(2));
    expect(vi.mocked(reportLiveVideoState).mock.calls[1][1]).toBe("off");
    await waitFor(() => expect(screen.queryByRole("button", { name: "映像状態を再送" })).toBeNull());
    expect(media.cameraTrack.stop).toHaveBeenCalled();
  });

  it("stops local video when the server rejects video state for the session", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState).mockRejectedValue(
      new ApiError(409, "video_not_enabled", { error: "video_not_enabled" }),
    );
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "画面共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "画面共有" }));
    await waitFor(() => expect(media.sender?.replaceTrack).toHaveBeenCalledWith(null));
    await waitFor(() => expect(screen.queryByRole("button", { name: "映像を停止" })).toBeNull());
    expect(media.screenTrack.stop).toHaveBeenCalled();
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("shows standby state on the video indicator while sharing continues", async () => {
    vi.mocked(getLiveStatus).mockResolvedValue(baseStatus);
    vi.mocked(createLiveSession).mockResolvedValue({
      live_session_id: "rts_1",
      agent_id: "agent_1",
      agent_session_id: "asess_1",
      openai_session_id: "live_1",
      sdp_answer: "v=0 answer",
      status: "active",
      video_enabled: true,
    } as any);
    vi.mocked(getLiveSession).mockResolvedValue({ ...activeSnapshot, video_enabled: true } as any);
    vi.mocked(closeLiveSession).mockResolvedValue({ status: "closed" } as any);
    vi.mocked(reportLiveVideoState).mockResolvedValue({
      video_event: { id: 1, state: "screen", start_ms: 0, append_state: "sent", created_at: null },
      append_status: "sent",
    });
    const media = installFakeVideoMedia();
    render(<MemoryRouter><RealtimePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "開始" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "開始" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "画面共有" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "画面共有" }));
    await waitFor(() => expect(reportLiveVideoState).toHaveBeenCalledTimes(1));
    vi.mocked(getLiveSession).mockResolvedValue({
      ...activeSnapshot, video_enabled: true, inference_state: "standby",
    } as any);
    await waitFor(
      () => expect(screen.getByText(/待機中・映像共有中/)).toBeInTheDocument(),
      { timeout: 3000 },
    );
    expect(media.screenTrack.stop).not.toHaveBeenCalled();
    expect(media.sender?.replaceTrack).not.toHaveBeenCalledWith(null);
  });

  it("shows no end reason while a session is active", async () => {
    const { endReasonLabel } = await import("./realtimeFormat");
    expect(endReasonLabel(null)).toBeNull();
    expect(endReasonLabel({
      live_session_id: "rts_1", agent_id: "a", agent_session_id: "s",
      status: "active", inference_state: "active", finalization_state: "pending",
      usage_seconds: 0, close_reason: null, error: null, conversation_revision: 0,
      created_at: null, started_at: null, ended_at: null, delegations: [],
    })).toBeNull();
    expect(endReasonLabel({
      live_session_id: "rts_1", agent_id: "a", agent_session_id: "s",
      status: "closed", inference_state: "active", finalization_state: "confirmed",
      usage_seconds: 3, close_reason: "expired", error: null, conversation_revision: 0,
      created_at: null, started_at: null, ended_at: null, delegations: [],
    })).not.toBeNull();
  });
});
