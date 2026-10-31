/**
 * Single-instance controller for reading assistant messages aloud.
 *
 * Exactly one message plays at a time: starting another message aborts the
 * in-flight request (which also stops the server from finishing the cached
 * audio), and playback always starts from the beginning.
 *
 * The transport (Bearer-authenticated `fetch`) and the player (MediaSource)
 * are injectable so the arbitration rules can be tested without real audio.
 */

import {
  ApiError,
  openMessageSpeech,
  openTtsSpeech,
} from "../../api/client";
import {
  DEFAULT_PLAYBACK_RATE,
  PLAYBACK_RATES,
  loadPlaybackRate,
  savePlaybackRate,
} from "./playbackRate";

export type SpeechStatus = "idle" | "connecting" | "playing" | "error";
export type SpeechMode = "message" | "stream" | null;

export interface SpeechState {
  messageId: string | null;
  status: SpeechStatus;
  error: string | null;
  rate: number;
  /** Auto-play was rejected by the browser for this message; manual play still works. */
  blockedMessageId: string | null;
  /** "stream" while a run's sentences are read progressively. */
  mode: SpeechMode;
}

export type SegmentTransport = (
  text: string,
  signal: AbortSignal,
) => Promise<ReadableStream<Uint8Array>>;

export type SpeechTransport = (
  sessionId: string,
  messageId: string,
  signal: AbortSignal,
) => Promise<ReadableStream<Uint8Array>>;

export interface SpeechPlayer {
  append(chunk: Uint8Array): Promise<void>;
  /** Resolves when playback has finished reaching the end of the stream. */
  finish(): Promise<void>;
  stop(): void;
  setRate(rate: number): void;
}

export type SpeechPlayerFactory = (rate: number) => SpeechPlayer;

const INITIAL_STATE: SpeechState = {
  messageId: null,
  status: "idle",
  error: null,
  rate: DEFAULT_PLAYBACK_RATE,
  blockedMessageId: null,
  mode: null,
};

const PREFETCH_SEGMENTS = 2;
const MAX_STREAM_SEGMENTS = 200;
const MAX_STREAM_CHARS = 12_000;

const ERROR_TEXT: Record<number, string> = {
  400: "このメッセージは読み上げできません",
  404: "メッセージが見つかりません",
  409: "読み上げられる本文がありません",
  502: "音声エンジンに接続できません",
  503: "読み上げは無効になっています",
  504: "音声エンジンが応答しませんでした",
};

