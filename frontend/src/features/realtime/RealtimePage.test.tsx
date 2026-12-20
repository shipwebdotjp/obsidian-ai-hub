import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import RealtimePage from "./RealtimePage";
import { getLiveStatus, listAgents, createLiveSession, getLiveSession, closeLiveSession } from "../../api/client";

vi.mock("../../api/client", () => ({
  getLiveStatus: vi.fn(),
  listAgents: vi.fn(),
  createLiveSession: vi.fn(),
  getLiveSession: vi.fn(),
  closeLiveSession: vi.fn(),
  closeLiveSessionKeepalive: vi.fn(),
  cancelLiveDelegation: vi.fn(),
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
  localStorage.clear();
  sessionStorage.clear();
});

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
