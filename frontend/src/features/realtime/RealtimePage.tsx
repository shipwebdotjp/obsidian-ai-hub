import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  cancelLiveDelegation,
  closeLiveSession,
  closeLiveSessionKeepalive,
  createLiveSession,
  getLiveSession,
  getLiveStatus,
  listAgents,
  type LiveDelegation,
  type LiveSessionSnapshot,
  type LiveStatus,
} from "../../api/client";
import type { Agent } from "../../api/types";
import { ROUTES } from "../../constants/routes";
import { getErrorMessage } from "../../utils/error";

const AGENT_STORAGE_KEY = "obsidian-ai-hub:realtime-agent-id";
const SESSION_STORAGE_KEY = "obsidian-ai-hub:realtime-live-session-id";
const TERMINAL = new Set(["closed", "failed", "recovery_required"]);

interface CaptionSegment {
  speaker: "user" | "assistant";
  text: string;
  startMs: number;
  endMs: number;
}

function statusLabel(snapshot: LiveSessionSnapshot | null, started: boolean): string {
  if (!snapshot) return started ? "接続中" : "待機中";
  if (snapshot.status === "recovery_required") return "エラー（復旧できません）";
  if (snapshot.status === "failed") return "エラー";
  if (snapshot.status === "closed") return "終了";
  if (snapshot.status === "closing") return "終了中";
  if (snapshot.inference_state === "standby") return "スタンバイ（話しかけてください）";
  if (snapshot.status === "active") return "会話中";
  return "待機中（話しかけてください）";
}

function delegationLabel(d: LiveDelegation): string {
  switch (d.status) {
    case "queued": return "待機中";
    case "running": return "実行中";
    case "waiting_user": return "確認待ち";
    case "cancelling": return "キャンセル中";
    case "succeeded": return "完了";
    case "failed": return "失敗";
    case "cancelled": return "キャンセル済み";
    default: return d.status;
  }
}