export function describeSpeechError(error: unknown): string {
  if (error instanceof ApiError) {
    return ERROR_TEXT[error.status] ?? "音声を取得できませんでした";
  }
  if (errorName(error) === "NotAllowedError") {
    // Safari/iOS はユーザー操作外の play() を拒否する。押し直せば通る。
    return "再生が許可されませんでした。もう一度再生ボタンを押してください。";
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "音声を取得できませんでした";
}

function errorName(error: unknown): string | null {
  if (typeof error === "object" && error !== null && "name" in error) {
    const name = (error as { name?: unknown }).name;
    return typeof name === "string" ? name : null;
  }
  return null;
}

/** The browser refused playback (autoplay policy), not the engine. */
function isAutoplayBlocked(error: unknown): boolean {
  return errorName(error) === "NotAllowedError";
}

/** Auto-play noise: nothing to read, or TTS is turned off. */
function isSilentSkip(error: unknown): boolean {
  return (
    error instanceof ApiError && (error.status === 409 || error.status === 503)
  );
}

interface Wake {
  wait: () => Promise<void>;
  signal: () => void;
}

function makeWake(): Wake {
  let resolve: (() => void) | null = null;
  let promise = new Promise<void>((r) => {
    resolve = r;
  });
  return {
    wait: () => promise,
    signal: () => {
      const current = resolve;
      promise = new Promise<void>((r) => {
        resolve = r;
      });
      current?.();
    },
  };
}

interface StreamSession {
  sessionId: string;
  generation: number;
  abort: AbortController;
  queue: string[];
  pending: Map<number, Promise<Uint8Array>>;
  nextFetch: number;
  nextDeliver: number;
  finished: boolean;
  messageId: string | null;
  started: boolean;
  blocked: boolean;
  chars: number;
  wake: Wake;
}

export class MessageSpeechController {
  private state: SpeechState = { ...INITIAL_STATE, rate: loadPlaybackRate() };
  private listeners = new Set<() => void>();
  private abort: AbortController | null = null;
  private player: SpeechPlayer | null = null;
  private generation = 0;
  /** Auto-play is attempted at most once per assistant message (SSE may replay). */
  private autoAttempted = new Set<string>();
  private streamSession: StreamSession | null = null;

  private rememberAttempt(messageId: string): boolean {
    if (this.autoAttempted.has(messageId)) return false;
    this.autoAttempted.add(messageId);
    if (this.autoAttempted.size > 500) {
      // Insertion order is the iteration order: drop the oldest.
      const oldest = this.autoAttempted.values().next().value;
      if (oldest !== undefined) this.autoAttempted.delete(oldest);
    }
    return true;
  }

  constructor(
    private readonly transport: SpeechTransport,
    private readonly createPlayer: SpeechPlayerFactory,
    private readonly segmentTransport: SegmentTransport = fetchSegmentStream,
  ) {}

  getState = (): SpeechState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private setState(patch: Partial<SpeechState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  /** Press behaviour: same message while active stops, otherwise starts it. */
  toggle(sessionId: string, messageId: string): void {
    const { messageId: activeId, status } = this.state;
    if (activeId === messageId && (status === "playing" || status === "connecting")) {
      this.stop();
      return;
    }
    void this.play(sessionId, messageId);
  }

  /**
   * Start reading automatically, without interrupting anything already playing.
   *
   * Each message gets exactly one attempt: a later `done` replay or a session
   * switch must not make an old reply start speaking. Auto-play failures that
   * mean "nothing to read" (409, 503) stay silent; a browser block is recorded
   * so the manual button can explain itself.
   */
  playIfIdle(sessionId: string, messageId: string): void {
    if (!this.rememberAttempt(messageId)) return;
    if (this.streamSession?.blocked) this.stop();
    if (this.state.status !== "idle" || this.streamSession !== null) return;
    void this.play(sessionId, messageId, { auto: true });
  }

  /**
   * Start reading a run's sentences as they arrive.
   *
   * Returns false when another playback owns the player or the browser cannot
   * create one; the caller can then fall back to the done-time auto-play.
   */
  startStreaming(sessionId: string): boolean {
    if (this.streamSession?.blocked) this.stop();
    if (this.state.status !== "idle" || this.streamSession !== null) return false;
    this.stop();
    let player: SpeechPlayer;
    try {
      player = this.createPlayer(this.state.rate);
    } catch {
      return false;
    }
    const generation = ++this.generation;
    const abort = new AbortController();
    this.player = player;
    this.abort = abort;
    this.streamSession = {
      sessionId,
      generation,
      abort,
      queue: [],
      pending: new Map(),
      nextFetch: 0,
      nextDeliver: 0,
      finished: false,
      messageId: null,
      started: false,
      blocked: false,
      chars: 0,
      wake: makeWake(),
    };
    this.setState({
      mode: "stream",
      messageId: null,
      status: "connecting",
      error: null,
      blockedMessageId: null,
    });
    void this.runStream(this.streamSession);
    return true;
  }

  /** Queue one sentence candidate; order is preserved, two are prefetched. */
  enqueueSegment(text: string): void {
    const session = this.streamSession;
    if (!session || session.finished || session.blocked) return;
    const trimmed = text.trim();
    if (!trimmed) return;
    if (session.chars + trimmed.length > MAX_STREAM_CHARS) return;
    if (session.nextFetch >= MAX_STREAM_SEGMENTS) return;
    if (session.queue.length + session.pending.size >= MAX_STREAM_SEGMENTS) return;
    session.chars += trimmed.length;
    session.queue.push(trimmed);
    session.wake.signal();
  }

  /** Mark the run's text complete; playback ends after the queue drains. */
  finishStreaming(messageId?: string | null): void {
    const session = this.streamSession;
    if (!session) return;
    if (messageId) {
      session.messageId = messageId;
      if (session.started) this.setState({ messageId });
    }
    if (session.blocked) {
      this.streamSession = null;
      this.setState({
        mode: null,
        messageId: null,
        status: "idle",
        error: null,
        blockedMessageId: session.messageId,
      });
      return;
    }
    session.finished = true;
    session.wake.signal();
  }

  private fillFetches(session: StreamSession): void {
    while (
      session.queue.length > 0 &&
      session.pending.size < PREFETCH_SEGMENTS
    ) {
      const text = session.queue.shift();
      if (text === undefined) break;
      const seq = session.nextFetch;
      session.nextFetch += 1;
      const promise = this.readSegment(text, session.abort.signal);
      session.pending.set(seq, promise);
      void promise.then(
        () => session.wake.signal(),
        () => session.wake.signal(),
      );
    }
  }

  private async readSegment(
    text: string,
    signal: AbortSignal,
  ): Promise<Uint8Array> {
    const stream = await this.segmentTransport(text, signal);
    const reader = stream.getReader();
    const chunks: Uint8Array[] = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value && value.byteLength > 0) {
          chunks.push(value);
          total += value.byteLength;
        }
      }
    } finally {
      reader.releaseLock();
    }
    const merged = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      merged.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return merged;
  }

  private blockStream(session: StreamSession): void {
    session.blocked = true;
    session.queue.length = 0;
    session.pending.clear();
    session.abort.abort();
    this.player?.stop();
    this.player = null;
    this.abort = null;
    if (session.finished && session.messageId) {
      // The run already finished: attach the hint now, nothing else will call
      // finishStreaming for this session.
      this.streamSession = null;
      this.setState({
        mode: null,
        messageId: null,
        status: "idle",
        error: null,
        blockedMessageId: session.messageId,
      });
      return;
    }
    this.setState({
      mode: null,
      messageId: null,
      status: "idle",
      error: null,
    });
    // Keep the session until `finishStreaming(messageId)` so the done-time
    // hint can point at the message that failed to start.
  }

  private async runStream(session: StreamSession): Promise<void> {
    const generation = session.generation;
    try {
      for (;;) {
        if (generation !== this.generation) return;
        this.fillFetches(session);
        if (session.pending.has(session.nextDeliver)) {
          const promise = session.pending.get(session.nextDeliver);
          let bytes: Uint8Array | null = null;
          try {
            bytes = await promise ?? null;
          } catch {
            bytes = null; // one failed sentence must not stop the reply
          }
          if (generation !== this.generation) return;
          session.pending.delete(session.nextDeliver);
          session.nextDeliver += 1;
          if (bytes && bytes.byteLength > 0) {
            try {
              await this.player?.append(bytes);
            } catch (error) {
              if (generation !== this.generation) return;
              if (isAutoplayBlocked(error)) {
                this.blockStream(session);
                return;
              }
              throw error;
            }
            if (!session.started) {
              session.started = true;
              // The run may have finished before the first audio arrived.
              this.setState({
                status: "playing",
                ...(session.messageId ? { messageId: session.messageId } : {}),
              });
            }
          }
          continue;
        }
        if (
          session.finished &&
          session.queue.length === 0 &&
          session.pending.size === 0
        ) {
          break;
        }
        await session.wake.wait();
      }
      if (session.started) {
        // A run with nothing speakable must not wait on the player watchdog.
        await this.player?.finish();
      }
      if (generation !== this.generation) return;
      this.player?.stop();
      this.player = null;
      this.abort = null;
      this.streamSession = null;
      this.setState({ mode: null, messageId: null, status: "idle", error: null });
    } catch (error) {
      if (generation !== this.generation) return;
      session.abort.abort();
      this.player?.stop();
      this.player = null;
      this.abort = null;
      this.streamSession = null;
      this.setState({
        mode: null,
        messageId: session.messageId,
        status: "error",
        error: describeSpeechError(error),
      });
    }
  }

  async play(
    sessionId: string,
    messageId: string,
    options: { auto?: boolean } = {},
  ): Promise<void> {
    this.stop();
    const generation = ++this.generation;
    const abort = new AbortController();
    this.abort = abort;
    this.setState({
      messageId,
      status: "connecting",
      error: null,
      blockedMessageId: null,
      mode: "message",
    });

    try {
      const stream = await this.transport(sessionId, messageId, abort.signal);
      if (generation !== this.generation) {
        stream.cancel().catch(() => undefined);
        return;
      }

      const player = this.createPlayer(this.state.rate);
      this.player = player;
      this.setState({ status: "playing" });

      const reader = stream.getReader();
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (value && value.byteLength > 0) {
            await player.append(value);
          }
          if (generation !== this.generation) {
            await reader.cancel().catch(() => undefined);
            return;
          }
        }
      } finally {
        reader.releaseLock();
      }
      await player.finish();
      // Playback reached the end: release the object URL and Audio element.
      player.stop();
      if (generation !== this.generation) return;
      this.player = null;
      this.abort = null;
      this.setState({
        messageId: null,
        status: "idle",
        error: null,
        mode: null,
      });
    } catch (error) {
      if (generation !== this.generation) return; // superseded or stopped
      this.stop();
      if (options.auto) {
        if (isAutoplayBlocked(error)) {
          this.setState({ blockedMessageId: messageId });
          return;
        }
        if (isSilentSkip(error)) return;
      }
      this.setState({ messageId, status: "error", error: describeSpeechError(error) });
    }
  }

  stop(): void {
    this.generation += 1;
    const session = this.streamSession;
    this.streamSession = null;
    if (session) {
      session.abort.abort();
      // Wake a runStream parked on the wake promise so it can observe the
      // generation change and return instead of leaking.
      session.wake.signal();
    }
    const abort = this.abort;
    this.abort = null;
    if (abort) abort.abort();
    if (this.player) {
      this.player.stop();
      this.player = null;
    }
    if (
      this.state.status !== "idle" ||
      this.state.error !== null ||
      this.state.blockedMessageId !== null ||
      this.state.mode !== null
    ) {
      this.setState({
        messageId: null,
        status: "idle",
        error: null,
        blockedMessageId: null,
        mode: null,
      });
    }
  }

  setRate(rate: number): void {
    // Ignore anything outside the allowed ladder (e.g. NaN from parseFloat).
    if (!(PLAYBACK_RATES as readonly number[]).includes(rate)) return;
    savePlaybackRate(rate);
    this.player?.setRate(rate);
    this.setState({ rate });
  }
}

