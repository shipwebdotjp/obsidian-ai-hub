import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import RealtimeHistoryPage from "./RealtimeHistoryPage";
import RealtimeHistoryDetailPage from "./RealtimeHistoryDetailPage";
import { getLiveHistoryRecord, listLiveHistory } from "../../api/client";
import {
  agentDisplayName,
  buildVideoTimelineMarkers,
  formatCallDuration,
  groupTranscriptFragments,
} from "./realtimeFormat";

vi.mock("../../api/client", () => ({
  listLiveHistory: vi.fn(),
  getLiveHistoryRecord: vi.fn(),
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

const fragment = (overrides: Record<string, unknown> = {}) => ({
  id: 1,
  speaker: "user",
  delta: "発話",
  start_ms: 0,
  end_ms: 500,
  created_at: "2026-01-01T00:00:00+00:00",
  ...overrides,
});

const listSession = (overrides: Record<string, unknown> = {}) => ({
  live_session_id: "rts_1",
  agent_id: "agent_1",
  agent_name: "Agent One",
  status: "closed",
  inference_state: "active",
  finalization_state: "confirmed",
  usage_seconds: 12.6,
  close_reason: "close_requested",
  error: null,
  created_at: "2026-01-01T10:00:00+00:00",
  started_at: "2026-01-01T10:00:01+00:00",
  ended_at: "2026-01-01T10:01:01+00:00",
  delegation_count: 1,
  ...overrides,
});

beforeEach(() => {
  vi.mocked(listLiveHistory).mockReset();
  vi.mocked(getLiveHistoryRecord).mockReset();
});

describe("realtime history format helpers", () => {
  it("groups contiguous same-speaker fragments and keeps gaps ordered", () => {
    const segments = groupTranscriptFragments([
      fragment({ id: 2, speaker: "assistant", delta: "応答", start_ms: 1200, end_ms: 1500 }),
      fragment({ id: 1, delta: "こん", start_ms: 0, end_ms: 500 }),
      fragment({ id: 3, delta: "にちは", start_ms: 600, end_ms: 900 }),
      fragment({ id: 4, delta: "別の", start_ms: 4000, end_ms: 4500 }),
    ]);
    expect(segments).toEqual([
      { speaker: "user", source: "voice", text: "こんにちは", startMs: 0, endMs: 900 },
      { speaker: "assistant", source: "voice", text: "応答", startMs: 1200, endMs: 1500 },
      { speaker: "user", source: "voice", text: "別の", startMs: 4000, endMs: 4500 },
    ]);
  });

  it("keeps typed input separate from adjacent voice captions", () => {
    const segments = groupTranscriptFragments([
      fragment({ id: 1, source: "voice", delta: "発話", start_ms: 0, end_ms: 500 }),
      fragment({ id: 2, source: "typed", delta: "taro@example.com", start_ms: 600, end_ms: 600 }),
      fragment({ id: 3, source: "typed", delta: "山田太郎", start_ms: 700, end_ms: 700 }),
    ]);
    expect(segments).toEqual([
      { speaker: "user", source: "voice", text: "発話", startMs: 0, endMs: 500 },
      { speaker: "user", source: "typed", text: "taro@example.com", startMs: 600, endMs: 600 },
      { speaker: "user", source: "typed", text: "山田太郎", startMs: 700, endMs: 700 },
    ]);
  });

  it("returns null call duration when either timestamp is missing", () => {
    expect(formatCallDuration(null, "2026-01-01T10:00:00+00:00")).toBeNull();
    expect(formatCallDuration("2026-01-01T10:00:00+00:00", null)).toBeNull();
    expect(formatCallDuration("2026-01-01T10:00:00+00:00", "2026-01-01T10:00:35+00:00"))
      .toBe("00:35");
  });

  it("falls back to the agent id for missing agent names", () => {
    expect(agentDisplayName({ agent_id: "agent_x", agent_name: null }))
      .toContain("agent_x");
    expect(agentDisplayName({ agent_id: "agent_x", agent_name: "Name" }))
      .toBe("Name");
  });

  it("builds video start/stop markers from state transitions sorted by time", () => {
    expect(buildVideoTimelineMarkers([
      { id: 4, state: "camera", start_ms: 400, created_at: null },
      { id: 3, state: "off", start_ms: 300, created_at: null },
      { id: 1, state: "camera", start_ms: 100, created_at: null },
      { id: 5, state: "off", start_ms: 500, created_at: null },
      { id: 2, state: "screen", start_ms: 200, created_at: null },
    ])).toEqual([
      { id: 1, kind: "start", source: "camera", startMs: 100 },
      { id: 2, kind: "start", source: "screen", startMs: 200 },
      { id: 3, kind: "stop", source: "screen", startMs: 300 },
      { id: 4, kind: "start", source: "camera", startMs: 400 },
      { id: 5, kind: "stop", source: "camera", startMs: 500 },
    ]);
  });
});

describe("RealtimeHistoryPage", () => {
  it("loads a page and links each row to its history detail", async () => {
    vi.mocked(listLiveHistory).mockResolvedValue({
      sessions: [
        listSession(),
        listSession({ live_session_id: "rts_2", agent_name: null, agent_id: "agent_deleted" }),
      ],
      total: 21,
      limit: 20,
      offset: 0,
    } as any);

    const { container } = render(
      <MemoryRouter>
        <RealtimeHistoryPage />
      </MemoryRouter>,
    );

    await waitFor(() => expect(listLiveHistory).toHaveBeenCalledWith({ limit: 20, offset: 0 }));
    await waitFor(() => expect(screen.getByRole("button", { name: "次へ" })).not.toBeDisabled());
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toContain("/realtime/history/rts_1");
    expect(hrefs).toContain("/realtime/history/rts_2");
    expect(container.textContent).toContain("agent_deleted");

    screen.getByRole("button", { name: "次へ" }).click();
    await waitFor(() => expect(listLiveHistory).toHaveBeenCalledWith({ limit: 20, offset: 20 }));
  });
});

describe("RealtimeHistoryDetailPage", () => {
  it("renders transcript, settings, delegation links and summary", async () => {
    vi.mocked(getLiveHistoryRecord).mockResolvedValue({
      ...listSession({
        finalization_state: "confirmed",
        delegation_count: 1,
        started_at: "2026-01-01T10:00:00+00:00",
        ended_at: "2026-01-01T10:00:35+00:00",
      }),
      conversation_revision: 3,
      settings: {
        model: "gpt-live-1.2",
        voice: "harema",
        speech_eagerness: "medium",
        idle_timeout_s: 60,
        instructions: "effective instructions",
        instructions_overrides: { assistant_name: "ハル" },
      },
      fragments: [
        fragment({ id: 1, delta: "こん", start_ms: 0, end_ms: 500 }),
        fragment({ id: 2, delta: "にちは", start_ms: 600, end_ms: 900 }),
        fragment({ id: 3, speaker: "assistant", delta: "はい", start_ms: 1200, end_ms: 1500 }),
      ],
      delegations: [{
        delegation_id: "item_1",
        status: "succeeded",
        offset_ms: 1000,
        task_text: "予定確認",
        run_id: "arun_1",
        agent_session_id: "asess_1",
        hitl_run_id: "hrun_1",
        cancel_reason: null,
        error: null,
        created_at: "2026-01-01T10:00:10+00:00",
        started_at: null,
        completed_at: "2026-01-01T10:00:20+00:00",
      }],
      voice_answers: [{
        live_session_id: "rts_1",
        hitl_run_id: "hrun_1",
        delegation_id: "item_1",
        question_key: "q1",
        answered_via: "voice",
        fragment_ids: [4],
        created_at: "2026-01-01T10:00:15+00:00",
      }],
    } as any);

    const { container } = render(
      <MemoryRouter initialEntries={["/realtime/history/rts_1"]}>
        <Routes>
          <Route path="/realtime/history/:liveSessionId" element={<RealtimeHistoryDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(getLiveHistoryRecord).toHaveBeenCalledWith("rts_1"));
    await waitFor(() => expect(container.textContent).toContain("effective instructions"));

    expect(container.textContent).toContain("こんにちは");
    expect(container.textContent).toContain("予定確認");
    expect(container.textContent).toContain("音声で回答");
    expect(container.textContent).toContain("00:35");
    expect(container.textContent).toContain("13 秒");
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toContain("/hitl?run_id=hrun_1");
    expect(hrefs).toContain("/agents?session_id=asess_1");
  });

  it("renders video sharing markers interleaved with transcript segments", async () => {
    vi.mocked(getLiveHistoryRecord).mockResolvedValue({
      ...listSession({
        live_session_id: "rts_video",
        video_enabled: true,
        delegation_count: 0,
      }),
      conversation_revision: 1,
      settings: {
        model: "gpt-live-1.2",
        voice: "harema",
        speech_eagerness: "medium",
        idle_timeout_s: 60,
        instructions: "effective instructions",
        instructions_overrides: null,
      },
      fragments: [
        fragment({ id: 1, delta: "映像を見て", start_ms: 1000, end_ms: 1500 }),
        fragment({ id: 2, speaker: "assistant", delta: "確認します", start_ms: 2500, end_ms: 3000 }),
      ],
      video_events: [
        { id: 1, state: "screen", start_ms: 500, created_at: "2026-01-01T10:00:00+00:00" },
        { id: 2, state: "off", start_ms: 2000, created_at: "2026-01-01T10:00:02+00:00" },
      ],
      delegations: [],
      seed: null,
    } as any);
    const { container } = render(
      <MemoryRouter initialEntries={["/realtime/history/rts_video"]}>
        <Routes>
          <Route path="/realtime/history/:liveSessionId" element={<RealtimeHistoryDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(getLiveHistoryRecord).toHaveBeenCalledWith("rts_video"));
    await waitFor(() => expect(container.querySelectorAll("[data-video-marker]")).toHaveLength(2));
    const markers = Array.from(container.querySelectorAll("[data-video-marker]"));
    expect(markers[0].getAttribute("data-video-kind")).toBe("start");
    expect(markers[0].getAttribute("data-video-source")).toBe("screen");
    expect(markers[1].getAttribute("data-video-kind")).toBe("stop");
    expect(markers[1].getAttribute("data-video-source")).toBe("screen");
    const text = container.textContent || "";
    expect(text.indexOf("映像を見て")).toBeGreaterThan(text.indexOf("画面共有開始"));
    expect(text.indexOf("確認します")).toBeGreaterThan(text.indexOf("画面共有停止"));
    expect(container.textContent).not.toContain("録画");
  });

  it("links eligible sessions to resume and shows parent and seed provenance", async () => {
    vi.mocked(getLiveHistoryRecord).mockResolvedValue({
      ...listSession({
        live_session_id: "rts_child",
        resumed_from_live_session_id: "rts_parent",
        resume_eligible: true,
        resume_unavailable_reason: null,
      }),
      conversation_revision: 1,
      settings: {
        model: "gpt-live-1.2",
        voice: "harema",
        speech_eagerness: "medium",
        idle_timeout_s: 60,
        instructions: "effective instructions",
        instructions_overrides: null,
      },
      fragments: [fragment({ id: 1, delta: "子セッションの発話" })],
      delegations: [],
      seed: {
        seed_id: "rseed_1",
        source_live_session_id: "rts_parent",
        messages: [
          { role: "developer", kind: "history_instruction", text: "history" },
          { role: "user", kind: "turn", text: "親セッションの発話" },
        ],
        message_count: 2,
        estimated_tokens: 30,
        truncated: false,
        content_hash: "hash",
        unfinished: [],
        created_at: "2026-01-01T10:00:00+00:00",
      },
    } as any);

    const { container } = render(
      <MemoryRouter initialEntries={["/realtime/history/rts_child"]}>
        <Routes>
          <Route path="/realtime/history/:liveSessionId" element={<RealtimeHistoryDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(getLiveHistoryRecord).toHaveBeenCalledWith("rts_child"));
    await waitFor(() => expect(container.textContent).toContain("親セッションの発話"));
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).toContain("/realtime?resume_from=rts_child");
    expect(hrefs).toContain("/realtime/history/rts_parent");
  });

  it("does not link ineligible sessions to resume", async () => {
    vi.mocked(getLiveHistoryRecord).mockResolvedValue({
      ...listSession({
        live_session_id: "rts_closed",
        status: "closed",
        close_reason: "content",
        resumed_from_live_session_id: null,
        resume_eligible: false,
        resume_unavailable_reason: "resume_source_content_closed",
      }),
      conversation_revision: 1,
      settings: {
        model: "gpt-live-1.2",
        voice: "harema",
        speech_eagerness: "medium",
        idle_timeout_s: 60,
        instructions: "effective instructions",
        instructions_overrides: null,
      },
      fragments: [fragment({ id: 1, delta: "発話" })],
      delegations: [],
      seed: null,
    } as any);
    const { container } = render(
      <MemoryRouter initialEntries={["/realtime/history/rts_closed"]}>
        <Routes>
          <Route path="/realtime/history/:liveSessionId" element={<RealtimeHistoryDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(getLiveHistoryRecord).toHaveBeenCalledWith("rts_closed"));
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs).not.toContain("/realtime?resume_from=rts_closed");
  });
});
