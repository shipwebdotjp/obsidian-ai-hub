import type {
  LiveHistoryFragment,
  LiveHistorySession,
  LiveHistoryVideoEvent,
  LiveSessionSnapshot,
} from "../../api/client";
import { formatDateTime } from "../../utils/date";

export const TERMINAL_LIVE_STATUSES = new Set([
  "closed",
  "failed",
  "recovery_required",
]);

export interface LiveSessionStatusFields {
  status: string;
  close_reason: string | null;
  error: string | null;
}

export interface TranscriptSegment {
  speaker: "user" | "assistant";
  source: "voice" | "typed";
  text: string;
  startMs: number;
  endMs: number;
}

export function formatDuration(totalSeconds: number): string {
  const total = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  return hours > 0 ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function formatCallDuration(
  startedAt: string | null | undefined,
  endedAt: string | null | undefined,
): string | null {
  if (!startedAt || !endedAt) return null;
  const start = Date.parse(startedAt);
  const end = Date.parse(endedAt);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return formatDuration(Math.max(0, Math.floor((end - start) / 1000)));
}

export function formatHistoryDateTime(
  value: string | null | undefined,
): string {
  if (!value) return "—";
  return formatDateTime(value) || value;
}

export function roundedUsageSeconds(
  value: number | null | undefined,
): number {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? Math.round(numeric) : 0;
}

export function endReasonLabel(
  snapshot: LiveSessionStatusFields | LiveSessionSnapshot | LiveHistorySession | null,
): string | null {
  if (!snapshot || !TERMINAL_LIVE_STATUSES.has(snapshot.status)) return null;
  if (snapshot.status === "recovery_required") return "復旧できません";
  if (snapshot.close_reason === "close_requested") return "手動で終了";
  if (snapshot.close_reason === "expired") return "期限切れ";
  if (snapshot.close_reason === "content") return "コンテンツ制限";
  if (snapshot.error === "close_unconfirmed") return "終了の確定に失敗";
  if (snapshot.status === "failed" || snapshot.error) return "エラー";
  return null;
}

export function historyStatusLabel(
  session: { status: string; inference_state?: string | null },
): string {
  switch (session.status) {
    case "creating":
    case "starting":
      return "接続中";
    case "active":
      return session.inference_state === "standby" ? "スタンバイ" : "会話中";
    case "standby":
      return "スタンバイ";
    case "closing":
      return "終了中";
    case "closed":
      return "終了";
    case "failed":
      return "エラー";
    case "recovery_required":
      return "復旧できません";
    default:
      return session.status;
  }
}

export function delegationStatusLabel(status: string): string {
  switch (status) {
    case "queued": return "待機中";
    case "running": return "実行中";
    case "waiting_user": return "確認待ち";
    case "cancelling": return "キャンセル中";
    case "succeeded": return "完了";
    case "failed": return "失敗";
    case "cancelled": return "キャンセル済み";
    default: return status;
  }
}

export function canMergeCaption(
  lastSpeaker: string,
  lastEndMs: number,
  speaker: string,
  startMs: number,
  hasTiming = true,
): boolean {
  if (lastSpeaker !== speaker) return false;
  if (!hasTiming) return true;
  return startMs - lastEndMs < 2000 && startMs >= lastEndMs - 2000;
}

/**
 * Group saved transcript fragments into display segments.
 * Ordering follows start_ms then fragment id; contiguous fragments from the
 * same speaker merge with the same timing rule as the live caption view.
 */
export function groupTranscriptFragments(
  fragments: readonly LiveHistoryFragment[],
): TranscriptSegment[] {
  const normalized = fragments.map((fragment) => {
    const startMs = Number.isFinite(fragment.start_ms) ? fragment.start_ms : 0;
    const endMs = Number.isFinite(fragment.end_ms)
      ? fragment.end_ms
      : startMs;
    const source: "voice" | "typed" =
      fragment.source === "typed" ? "typed" : "voice";
    return {
      id: fragment.id,
      speaker: (fragment.speaker === "user" ? "user" : "assistant") as "user" | "assistant",
      source,
      text: fragment.delta,
      startMs,
      endMs,
    };
  });
  normalized.sort((a, b) => a.startMs - b.startMs || a.id - b.id);
  const segments: TranscriptSegment[] = [];
  for (const fragment of normalized) {
    const last = segments[segments.length - 1];
    if (
      last &&
      last.source === "voice" &&
      fragment.source === "voice" &&
      canMergeCaption(last.speaker, last.endMs, fragment.speaker, fragment.startMs)
    ) {
      last.text += fragment.text;
      last.endMs = Math.max(last.endMs, fragment.endMs);
    } else {
      segments.push({
        speaker: fragment.speaker,
        source: fragment.source,
        text: fragment.text,
        startMs: fragment.startMs,
        endMs: fragment.endMs,
      });
    }
  }
  return segments;
}

export interface VideoTimelineMarker {
  id: number;
  kind: "start" | "stop";
  source: "camera" | "screen" | null;
  startMs: number;
}

export function buildVideoTimelineMarkers(
  events: readonly LiveHistoryVideoEvent[],
): VideoTimelineMarker[] {
  const normalized: { id: number; state: "off" | "camera" | "screen"; startMs: number }[] =
    events.map((event) => ({
      id: event.id,
      state: event.state === "camera" || event.state === "screen" ? event.state : "off",
      startMs: Number.isFinite(event.start_ms) ? event.start_ms : 0,
    }));
  normalized.sort((a, b) => a.startMs - b.startMs || a.id - b.id);
  let previous: "off" | "camera" | "screen" = "off";
  return normalized.map((event) => {
    const state = event.state;
    let kind: "start" | "stop" = "stop";
    let source: "camera" | "screen" | null = previous === "off" ? null : previous;
    if (state !== "off") {
      kind = "start";
      source = state;
    }
    previous = state;
    return {
      id: event.id,
      kind,
      source,
      startMs: event.startMs,
    };
  });
}

export function videoMarkerLabel(marker: VideoTimelineMarker): string {
  if (marker.kind === "start") {
    return marker.source === "camera" ? "カメラ共有開始" : "画面共有開始";
  }
  if (marker.source === "camera") return "カメラ共有停止";
  if (marker.source === "screen") return "画面共有停止";
  return "映像共有停止";
}

export function agentDisplayName(
  session: { agent_name: string | null; agent_id: string },
): string {
  return session.agent_name || `${session.agent_id}（削除済み）`;
}

export function resumeUnavailableLabel(reason: string | null | undefined): string | null {
  switch (reason) {
    case "resume_source_not_terminal":
      return "会話が終了するまで再開できません。";
    case "resume_source_content_closed":
      return "コンテンツ制限で終了した会話は再開できません。";
    case "resume_source_empty":
      return "文字起こしがない会話は再開できません。";
    case "resume_agent_unavailable":
      return "元の Agent が利用できないため再開できません。";
    case "resume_source_not_found":
      return "元の会話が見つかりません。";
    case "resume_agent_mismatch":
      return "元の会話と同じ Agent で再開してください。";
    default:
      return reason ? "この会話は再開できません。" : null;
  }
}

export function unfinishedStatusLabel(item: {
  kind: string;
  status: string;
}): string {
  if (item.kind === "hitl") {
    switch (item.status) {
      case "pending_user":
        return "回答待ち";
      case "ready_to_resume":
        return "再開可能";
      case "running":
        return "実行中";
      case "completed":
        return "完了";
      case "failed":
        return "失敗";
      case "cancelled":
        return "キャンセル済み";
      default:
        return item.status;
    }
  }
  return delegationStatusLabel(item.status);
}