async function fetchSegmentStream(
  text: string,
  signal: AbortSignal,
): Promise<ReadableStream<Uint8Array>> {
  const response = await openTtsSpeech(text, signal);
  if (!response.body) {
    throw new Error("音声を取得できませんでした");
  }
  return response.body;
}

async function fetchSpeechStream(
  sessionId: string,
  messageId: string,
  signal: AbortSignal,
): Promise<ReadableStream<Uint8Array>> {
  const response = await openMessageSpeech(sessionId, messageId, signal);
  if (!response.body) {
    throw new Error("音声を取得できませんでした");
  }
  return response.body;
}

const UPDATE_END_TIMEOUT_MS = 15000;

/** Resolve on *type*, but never hang forever if the SourceBuffer stalls. */
function once(target: EventTarget, type: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      window.clearTimeout(timer);
      target.removeEventListener(type, handler);
      target.removeEventListener("error", onError);
    };
    const handler = () => {
      cleanup();
      resolve();
    };
    const onError = () => {
      cleanup();
      reject(new Error("音声の再生に失敗しました"));
    };
    const timer = window.setTimeout(() => {
      cleanup();
      reject(new Error("音声の再生がタイムアウトしました"));
    }, UPDATE_END_TIMEOUT_MS);
    target.addEventListener(type, handler, { once: true });
    target.addEventListener("error", onError, { once: true });
  });
}

