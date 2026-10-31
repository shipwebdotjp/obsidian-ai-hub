import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../api/client", () => ({
  warmUpStt: vi.fn(),
  getSttStatus: vi.fn(),
  transcribeAudio: vi.fn(),
}));

vi.mock("../pcmStream", () => ({
  startPcmCapture: vi.fn(),
}));

import { getSttStatus, transcribeAudio, warmUpStt } from "../../../api/client";
import { startPcmCapture, type PcmCaptureOptions } from "../pcmStream";
import { useAgentVoiceInput } from "../useAgentVoiceInput";

const mockGetSttStatus = vi.mocked(getSttStatus);
const mockTranscribe = vi.mocked(transcribeAudio);
const mockWarmUp = vi.mocked(warmUpStt);
const mockStartPcm = vi.mocked(startPcmCapture);

class FakeMediaRecorder {
  static isTypeSupported = vi.fn(() => true);
  static instances: FakeMediaRecorder[] = [];

  state: "inactive" | "recording" = "inactive";
  mimeType: string;
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onstop: (() => void) | null = null;

  constructor(public stream: unknown, options?: { mimeType?: string }) {
    this.mimeType = options?.mimeType ?? "audio/webm";
    FakeMediaRecorder.instances.push(this);
  }

  start() {
    this.state = "recording";
  }

  stop() {
    if (this.state === "inactive") return;
    this.state = "inactive";
    this.onstop?.();
  }

  emit(data: Blob) {
    this.ondataavailable?.({ data } as BlobEvent);
  }
}

const trackStop = vi.fn();
const fakeStream = { getTracks: () => [{ stop: trackStop }] };
const getUserMedia = vi.fn();

function setup(options: { enabled?: boolean; onRecordingStart?: () => void } = {}) {
  const onTranscript = vi.fn(async () => {});
  const onError = vi.fn();
  const hook = renderHook(() =>
    useAgentVoiceInput({
      sessionId: "asess_1",
      onTranscript,
      onError,
      onRecordingStart: options.onRecordingStart,
    }),
  );
  return { ...hook, onTranscript, onError };
}

beforeEach(() => {
  vi.clearAllMocks();
  FakeMediaRecorder.instances = [];
  FakeMediaRecorder.isTypeSupported.mockReset();
  FakeMediaRecorder.isTypeSupported.mockReturnValue(true);
  mockGetSttStatus.mockResolvedValue({
    enabled: true,
    provider: "local_whisper",
    max_upload_bytes: 26214400,
    max_duration_seconds: 300,
  });
  mockTranscribe.mockResolvedValue({ text: "話した内容" });
  mockWarmUp.mockResolvedValue({ ready: true });
  mockStartPcm.mockReset();
  // Progressive capture is opt-in per test; the default exercises the
  // MediaRecorder fallback that every existing test relies on.
  mockStartPcm.mockRejectedValue(new Error("pcm unavailable"));
  getUserMedia.mockResolvedValue(fakeStream);
  Object.defineProperty(globalThis, "MediaRecorder", {
    configurable: true,
    writable: true,
    value: FakeMediaRecorder,
  });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  });
});

