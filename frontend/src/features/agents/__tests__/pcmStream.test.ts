import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../api/client", () => ({
  createSttStream: vi.fn(),
  appendSttChunk: vi.fn(),
  finishSttStream: vi.fn(),
  discardSttStream: vi.fn(),
}));

import {
  appendSttChunk,
  createSttStream,
  discardSttStream,
  finishSttStream,
} from "../../../api/client";
import { startPcmCapture, type PcmCaptureOptions } from "../pcmStream";

const mockCreate = vi.mocked(createSttStream);
const mockAppend = vi.mocked(appendSttChunk);
const mockFinish = vi.mocked(finishSttStream);
const mockDiscard = vi.mocked(discardSttStream);

class FakeNode {
  port = {
    postMessage: vi.fn((message: unknown) => {
      if ((message as { type?: string })?.type === "flush") {
        queueMicrotask(() => {
          this.port.onmessage?.({ data: { type: "flushed" } } as MessageEvent);
        });
      }
    }),
    onmessage: null as ((event: MessageEvent) => void) | null,
  };
  connect = vi.fn();
  disconnect = vi.fn();
}

const nodes: FakeNode[] = [];
const contexts: FakeAudioContext[] = [];

class FakeAudioContext {
  sampleRate = 16000;
  destination = {};
  audioWorklet = { addModule: vi.fn(async () => undefined) };
  createMediaStreamSource = vi.fn(() => ({
    connect: vi.fn(),
    disconnect: vi.fn(),
  }));
  resume = vi.fn(async () => undefined);
  close = vi.fn(async () => undefined);

  constructor() {
    contexts.push(this);
  }
}

function options(overrides: Partial<PcmCaptureOptions> = {}): PcmCaptureOptions {
  return {
    sessionId: "asess_1",
    stream: {} as MediaStream,
    onPartial: vi.fn(),
    ...overrides,
  };
}

function emit(samples: number[]): void {
  nodes[nodes.length - 1].port.onmessage?.({
    data: new Int16Array(samples) as unknown,
  } as MessageEvent);
}

beforeEach(() => {
  vi.clearAllMocks();
  nodes.length = 0;
  contexts.length = 0;
  vi.stubGlobal("AudioContext", FakeAudioContext);
  vi.stubGlobal(
    "AudioWorkletNode",
    class extends FakeNode {
      constructor() {
        super();
        nodes.push(this);
      }
    },
  );
  vi.stubGlobal("URL", {
    createObjectURL: vi.fn(() => "blob:worklet"),
    revokeObjectURL: vi.fn(),
  });
  mockCreate.mockResolvedValue({
    stream_id: "stt_1",
    expires_at: 0,
    sample_rate: 16000,
  });
  mockAppend.mockResolvedValue({ text: "", revision: 0 });
  mockFinish.mockResolvedValue({ text: "", revision: 0, final: true });
  mockDiscard.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("startPcmCapture", () => {
  it("sends captured chunks and reports newer revisions", async () => {
    mockAppend.mockResolvedValueOnce({ text: "こんにちは", revision: 1 });
    const onPartial = vi.fn();
    const capture = await startPcmCapture(options({ onPartial }));

    emit([1, 2, 3, 4]);

    await vi.waitFor(() => expect(mockAppend).toHaveBeenCalledTimes(1));
    expect(mockAppend.mock.calls[0][0]).toBe("stt_1");
    expect(mockAppend.mock.calls[0][1].byteLength).toBe(8);
    await vi.waitFor(() => expect(onPartial).toHaveBeenCalledWith("こんにちは"));
    await capture.discard();
  });

  it("sends only the view's byte range", async () => {
    const capture = await startPcmCapture(options());

    const backing = new Int16Array([9, 1, 2, 3, 9]);
    emit([1, 2]);
    nodes[nodes.length - 1].port.onmessage?.({
      data: backing.subarray(1, 4) as unknown,
    } as MessageEvent);

    await vi.waitFor(() => expect(mockAppend).toHaveBeenCalledTimes(2));
    const sent = mockAppend.mock.calls[1][1];
    expect(sent.byteLength).toBe(6);
    expect(
      Array.from(
        new Int16Array(sent.buffer, sent.byteOffset, sent.byteLength / 2),
      ),
    ).toEqual([1, 2, 3]);
    await capture.discard();
  });

  it("returns the final text on finish", async () => {
    mockFinish.mockResolvedValue({ text: "おわり", revision: 2, final: true });
    const capture = await startPcmCapture(options());

    emit([1, 2]);
    await vi.waitFor(() => expect(mockAppend).toHaveBeenCalled());

    const result = await capture.finish();

    expect(result).toEqual({ text: "おわり", final: true });
    expect(mockFinish).toHaveBeenCalledWith("stt_1");
  });

  it("degrades and refuses to finish after a chunk failure", async () => {
    mockAppend.mockRejectedValue(new Error("network"));
    const capture = await startPcmCapture(options());

    emit([1, 2]);
    await vi.waitFor(() => expect(mockAppend).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 10));

    await expect(capture.finish()).rejects.toThrow();
    expect(mockDiscard).toHaveBeenCalledWith("stt_1");
  });

  it("discards the stream when finish fails", async () => {
    mockFinish.mockRejectedValue(new Error("502"));
    const capture = await startPcmCapture(options());

    await expect(capture.finish()).rejects.toThrow();
    expect(mockDiscard).toHaveBeenCalledWith("stt_1");
  });

  it("drops the server stream on discard", async () => {
    const capture = await startPcmCapture(options());

    await capture.discard();

    expect(mockDiscard).toHaveBeenCalledWith("stt_1");
    expect(mockFinish).not.toHaveBeenCalled();
  });

  it("does not create a stream when the browser cannot capture 16 kHz", async () => {
    class WrongRateContext extends FakeAudioContext {
      sampleRate = 48000;
    }
    vi.stubGlobal("AudioContext", WrongRateContext);

    await expect(startPcmCapture(options())).rejects.toThrow();
    expect(mockDiscard).toHaveBeenCalledWith("stt_1");
  });
});
