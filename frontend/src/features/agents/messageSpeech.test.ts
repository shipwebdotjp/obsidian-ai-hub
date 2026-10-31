import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import {
  MessageSpeechController,
  type SegmentTransport,
  type SpeechPlayer,
  type SpeechPlayerFactory,
} from "./messageSpeech";
import { cyclePlaybackRate, DEFAULT_PLAYBACK_RATE } from "./playbackRate";

class FakePlayer implements SpeechPlayer {
  appended: Uint8Array[] = [];
  stopped = false;
  rate: number;
  private settle: (() => void) | null = null;

  constructor(rate: number) {
    this.rate = rate;
  }

  async append(chunk: Uint8Array): Promise<void> {
    this.appended.push(chunk);
  }

  finish(): Promise<void> {
    return new Promise<void>((resolve) => {
      this.settle = resolve;
    });
  }

  stop(): void {
    this.stopped = true;
    this.settle?.();
  }

  setRate(rate: number): void {
    this.rate = rate;
  }

  complete(): void {
    this.settle?.();
  }
}

function chunkStream(chunks: string[], onStart?: (signal: AbortSignal) => void) {
  return (_sessionId: string, _messageId: string, signal: AbortSignal) => {
    onStart?.(signal);
    return Promise.resolve(
      new ReadableStream<Uint8Array>({
        start(controller) {
          for (const chunk of chunks) {
            controller.enqueue(new TextEncoder().encode(chunk));
          }
          controller.close();
        },
      }),
    );
  };
}

