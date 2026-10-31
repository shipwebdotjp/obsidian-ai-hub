import { useCallback, useEffect, useRef, useState } from "react";
import { getErrorMessage } from "../../utils/error";
import { getSttStatus, transcribeAudio, warmUpStt } from "../../api/client";
import { startPcmCapture, type PcmCapture } from "./pcmStream";
import type { SttStatus } from "../../api/types";

export type VoiceInputStatus = "idle" | "requesting" | "recording" | "transcribing";

interface UseAgentVoiceInputOptions {
  sessionId: string | null;
  /**
   * 録音停止後に文字起こしを受け取り、そのまま送信を開始する。
   * 第2引数は録音を開始したセッション。切り替え後に別セッションへ送らないための境界。
   */
  onTranscript: (text: string, recordingSessionId: string) => void | Promise<void>;
  onError: (message: string) => void;
  /** Called before the mic is opened: stop any read-aloud so it is not recorded. */
  onRecordingStart?: () => void;
}

const RECORDER_MIME_CANDIDATES = [
  "audio/mp4",
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/wav",
];

const DEFAULT_MAX_DURATION_SECONDS = 300;

function pickRecorderMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  if (typeof MediaRecorder.isTypeSupported !== "function") return undefined;
  return RECORDER_MIME_CANDIDATES.find((mime) => MediaRecorder.isTypeSupported(mime));
}

function stopStream(stream: MediaStream | null) {
  stream?.getTracks().forEach((track) => track.stop());
}

/**
 * エージェント composer のマイク録音を管理する。
 *
 * 録音停止で即座に文字起こしを投げ、成功したらそのまま送信につなぐ。
 * 録音中・文字起こし中は `isBusy` が true になり、通常の送信を止める。
 * 失敗しても composer の内容は変更しない。録音したセッション以外へ送らない。
 */
