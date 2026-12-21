import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ApiError,
  cancelLiveDelegation,
  closeLiveSession,
  closeLiveSessionKeepalive,
  createLiveSession,
  getHitlRun,
  getLiveResumePreview,
  getLiveSession,
  getLiveStatus,
  listAgents,
  reportLiveVideoState,
  retryLiveTypedInputAppend,
  submitLiveTypedInput,
  type LiveDelegation,
  type LiveInstructionSettings,
  type LiveResumePreview,
  type LiveSessionSnapshot,
  type LiveStatus,
  type LiveTypedFragment,
  type LiveVoiceAnswer,
} from "../../api/client";
import type { Agent, HitlRunDetail } from "../../api/types";
import InlineHitlPanel from "../hitl/InlineHitlPanel";
import { voiceAnsweredQuestionKeysFor } from "../../utils/hitl";
import { ROUTES, realtimeResumePath } from "../../constants/routes";
import { getErrorMessage } from "../../utils/error";
import {
  getChatInputPlaceholder,
  shouldSendOnEnter,
  useChatSendMode,
} from "../settings/chatSendMode";
import {
  TERMINAL_LIVE_STATUSES,
  canMergeCaption,
  delegationStatusLabel,
  endReasonLabel,
  formatDuration,
  resumeUnavailableLabel,
  unfinishedStatusLabel,
} from "./realtimeFormat";

const AGENT_STORAGE_KEY = "obsidian-ai-hub:realtime-agent-id";
const SESSION_STORAGE_KEY = "obsidian-ai-hub:realtime-live-session-id";
const SETTINGS_STORAGE_KEY = "obsidian-ai-hub:realtime-settings";

const FALLBACK_VOICES = ["harema", "shida"];
const IDLE_TIMEOUT_MIN = 5;
const IDLE_TIMEOUT_MAX = 60;
// Fallback when /live/status has not loaded yet; the server value is authoritative.
const DEFAULT_TYPED_INPUT_MAX_CHARS = 400;

const EAGERNESS_OPTIONS = ["low", "medium", "high"];
const SPEECH_PACE_OPTIONS = ["slow", "normal", "fast"];
const BACKCHANNEL_OPTIONS = ["none", "moderate", "frequent", "very_frequent"];

const FALLBACK_INSTRUCTIONS: LiveInstructionSettings = {
  assistant_name: "",
  user_name: "",
  tone: "簡潔で自然に話す。親しみやすく落ち着いた口調。",
  speech_pace: "normal",
  backchannel_policy: "moderate",
  interruption_policy: "ユーザーが話し始めたら発話を止め、最後まで聞いてから応答する。",
  patience: "質問や回答のあとはユーザーの番として、沈黙だけで追いかけない。",
  in_progress_speech: "バックエンドでの処理中は、短く確認してから待つ。",
  extra: "",
};

interface SessionSettings {
  voice: string;
  speech_eagerness: string;
  idle_timeout_s: number;
  instructions: LiveInstructionSettings;
}

const FALLBACK_SETTINGS: SessionSettings = {
  voice: "harema",
  speech_eagerness: "medium",
  idle_timeout_s: 60,
  instructions: FALLBACK_INSTRUCTIONS,
};

function settingsFromStatus(status: LiveStatus): SessionSettings {
  const instructions = { ...FALLBACK_INSTRUCTIONS, ...(status.instructions || {}) };
  return {
    voice: status.voice || FALLBACK_SETTINGS.voice,
    speech_eagerness: status.speech_eagerness || FALLBACK_SETTINGS.speech_eagerness,
    idle_timeout_s: status.idle_timeout_s || FALLBACK_SETTINGS.idle_timeout_s,
    instructions,
  };
}

export function sanitizeSettings(raw: unknown, defaults: SessionSettings): SessionSettings {
  if (!raw || typeof raw !== "object") return defaults;
  const r = raw as Record<string, unknown>;
  const ri = (r.instructions && typeof r.instructions === "object"
    ? r.instructions
    : {}) as Record<string, unknown>;
  const str = (value: unknown, fallback: string) =>
    typeof value === "string" ? value : fallback;

  const rawVoice = str(r.voice, defaults.voice).trim();
  const voice = rawVoice || defaults.voice;
  const rawEagerness = str(r.speech_eagerness, defaults.speech_eagerness);
  const speech_eagerness = EAGERNESS_OPTIONS.includes(rawEagerness)
    ? rawEagerness
    : defaults.speech_eagerness;
  const rawIdle =
    typeof r.idle_timeout_s === "number"
    || (typeof r.idle_timeout_s === "string" && r.idle_timeout_s.trim() !== "")
      ? Number(r.idle_timeout_s)
      : NaN;
  const idle_timeout_s = Number.isFinite(rawIdle)
    ? Math.min(IDLE_TIMEOUT_MAX, Math.max(IDLE_TIMEOUT_MIN, Math.round(rawIdle)))
    : defaults.idle_timeout_s;

  const instructions: LiveInstructionSettings = { ...defaults.instructions };
  for (const key of Object.keys(instructions) as (keyof LiveInstructionSettings)[]) {
    if (typeof ri[key] === "string") instructions[key] = ri[key] as string;
  }
  if (!SPEECH_PACE_OPTIONS.includes(instructions.speech_pace)) {
    instructions.speech_pace = defaults.instructions.speech_pace;
  }
  if (!BACKCHANNEL_OPTIONS.includes(instructions.backchannel_policy)) {
    instructions.backchannel_policy = defaults.instructions.backchannel_policy;
  }
  return { voice, speech_eagerness, idle_timeout_s, instructions };
}

function readStoredSettings(defaults: SessionSettings): SessionSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!raw) return defaults;
    return sanitizeSettings(JSON.parse(raw), defaults);
  } catch {
    return defaults;
  }
}

function persistSettings(settings: SessionSettings): void {
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
  } catch {
    /* ignore storage failures */
  }
}

function settingsFromResumePreview(
  preview: LiveResumePreview,
  defaults: SessionSettings,
): SessionSettings {
  return sanitizeSettings({
    voice: preview.settings.voice || defaults.voice,
    speech_eagerness: preview.settings.speech_eagerness || defaults.speech_eagerness,
    idle_timeout_s: preview.settings.idle_timeout_s ?? defaults.idle_timeout_s,
    instructions: {
      ...defaults.instructions,
      ...(preview.settings.instructions_overrides || {}),
    },
  }, defaults);
}

interface CaptionSegment {
  speaker: "user" | "assistant";
  source: "voice" | "typed";
  text: string;
  startMs: number;
  endMs: number;
}

function typedInputErrorMessageForCode(
  code: string | undefined,
  fallback: string,
  maxChars: number,
): string {
  switch (code) {
    case "invalid_text_empty":
      return "テキストを入力してください。";
    case "invalid_text_too_long":
      return `テキストは${maxChars}文字以内で入力してください。`;
    case "invalid_text_control":
      return "使用できない制御文字が含まれています。";
    case "session_not_active":
      return "会話中のみテキストを送信できます。";
    case "client_event_id_conflict":
      return "テキストを送信できませんでした。もう一度お試しください。";
    case "append_failed":
      return "テキストは保存しましたが、音声アシスタントに送信できませんでした。再送できます。";
    default:
      return fallback;
  }
}

function typedInputErrorMessage(e: unknown, maxChars: number): string {
  const fallback = "テキストを送信できませんでした。";
  if (e instanceof ApiError) {
    const body = e.body as { error?: string } | null;
    return typedInputErrorMessageForCode(body?.error, fallback, maxChars);
  }
  return fallback;
}

type VideoSource = "off" | "camera" | "screen";

interface VideoReportPayload {
  state: VideoSource;
  clientEventId: string;
}

function videoErrorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const body = e.body as { error?: string } | null;
    if (body?.error === "append_failed") {
      return "映像の状態を音声アシスタントに通知できませんでした。再送できます。";
    }
  }
  return fallback;
}

function statusLabel(snapshot: LiveSessionSnapshot | null, phase: "idle" | "starting" | "active" | "closing"): string {
  if (phase === "starting") return "接続中";
  if (phase === "closing") return "終了中";
  if (phase === "active") {
    if (snapshot?.inference_state === "standby") return "スタンバイ（話しかけてください）";
    if (snapshot?.status === "active") return "会話中";
    return "待機中（話しかけてください）";
  }
  if (snapshot?.status === "recovery_required") return "エラー（復旧できません）";
  if (snapshot?.status === "failed") return "エラー";
  if (snapshot?.status === "closed") return "終了";
  return "待機中";
}