function setup(options: { chunks?: string[] } = {}) {
  const players: FakePlayer[] = [];
  const factory: SpeechPlayerFactory = (rate) => {
    const player = new FakePlayer(rate);
    players.push(player);
    return player;
  };
  const signals: AbortSignal[] = [];
  const controller = new MessageSpeechController(
    chunkStream(options.chunks ?? ["a", "b"], (signal) => signals.push(signal)),
    factory,
  );
  return { controller, players, signals };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("MessageSpeechController", () => {
  it("streams chunks into the player and returns to idle when playback ends", async () => {
    const { controller, players } = setup({ chunks: ["one", "two"] });

    void controller.play("ses_1", "msg_1");
    await vi.waitFor(() => expect(controller.getState().status).toBe("playing"));
    await vi.waitFor(() => expect(players[0].appended).toHaveLength(2));

    players[0].complete();
    await vi.waitFor(() => expect(controller.getState().status).toBe("idle"));
    expect(controller.getState().messageId).toBeNull();
  });

  it("stops the previous message when another message starts", async () => {
    const { controller, players, signals } = setup({ chunks: ["first"] });

    void controller.play("ses_1", "msg_1");
    await vi.waitFor(() => expect(players).toHaveLength(1));

    void controller.play("ses_1", "msg_2");
    await vi.waitFor(() => expect(players).toHaveLength(2));

    expect(players[0].stopped).toBe(true);
    expect(signals[0].aborted).toBe(true);
    expect(controller.getState().messageId).toBe("msg_2");
  });

  it("toggle on the playing message stops it", async () => {
    const { controller, players } = setup({ chunks: ["only"] });

    controller.toggle("ses_1", "msg_1");
    await vi.waitFor(() => expect(players).toHaveLength(1));

    controller.toggle("ses_1", "msg_1");
    expect(players[0].stopped).toBe(true);
    expect(controller.getState().status).toBe("idle");
  });

  it("reports an error state and clears the message on failure", async () => {
    const controller = new MessageSpeechController(
      () => Promise.reject(new Error("boom")),
      () => new FakePlayer(1),
    );

    await controller.play("ses_1", "msg_1");
    expect(controller.getState().status).toBe("error");
    expect(controller.getState().error).toBe("boom");
  });

  it("ignores rates outside the allowed ladder", async () => {
    const { controller } = setup();

    controller.setRate(1.5);
    controller.setRate(Number.NaN);
    controller.setRate(3);

    expect(controller.getState().rate).toBe(1.5);
  });

  it("applies a new rate to the active player and persists it", async () => {
    const { controller, players } = setup({ chunks: ["x"] });

    void controller.play("ses_1", "msg_1");
    await vi.waitFor(() => expect(players).toHaveLength(1));

    controller.setRate(2);
    expect(players[0].rate).toBe(2);
    expect(controller.getState().rate).toBe(2);
    expect(window.localStorage.getItem("agent-tts-playback-rate")).toBe("2");
  });
});

describe("cyclePlaybackRate", () => {
  it("cycles through the allowed speeds and wraps", () => {
    expect(cyclePlaybackRate(1)).toBe(1.25);
    expect(cyclePlaybackRate(2)).toBe(1);
    expect(cyclePlaybackRate(DEFAULT_PLAYBACK_RATE)).toBe(1.75);
  });

  it("falls back to the first speed for unknown values", () => {
    expect(cyclePlaybackRate(1.37)).toBe(1);
  });
});

class ThrowingPlayer implements SpeechPlayer {
  stopped = false;

  constructor(private readonly error: unknown) {}

  async append(): Promise<void> {
    throw this.error;
  }

  async finish(): Promise<void> {}

  stop(): void {
    this.stopped = true;
  }

  setRate(): void {}
}

describe("MessageSpeechController auto-play", () => {
  it("starts only when idle and attempts each message once", async () => {
    const { controller, players } = setup({ chunks: ["a"] });
    await vi.waitFor(() => expect(controller.getState().status).toBe("idle"));

    controller.playIfIdle("ses_1", "msg_1");
    await vi.waitFor(() => expect(controller.getState().status).toBe("playing"));

    controller.playIfIdle("ses_1", "msg_2");
    expect(players).toHaveLength(1);

    controller.stop();
    controller.playIfIdle("ses_1", "msg_2");
    expect(players).toHaveLength(1);
  });

  it("does not retry a message the SSE stream replays", async () => {
    const transport = vi.fn(
      (_sessionId: string, _messageId: string, _signal: AbortSignal) =>
        Promise.reject(new ApiError(409, "no speakable text")),
    );
    const controller = new MessageSpeechController(
      transport,
      () => new FakePlayer(1),
    );

    controller.playIfIdle("ses_1", "msg_code");
    await vi.waitFor(() => expect(transport).toHaveBeenCalledTimes(1));
    controller.playIfIdle("ses_1", "msg_code");

    expect(transport).toHaveBeenCalledTimes(1);
  });

  it("stays silent when there is nothing to read", async () => {
    const controller = new MessageSpeechController(
      () => Promise.reject(new ApiError(409, "no speakable text")),
      () => new FakePlayer(1),
    );

    await controller.play("ses_1", "msg_code", { auto: true });

    expect(controller.getState().status).toBe("idle");
    expect(controller.getState().error).toBeNull();
    expect(controller.getState().blockedMessageId).toBeNull();
  });

  it("stays silent when TTS is disabled", async () => {
    const controller = new MessageSpeechController(
      () => Promise.reject(new ApiError(503, "tts is disabled")),
      () => new FakePlayer(1),
    );

    await controller.play("ses_1", "msg_1", { auto: true });

    expect(controller.getState().status).toBe("idle");
    expect(controller.getState().error).toBeNull();
  });

  it("records a browser block and recovers through the manual button", async () => {
    const blocked = new DOMException("play() blocked", "NotAllowedError");
    let players = 0;
    const controller = new MessageSpeechController(chunkStream(["a"]), (rate) => {
      players += 1;
      return players === 1 ? new ThrowingPlayer(blocked) : new FakePlayer(rate);
    });

    await controller.play("ses_1", "msg_1", { auto: true });

    expect(controller.getState().status).toBe("idle");
    expect(controller.getState().blockedMessageId).toBe("msg_1");
    expect(controller.getState().error).toBeNull();

    controller.toggle("ses_1", "msg_1");
    await vi.waitFor(() => expect(controller.getState().status).toBe("playing"));
    expect(controller.getState().blockedMessageId).toBeNull();
    controller.stop();
  });

  it("keeps reporting manual failures as errors", async () => {
    const controller = new MessageSpeechController(
      () => Promise.reject(new ApiError(409, "no speakable text")),
      () => new FakePlayer(1),
    );

    await controller.play("ses_1", "msg_code");

    expect(controller.getState().status).toBe("error");
    expect(controller.getState().error).not.toBeNull();
  });
});

function byteStream(values: number[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(new Uint8Array(values));
      controller.close();
    },
  });
}