export default function RealtimePage() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState<string>("");
  const [liveStatus, setLiveStatus] = useState<LiveStatus | null>(null);
  const [snapshot, setSnapshot] = useState<LiveSessionSnapshot | null>(null);
  const [captions, setCaptions] = useState<CaptionSegment[]>([]);
  const [phase, setPhase] = useState<"idle" | "starting" | "active" | "closing">("idle");
  const [error, setError] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [conflictSessionId, setConflictSessionId] = useState<string | null>(null);

  const pcRef = useRef<RTCPeerConnection | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const channelRef = useRef<RTCDataChannel | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const liveIdRef = useRef<string | null>(null);
  const mutePendingRef = useRef<Map<string, boolean>>(new Map());
  const muteTimersRef = useRef<Map<string, number>>(new Map());
  const attemptRef = useRef(0);
  const startedRef = useRef(false);

  const enabled = Boolean(liveStatus?.enabled && liveStatus?.api_key_configured);
  const inCall = phase === "starting" || phase === "active";

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [status, agentRes] = await Promise.all([getLiveStatus(), listAgents()]);
        if (cancelled) return;
        setLiveStatus(status);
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

  const cleanupMedia = useCallback(() => {
    mutePendingRef.current.clear();
    muteTimersRef.current.forEach((t) => window.clearTimeout(t));
    muteTimersRef.current.clear();
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    try { channelRef.current?.close(); } catch { /* ignore */ }
    channelRef.current = null;
    try { pcRef.current?.close(); } catch { /* ignore */ }
    pcRef.current = null;
    if (audioRef.current) audioRef.current.srcObject = null;
    startedRef.current = false;
  }, []);

  const handleChannelMessage = useCallback((event: MessageEvent) => {
    let msg: Record<string, unknown>;
    try { msg = JSON.parse(String(event.data)); } catch { return; }
    const type = String(msg.type || "");
    if (type === "session.started") {
      startedRef.current = true;
      setPhase("active");
      return;
    }
    if (type === "session.closed") {
      cleanupMedia();
      setPhase("idle");
      setSnapshot(null);
      setMuted(false);
      sessionStorage.removeItem(SESSION_STORAGE_KEY);
      liveIdRef.current = null;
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
        // Merge into the last bubble when timing is missing or segments are < 2s apart.
        if (last && last.speaker === speaker && (!hasTiming || (startMs - last.endMs < 2000 && startMs >= last.endMs - 2000))) {
          const next = [...prev];
          next[next.length - 1] = { ...last, text: last.text + delta, endMs };
          return next;
        }
        return [...prev, { speaker, text: delta, startMs, endMs }].slice(-200);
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
    const attempt = ++attemptRef.current;
    const stale = () => attemptRef.current !== attempt;
    setError(null);
    setConflictSessionId(null);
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
          if (id) void closeLiveSession(id).catch(() => undefined);
          cleanupMedia();
          setPhase("idle");
        }
      };
      const channel = pc.createDataChannel("oai-events");
      channelRef.current = channel;
      channel.onmessage = handleChannelMessage;
      stream.getAudioTracks().forEach((track) => pc.addTrack(track, stream));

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
      const created = await createLiveSession({
        agent_id: agentId, sdp_offer: localSdp, idempotency_key: attemptKey,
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
      setPhase("active");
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
        if (e.status === 409 && body?.live_session_id) {
          setConflictSessionId(String(body.live_session_id));
          setError("すでに音声会話が開始されています。");
        } else if (body?.error === "create_outcome_unknown" || body?.detail === "create_outcome_unknown") {
          setError("接続の作成結果が不明です。再度開始してください。");
        } else {
          setError(getErrorMessage(e, "エラーが発生しました。"));
        }
      } else {
        setError(getErrorMessage(e, "エラーが発生しました。"));
      }
    }
  }, [agentId, cleanupMedia, closeExisting, enabled, handleChannelMessage, phase]);

  const end = useCallback(async () => {
    attemptRef.current += 1;
    setPhase("closing");
    const id = liveIdRef.current || sessionStorage.getItem(SESSION_STORAGE_KEY);
    // Release the microphone immediately; the server close runs afterwards.
    cleanupMedia();
    setPhase("idle");
    setSnapshot(null);
    liveIdRef.current = null;
    if (id) {
      try { await closeLiveSession(id); } catch { setError("終了の確認に失敗しました。サーバー側で自動終了します。"); }
      sessionStorage.removeItem(SESSION_STORAGE_KEY);
    }
  }, [cleanupMedia]);

  // Polling heartbeat.
  useEffect(() => {
    if (!inCall) return;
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
        if (snap.status === "active") {
          startedRef.current = true;
          setPhase("active");
        }
        if (TERMINAL.has(snap.status)) {
          cleanupMedia();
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
  }, [inCall, cleanupMedia]);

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

  const delegations = snapshot?.delegations ?? [];
  const userCaptions = captions.filter((c) => c.speaker === "user");
  const assistantCaptions = captions.filter((c) => c.speaker === "assistant");

  return (
    <div className="h-full overflow-y-auto bg-slate-50">
      <div className="mx-auto max-w-4xl p-4">
      <h1 className="text-xl font-semibold">音声会話</h1>
      <p className="mt-1 text-sm text-slate-500">{statusLabel(snapshot, inCall)}</p>
      <audio ref={audioRef} autoPlay />

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <label className="text-sm">
          Agent
          <select
            className="ml-2 rounded border px-2 py-1"
            value={agentId}
            disabled={inCall}
            onChange={(e) => setAgentId(e.target.value)}
          >
            {agents.map((a) => (
              <option key={a.agent_id} value={a.agent_id}>{a.name}</option>
            ))}
          </select>
        </label>
        {!inCall ? (
          <button type="button" className="cursor-pointer rounded bg-blue-600 px-3 py-1 text-sm text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
            disabled={!enabled || !agentId || phase === "closing"} onClick={() => void start()}>
            開始
          </button>
        ) : (
          <>
            <button type="button" className="cursor-pointer rounded border px-3 py-1 text-sm" onClick={toggleMute}>
              {muted ? "ミュート解除" : "ミュート"}
            </button>
            <button type="button" className="cursor-pointer rounded bg-rose-800 px-3 py-1 text-sm text-white" onClick={() => void end()}>
              終了
            </button>
          </>
        )}
      </div>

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
      {snapshot?.close_reason === "expired" && <p className="mt-2 text-sm">セッションの有効期限が切れました。</p>}
      {snapshot?.close_reason === "content" && <p className="mt-2 text-sm">セッションが終了しました。</p>}
      {snapshot?.error && <p className="mt-2 text-sm text-red-600" role="alert">{snapshot.error}</p>}

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <section aria-label="あなた" className="rounded border bg-white p-3">
          <h2 className="text-sm font-medium">あなた</h2>
          {userCaptions.length === 0 ? <p className="mt-2 text-sm text-slate-400">話しかけてください</p> :
            userCaptions.map((c, i) => <p key={i} className="mt-1 text-sm">{c.text}</p>)}
        </section>
        <section aria-label="アシスタント" className="rounded border bg-white p-3">
          <h2 className="text-sm font-medium">アシスタント</h2>
          {assistantCaptions.length === 0 ? <p className="mt-2 text-sm text-slate-400">—</p> :
            assistantCaptions.map((c, i) => <p key={i} className="mt-1 text-sm">{c.text}</p>)}
        </section>
      </div>

      <section aria-label="実行中タスク" className="mt-4 rounded border p-3">
        <h2 className="text-sm font-medium">タスク</h2>
        {delegations.length === 0 ? <p className="mt-2 text-sm text-slate-400">タスクはありません。</p> : (
          <ul className="mt-2 space-y-2">
            {delegations.map((d) => (
              <li key={d.delegation_id} className="flex flex-wrap items-center gap-2 text-sm">
                <span>{delegationLabel(d)}</span>
                <span className="max-w-md truncate text-slate-600">{d.task_text || d.error || ""}</span>
                {(d.status === "queued" || d.status === "running" || d.status === "waiting_user" || d.status === "cancelling") && (
                  <button type="button" className="cursor-pointer underline" onClick={() => void cancelDelegation(d.delegation_id)}>キャンセル</button>
                )}
                {d.hitl_run_id && <Link className="underline" to={ROUTES.HITL}>確認画面へ</Link>}
                {d.status === "waiting_user" && d.agent_session_id && (
                  <Link className="underline" to={`${ROUTES.AGENTS}?session_id=${encodeURIComponent(d.agent_session_id)}`}>Agent 画面へ</Link>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      </div>
    </div>
  );
}