function CaptionPane({
  title,
  speaker,
  captions,
  emptyText,
}: {
  title: string;
  speaker: "user" | "assistant";
  captions: CaptionSegment[];
  emptyText: string;
}) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const stickToBottomRef = useRef(true);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (captions.length === 0) {
      stickToBottomRef.current = true;
      el.scrollTop = 0;
      return;
    }
    if (stickToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [captions]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 32;
  };

  return (
    <section aria-label={title} className="flex min-h-0 flex-1 flex-col rounded border border-slate-200 bg-white">
      <h2 className="shrink-0 border-b border-slate-100 px-3 py-2 text-sm font-medium">{title}</h2>
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3"
      >
        {captions.length === 0 ? (
          <p className="text-sm text-slate-400">{emptyText}</p>
        ) : (
          captions.map((caption, index) => (
            <div
              key={index}
              className={`flex ${speaker === "user" ? "justify-end" : "justify-start"}`}
            >
              <p
                className={`max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-3 py-2 text-sm ${
                  speaker === "user"
                    ? "bg-blue-600 text-white"
                    : "bg-slate-100 text-slate-900"
                }`}
              >
                {caption.source === "typed" && (
                  <span className="mb-1 block text-[11px] opacity-80">テキスト</span>
                )}
                {caption.text}
              </p>
            </div>
          ))
        )}
      </div>
    </section>
  );
}

function TaskList({
  delegations,
  voiceAnswers = [],
  onCancel,
}: {
  delegations: LiveDelegation[];
  voiceAnswers?: LiveVoiceAnswer[];
  onCancel: (delegationId: string) => void;
}) {
  if (delegations.length === 0) {
    return <p className="text-sm text-slate-400">タスクはありません。</p>;
  }
  return (
    <ul className="space-y-2">
      {delegations.map((d) => {
        const voiceAnswered = voiceAnsweredQuestionKeysFor(d, voiceAnswers).length > 0;
        return (
        <li key={d.delegation_id} className="rounded border border-slate-100 p-2 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{delegationStatusLabel(d.status)}</span>
            {(d.status === "queued" || d.status === "running" || d.status === "waiting_user" || d.status === "cancelling") && (
              <button
                type="button"
                className="cursor-pointer underline"
                onClick={() => onCancel(d.delegation_id)}
              >
                キャンセル
              </button>
            )}
            {voiceAnswered && (
              <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800">
                音声で回答
              </span>
            )}
          </div>
          {(d.task_text || d.error) && (
            <p className="mt-1 break-words text-slate-600">{d.task_text || d.error}</p>
          )}
          <div className="mt-1 flex flex-wrap gap-3">
            {d.hitl_run_id && (
              <a
                className="underline"
                href={`${ROUTES.HITL}?run_id=${encodeURIComponent(d.hitl_run_id)}`}
                target="_blank"
                rel="noreferrer"
              >
                確認画面へ
              </a>
            )}
            {d.status === "waiting_user" && d.agent_session_id && (
              <Link
                className="underline"
                to={`${ROUTES.AGENTS}?session_id=${encodeURIComponent(d.agent_session_id)}`}
              >
                Agent 画面へ
              </Link>
            )}
          </div>
        </li>
        );
      })}
    </ul>
  );
}

function collectHitlIds(snapshot: LiveSessionSnapshot | null): string[] {
  const ids = new Set<string>();
  for (const d of snapshot?.delegations ?? []) {
    if (d.hitl_run_ids) {
      for (const id of d.hitl_run_ids) if (id) ids.add(id);
    }
    if (d.hitl_run_id) ids.add(d.hitl_run_id);
  }
  return [...ids];
}

function isPendingHitlStatus(status: string): boolean {
  return status === "pending_user" || status === "ready_to_resume" || status === "running";
}

function isTerminalHitlStatus(status: string): boolean {
  return status === "completed" || status === "failed" || status === "cancelled";
}