function streamingController(
  transport: SegmentTransport,
  playerFactory?: SpeechPlayerFactory,
) {
  const players: FakePlayer[] = [];
  const controller = new MessageSpeechController(
    () => Promise.reject(new Error("message transport unused")),
    playerFactory ??
      ((rate) => {
        const player = new FakePlayer(rate);
        players.push(player);
        return player;
      }),
    transport,
  );
  return { controller, players };
}

describe("MessageSpeechController progressive playback", () => {
  it("reads queued segments in order and finishes", async () => {
    const seen: string[] = [];
    const { controller, players } = streamingController((text) => {
      seen.push(text);
      return Promise.resolve(byteStream([text.length]));
    });

    expect(controller.startStreaming("ses_1")).toBe(true);
    controller.enqueueSegment("一つ目。");
    controller.enqueueSegment("二つ目。");
    controller.finishStreaming("msg_1");

    await vi.waitFor(() => expect(players[0].appended).toHaveLength(2));
    expect(seen).toEqual(["一つ目。", "二つ目。"]);
    expect(controller.getState().mode).toBe("stream");
    expect(controller.getState().messageId).toBe("msg_1");

    players[0].complete();
    await vi.waitFor(() => expect(controller.getState().status).toBe("idle"));
    expect(controller.getState().mode).toBeNull();
  });

  it("prefetches at most two segments and appends them in order", async () => {
    const pending = new Map<
      string,
      (stream: ReadableStream<Uint8Array>) => void
    >();
    const { controller, players } = streamingController(
      (text) =>
        new Promise((resolve) => {
          pending.set(text, resolve);
        }),
    );

    controller.startStreaming("ses_1");
    controller.enqueueSegment("A");
    controller.enqueueSegment("B");
    controller.enqueueSegment("C");

    await vi.waitFor(() => expect(pending.size).toBe(2));
    pending.get("B")?.(byteStream([2]));
    pending.get("A")?.(byteStream([1]));

    await vi.waitFor(() => expect(players[0].appended).toHaveLength(2));
    expect(Array.from(players[0].appended[0])).toEqual([1]);
    expect(Array.from(players[0].appended[1])).toEqual([2]);
    controller.stop();
  });

  it("skips a failed sentence and keeps the rest", async () => {
    const { controller, players } = streamingController((text) =>
      text === "A"
        ? Promise.reject(new Error("boom"))
        : Promise.resolve(byteStream([7])),
    );

    controller.startStreaming("ses_1");
    controller.enqueueSegment("A");
    controller.enqueueSegment("B");
    controller.finishStreaming("msg_1");

    await vi.waitFor(() => expect(players[0].appended).toHaveLength(1));
    expect(Array.from(players[0].appended[0])).toEqual([7]);
    players[0].complete();
    await vi.waitFor(() => expect(controller.getState().status).toBe("idle"));
  });

  it("records an autoplay block for the finished message", async () => {
    const blocked = new DOMException("blocked", "NotAllowedError");
    const controller = new MessageSpeechController(
      () => Promise.reject(new Error("unused")),
      () => new ThrowingPlayer(blocked),
      () => Promise.resolve(byteStream([1])),
    );

    expect(controller.startStreaming("ses_1")).toBe(true);
    controller.enqueueSegment("A");
    await vi.waitFor(() => expect(controller.getState().status).toBe("idle"));

    controller.finishStreaming("msg_block");

    expect(controller.getState().blockedMessageId).toBe("msg_block");
    expect(controller.getState().mode).toBeNull();
  });

  it("stop cancels in-flight fetches and the player", async () => {
    const signals: AbortSignal[] = [];
    const { controller, players } = streamingController((_text, signal) => {
      signals.push(signal);
      return new Promise<ReadableStream<Uint8Array>>(() => undefined);
    });

    controller.startStreaming("ses_1");
    controller.enqueueSegment("A");
    await vi.waitFor(() => expect(signals).toHaveLength(1));

    controller.stop();

    expect(signals[0].aborted).toBe(true);
    expect(players[0].stopped).toBe(true);
    expect(controller.getState().mode).toBeNull();
    expect(controller.getState().status).toBe("idle");
  });

  it("does not start while another playback owns the player", () => {
    const { controller } = setup({ chunks: ["a"] });
    controller.toggle("ses_1", "msg_1");

    expect(controller.startStreaming("ses_1")).toBe(false);
    controller.stop();
  });
});