/**
 * MediaSource Extensions player. mp3 frames concatenate cleanly, so the chunks
 * that arrive from the server can be appended in order as they are read.
 */
export function createMediaSourcePlayer(rate: number): SpeechPlayer {
  if (
    typeof MediaSource === "undefined" ||
    !MediaSource.isTypeSupported("audio/mpeg")
  ) {
    throw new Error("このブラウザは音声のストリーミング再生に対応していません");
  }

  const mediaSource = new MediaSource();
  const objectUrl = URL.createObjectURL(mediaSource);
  const audio = new Audio();
  audio.preload = "auto";
  audio.src = objectUrl;
  audio.playbackRate = rate;
  audio.preservesPitch = true;

  const queue: Uint8Array[] = [];
  let sourceBuffer: SourceBuffer | null = null;
  let pumping = false;
  let stopped = false;
  let finished = false;
  let started = false;
  let settle: (() => void) | null = null;
  let appendError: Error | null = null;
  let endedHandler: (() => void) | null = null;

  const fail = (error: unknown) => {
    if (appendError === null) {
      appendError = error instanceof Error ? error : new Error(String(error));
    }
    stopped = true;
    settle?.();
    settle = null;
  };

  const opened = new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(
      () => reject(new Error("音声の初期化に失敗しました")),
      10000,
    );
    mediaSource.addEventListener(
      "sourceopen",
      () => {
        window.clearTimeout(timer);
        try {
          sourceBuffer = mediaSource.addSourceBuffer("audio/mpeg");
          sourceBuffer.addEventListener("error", () => {
            fail(new Error("音声の再生に失敗しました"));
          });
          resolve();
        } catch (error) {
          reject(error);
        }
      },
      { once: true },
    );
  });

  async function pump(): Promise<void> {
    if (pumping || stopped || !sourceBuffer) return;
    pumping = true;
    try {
      for (;;) {
        if (stopped) return;
        if (sourceBuffer.updating) {
          await once(sourceBuffer, "updateend");
          continue;
        }
        const chunk = queue.shift();
        if (!chunk) break;
        if (!started) {
          started = true;
          // Ask for playback but keep appending: with MediaSource nothing is
          // buffered yet, so `play()` stays pending until the first append.
          // Awaiting it here would stall the pump and append nothing at all,
          // leaving the UI in "playing" with silence forever.
          audio.play().catch((error: unknown) => {
            // Blocked autoplay or a decoder failure: report it instead of
            // staying in "playing" with silence until the watchdog fires.
            if (!stopped) fail(error);
          });
        }
        sourceBuffer.appendBuffer(chunk as BufferSource);
        await once(sourceBuffer, "updateend");
      }
      if (
        !stopped &&
        finished &&
        queue.length === 0 &&
        !sourceBuffer.updating &&
        mediaSource.readyState === "open"
      ) {
        try {
          mediaSource.endOfStream();
        } catch {
          // Already closed; nothing else to do.
        }
      }
    } catch (error) {
      fail(error);
    } finally {
      pumping = false;
    }
  }

  return {
    async append(chunk: Uint8Array): Promise<void> {
      await opened;
      if (appendError) throw appendError;
      // Backpressure: do not let a fast network outrun playback and grow the
      // queue without bound.
      while (!stopped && queue.length >= 64) {
        await new Promise<void>((resolve) => {
          window.setTimeout(resolve, 100);
        });
      }
      if (stopped) return;
      queue.push(chunk);
      void pump();
    },
    async finish(): Promise<void> {
      await opened;
      if (appendError) throw appendError;
      if (stopped) return;
      finished = true;
      void pump();
      await new Promise<void>((resolve) => {
        if (audio.ended) {
          resolve();
          return;
        }
        const done = () => {
          window.clearTimeout(timer);
          if (settle === done) settle = null;
          resolve();
        };
        // `ended` fires when playback actually reaches the end of the buffer.
        endedHandler = done;
        audio.addEventListener("ended", done, { once: true });
        // Guard against a buffer that never reaches `ended`.
        const timer = window.setTimeout(done, 5 * 60 * 1000);
        settle = done;
      });
      // Surface a mid-playback decode/append failure instead of going idle.
      if (appendError) throw appendError;
    },
    stop(): void {
      if (stopped) return;
      stopped = true;
      queue.length = 0;
      settle?.();
      settle = null;
      try {
        audio.pause();
      } catch {
        // ignore
      }
      try {
        if (mediaSource.readyState === "open") mediaSource.endOfStream();
      } catch {
        // ignore
      }
      if (endedHandler) {
        audio.removeEventListener("ended", endedHandler);
        endedHandler = null;
      }
      // Detach the revoked blob so the element stops retaining it.
      audio.removeAttribute("src");
      try {
        audio.load();
      } catch {
        // ignore
      }
      URL.revokeObjectURL(objectUrl);
    },
    setRate(nextRate: number): void {
      audio.playbackRate = nextRate;
    },
  };
}

