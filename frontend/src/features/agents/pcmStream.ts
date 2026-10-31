/**
 * Progressive microphone capture over 16 kHz PCM.
 *
 * While the user speaks, small PCM chunks go to the server, which transcribes
 * them at silence boundaries and returns cumulative text. Stopping then only
 * needs to transcribe the tail, so the wait after a long utterance collapses.
 *
 * This path is optional: every failure throws, and the caller falls back to the
 * existing MediaRecorder upload. Partial text is best-effort and never
 * authoritative.
 */

import {
  appendSttChunk,
  createSttStream,
  discardSttStream,
  finishSttStream,
} from "../../api/client";

const SAMPLE_RATE = 16_000;
const CHUNK_SAMPLES = 4_000; // 250 ms
const MAX_QUEUED_CHUNKS = 200; // 50 s of unsent audio
const DRAIN_TIMEOUT_MS = 5_000;
const FLUSH_ACK_TIMEOUT_MS = 300;

const WORKLET_SOURCE = `
class PcmTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Int16Array(${CHUNK_SAMPLES});
    this.length = 0;
    this.port.onmessage = (event) => {
      if (event.data && event.data.type === "flush") this.flush();
    };
  }

  flush() {
    if (this.length > 0) {
      this.port.postMessage(this.buffer.slice(0, this.length));
      this.buffer = new Int16Array(${CHUNK_SAMPLES});
      this.length = 0;
    }
    this.port.postMessage({ type: "flushed" });
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i += 1) {
      const value = Math.max(-1, Math.min(1, channel[i]));
      this.buffer[this.length] = value < 0 ? value * 0x8000 : value * 0x7fff;
      this.length += 1;
      if (this.length === this.buffer.length) this.flush();
    }
    return true;
  }
}
registerProcessor("pcm-tap", PcmTap);
`;

export interface PcmCaptureOptions {
  sessionId: string;
  stream: MediaStream;
  /** Newest cumulative text (may arrive out of order; revisions are guarded). */
  onPartial: (text: string) => void;
}

export interface PcmCapture {
  /** Stop capture, send the tail, and return the final transcript. */
  finish(): Promise<{ text: string; final: boolean }>;
  /** Stop capture and drop the server-side stream. */
  discard(): Promise<void>;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (typeof error === "object" &&
      error !== null &&
      "name" in error &&
      (error as { name?: string }).name === "AbortError")
  );
}

/** Start streaming. Throws when PCM capture is not usable in this browser. */
export async function startPcmCapture(
  options: PcmCaptureOptions,
): Promise<PcmCapture> {
  if (typeof AudioContext === "undefined") {
    throw new Error("AudioContext is unavailable");
  }
  const created = await createSttStream(options.sessionId);
  const streamId = created.stream_id;

  let context: AudioContext | null = null;
  let node: AudioWorkletNode | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let workletUrl: string | null = null;

  try {
    context = new AudioContext({ sampleRate: SAMPLE_RATE });
    if (context.sampleRate !== SAMPLE_RATE) {
      throw new Error("16 kHz capture is not supported");
    }
    workletUrl = URL.createObjectURL(
      new Blob([WORKLET_SOURCE], { type: "application/javascript" }),
    );
    await context.audioWorklet.addModule(workletUrl);
    source = context.createMediaStreamSource(options.stream);
    node = new AudioWorkletNode(context, "pcm-tap");
    source.connect(node);
    // Keep the node alive without audible output.
    node.connect(context.destination);
    await context.resume();
  } catch (error) {
    source?.disconnect();
    node?.disconnect();
    if (context) void context.close().catch(() => undefined);
    if (workletUrl) URL.revokeObjectURL(workletUrl);
    void discardSttStream(streamId).catch(() => undefined);
    throw error;
  }

  const queue: Int16Array[] = [];
  let sending = false;
  let stopped = false;
  let degraded = false;
  let overflowed = false;
  let lastRevision = -1;
  let flushWaiter: (() => void) | null = null;

  async function sendQueue(): Promise<void> {
    if (sending) return;
    sending = true;
    try {
      while (queue.length > 0) {
        const samples = queue.shift();
        if (!samples) break;
        try {
          const result = await appendSttChunk(
            streamId,
            new Uint8Array(
              samples.buffer,
              samples.byteOffset,
              samples.byteLength,
            ),
          );
          if (result.revision > lastRevision) {
            lastRevision = result.revision;
            options.onPartial(result.text);
          }
        } catch (error) {
          if (isAbortError(error)) return;
          // A gap in the audio would corrupt the transcript. Stop streaming
          // and let the caller fall back to the full recording.
          degraded = true;
          queue.length = 0;
          return;
        }
      }
    } finally {
      sending = false;
    }
  }

  node.port.onmessage = (event: MessageEvent) => {
    if (stopped) return;
    const data = event.data;
    // Views can cross the AudioWorklet realm (instanceof is unreliable there),
    // so accept any 16-bit view structurally before treating it as a message.
    if (
      data !== null &&
      typeof data === "object" &&
      ArrayBuffer.isView(data) &&
      (data as Int16Array).BYTES_PER_ELEMENT === 2
    ) {
      const samples = data as Int16Array;
      if (samples.length === 0) return;
      if (queue.length >= MAX_QUEUED_CHUNKS) {
        overflowed = true;
        queue.length = 0;
        return;
      }
      queue.push(samples);
      void sendQueue();
      return;
    }
    if (data && typeof data === "object") {
      if ((data as { type?: string }).type === "flushed") {
        const waiter = flushWaiter;
        flushWaiter = null;
        waiter?.();
      }
    }
  };

  const stopNodes = () => {
    if (stopped) return;
    stopped = true;
    source?.disconnect();
    node?.disconnect();
    if (context) void context.close().catch(() => undefined);
    if (workletUrl) URL.revokeObjectURL(workletUrl);
  };

  /** Flush the worklet's partial buffer and wait for its acknowledgement. */
  async function flushWorklet(): Promise<void> {
    await new Promise<void>((resolve) => {
      flushWaiter = resolve;
      try {
        node?.port.postMessage({ type: "flush" });
      } catch {
        flushWaiter = null;
        resolve();
        return;
      }
      window.setTimeout(() => {
        if (flushWaiter === resolve) {
          flushWaiter = null;
          resolve();
        }
      }, FLUSH_ACK_TIMEOUT_MS);
    });
  }

  async function drain(): Promise<void> {
    const deadline = Date.now() + DRAIN_TIMEOUT_MS;
    while ((sending || queue.length > 0) && Date.now() < deadline) {
      await sleep(25);
    }
    if (sending || queue.length > 0) {
      degraded = true;
    }
  }

  return {
    async finish() {
      if (degraded || overflowed) {
        stopNodes();
        void discardSttStream(streamId).catch(() => undefined);
        throw new Error("progressive transcription degraded");
      }
      // Ask the worklet for the last partial chunk before closing it.
      await flushWorklet();
      stopNodes();
      await drain();
      if (degraded) {
        void discardSttStream(streamId).catch(() => undefined);
        throw new Error("progressive transcription degraded");
      }
      try {
        const result = await finishSttStream(streamId);
        return { text: result.text, final: result.final };
      } catch (error) {
        // The stream may still exist (e.g. 502); free the slot best-effort.
        void discardSttStream(streamId).catch(() => undefined);
        throw error;
      }
    },
    async discard() {
      stopNodes();
      queue.length = 0;
      await discardSttStream(streamId).catch(() => undefined);
    },
  };
}