describe("useAgentVoiceInput", () => {
  it("録音停止で即座に文字起こしを送り、結果をそのまま渡す", async () => {
    const { result, onTranscript, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    expect(result.current.status).toBe("recording");
    expect(result.current.isBusy).toBe(true);

    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() => expect(onTranscript).toHaveBeenCalledWith("話した内容", "asess_1"));
    expect(mockTranscribe).toHaveBeenCalledTimes(1);
    expect(mockTranscribe.mock.calls[0][0]).toBe("asess_1");
    expect(onError).not.toHaveBeenCalled();
    await waitFor(() => expect(result.current.status).toBe("idle"));
    expect(result.current.isBusy).toBe(false);
    expect(trackStop).toHaveBeenCalled();
  });

  it("録音を始める前に再生を止める（マイクへの回り込み防止）", async () => {
    const onRecordingStart = vi.fn();
    const { result } = setup({ onRecordingStart });
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });

    expect(onRecordingStart).toHaveBeenCalledTimes(1);
    expect(mockWarmUp).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe("recording");
  });

  it("録音の破棄では送信も文字起こしもしない", async () => {
    const { result, onTranscript } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.discard());

    await waitFor(() => expect(result.current.status).toBe("idle"));
    expect(mockTranscribe).not.toHaveBeenCalled();
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it("文字起こしの失敗では下書きを変更せずエラーだけ出す", async () => {
    mockTranscribe.mockRejectedValueOnce(new Error("boom"));
    const { result, onTranscript, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() => expect(onError).toHaveBeenCalled());
    expect(onTranscript).not.toHaveBeenCalled();
    await waitFor(() => expect(result.current.status).toBe("idle"));
  });

  it("空の文字起こしは送信しない", async () => {
    mockTranscribe.mockResolvedValueOnce({ text: "   " });
    const { result, onTranscript, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() => expect(onError).toHaveBeenCalled());
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it("対応する録音形式がないブラウザでは録音を始めない", async () => {
    FakeMediaRecorder.isTypeSupported.mockReturnValue(false);
    const { result, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });

    expect(onError).toHaveBeenCalled();
    expect(result.current.status).toBe("idle");
    expect(FakeMediaRecorder.instances).toHaveLength(0);
    expect(trackStop).toHaveBeenCalled();
  });

  it("マイク権限が拒否されたら録音を始めない", async () => {
    getUserMedia.mockRejectedValueOnce(new Error("denied"));
    const { result, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });

    expect(onError).toHaveBeenCalled();
    expect(result.current.status).toBe("idle");
    expect(FakeMediaRecorder.instances).toHaveLength(0);
  });

  it("権限待ちのままでも中止でき、後から許可されても録音しない", async () => {
    let resolvePermission: (stream: unknown) => void = () => {};
    getUserMedia.mockReturnValueOnce(
      new Promise((resolve) => {
        resolvePermission = resolve;
      }),
    );
    const { result } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.start();
    });
    await waitFor(() => expect(result.current.status).toBe("requesting"));

    act(() => result.current.discard());
    expect(result.current.status).toBe("idle");

    await act(async () => {
      resolvePermission(fakeStream);
      await pending;
    });

    expect(FakeMediaRecorder.instances).toHaveLength(0);
    expect(result.current.status).toBe("idle");
  });

  it("送信処理が長引いても文字起こし完了で待機状態に戻る", async () => {
    let releaseSend: () => void = () => {};
    const onTranscript = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          releaseSend = resolve;
        }),
    );
    const onError = vi.fn();
    const { result } = renderHook(() =>
      useAgentVoiceInput({
        sessionId: "asess_1",
        onTranscript,
        onError,
      }),
    );
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() => expect(onTranscript).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(result.current.status).toBe("idle"));
    expect(result.current.isBusy).toBe(false);

    releaseSend();
    await act(async () => {});
    expect(onError).not.toHaveBeenCalled();
  });

  it("文字起こし中にセッションを切り替えたら送信しない", async () => {
    let resolveTranscript: (value: { text: string }) => void = () => {};
    mockTranscribe.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveTranscript = resolve;
      }) as Promise<{ text: string }>,
    );
    const onTranscript = vi.fn(async () => {});
    const onError = vi.fn();
    const { result, rerender } = renderHook(
      ({ sid }: { sid: string }) =>
        useAgentVoiceInput({ sessionId: sid, onTranscript, onError }),
      { initialProps: { sid: "asess_1" } },
    );
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());
    await waitFor(() => expect(mockTranscribe).toHaveBeenCalledTimes(1));

    rerender({ sid: "asess_2" });
    await act(async () => {
      resolveTranscript({ text: "話した内容" });
    });

    await waitFor(() => expect(result.current.status).toBe("idle"));
    expect(onTranscript).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it("文字起こしを中止すると送信もエラー表示もしない", async () => {
    mockTranscribe.mockImplementation(
      (_sessionId, _blob, signal) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );
    const { result, onTranscript, onError } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());
    await waitFor(() => expect(result.current.status).toBe("transcribing"));

    act(() => result.current.discard());

    await waitFor(() => expect(result.current.status).toBe("idle"));
    expect(onTranscript).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it("STT が無効ならマイクを出さず録音もしない", async () => {
    mockGetSttStatus.mockResolvedValueOnce({
      enabled: false,
      provider: "local_whisper",
      max_upload_bytes: 1,
      max_duration_seconds: 1,
    });
    const { result } = setup();

    await waitFor(() => expect(result.current.available).toBe(false));
    await act(async () => {
      await result.current.start();
    });
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(result.current.status).toBe("idle");
  });

  it("逐次文字起こしが使えるときは停止時に最終テキストを使う", async () => {
    const finish = vi.fn(async () => ({ text: "進んだ文字起こし", final: true }));
    const discard = vi.fn(async () => {});
    mockStartPcm.mockResolvedValue({ finish, discard });
    const { result, onTranscript } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() =>
      expect(onTranscript).toHaveBeenCalledWith("進んだ文字起こし", "asess_1"),
    );
    expect(finish).toHaveBeenCalledTimes(1);
    expect(mockTranscribe).not.toHaveBeenCalled();
    await waitFor(() => expect(result.current.status).toBe("idle"));
  });

  it("逐次文字起こしが失敗したら一括アップロードへ戻る", async () => {
    mockStartPcm.mockResolvedValue({
      finish: vi.fn(async () => {
        throw new Error("expired");
      }),
      discard: vi.fn(async () => {}),
    });
    const { result, onTranscript } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    const recorder = FakeMediaRecorder.instances[0];
    act(() => recorder.emit(new Blob(["audio"], { type: "audio/webm" })));
    act(() => result.current.stop());

    await waitFor(() => expect(mockTranscribe).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(onTranscript).toHaveBeenCalledWith("話した内容", "asess_1"),
    );
  });

  it("録音中は部分結果を出し、破棄でストリームも捨てる", async () => {
    let captured: PcmCaptureOptions | undefined;
    const discard = vi.fn(async () => {});
    mockStartPcm.mockImplementation(async (options) => {
      captured = options;
      return { finish: vi.fn(async () => ({ text: "", final: true })), discard };
    });
    const { result } = setup();
    await waitFor(() => expect(result.current.available).toBe(true));

    await act(async () => {
      await result.current.start();
    });
    await waitFor(() => expect(captured).toBeDefined());

    act(() => captured?.onPartial("今日は"));
    expect(result.current.partialText).toBe("今日は");

    act(() => result.current.discard());

    await waitFor(() => expect(discard).toHaveBeenCalledTimes(1));
    expect(result.current.partialText).toBe("");
  });
});