export function useAgentVoiceInput({
  sessionId,
  onTranscript,
  onError,
  onRecordingStart,
}: UseAgentVoiceInputOptions) {
  const [status, setStatus] = useState<VoiceInputStatus>("idle");
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [partialText, setPartialText] = useState("");
  const [sttStatus, setSttStatus] = useState<SttStatus | null>(null);

  const statusRef = useRef<VoiceInputStatus>("idle");
  const sessionIdRef = useRef<string | null>(sessionId);
  const onTranscriptRef = useRef(onTranscript);
  const onErrorRef = useRef(onError);
  const onRecordingStartRef = useRef(onRecordingStart);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const discardRef = useRef(false);
  const generationRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const tickRef = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pcmRef = useRef<PcmCapture | null>(null);
  const captureWantedRef = useRef(false);
  const sttStatusRef = useRef<SttStatus | null>(null);
  const stopRef = useRef<() => void>(() => {});

  sessionIdRef.current = sessionId;
  onTranscriptRef.current = onTranscript;
  onErrorRef.current = onError;
  onRecordingStartRef.current = onRecordingStart;
  sttStatusRef.current = sttStatus;

  const setVoiceStatus = useCallback((next: VoiceInputStatus) => {
    statusRef.current = next;
    setStatus(next);
  }, []);

  const clearTimers = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (tickRef.current !== null) {
      window.clearInterval(tickRef.current);
      tickRef.current = null;
    }
    setElapsedSeconds(0);
  }, []);

  useEffect(() => {
    let cancelled = false;
    getSttStatus()
      .then((value) => {
        if (!cancelled) setSttStatus(value);
      })
      .catch(() => {
        // 状態が取れないときはマイクを出さない（composer は通常どおり使える）。
        if (!cancelled) setSttStatus(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const uploadBlob = useCallback(
    async (blob: Blob, targetSessionId: string) => {
      const generationAtUpload = generationRef.current;
      const controller = new AbortController();
      abortRef.current = controller;
      setVoiceStatus("transcribing");
      try {
        const { text } = await transcribeAudio(
          targetSessionId,
          blob,
          controller.signal,
        );
        // 破棄・セッション切替の後に返ってきた結果は送らない。
        if (generationAtUpload !== generationRef.current) return;
        const trimmed = text.trim();
        if (!trimmed) {
          onErrorRef.current("音声を認識できませんでした。");
          return;
        }
        // 文字起こしが終わった時点で待機を解除する。送信後の Run は
        // 通常の composer と同じく、完了を待たずに次の入力を受け付ける。
        setVoiceStatus("idle");
        await onTranscriptRef.current(trimmed, targetSessionId);
      } catch (err) {
        if (generationAtUpload !== generationRef.current) return;
        onErrorRef.current(
          getErrorMessage(err, "音声の文字起こしに失敗しました。"),
        );
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        if (generationAtUpload === generationRef.current) {
          setVoiceStatus("idle");
        }
      }
    },
    [setVoiceStatus],
  );

  const start = useCallback(async () => {
    if (statusRef.current !== "idle") return;
    const targetSessionId = sessionIdRef.current;
    if (!targetSessionId) return;
    const currentStt = sttStatusRef.current;
    if (!currentStt?.enabled) return;
    if (
      typeof MediaRecorder === "undefined" ||
      !navigator.mediaDevices?.getUserMedia
    ) {
      onErrorRef.current("このブラウザは音声録音に対応していません。");
      return;
    }

    const generation = ++generationRef.current;
    // Stop read-aloud before opening the mic: speaker output would otherwise
    // be captured by the recording.
    onRecordingStartRef.current?.();
    // Load the local model while the user speaks. Best-effort: a failure is
    // reported by the transcription request itself, not here.
    void warmUpStt().catch(() => undefined);
    setVoiceStatus("requesting");

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      if (generation !== generationRef.current) return;
      setVoiceStatus("idle");
      onErrorRef.current("マイクの使用が許可されていません。");
      return;
    }
    if (generation !== generationRef.current) {
      stopStream(stream);
      return;
    }

    const mimeType = pickRecorderMimeType();
    if (!mimeType) {
      // 許可外のコンテナ（例: audio/ogg）で録音すると、送信時に必ず失敗する。
      stopStream(stream);
      setVoiceStatus("idle");
      onErrorRef.current("このブラウザの録音形式には対応していません。");
      return;
    }
    const recorder = new MediaRecorder(stream, { mimeType });
    recorderRef.current = recorder;
    streamRef.current = stream;
    chunksRef.current = [];
    discardRef.current = false;

    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data && event.data.size > 0) chunksRef.current.push(event.data);
    };
    recorder.onstop = () => {
      captureWantedRef.current = false;
      const capture = pcmRef.current;
      pcmRef.current = null;
      const generationAtStop = generationRef.current;
      stopStream(streamRef.current);
      streamRef.current = null;
      recorderRef.current = null;
      clearTimers();
      const chunks = chunksRef.current;
      chunksRef.current = [];
      const discarded = discardRef.current;
      discardRef.current = false;
      if (discarded) {
        if (capture) void capture.discard();
        setPartialText("");
        setVoiceStatus("idle");
        return;
      }
      const blob = new Blob(chunks, {
        type: recorder.mimeType || mimeType,
      });
      if (blob.size === 0) {
        if (capture) void capture.discard();
        setVoiceStatus("idle");
        onErrorRef.current("録音が空でした。");
        return;
      }
      const maxBytes = sttStatusRef.current?.max_upload_bytes ?? 0;
      if (maxBytes > 0 && blob.size > maxBytes) {
        if (capture) void capture.discard();
        setVoiceStatus("idle");
        onErrorRef.current("録音が大きすぎます。短く録音し直してください。");
        return;
      }
      if (!capture) {
        void uploadBlob(blob, targetSessionId);
        return;
      }
      // Progressive transcription is ready: only the tail is left. If anything
      // is off, the full recording above is uploaded instead.
      setVoiceStatus("transcribing");
      void (async () => {
        let result: { text: string; final: boolean } | null = null;
        try {
          result = await capture.finish();
        } catch {
          result = null;
        }
        if (generationAtStop !== generationRef.current) return;
        const text = result?.text.trim() ?? "";
        if (result?.final && text) {
          setPartialText("");
          setVoiceStatus("idle");
          try {
            await onTranscriptRef.current(text, targetSessionId);
          } catch (err) {
            onErrorRef.current(
              getErrorMessage(err, "音声の文字起こしに失敗しました。"),
            );
          }
          return;
        }
        setPartialText("");
        void uploadBlob(blob, targetSessionId);
      })();
    };

    setPartialText("");
    try {
      recorder.start();
    } catch {
      stopStream(stream);
      recorderRef.current = null;
      streamRef.current = null;
      setVoiceStatus("idle");
      onErrorRef.current("録音を開始できませんでした。");
      return;
    }

    // Progressive capture is optional: setup failures silently fall back to
    // the MediaRecorder file uploaded on stop.
    captureWantedRef.current = true;
    void startPcmCapture({
      sessionId: targetSessionId,
      stream,
      onPartial: (text) => {
        if (generation === generationRef.current) setPartialText(text);
      },
    })
      .then((capture) => {
        if (!captureWantedRef.current || generation !== generationRef.current) {
          void capture.discard();
          return;
        }
        pcmRef.current = capture;
      })
      .catch(() => undefined);

    const maxSeconds = Math.max(
      1,
      currentStt.max_duration_seconds ?? DEFAULT_MAX_DURATION_SECONDS,
    );
    setVoiceStatus("recording");
    setElapsedSeconds(0);
    tickRef.current = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    timerRef.current = window.setTimeout(() => {
      stopRef.current();
    }, maxSeconds * 1000);
  }, [clearTimers, setVoiceStatus, uploadBlob]);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (!recorder || recorder.state === "inactive") return;
    // クライアント側の上限到達でも同じ経路で停止する。
    recorder.stop();
  }, []);
  stopRef.current = stop;

  const discard = useCallback(() => {
    generationRef.current += 1;
    captureWantedRef.current = false;
    const capture = pcmRef.current;
    pcmRef.current = null;
    if (capture) void capture.discard();
    setPartialText("");
    clearTimers();
    abortRef.current?.abort();
    abortRef.current = null;
    const recorder = recorderRef.current;
    discardRef.current = true;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
      return;
    }
    stopStream(streamRef.current);
    streamRef.current = null;
    recorderRef.current = null;
    setVoiceStatus("idle");
  }, [clearTimers, setVoiceStatus]);

  // セッション切替・アンマウントでは保留中の録音・文字起こしを破棄する
  // （録音したセッション以外へ送らない）。
  useEffect(() => {
    return () => {
      discard();
    };
  }, [discard]);

  useEffect(() => {
    if (statusRef.current !== "idle") {
      discard();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  const available = Boolean(sttStatus?.enabled);
  const isBusy = status !== "idle";
  const maxDurationSeconds =
    sttStatus?.max_duration_seconds ?? DEFAULT_MAX_DURATION_SECONDS;

  return {
    available,
    status,
    isBusy,
    elapsedSeconds,
    partialText,
    maxDurationSeconds,
    start,
    stop,
    discard,
  };
}

export type AgentVoiceInputControls = ReturnType<typeof useAgentVoiceInput>;