interface ManagedMediaSourceLike extends MediaSource {
  streaming: boolean;
}

interface ManagedMediaSourceCtor {
  new (): ManagedMediaSourceLike;
  isTypeSupported(type: string): boolean;
}

const MANAGED_WINDOW_SECONDS = 15;
const MANAGED_RETRY_MS = 300;

function managedMediaSourceCtor(): ManagedMediaSourceCtor | null {
  const candidate = (
    globalThis as unknown as { ManagedMediaSource?: ManagedMediaSourceCtor }
  ).ManagedMediaSource;
  if (!candidate) return null;
  try {
    return candidate.isTypeSupported("audio/mpeg") ? candidate : null;
  } catch {
    return null;
  }
}

function isQuotaError(error: unknown): boolean {
  return errorName(error) === "QuotaExceededError";
}

/**
 * ManagedMediaSource player for iPhone Safari.
 *
 * The browser decides when it wants more data (`startstreaming` /
 * `endstreaming`) and evicts its own buffers, so the pump only appends while
 * streaming and keeps roughly 15 seconds ahead of the playhead. Appending the
 * whole response would hit the quota (verified on iOS); this window is the
 * supported pattern.
 */
export function createManagedMediaSourcePlayer(
  rate: number,
  Ctor: ManagedMediaSourceCtor | null = managedMediaSourceCtor(),
): SpeechPlayer {
  if (!Ctor) {
    throw new Error("このブラウザは音声のストリーミング再生に対応していません");
  }
  const mediaSource = new Ctor();
  const objectUrl = URL.createObjectURL(mediaSource);
  const audio = new Audio();
  audio.preload = "auto";
  audio.disableRemotePlayback = true;
  audio.src = objectUrl;
  audio.playbackRate = rate;
  audio.preservesPitch = true;

  const queue: Uint8Array[] = [];
  let sourceBuffer: SourceBuffer | null = null;
  let pumping = false;
  let stopped = false;
  let finished = false;
  let started = false;
  let settle: (() => void) | null = null;
  let appendError: Error | null = null;
  let retryTimer: number | null = null;
  let endedHandler: (() => void) | null = null;

  const fail = (error: unknown) => {
    if (appendError === null) {
      appendError = error instanceof Error ? error : new Error(String(error));
    }
    stopped = true;
    settle?.();
    settle = null;
  };

  const bufferedAhead = (): number => {
    if (!sourceBuffer) return 0;
    const buffered = sourceBuffer.buffered;
    for (let i = 0; i < buffered.length; i += 1) {
      if (
        audio.currentTime >= buffered.start(i) &&
        audio.currentTime <= buffered.end(i)
      ) {
        return buffered.end(i) - audio.currentTime;
      }
    }
    return buffered.length
      ? buffered.end(buffered.length - 1) - audio.currentTime
      : 0;
  };

  const scheduleRetry = () => {
    if (stopped || retryTimer !== null) return;
    retryTimer = window.setTimeout(() => {
      retryTimer = null;
      void pump();
    }, MANAGED_RETRY_MS);
  };

  const opened = new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(
      () => reject(new Error("音声の初期化に失敗しました")),
      10000,
    );
    mediaSource.addEventListener(
      "sourceopen",
      () => {
        window.clearTimeout(timer);
        try {
          sourceBuffer = mediaSource.addSourceBuffer("audio/mpeg");
          sourceBuffer.addEventListener("error", () => {
            fail(new Error("音声の再生に失敗しました"));
          });
          sourceBuffer.addEventListener("bufferedchange", () => {
            void pump();
          });
          audio.defaultPlaybackRate = rate;
          audio.playbackRate = rate;
          resolve();
        } catch (error) {
          reject(error);
        }
      },
      { once: true },
    );
  });

  async function pump(): Promise<void> {
    if (pumping || stopped || !sourceBuffer) return;
    pumping = true;
    try {
      for (;;) {
        if (stopped) return;
        if (!mediaSource.streaming) return;
        if (sourceBuffer.updating) {
          await once(sourceBuffer, "updateend");
          continue;
        }
        if (bufferedAhead() >= MANAGED_WINDOW_SECONDS) return;
        const chunk = queue[0];
        if (!chunk) break;
        if (!started) {
          started = true;
          audio.play().catch((error: unknown) => {
            if (!stopped) fail(error);
          });
        }
        try {
          sourceBuffer.appendBuffer(chunk as BufferSource);
        } catch (error) {
          if (isQuotaError(error)) {
            if (bufferedAhead() >= MANAGED_WINDOW_SECONDS) return;
            scheduleRetry();
            return;
          }
          fail(error);
          return;
        }
        queue.shift();
        await once(sourceBuffer, "updateend");
      }
      if (
        !stopped &&
        finished &&
        queue.length === 0 &&
        !sourceBuffer.updating &&
        mediaSource.readyState === "open"
      ) {
        try {
          mediaSource.endOfStream();
        } catch {
          // Already closed; nothing else to do.
        }
      }
    } catch (error) {
      fail(error);
    } finally {
      pumping = false;
    }
  }

  mediaSource.addEventListener("startstreaming", () => {
    void pump();
  });
  mediaSource.addEventListener("endstreaming", () => {
    // The browser has enough data; the next startstreaming resumes the pump.
  });
  audio.addEventListener("timeupdate", () => {
    void pump();
  });

  return {
    async append(chunk: Uint8Array): Promise<void> {
      await opened;
      if (appendError) throw appendError;
      // Backpressure: do not let a fast network outrun playback and grow the
      // queue without bound.
      while (!stopped && queue.length >= 64) {
        await new Promise<void>((resolve) => {
          window.setTimeout(resolve, 100);
        });
      }
      if (stopped) return;
      queue.push(chunk);
      void pump();
    },
    async finish(): Promise<void> {
      await opened;
      if (appendError) throw appendError;
      if (stopped) return;
      finished = true;
      void pump();
      await new Promise<void>((resolve) => {
        if (audio.ended) {
          resolve();
          return;
        }
        const done = () => {
          window.clearTimeout(timer);
          if (settle === done) settle = null;
          resolve();
        };
        endedHandler = done;
        audio.addEventListener("ended", done, { once: true });
        const timer = window.setTimeout(done, 5 * 60 * 1000);
        settle = done;
      });
      if (appendError) throw appendError;
    },
    stop(): void {
      if (stopped) return;
      stopped = true;
      queue.length = 0;
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
      settle?.();
      settle = null;
      try {
        audio.pause();
      } catch {
        // ignore
      }
      try {
        if (mediaSource.readyState === "open") mediaSource.endOfStream();
      } catch {
        // ignore
      }
      if (endedHandler) {
        audio.removeEventListener("ended", endedHandler);
        endedHandler = null;
      }
      audio.removeAttribute("src");
      try {
        audio.load();
      } catch {
        // ignore
      }
      URL.revokeObjectURL(objectUrl);
    },
    setRate(nextRate: number): void {
      audio.playbackRate = nextRate;
    },
  };
}

