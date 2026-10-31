import { AlertTriangle, Loader2, Play, Square } from "lucide-react";
import { formatPlaybackRate } from "../features/agents/playbackRate";
import type { SpeechState } from "../features/agents/messageSpeech";

function PlayIcon({
  isConnecting,
  isPlaying,
  hasError,
}: {
  isConnecting: boolean;
  isPlaying: boolean;
  hasError: boolean;
}) {
  if (isConnecting) {
    return <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-500" aria-hidden="true" />;
  }
  if (isPlaying) {
    return <Square className="h-3.5 w-3.5 text-slate-700" aria-hidden="true" />;
  }
  if (hasError) {
    return <AlertTriangle className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />;
  }
  return <Play className="h-3.5 w-3.5" aria-hidden="true" />;
}

interface PlayMessageButtonProps {
  sessionId: string;
  messageId: string;
  state: SpeechState;
  onToggle: (sessionId: string, messageId: string) => void;
  onCycleRate: () => void;
}

/**
 * メッセージバブルの読み上げボタン。
 * 再生は1メッセージずつ、常に頭から。途中停止は取得自体を中断する。
 */
export function PlayMessageButton({
  sessionId,
  messageId,
  state,
  onToggle,
  onCycleRate,
}: PlayMessageButtonProps) {
  const isActive = state.messageId === messageId;
  const isPlaying = isActive && state.status === "playing";
  const isConnecting = isActive && state.status === "connecting";
  const hasError = isActive && state.status === "error";
  // Auto-play was refused by the browser (not by the engine). The manual
  // button above is the recovery path, so this is a hint, not an error.
  const autoPlayBlocked = !isActive && state.blockedMessageId === messageId;

  return (
    <span className="inline-flex items-center gap-1.5">
      <button
        type="button"
        onClick={() => onToggle(sessionId, messageId)}
        className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 transition hover:bg-slate-100 hover:text-slate-600"
        aria-label={isPlaying || isConnecting ? "読み上げを停止" : "読み上げる"}
        aria-pressed={isPlaying || isConnecting}
        data-testid={`play-message-${messageId}`}
      >
        <PlayIcon
          isConnecting={isConnecting}
          isPlaying={isPlaying}
          hasError={hasError}
        />
      </button>
      {isPlaying && (
        <button
          type="button"
          onClick={onCycleRate}
          className="cursor-pointer rounded px-1 font-mono text-[10px] text-slate-500 transition hover:bg-slate-100 hover:text-slate-700"
          aria-label={`再生速度を変更（現在 ${formatPlaybackRate(state.rate)}）`}
          data-testid={`play-message-rate-${messageId}`}
        >
          {formatPlaybackRate(state.rate)}
        </button>
      )}
      {hasError && (
        <span className="text-[10px] text-rose-600" role="status">
          {state.error}
        </span>
      )}
      {autoPlayBlocked && (
        <span className="text-[10px] text-amber-700" role="status">
          自動再生がブロックされました。▶で再生できます。
        </span>
      )}
    </span>
  );
}