export default function RealtimePage() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState<string>("");
  const [liveStatus, setLiveStatus] = useState<LiveStatus | null>(null);
  const [settings, setSettings] = useState<SessionSettings>(FALLBACK_SETTINGS);
  const [defaultSettings, setDefaultSettings] = useState<SessionSettings | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [mobileTasksOpen, setMobileTasksOpen] = useState(false);
  const [snapshot, setSnapshot] = useState<LiveSessionSnapshot | null>(null);
  const [captions, setCaptions] = useState<CaptionSegment[]>([]);
  const [phase, setPhase] = useState<"idle" | "starting" | "active" | "closing">("idle");
  const [error, setError] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [conflictSessionId, setConflictSessionId] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [typedText, setTypedText] = useState("");
  const [typedSending, setTypedSending] = useState(false);
  const [typedError, setTypedError] = useState<string | null>(null);
  const [typedRetryFragmentId, setTypedRetryFragmentId] = useState<number | null>(null);
  const [typedRetrying, setTypedRetrying] = useState(false);
  const [typedUnknownRetry, setTypedUnknownRetry] = useState<{ eventId: string; text: string } | null>(null);
  const [chatSendMode] = useChatSendMode();
  const [searchParams, setSearchParams] = useSearchParams();
  const resumeFrom = searchParams.get("resume_from") || "";
  const [resumePreview, setResumePreview] = useState<LiveResumePreview | null>(null);
  const [resumeLoading, setResumeLoading] = useState(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [resumeAppliedId, setResumeAppliedId] = useState<string | null>(null);
  const [videoSource, setVideoSource] = useState<VideoSource>("off");
  const [videoNegotiated, setVideoNegotiated] = useState(false);
  const [videoNotice, setVideoNotice] = useState<string | null>(null);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [videoBusy, setVideoBusy] = useState(false);
  const [videoRetryPayload, setVideoRetryPayload] = useState<VideoReportPayload | null>(null);
  const [hitlRuns, setHitlRuns] = useState<Record<string, HitlRunDetail>>({});
  const [hitlErrors, setHitlErrors] = useState<Record<string, string>>({});
  const hitlTerminalIdsRef = useRef<Set<string>>(new Set());

  const pcRef = useRef<RTCPeerConnection | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const channelRef = useRef<RTCDataChannel | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const liveIdRef = useRef<string | null>(null);
  const videoTransceiverRef = useRef<RTCRtpTransceiver | null>(null);
  const videoStreamRef = useRef<MediaStream | null>(null);
  const videoTrackRef = useRef<MediaStreamTrack | null>(null);
  const videoEndedHandlerRef = useRef<(() => void) | null>(null);
  const videoReportQueueRef = useRef<VideoReportPayload[]>([]);
  const videoFailedPayloadRef = useRef<VideoReportPayload | null>(null);
  const videoReportRunningRef = useRef(false);
  const videoSessionEpochRef = useRef(0);
  const mutePendingRef = useRef<Map<string, boolean>>(new Map());
  const muteTimersRef = useRef<Map<string, number>>(new Map());
  const attemptRef = useRef(0);
  const startedRef = useRef(false);
  const resumeAppliedRef = useRef<string | null>(null);
  const snapshotRef = useRef<LiveSessionSnapshot | null>(null);

  const resumeReady = Boolean(
    resumeFrom
    && resumePreview?.eligible
    && resumePreview.source_live_session_id === resumeFrom
    && resumeAppliedId === resumeFrom,
  );
  const enabled = Boolean(liveStatus?.enabled && liveStatus?.api_key_configured);
  const inCall = phase === "starting" || phase === "active";
  const polling = phase !== "idle";
  const settingsEditable = phase === "idle" && (!resumeFrom || resumeReady);
  const typedEditable = phase === "active" && snapshot?.status === "active";
  const typedMaxChars = liveStatus?.typed_input_max_chars ?? DEFAULT_TYPED_INPUT_MAX_CHARS;
  const typedLength = [...typedText.trim()].length;
  const videoShareAvailable =
    phase === "active" && videoNegotiated && snapshot?.status === "active";
  const canShareCamera = videoShareAvailable
    && typeof navigator !== "undefined"
    && Boolean(navigator.mediaDevices?.getUserMedia);
  const canShareScreen = videoShareAvailable
    && typeof navigator !== "undefined"
    && Boolean(navigator.mediaDevices?.getDisplayMedia);
  const videoLabel = videoSource === "camera" ? "カメラ" : "画面";

  const resetHitlState = useCallback(() => {
    setHitlRuns({});
    setHitlErrors({});
    hitlTerminalIdsRef.current.clear();
  }, []);

  const refreshHitlRun = useCallback(async (runId: string) => {
    try {
      const detail = await getHitlRun(runId);
      if (isTerminalHitlStatus(detail.status)) {
        hitlTerminalIdsRef.current.add(runId);
      }
      setHitlRuns((prev) => ({ ...prev, [runId]: detail }));
      setHitlErrors((prev) => {
        if (!(runId in prev)) return prev;
        const next = { ...prev };
        delete next[runId];
        return next;
      });
    } catch (e) {
      setHitlErrors((prev) => ({
        ...prev,
        [runId]: getErrorMessage(e, "確認パネルの更新に失敗しました。"),
      }));
    }
  }, []);

  const refreshLiveSnapshot = useCallback(async () => {
    const id = liveIdRef.current;
    if (!id) return;
    try {
      const snap = await getLiveSession(id);
      if (liveIdRef.current === id) setSnapshot(snap);
    } catch {
      /* polling will retry */
    }
  }, []);

  const resetTypedState = useCallback(() => {
    setTypedText("");
    setTypedSending(false);
    setTypedError(null);
    setTypedRetryFragmentId(null);
    setTypedRetrying(false);
    setTypedUnknownRetry(null);
  }, []);

  const resetVideoReporting = useCallback(() => {
    videoSessionEpochRef.current += 1;
    videoReportQueueRef.current = [];
    videoFailedPayloadRef.current = null;
    videoReportRunningRef.current = false;
    setVideoRetryPayload(null);
    setVideoError(null);
    setVideoBusy(false);
  }, []);

  const stopLocalVideo = useCallback(() => {
    const track = videoTrackRef.current;
    const handler = videoEndedHandlerRef.current;
    if (track && handler) {
      track.removeEventListener?.("ended", handler);
    }
    videoStreamRef.current?.getTracks().forEach((t) => {
      try { t.stop(); } catch { /* ignore */ }
    });
    videoStreamRef.current = null;
    videoTrackRef.current = null;
    videoEndedHandlerRef.current = null;
  }, []);

  const detachVideoTrack = useCallback(async () => {
    const sender = videoTransceiverRef.current?.sender;
    if (!sender) return;
    try {
      await sender.replaceTrack(null);
    } catch { /* ignore */ }
  }, []);

  const processVideoReportQueue = useCallback(async () => {
    if (videoReportRunningRef.current) return;
    const epoch = videoSessionEpochRef.current;
    videoReportRunningRef.current = true;
    try {
      while (videoReportQueueRef.current.length > 0) {
        const payload = videoReportQueueRef.current[0];
        const liveId = liveIdRef.current;
        if (!liveId) {
          videoReportQueueRef.current = [];
          break;
        }
        try {
          await reportLiveVideoState(liveId, payload.state, payload.clientEventId);
          if (videoSessionEpochRef.current !== epoch) return;
          videoReportQueueRef.current.shift();
          if (videoFailedPayloadRef.current?.clientEventId === payload.clientEventId) {
            videoFailedPayloadRef.current = null;
          }
          setVideoRetryPayload(null);
          setVideoError(null);
        } catch (e) {
          if (videoSessionEpochRef.current !== epoch) return;
          if (liveIdRef.current !== liveId) break;
          const failedPayload = videoReportQueueRef.current.shift();
          const code = e instanceof ApiError
            ? String((e.body as { error?: string } | null)?.error || "")
            : "";
          if (code === "session_not_active" || code === "video_not_enabled") {
            videoReportQueueRef.current = [];
            videoFailedPayloadRef.current = null;
            setVideoRetryPayload(null);
            void detachVideoTrack();
            stopLocalVideo();
            setVideoSource("off");
            setVideoNegotiated(false);
            setVideoError(videoErrorMessage(e, "映像の状態を通知できませんでした。"));
            break;
          }
          if (videoReportQueueRef.current.length > 0) {
            // A newer transition is already queued and supersedes this failed
            // notification; keep draining rather than blocking the latest state.
            continue;
          }
          if (failedPayload) {
            videoFailedPayloadRef.current = failedPayload;
            setVideoRetryPayload(failedPayload);
          }
          setVideoError(videoErrorMessage(e, "映像の状態を音声アシスタントに通知できませんでした。"));
          break;
        }
      }
    } finally {
      if (videoSessionEpochRef.current === epoch) {
        videoReportRunningRef.current = false;
      }
    }
  }, [detachVideoTrack, stopLocalVideo]);

  const enqueueVideoState = useCallback((state: VideoSource) => {
    const liveId = liveIdRef.current;
    if (!liveId) return;
    if (videoFailedPayloadRef.current) {
      videoFailedPayloadRef.current = null;
      setVideoRetryPayload(null);
      setVideoError(null);
    }
    const clientEventId = crypto.randomUUID
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    videoReportQueueRef.current.push({ state, clientEventId });
    void processVideoReportQueue();
  }, [processVideoReportQueue]);

  const retryVideoReport = useCallback(() => {
    const failed = videoFailedPayloadRef.current;
    if (failed) {
      videoFailedPayloadRef.current = null;
      videoReportQueueRef.current.unshift(failed);
    }
    setVideoError(null);
    void processVideoReportQueue();
  }, [processVideoReportQueue]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [status, agentRes] = await Promise.all([getLiveStatus(), listAgents()]);
        if (cancelled) return;
        setLiveStatus(status);
        const defaults = settingsFromStatus(status);
        setDefaultSettings(defaults);
        setSettings(readStoredSettings(defaults));
        setAgents(agentRes.agents);
        const remembered = localStorage.getItem(AGENT_STORAGE_KEY);
        const initial = agentRes.agents.find((a) => a.agent_id === remembered)?.agent_id
          ?? agentRes.agents[0]?.agent_id ?? "";
        setAgentId(initial);
      } catch (e) {
        if (!cancelled) setError(getErrorMessage(e, "エラーが発生しました。"));
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!resumeFrom) {
      const wasResuming = resumeAppliedRef.current !== null;
      setResumePreview(null);
      setResumeLoading(false);
      setResumeError(null);
      setResumeAppliedId(null);
      resumeAppliedRef.current = null;
      if (wasResuming && phase === "idle" && liveStatus) {
        const defaults = defaultSettings ?? settingsFromStatus(liveStatus);
        setSettings(readStoredSettings(defaults));
        const remembered = localStorage.getItem(AGENT_STORAGE_KEY);
        const initial = agents.find((a) => a.agent_id === remembered)?.agent_id
          ?? agents[0]?.agent_id ?? "";
        setAgentId(initial);
      }
      return;
    }
    let cancelled = false;
    setResumePreview(null);
    setResumeLoading(true);
    setResumeError(null);
    setResumeAppliedId(null);
    resumeAppliedRef.current = null;
    (async () => {
      try {
        const preview = await getLiveResumePreview(resumeFrom);
        if (!cancelled) setResumePreview(preview);
      } catch (e: unknown) {
        if (!cancelled) {
          setResumeError(
            e instanceof ApiError && e.status === 404
              ? resumeUnavailableLabel("resume_source_not_found") || "元の会話が見つかりません。"
              : getErrorMessage(e, "再開情報の取得に失敗しました。"),
          );
        }
      } finally {
        if (!cancelled) setResumeLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [resumeFrom, phase, liveStatus, defaultSettings, agents]);

  useEffect(() => {
    if (!resumeFrom || phase !== "idle" || !resumePreview || !liveStatus || !defaultSettings) return;
    if (resumePreview.source_live_session_id !== resumeFrom) return;
    if (!resumePreview.eligible) return;
    if (resumeAppliedRef.current === resumePreview.source_live_session_id) return;
    resumeAppliedRef.current = resumePreview.source_live_session_id;
    setAgentId(resumePreview.agent_id);
    setSettings(settingsFromResumePreview(resumePreview, defaultSettings));
    setResumeAppliedId(resumePreview.source_live_session_id);
  }, [resumeFrom, phase, resumePreview, liveStatus, defaultSettings]);

  useEffect(() => {
    if (phase !== "idle") setSettingsOpen(false);
  }, [phase]);

  useEffect(() => {
    if (!polling) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [polling]);

  const cleanupMedia = useCallback(() => {
    mutePendingRef.current.clear();
    muteTimersRef.current.forEach((t) => window.clearTimeout(t));
    muteTimersRef.current.clear();
    stopLocalVideo();
    void detachVideoTrack();
    videoTransceiverRef.current = null;
    resetVideoReporting();
    setVideoNotice(null);
    setVideoSource("off");
    setVideoNegotiated(false);
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    try { channelRef.current?.close(); } catch { /* ignore */ }
    channelRef.current = null;
    try { pcRef.current?.close(); } catch { /* ignore */ }
    pcRef.current = null;
    if (audioRef.current) audioRef.current.srcObject = null;
    startedRef.current = false;
  }, [detachVideoTrack, resetVideoReporting, stopLocalVideo]);

  useEffect(() => {
    if (phase !== "closing") return;
    const timer = window.setTimeout(() => {
      cleanupMedia();
      resetTypedState();
      sessionStorage.removeItem(SESSION_STORAGE_KEY);
      liveIdRef.current = null;
      setPhase("idle");
      setError("終了の確認にタイムアウトしました。サーバー側で自動終了します。");
    }, 20000);
    return () => window.clearTimeout(timer);
  }, [phase, cleanupMedia, resetTypedState]);

  const handleChannelMessage = useCallback((event: MessageEvent) => {
    let msg: Record<string, unknown>;
    try { msg = JSON.parse(String(event.data)); } catch { return; }
    const type = String(msg.type || "");
    if (type === "session.started") {
      startedRef.current = true;
      setPhase((prev) => (prev === "starting" ? "active" : prev));
      return;
    }
    if (type === "session.closed") {
      cleanupMedia();
      setMuted(false);
      // Keep polling until the server snapshot records the terminal state.
      setPhase((prev) => (prev === "starting" || prev === "active" ? "closing" : prev));
      return;
    }
    if (type === "session.input_transcript.delta" || type === "session.output_transcript.delta") {
      const speaker: "user" | "assistant" = type.includes("input") ? "user" : "assistant";
      const delta = String(msg.delta || "");
      const startMs = Number(msg.start_ms || 0);
      const endMs = Number(msg.end_ms || startMs);
      const hasTiming = typeof msg.start_ms === "number" && typeof msg.end_ms === "number";
      setCaptions((prev) => {
        const last = prev[prev.length - 1];
        // Merge into the last voice bubble when timing is missing or segments are < 2s apart.
        if (
          last &&
          last.source === "voice" &&
          canMergeCaption(last.speaker, last.endMs, speaker, startMs, hasTiming)
        ) {
          const next = [...prev];
          next[next.length - 1] = { ...last, text: last.text + delta, endMs };
          return next;
        }
        return [...prev, { speaker, source: "voice" as const, text: delta, startMs, endMs }].slice(-200);
      });
      return;
    }
    if (type === "session.input_audio.muted" || type === "session.input_audio.unmuted") {
      const clientId = String(msg.client_event_id ?? msg.event_id ?? "");
      const target = mutePendingRef.current.get(clientId);
      if (target !== undefined) {
        mutePendingRef.current.delete(clientId);
        const timer = muteTimersRef.current.get(clientId);
        if (timer !== undefined) { window.clearTimeout(timer); muteTimersRef.current.delete(clientId); }
        setMuted(target);
      }
      return;
    }
    if (type === "error") {
      const clientId = String(msg.client_event_id ?? msg.event_id ?? "");
      if (clientId && mutePendingRef.current.delete(clientId)) {
        setError("ミュート状態を変更できませんでした。");
      } else {
        const errObj = msg.error as { message?: unknown } | undefined;
        setError(String(errObj?.message || "音声会話でエラーが発生しました。"));
      }
    }
  }, [cleanupMedia]);

  const closeExisting = useCallback(async (id: string) => {
    try { await closeLiveSession(id); } catch { /* watchdog will close */ }
    if (sessionStorage.getItem(SESSION_STORAGE_KEY) === id) sessionStorage.removeItem(SESSION_STORAGE_KEY);
  }, []);

  const start = useCallback(async () => {
    if (!enabled || !agentId || phase === "starting") return;
    if (resumeFrom && (!resumeReady || resumeLoading)) return;
    const voice = settings.voice.trim();
    const idleTimeout = Number(settings.idle_timeout_s);
    if (!voice) {
      setError("声（voice）を入力してください。");
      return;
    }
    if (!Number.isFinite(idleTimeout) || !Number.isInteger(idleTimeout) || idleTimeout < IDLE_TIMEOUT_MIN || idleTimeout > IDLE_TIMEOUT_MAX) {
      setError(`待機タイムアウトは${IDLE_TIMEOUT_MIN}〜${IDLE_TIMEOUT_MAX}の整数で入力してください。`);
      return;
    }
    const attempt = ++attemptRef.current;
    const stale = () => attemptRef.current !== attempt;
    setError(null);
    setConflictSessionId(null);
    setSnapshot(null);
    resetHitlState();
    setCaptions([]);
    resetTypedState();
    resetVideoReporting();
    setVideoNotice(null);
    setVideoNegotiated(false);
    setVideoSource("off");
    setPhase("starting");
    try {
      const previousId = sessionStorage.getItem(SESSION_STORAGE_KEY);
      if (previousId) await closeExisting(previousId);
      if (stale()) return;

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (stale()) { stream.getTracks().forEach((t) => t.stop()); return; }
      streamRef.current = stream;
      const pc = new RTCPeerConnection();
      pcRef.current = pc;
      pc.ontrack = (ev) => {
        if (audioRef.current && ev.streams[0]) {
          audioRef.current.srcObject = ev.streams[0];
          void audioRef.current.play().catch(() => setError("音声を再生できませんでした。"));
        }
      };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed") {
          setError("接続が切断されました。通話を終了します。");
          const id = liveIdRef.current;
          cleanupMedia();
          if (id) {
            setPhase("closing");
            void closeLiveSession(id)
              .then((snap) => {
                if (liveIdRef.current === id) setSnapshot(snap);
              })
              .catch(() => undefined)
              .finally(() => {
                if (liveIdRef.current !== id) return;
                sessionStorage.removeItem(SESSION_STORAGE_KEY);
                liveIdRef.current = null;
                resetTypedState();
                resetHitlState();
                setPhase("idle");
              });
          } else {
            resetTypedState();
            resetHitlState();
            setPhase("idle");
          }
        }
      };
      const channel = pc.createDataChannel("oai-events");
      channelRef.current = channel;
      channel.onmessage = handleChannelMessage;
      stream.getAudioTracks().forEach((track) => pc.addTrack(track, stream));
      const videoRequested = Boolean(liveStatus?.video_enabled && typeof pc.addTransceiver === "function");
      if (videoRequested) {
        videoTransceiverRef.current = pc.addTransceiver("video", { direction: "sendonly" });
      }

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      if (stale()) return;
      await new Promise<void>((resolve) => {
        if (pc.iceGatheringState === "complete") { resolve(); return; }
        let done = false;
        const timer = window.setTimeout(() => finish(), 3000);
        const check = () => {
          if (pc.iceGatheringState === "complete") finish();
        };
        const finish = () => {
          if (done) return;
          done = true;
          window.clearTimeout(timer);
          pc.removeEventListener("icegatheringstatechange", check);
          resolve();
        };
        pc.addEventListener("icegatheringstatechange", check);
      });
      if (stale()) return;
      const localSdp = pc.localDescription?.sdp;
      if (!localSdp) throw new Error("SDP offer を作成できませんでした。");

      // New key per start attempt: retrying with a different SDP offer under the same
      // key would replay the previous (failed/stale) session server-side.
      const attemptKey = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
      localStorage.setItem(AGENT_STORAGE_KEY, agentId);
      const resumeSourceId = resumeFrom && resumeReady && resumePreview?.eligible
        ? resumePreview.source_live_session_id
        : undefined;
      const created = await createLiveSession({
        agent_id: agentId,
        sdp_offer: localSdp,
        idempotency_key: attemptKey,
        voice,
        speech_eagerness: settings.speech_eagerness,
        idle_timeout_s: idleTimeout,
        instructions: settings.instructions,
        ...(resumeSourceId ? { resume_from_live_session_id: resumeSourceId } : {}),
      });
      if (stale()) {
        void closeLiveSession(created.live_session_id).catch(() => undefined);
        return;
      }
      // The server session already exists; remember its id before anything can fail
      // so the catch path (and the watchdog) can close it.
      liveIdRef.current = created.live_session_id;
      sessionStorage.setItem(SESSION_STORAGE_KEY, created.live_session_id);
      if (!created.sdp_answer) throw new Error("接続を作成できませんでした。");
      await pc.setRemoteDescription({ type: "answer", sdp: created.sdp_answer });
      setCaptions([]);
      setSnapshot(null);
      setMuted(false);
      if (created.video_enabled === true) {
        setVideoNegotiated(true);
      } else {
        setVideoNegotiated(false);
        if (videoRequested) {
          setVideoNotice("映像共有を利用できないため、音声のみで接続しています。");
        }
      }
      setPhase("active");
      if (resumeSourceId) {
        const next = new URLSearchParams(searchParams);
        next.delete("resume_from");
        setSearchParams(next, { replace: true });
        setResumePreview(null);
        setResumeAppliedId(null);
        resumeAppliedRef.current = null;
      }
    } catch (e) {
      if (stale()) return;
      const orphanId = liveIdRef.current;
      if (orphanId) {
        void closeLiveSession(orphanId).catch(() => undefined);
        sessionStorage.removeItem(SESSION_STORAGE_KEY);
        liveIdRef.current = null;
      }
      cleanupMedia();
      setPhase("idle");
      if (e instanceof ApiError) {
        const body = e.body as { error?: string; detail?: string; live_session_id?: string } | null;
        let code = "";
        if (typeof body?.error === "string") code = body.error;
        else if (typeof body?.detail === "string") code = body.detail;
        if (e.status === 409 && body?.live_session_id) {
          setConflictSessionId(String(body.live_session_id));
          setError("すでに音声会話が開始されています。");
        } else if (code.startsWith("resume_")) {
          setError(resumeUnavailableLabel(code) || "この会話は再開できません。");
        } else if (body?.error === "create_outcome_unknown" || body?.detail === "create_outcome_unknown") {
          setError("接続の作成結果が不明です。再度開始してください。");
        } else {
          setError(getErrorMessage(e, "エラーが発生しました。"));
        }
      } else {
        setError(getErrorMessage(e, "エラーが発生しました。"));
      }
    }
  }, [agentId, cleanupMedia, closeExisting, enabled, handleChannelMessage, liveStatus,
      phase, resetHitlState, resetTypedState, resetVideoReporting, resumeFrom, resumeLoading,
      resumePreview, resumeReady, searchParams, setSearchParams, settings]);

  const end = useCallback(async () => {
    const attempt = ++attemptRef.current;
    const stale = () => attemptRef.current !== attempt;
    const id = liveIdRef.current || sessionStorage.getItem(SESSION_STORAGE_KEY);
    // Release the microphone immediately; wait for the server close to finish.
    cleanupMedia();
    setMuted(false);
    resetTypedState();
    resetHitlState();
    if (id) {
      setPhase("closing");
      try {
        const snap = await closeLiveSession(id);
        if (stale()) return;
        setSnapshot(snap);
      } catch {
        if (stale()) return;
        setError("終了の確認に失敗しました。サーバー側で自動終了します。");
      }
      sessionStorage.removeItem(SESSION_STORAGE_KEY);
    }
    if (stale()) return;
    liveIdRef.current = null;
    setPhase("idle");
  }, [cleanupMedia, resetHitlState, resetTypedState]);

  // Keep the latest snapshot available to the decoupled HITL detail poller.
  useEffect(() => {
    snapshotRef.current = snapshot;
  }, [snapshot]);

  // Polling heartbeat.
  useEffect(() => {
    if (!polling) return;
    let stopped = false;
    let inFlight = false;
    let failures = 0;
    const tick = async () => {
      if (inFlight) return;
      const id = liveIdRef.current;
      if (!id) return;
      inFlight = true;
      try {
        const snap = await getLiveSession(id);
        if (stopped) return;
        if (failures > 0) setError(null);
        failures = 0;
        setSnapshot(snap);
        if (TERMINAL_LIVE_STATUSES.has(snap.status)) {
          setHitlRuns({});
          setHitlErrors({});
          hitlTerminalIdsRef.current.clear();
        }
        if (snap.status === "active" || snap.status === "standby") {
          startedRef.current = true;
          setPhase((prev) => (prev === "starting" ? "active" : prev));
        }
        if (TERMINAL_LIVE_STATUSES.has(snap.status)) {
          cleanupMedia();
          setMuted(false);
          resetTypedState();
          setPhase("idle");
          sessionStorage.removeItem(SESSION_STORAGE_KEY);
          liveIdRef.current = null;
        }
      } catch (e) {
        failures += 1;
        if (e instanceof ApiError && (e.status === 401 || e.status === 404)) {
          if (!stopped) {
            setError("接続状態を確認できませんでした。通話を終了します。");
            cleanupMedia();
            resetTypedState();
            setPhase("idle");
            sessionStorage.removeItem(SESSION_STORAGE_KEY);
            liveIdRef.current = null;
          }
        } else if (!stopped && failures >= 3) {
          setError("接続状態を確認できません。");
        }
      } finally {
        inFlight = false;
      }
    };
    void tick();
    const timer = window.setInterval(() => { void tick(); }, 1000);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [polling, cleanupMedia, resetTypedState]);

  // HITL detail polling runs separately so a slow detail request cannot stall
  // the 1s live-session heartbeat.
  useEffect(() => {
    if (!polling) return;
    let stopped = false;
    let inFlight = false;
    const tick = async () => {
      if (inFlight) return;
      const snap = snapshotRef.current;
      if (!snap || TERMINAL_LIVE_STATUSES.has(snap.status)) return;
      const hitlIds = collectHitlIds(snap);
      if (hitlIds.length === 0) return;
      const toFetch = hitlIds.filter((hid) => !hitlTerminalIdsRef.current.has(hid));
      if (toFetch.length === 0) return;
      inFlight = true;
      try {
        const fetched = await Promise.all(toFetch.map(async (hid) => {
          try {
            return { hid, detail: await getHitlRun(hid), error: null as string | null };
          } catch (e) {
            return {
              hid,
              detail: null as HitlRunDetail | null,
              error: getErrorMessage(e, "確認パネルの読み込みに失敗しました。"),
            };
          }
        }));
        if (stopped) return;
        for (const item of fetched) {
          if (item.detail && isTerminalHitlStatus(item.detail.status)) {
            hitlTerminalIdsRef.current.add(item.hid);
          }
        }
        setHitlRuns((prev) => {
          const next: Record<string, HitlRunDetail> = {};
          for (const hid of hitlIds) {
            if (prev[hid]) next[hid] = prev[hid];
          }
          for (const item of fetched) {
            if (item.detail) next[item.hid] = item.detail;
          }
          return next;
        });
        setHitlErrors((prev) => {
          const next = { ...prev };
          for (const item of fetched) {
            if (item.error) next[item.hid] = item.error;
            else delete next[item.hid];
          }
          return next;
        });
      } finally {
        inFlight = false;
      }
    };
    const timer = window.setInterval(() => { void tick(); }, 1000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [polling]);

  useEffect(() => () => {
    attemptRef.current += 1;
    const id = liveIdRef.current;
    if (id) void closeLiveSession(id).catch(() => undefined);
    cleanupMedia();
  }, [cleanupMedia]);

  // Page leave: keepalive close.
  useEffect(() => {
    const onPageHide = () => {
      const id = liveIdRef.current || sessionStorage.getItem(SESSION_STORAGE_KEY);
      if (!id) return;
      closeLiveSessionKeepalive(id);
    };
    window.addEventListener("pagehide", onPageHide);
    return () => window.removeEventListener("pagehide", onPageHide);
  }, []);

  const toggleMute = useCallback(() => {
    const channel = channelRef.current;
    if (!channel || channel.readyState !== "open" || !startedRef.current) {
      setError("接続が完了してからミュートを切り替えてください。");
      return;
    }
    const next = !muted;
    const eventId = `mute-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    mutePendingRef.current.set(eventId, next);
    // Stop local capture immediately; restored below if the ack never arrives.
    streamRef.current?.getAudioTracks().forEach((t) => { t.enabled = !next; });
    const timer = window.setTimeout(() => {
      muteTimersRef.current.delete(eventId);
      if (mutePendingRef.current.delete(eventId)) {
        streamRef.current?.getAudioTracks().forEach((t) => { t.enabled = !muted; });
        setError("ミュート状態を変更できませんでした。");
      }
    }, 5000);
    muteTimersRef.current.set(eventId, timer);
    try {
      channel.send(JSON.stringify({ type: next ? "session.input_audio.mute" : "session.input_audio.unmute", event_id: eventId }));
    } catch {
      mutePendingRef.current.delete(eventId);
      window.clearTimeout(timer);
      muteTimersRef.current.delete(eventId);
      streamRef.current?.getAudioTracks().forEach((t) => { t.enabled = !muted; });
      setError("ミュート状態を変更できませんでした。");
    }
  }, [muted]);

  const stopVideoSharing = useCallback(async () => {
    const liveId = liveIdRef.current;
    const hasSender = Boolean(videoTransceiverRef.current?.sender);
    setVideoError(null);
    await detachVideoTrack();
    stopLocalVideo();
    setVideoSource("off");
    if (liveId && hasSender) enqueueVideoState("off");
  }, [detachVideoTrack, enqueueVideoState, stopLocalVideo]);

  const startVideoSource = useCallback(async (source: "camera" | "screen") => {
    const liveId = liveIdRef.current;
    const sender = videoTransceiverRef.current?.sender;
    if (!liveId || !sender || !videoNegotiated || phase !== "active" || videoBusy) return;
    const epoch = videoSessionEpochRef.current;
    setVideoError(null);
    setVideoBusy(true);
    let acquired: MediaStream | null = null;
    try {
      if (source === "camera") {
        if (!navigator.mediaDevices?.getUserMedia) throw new Error("getUserMedia unavailable");
        acquired = await navigator.mediaDevices.getUserMedia({ video: true });
      } else {
        if (!navigator.mediaDevices?.getDisplayMedia) throw new Error("getDisplayMedia unavailable");
        acquired = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
      }
      const stream = acquired;
      if (videoSessionEpochRef.current !== epoch || liveIdRef.current !== liveId) {
        stream.getTracks().forEach((t) => { try { t.stop(); } catch { /* ignore */ } });
        return;
      }
      const [track] = stream.getVideoTracks();
      if (!track) {
        stream.getTracks().forEach((t) => { try { t.stop(); } catch { /* ignore */ } });
        throw new Error("video track unavailable");
      }
      await sender.replaceTrack(track);
      if (videoSessionEpochRef.current !== epoch || liveIdRef.current !== liveId) {
        try { await sender.replaceTrack(null); } catch { /* ignore */ }
        stream.getTracks().forEach((t) => { try { t.stop(); } catch { /* ignore */ } });
        return;
      }
      // Replace the previous source only after the new track is accepted by the sender.
      const previousTrack = videoTrackRef.current;
      const hadPreviousSource = Boolean(previousTrack);
      const previousHandler = videoEndedHandlerRef.current;
      if (previousTrack && previousHandler) {
        previousTrack.removeEventListener?.("ended", previousHandler);
      }
      videoStreamRef.current?.getTracks().forEach((t) => {
        try { t.stop(); } catch { /* ignore */ }
      });
      const onEnded = () => {
        if (videoSessionEpochRef.current !== epoch) return;
        if (videoTrackRef.current !== track) return;
        stopLocalVideo();
        void detachVideoTrack();
        setVideoSource("off");
        enqueueVideoState("off");
      };
      videoStreamRef.current = stream;
      videoTrackRef.current = track;
      videoEndedHandlerRef.current = onEnded;
      track.addEventListener?.("ended", onEnded);
      setVideoSource(source);
      // Record the end of the superseded source before the new source starts so
      // history markers remain a faithful start/stop sequence.
      if (hadPreviousSource) enqueueVideoState("off");
      enqueueVideoState(source);
    } catch {
      if (videoSessionEpochRef.current === epoch) {
        setVideoError(
          source === "camera"
            ? "カメラ映像を開始できませんでした。権限と接続を確認してください。"
            : "画面共有を開始できませんでした。共有の選択と権限を確認してください。",
        );
      }
      if (acquired) {
        acquired.getTracks().forEach((t) => { try { t.stop(); } catch { /* ignore */ } });
      }
    } finally {
      if (videoSessionEpochRef.current === epoch) setVideoBusy(false);
    }
  }, [detachVideoTrack, enqueueVideoState, phase, stopLocalVideo, videoBusy, videoNegotiated]);

  const toggleVideoSource = useCallback(async (source: "camera" | "screen") => {
    if (videoSource === source) {
      await stopVideoSharing();
      return;
    }
    await startVideoSource(source);
  }, [startVideoSource, stopVideoSharing, videoSource]);

  const cancelDelegation = async (delegationId: string) => {
    const id = liveIdRef.current;
    if (!id) return;
    try {
      const snap = await cancelLiveDelegation(id, delegationId);
      setSnapshot(snap);
    } catch (e) {
      setError(getErrorMessage(e, "エラーが発生しました。"));
    }
  };

  const closeConflict = async () => {
    if (!conflictSessionId) return;
    await closeExisting(conflictSessionId);
    setConflictSessionId(null);
    setError(null);
  };

  const cancelResume = () => {
    const next = new URLSearchParams(searchParams);
    next.delete("resume_from");
    setSearchParams(next, { replace: true });
    resumeAppliedRef.current = null;
    setResumePreview(null);
    setResumeError(null);
    setResumeAppliedId(null);
    if (liveStatus) {
      const defaults = defaultSettings ?? settingsFromStatus(liveStatus);
      setSettings(readStoredSettings(defaults));
      const remembered = localStorage.getItem(AGENT_STORAGE_KEY);
      const initial = agents.find((a) => a.agent_id === remembered)?.agent_id
        ?? agents[0]?.agent_id ?? "";
      setAgentId(initial);
    }
  };

  const saveSettings = (next: SessionSettings) => {
    setSettings(next);
    persistSettings(next);
  };

  const updateSetting = <K extends "voice" | "speech_eagerness" | "idle_timeout_s">(
    key: K,
    value: SessionSettings[K],
  ) => {
    saveSettings({ ...settings, [key]: value });
  };

  const updateInstruction = (key: keyof LiveInstructionSettings, value: string) => {
    saveSettings({
      ...settings,
      instructions: { ...settings.instructions, [key]: value },
    });
  };

  const resetSettings = () => {
    if (!defaultSettings) return;
    setSettings(defaultSettings);
    try { localStorage.removeItem(SETTINGS_STORAGE_KEY); } catch { /* ignore */ }
  };

  const appendTypedCaption = useCallback((fragment: LiveTypedFragment) => {
    setCaptions((prev) => [
      ...prev,
      {
        speaker: "user" as const,
        source: "typed" as const,
        text: fragment.delta,
        startMs: fragment.start_ms,
        endMs: fragment.end_ms,
      },
    ].slice(-200));
  }, []);

  const submitTyped = useCallback(async () => {
    const liveId = liveIdRef.current;
    if (!liveId || !typedEditable || typedSending || typedRetryFragmentId != null) return;
    const trimmed = typedText.trim();
    if (!trimmed) {
      setTypedError(typedInputErrorMessageForCode("invalid_text_empty", "", typedMaxChars));
      return;
    }
    if ([...trimmed].length > typedMaxChars) {
      setTypedError(typedInputErrorMessageForCode("invalid_text_too_long", "", typedMaxChars));
      return;
    }
    let clientEventId: string;
    if (typedUnknownRetry != null) {
      if (trimmed !== typedUnknownRetry.text) return;
      clientEventId = typedUnknownRetry.eventId;
    } else {
      clientEventId = crypto.randomUUID
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }
    const requestAttempt = attemptRef.current;
    const isCurrent = () => liveIdRef.current === liveId && attemptRef.current === requestAttempt;
    setTypedSending(true);
    setTypedError(null);
    try {
      const res = await submitLiveTypedInput(liveId, trimmed, clientEventId);
      if (!isCurrent()) return;
      setTypedUnknownRetry(null);
      appendTypedCaption(res.fragment);
      setTypedText("");
    } catch (e) {
      if (!isCurrent()) return;
      const body = e instanceof ApiError
        ? (e.body as { error?: string; fragment?: LiveTypedFragment } | null)
        : null;
      if (body?.error === "append_failed" && body.fragment) {
        setTypedUnknownRetry(null);
        appendTypedCaption(body.fragment);
        setTypedText("");
        setTypedRetryFragmentId(body.fragment.id);
        setTypedError(typedInputErrorMessage(e, typedMaxChars));
      } else if (
        body?.error?.startsWith("invalid_text")
        || body?.error === "client_event_id_conflict"
        || body?.error === "session_not_active"
      ) {
        setTypedUnknownRetry(null);
        setTypedError(typedInputErrorMessage(e, typedMaxChars));
      } else {
        // Ambiguous network/server failure: keep the draft and bind its client_event_id
        // until an explicit retry or discard so a resend cannot duplicate a saved input.
        setTypedUnknownRetry({ eventId: clientEventId, text: trimmed });
        setTypedError(typedInputErrorMessage(e, typedMaxChars));
      }
    } finally {
      if (liveIdRef.current === liveId && attemptRef.current === requestAttempt) {
        setTypedSending(false);
      }
    }
  }, [appendTypedCaption, typedEditable, typedMaxChars, typedRetryFragmentId, typedSending, typedText, typedUnknownRetry]);

  const retryTypedAppend = useCallback(async () => {
    const liveId = liveIdRef.current;
    if (!liveId || typedRetryFragmentId == null || typedRetrying) return;
    const requestAttempt = attemptRef.current;
    const isCurrent = () => liveIdRef.current === liveId && attemptRef.current === requestAttempt;
    setTypedRetrying(true);
    try {
      await retryLiveTypedInputAppend(liveId, typedRetryFragmentId);
      if (!isCurrent()) return;
      setTypedRetryFragmentId(null);
      setTypedError(null);
    } catch (e) {
      if (!isCurrent()) return;
      setTypedError(typedInputErrorMessage(e, typedMaxChars));
    } finally {
      if (liveIdRef.current === liveId && attemptRef.current === requestAttempt) {
        setTypedRetrying(false);
      }
    }
  }, [typedMaxChars, typedRetryFragmentId, typedRetrying]);

  const discardUnknownTyped = () => {
    setTypedUnknownRetry(null);
    setTypedText("");
    setTypedError(null);
  };

  const handleTypedKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (shouldSendOnEnter(e, chatSendMode)) {
      e.preventDefault();
      void submitTyped();
    }
  };

  const delegations = snapshot?.delegations ?? [];
  const userCaptions = captions.filter((c) => c.speaker === "user");
  const assistantCaptions = captions.filter((c) => c.speaker === "assistant");
  const voiceAnswers = snapshot?.voice_answers ?? [];
  const voiceKeysByHitl = useMemo(() => {
    const result: Record<string, string[]> = {};
    for (const answer of voiceAnswers) {
      if (!result[answer.hitl_run_id]) result[answer.hitl_run_id] = [];
      result[answer.hitl_run_id].push(answer.question_key);
    }
    return result;
  }, [voiceAnswers]);
  const pendingHitlRuns = useMemo(() => {
    if (!snapshot || TERMINAL_LIVE_STATUSES.has(snapshot.status)) return [];
    const ids = new Set(collectHitlIds(snapshot));
    return Object.values(hitlRuns)
      .filter((run) => ids.has(run.run_id) && isPendingHitlStatus(run.status))
      .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
  }, [hitlRuns, snapshot]);
  const snapshotHitlIds = collectHitlIds(snapshot);
  const visibleHitlErrors = Object.entries(hitlErrors)
    .filter(([hid]) => snapshotHitlIds.includes(hid));
  const renderInlineHitlPanels = (scope: string) => (
    pendingHitlRuns.length > 0 || visibleHitlErrors.length > 0 ? (
      <div className="space-y-2">
        {visibleHitlErrors.map(([hid, message]) => (
          <p key={hid} role="alert" className="rounded border border-rose-200 bg-rose-50 p-2 text-xs text-rose-700">
            {message}
          </p>
        ))}
        {pendingHitlRuns.map((run) => (
          <InlineHitlPanel
            key={run.run_id}
            run={run}
            instanceId={scope}
            onRefresh={refreshHitlRun}
            onRunsChanged={refreshLiveSnapshot}
            voiceAnsweredQuestionKeys={voiceKeysByHitl[run.run_id] ?? []}
          />
        ))}
      </div>
    ) : null
  );

  const taskCounts = useMemo(() => {
    const counts = { queued: 0, running: 0, waiting_user: 0, cancelling: 0 };
    for (const d of delegations) {
      if (d.status in counts) counts[d.status as keyof typeof counts] += 1;
    }
    return counts;
  }, [delegations]);
  const activeTaskTotal =
    taskCounts.queued + taskCounts.running + taskCounts.waiting_user + taskCounts.cancelling;
  const waitingSignal =
    taskCounts.waiting_user + delegations.filter((d) => Boolean(d.hitl_run_id)).length;

  useEffect(() => {
    if (waitingSignal > 0) setMobileTasksOpen(true);
  }, [waitingSignal]);

  const taskCountItems = [
    { key: "running", label: "実行中", count: taskCounts.running },
    { key: "queued", label: "待機", count: taskCounts.queued },
    { key: "waiting_user", label: "確認待ち", count: taskCounts.waiting_user },
    { key: "cancelling", label: "キャンセル中", count: taskCounts.cancelling },
  ].filter((item) => item.count > 0);

  const startedMs = snapshot?.started_at ? Date.parse(snapshot.started_at) : NaN;
  const endedMs = snapshot?.ended_at ? Date.parse(snapshot.ended_at) : NaN;
  const elapsedSeconds = (() => {
    if (!Number.isFinite(startedMs)) return 0;
    const end = Number.isFinite(endedMs) ? endedMs : nowMs;
    return Math.max(0, Math.floor((end - startedMs) / 1000));
  })();
  const usageSeconds = Math.round(Number(snapshot?.usage_seconds ?? 0));
  const reason = endReasonLabel(snapshot);

  let callControls: ReactNode;
  if (inCall) {
    callControls = (
      <>
        {canShareCamera && (
          <button
            type="button"
            className="cursor-pointer rounded border px-3 py-1 text-sm disabled:cursor-not-allowed disabled:opacity-50"
            disabled={videoBusy}
            onClick={() => void toggleVideoSource("camera")}
          >
            {videoSource === "camera" ? "カメラ停止" : "カメラ共有"}
          </button>
        )}
        {canShareScreen && (
          <button
            type="button"
            className="cursor-pointer rounded border px-3 py-1 text-sm disabled:cursor-not-allowed disabled:opacity-50"
            disabled={videoBusy}
            onClick={() => void toggleVideoSource("screen")}
          >
            {videoSource === "screen" ? "画面共有停止" : "画面共有"}
          </button>
        )}
        <button type="button" className="cursor-pointer rounded border px-3 py-1 text-sm" onClick={toggleMute}>
          {muted ? "ミュート解除" : "ミュート"}
        </button>
        <button type="button" className="cursor-pointer rounded bg-rose-800 px-3 py-1 text-sm text-white" onClick={() => void end()}>
          終了
        </button>
      </>
    );
  } else if (phase === "closing") {
    callControls = (
      <>
        <span className="text-sm text-slate-500">終了中…</span>
        <button type="button" className="cursor-pointer rounded border px-3 py-1 text-sm" onClick={() => void end()}>
          終了
        </button>
      </>
    );
  } else {
    callControls = (
      <button
        type="button"
        className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
        disabled={!enabled || !agentId || (Boolean(resumeFrom) && !resumeReady)}
        onClick={() => void start()}
      >
        {resumeFrom ? "会話を再開" : "開始"}
      </button>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50">
      <header className="shrink-0 border-b border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold">音声会話</h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
              <span className="font-medium text-slate-800" aria-live="polite">{statusLabel(snapshot, phase)}</span>
              <span>通話 {formatDuration(elapsedSeconds)}</span>
              <span>利用 {usageSeconds} 秒</span>
              {taskCountItems.map((item) => (
                <span key={item.key}>{item.label} {item.count}</span>
              ))}
              {phase === "active" && videoSource !== "off" && (
                <span className="inline-flex items-center gap-2 rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
                  <span>
                    {`${snapshot?.inference_state === "standby" ? "待機中・" : ""}映像共有中（${videoLabel}）`}
                  </span>
                  <button
                    type="button"
                    className="cursor-pointer underline disabled:cursor-not-allowed disabled:opacity-50"
                    disabled={videoBusy}
                    onClick={() => void stopVideoSharing()}
                  >
                    映像を停止
                  </button>
                </span>
              )}
            </div>
            {reason && <p className="mt-1 text-xs text-slate-500">終了理由: {reason}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-sm">
              Agent
              <select
                className="ml-2 rounded border px-2 py-1"
                value={agentId}
                disabled={!settingsEditable || Boolean(resumeFrom)}
                onChange={(e) => setAgentId(e.target.value)}
              >
                {agents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>{a.name}</option>
                ))}
              </select>
              {resumeFrom && (
                <span className="ml-2 text-xs text-slate-500">再開元の Agent に固定</span>
              )}
            </label>
            <button
              type="button"
              className="cursor-pointer rounded border px-3 py-1 text-sm"
              aria-expanded={settingsOpen}
              onClick={() => setSettingsOpen((prev) => !prev)}
            >
              会話設定
            </button>
            {phase === "idle" && snapshot
              && TERMINAL_LIVE_STATUSES.has(snapshot.status)
              && snapshot.resume_eligible === true && (
              <Link
                to={realtimeResumePath(snapshot.live_session_id)}
                className="rounded border border-blue-300 px-3 py-1 text-sm text-blue-700 hover:bg-blue-50"
              >
                会話を再開
              </Link>
            )}
            {phase === "idle" && (
              <Link
                to={ROUTES.REALTIME_HISTORY}
                className="rounded border px-3 py-1 text-sm hover:bg-slate-50"
              >
                履歴
              </Link>
            )}
            {callControls}
          </div>
        </div>
        <audio ref={audioRef} autoPlay />

        {phase === "active" && videoNegotiated && (
          <p className="mt-2 text-xs text-slate-500">
            映像は OpenAI へ送信され、このアプリには保存されません。機密情報や他人の個人情報が映らないようにしてください。
          </p>
        )}
        {videoNotice && <p className="mt-2 text-sm text-amber-700" role="status">{videoNotice}</p>}
        {videoError && (
          <p className="mt-2 text-sm text-red-600" role="alert">
            {videoError}
            {videoRetryPayload && (
              <button
                type="button"
                className="ml-2 cursor-pointer underline"
                onClick={retryVideoReport}
              >
                映像状態を再送
              </button>
            )}
          </p>
        )}

        {!enabled && liveStatus && (
          <p className="mt-2 text-sm text-red-600">
            {!liveStatus.api_key_configured ? "OpenAI API キーが設定されていません。" : "音声会話は無効になっています。"}
          </p>
        )}
        {error && <p className="mt-2 text-sm text-red-600" role="alert">{error}</p>}
        {conflictSessionId && (
          <p className="mt-2 text-sm">
            既存の通話があります。
            <button type="button" className="ml-2 cursor-pointer underline" onClick={() => void closeConflict()}>既存の通話を終了</button>
          </p>
        )}
        {snapshot?.status === "recovery_required" && (
          <p className="mt-2 text-sm text-red-600">前回の接続は復旧できませんでした。新しい通話を開始してください。</p>
        )}
        {snapshot?.error && (
          <p className="mt-2 text-sm text-red-600" role="alert">{snapshot.error}</p>
        )}

        {resumeFrom && (
          <section
            aria-label="会話の再開"
            className="mt-3 rounded border border-slate-200 bg-slate-50 p-3 text-sm"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-medium">会話を再開</h2>
              <button
                type="button"
                className="cursor-pointer text-sm underline"
                onClick={cancelResume}
              >
                通常会話に戻る
              </button>
            </div>
            {resumeLoading && <p className="text-slate-500">再開情報を読み込み中…</p>}
            {resumeError && <p className="text-red-600" role="alert">{resumeError}</p>}
            {resumePreview && !resumeLoading && (
              <>
                {resumePreview.eligible ? (
                  <>
                    <p className="mt-1 break-all text-slate-600">
                      {resumePreview.source_live_session_id}
                      {" / "}
                      {resumePreview.agent_name || resumePreview.agent_id}
                    </p>
                    <p className="mt-1">
                      {resumePreview.message_count} 件のメッセージ
                      （概算 {resumePreview.estimated_tokens} トークン）を引き継ぎます。
                      {resumePreview.truncated && " 古い履歴の一部は省略されます。"}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      この履歴は OpenAI に送信され、新しい課金セッションとして開始されます。
                    </p>
                    {resumePreview.unfinished.length > 0 && (
                      <div className="mt-2 rounded border border-amber-200 bg-amber-50 p-2">
                        <p className="font-medium text-amber-900">
                          前回の未完了処理（自動で再実行されません）
                        </p>
                        <ul className="mt-1 space-y-1 text-xs text-amber-900">
                          {resumePreview.unfinished.map((item, index) => (
                            <li
                              key={`${item.kind}-${item.delegation_id || item.hitl_run_id || index}`}
                              className="flex flex-wrap items-center gap-2"
                            >
                              <span>
                                {item.label || item.delegation_id || item.hitl_run_id}
                                {"("}
                                {unfinishedStatusLabel(item)}
                                {")"}
                              </span>
                              {item.hitl_run_id && (
                                <Link
                                  className="underline"
                                  to={`${ROUTES.HITL}?run_id=${encodeURIComponent(item.hitl_run_id)}`}
                                >
                                  HITL 画面へ
                                </Link>
                              )}
                              {item.agent_session_id && (
                                <Link
                                  className="underline"
                                  to={`${ROUTES.AGENTS}?session_id=${encodeURIComponent(item.agent_session_id)}`}
                                >
                                  Agent 画面へ
                                </Link>
                              )}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    <details className="mt-2 rounded border border-slate-200 bg-white p-2">
                      <summary className="cursor-pointer font-medium">
                        引き継ぐ内容を表示（{resumePreview.messages.length}）
                      </summary>
                      <ul className="mt-2 max-h-64 space-y-2 overflow-y-auto">
                        {resumePreview.messages.map((message, index) => (
                          <li
                            key={`${message.item_id || message.kind}-${index}`}
                            className="rounded bg-slate-50 p-2 text-xs"
                          >
                            <p className="mb-1 text-[11px] text-slate-400">{message.role}</p>
                            <p className="whitespace-pre-wrap break-words text-slate-700">
                              {message.text}
                            </p>
                          </li>
                        ))}
                      </ul>
                    </details>
                  </>
                ) : (
                  <p className="mt-1 text-red-600" role="alert">
                    {resumeUnavailableLabel(resumePreview.reason) || "この会話は再開できません。"}
                  </p>
                )}
              </>
            )}
          </section>
        )}

        {settingsOpen && (
          <div className="mt-3 max-h-[55vh] overflow-y-auto rounded border border-slate-200 bg-slate-50 p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-medium">会話設定</h2>
              {settingsEditable ? (
                <button type="button" className="cursor-pointer text-sm underline" onClick={resetSettings}>
                  設定に戻す
                </button>
              ) : (
                <span className="text-xs text-slate-500">通話中は変更できません</span>
              )}
            </div>
            <div className="grid gap-3 md:grid-cols-2">
              <label className="text-sm">
                声（voice）
                <input
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  list="realtime-voice-options"
                  value={settings.voice}
                  disabled={!settingsEditable}
                  onChange={(e) => updateSetting("voice", e.target.value)}
                />
                <datalist id="realtime-voice-options">
                  {(liveStatus?.voices?.length ? liveStatus.voices : FALLBACK_VOICES).map((voice) => (
                    <option key={voice} value={voice} />
                  ))}
                </datalist>
              </label>
              <label className="text-sm">
                返答の早さ（speech_eagerness）
                <select
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.speech_eagerness}
                  disabled={!settingsEditable}
                  onChange={(e) => updateSetting("speech_eagerness", e.target.value)}
                >
                  {EAGERNESS_OPTIONS.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="text-sm">
                待機タイムアウト（idle_timeout_s: {IDLE_TIMEOUT_MIN}〜{IDLE_TIMEOUT_MAX}）
                <input
                  type="number"
                  min={IDLE_TIMEOUT_MIN}
                  max={IDLE_TIMEOUT_MAX}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.idle_timeout_s}
                  disabled={!settingsEditable}
                  onChange={(e) => updateSetting("idle_timeout_s", Number(e.target.value))}
                  onBlur={(e) => {
                    const value = Number(e.target.value);
                    const clamped = Number.isFinite(value)
                    ? Math.min(IDLE_TIMEOUT_MAX, Math.max(IDLE_TIMEOUT_MIN, Math.round(value)))
                    : IDLE_TIMEOUT_MAX;
                    if (clamped !== settings.idle_timeout_s) updateSetting("idle_timeout_s", clamped);
                  }}
                />
              </label>
              <label className="text-sm">
                話速（speech_pace）
                <select
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.speech_pace}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("speech_pace", e.target.value)}
                >
                  {SPEECH_PACE_OPTIONS.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="text-sm">
                アシスタント名
                <input
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.assistant_name}
                  maxLength={80}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("assistant_name", e.target.value)}
                />
              </label>
              <label className="text-sm">
                自分の呼び方
                <input
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.user_name}
                  maxLength={80}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("user_name", e.target.value)}
                />
              </label>
              <label className="text-sm">
                相づち（backchannel_policy）
                <select
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.backchannel_policy}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("backchannel_policy", e.target.value)}
                >
                  {BACKCHANNEL_OPTIONS.map((value) => <option key={value} value={value}>{value}</option>)}
                </select>
              </label>
              <label className="text-sm md:col-span-2">
                口調・性格・振る舞い
                <textarea
                  rows={2}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.tone}
                  maxLength={2000}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("tone", e.target.value)}
                />
              </label>
              <label className="text-sm md:col-span-2">
                割り込みポリシー
                <textarea
                  rows={2}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.interruption_policy}
                  maxLength={2000}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("interruption_policy", e.target.value)}
                />
              </label>
              <label className="text-sm md:col-span-2">
                返答待ち・沈黙時の振る舞い
                <textarea
                  rows={2}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.patience}
                  maxLength={2000}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("patience", e.target.value)}
                />
              </label>
              <label className="text-sm md:col-span-2">
                ツール実行中・委譲中の話し方
                <textarea
                  rows={2}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.in_progress_speech}
                  maxLength={2000}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("in_progress_speech", e.target.value)}
                />
              </label>
              <label className="text-sm md:col-span-2">
                その他の追加指示
                <textarea
                  rows={2}
                  className="mt-1 w-full rounded border px-2 py-1 disabled:bg-slate-100"
                  value={settings.instructions.extra}
                  maxLength={4000}
                  disabled={!settingsEditable}
                  onChange={(e) => updateInstruction("extra", e.target.value)}
                />
              </label>
            </div>
          </div>
        )}
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden p-3 lg:flex-row">
        <div className="shrink-0 rounded border border-slate-200 bg-white lg:hidden">
          <button
            type="button"
            className="flex w-full items-center justify-between px-3 py-2 text-sm"
            aria-expanded={mobileTasksOpen}
            onClick={() => setMobileTasksOpen((prev) => !prev)}
          >
            <span className="font-medium">
              タスク{activeTaskTotal > 0 ? `（${activeTaskTotal}）` : ""}
            </span>
            <span className="text-slate-500">{mobileTasksOpen ? "閉じる" : "開く"}</span>
          </button>
          {mobileTasksOpen && (
            <div className="max-h-[60vh] overflow-y-auto border-t border-slate-100 p-3">
              <div className="space-y-3">
                {renderInlineHitlPanels("mobile")}
                <TaskList
                  delegations={delegations}
                  voiceAnswers={voiceAnswers}
                  onCancel={(id) => void cancelDelegation(id)}
                />
              </div>
            </div>
          )}
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
          <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden lg:flex-row">
            <CaptionPane
              title="アシスタント"
              speaker="assistant"
              captions={assistantCaptions}
              emptyText="—"
            />
            <CaptionPane
              title="あなた"
              speaker="user"
              captions={userCaptions}
              emptyText="話しかけてください"
            />
          </div>

          <form
            className="shrink-0 rounded border border-slate-200 bg-white p-2"
            onSubmit={(e) => {
              e.preventDefault();
              void submitTyped();
            }}
          >
            <div className="flex items-start gap-2">
              <textarea
                aria-label="テキスト入力"
                rows={2}
                className="min-h-[2.5rem] flex-1 resize-y rounded border px-2 py-1 text-sm disabled:cursor-not-allowed disabled:bg-slate-100"
                value={typedText}
                disabled={!typedEditable || typedSending || typedUnknownRetry != null}
                placeholder={typedEditable
                  ? getChatInputPlaceholder(chatSendMode, "テキストを入力")
                  : "会話開始後にテキストを入力できます…"}
                onChange={(e) => {
                  setTypedText(e.target.value);
                  if (typedRetryFragmentId == null && typedUnknownRetry == null) setTypedError(null);
                }}
                onKeyDown={handleTypedKeyDown}
              />
              <button
                type="submit"
                className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                disabled={!typedEditable || typedSending || typedRetryFragmentId != null || typedUnknownRetry != null}
              >
                送信
              </button>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
              <span className={typedLength > typedMaxChars ? "text-red-600" : "text-slate-500"}>
                {typedLength}/{typedMaxChars}
              </span>
              {typedError && (
                <span className="text-red-600" role="alert">{typedError}</span>
              )}
              {(typedRetryFragmentId != null || typedUnknownRetry != null) && (
                <>
                  <button
                    type="button"
                    className="cursor-pointer underline disabled:cursor-not-allowed disabled:opacity-50"
                    disabled={!typedEditable || typedRetrying || typedSending}
                    onClick={() => (
                      typedUnknownRetry != null ? void submitTyped() : void retryTypedAppend()
                    )}
                  >
                    再送
                  </button>
                  {typedUnknownRetry != null && (
                    <button
                      type="button"
                      className="cursor-pointer underline"
                      onClick={discardUnknownTyped}
                    >
                      破棄
                    </button>
                  )}
                </>
              )}
            </div>
          </form>
        </div>

        <aside aria-label="実行中タスク" className="hidden min-h-0 w-80 shrink-0 flex-col rounded border border-slate-200 bg-white lg:flex">
          <h2 className="shrink-0 border-b border-slate-100 px-3 py-2 text-sm font-medium">タスク</h2>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
            {renderInlineHitlPanels("desktop")}
            <TaskList
              delegations={delegations}
              voiceAnswers={voiceAnswers}
              onCancel={(id) => void cancelDelegation(id)}
            />
          </div>
        </aside>
      </div>
    </div>
  );
}