/**
 * Choose the playback transport for this browser.
 *
 * Chrome and macOS Safari support MSE with `audio/mpeg`. iPhone Safari has no
 * `MediaSource`, but has `ManagedMediaSource` (iOS 17.1+), which needs the
 * managed append window above. Only browsers with neither fall back to
 * buffering the whole response as a Blob.
 */
export function createSpeechPlayer(rate: number): SpeechPlayer {
  if (
    typeof MediaSource !== "undefined" &&
    MediaSource.isTypeSupported("audio/mpeg")
  ) {
    return createMediaSourcePlayer(rate);
  }
  const managed = managedMediaSourceCtor();
  if (managed) {
    return createManagedMediaSourcePlayer(rate, managed);
  }
  return createBufferedAudioPlayer(rate);
}

/** Full-buffer fallback for browsers without MediaSource (iPhone Safari). */
export function createBufferedAudioPlayer(rate: number): SpeechPlayer {
  const chunks: Uint8Array[] = [];
  const audio = new Audio();
  audio.preload = "auto";
  audio.playbackRate = rate;
  audio.preservesPitch = true;

  let stopped = false;
  let objectUrl: string | null = null;
  let settle: (() => void) | null = null;

  const release = () => {
    settle?.();
    settle = null;
    try {
      audio.pause();
    } catch {
      // ignore
    }
    audio.removeAttribute("src");
    try {
      audio.load();
    } catch {
      // ignore
    }
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
  };

  return {
    async append(chunk: Uint8Array): Promise<void> {
      if (stopped) return;
      chunks.push(chunk);
    },
    async finish(): Promise<void> {
      if (stopped) return;
      if (chunks.length === 0) throw new Error("音声を取得できませんでした");
      objectUrl = URL.createObjectURL(new Blob(chunks as unknown as BlobPart[], { type: "audio/mpeg" }));
      audio.src = objectUrl;
      await new Promise<void>((resolve, reject) => {
        if (audio.ended) {
          resolve();
          return;
        }
        let settled = false;
        const cleanup = () => {
          window.clearTimeout(timer);
          audio.removeEventListener("ended", done);
          audio.removeEventListener("error", onError);
        };
        const done = () => {
          if (settled) return;
          settled = true;
          cleanup();
          if (settle === done) settle = null;
          resolve();
        };
        const onError = () => {
          if (settled) return;
          settled = true;
          cleanup();
          if (settle === done) settle = null;
          reject(new Error("音声の再生に失敗しました"));
        };
        // `ended` fires when playback reaches the end of the buffered file.
        audio.addEventListener("ended", done, { once: true });
        audio.addEventListener("error", onError, { once: true });
        // Guard against a playback that never reaches `ended`.
        const timer = window.setTimeout(done, 5 * 60 * 1000);
        settle = done;
        // A rejection (autoplay policy, decoder failure) is surfaced through
        // the controller so auto-play can fall back to the manual button.
        audio.play().catch((error: unknown) => {
          if (settled) return;
          settled = true;
          cleanup();
          if (settle === done) settle = null;
          reject(error);
        });
      });
    },
    stop(): void {
      if (stopped) return;
      stopped = true;
      chunks.length = 0;
      release();
    },
    setRate(nextRate: number): void {
      audio.playbackRate = nextRate;
    },
  };
}

export const messageSpeechController = new MessageSpeechController(
  fetchSpeechStream,
  createSpeechPlayer,
  fetchSegmentStream,
);
