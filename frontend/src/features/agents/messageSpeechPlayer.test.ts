import { afterEach, describe, expect, it, vi } from "vitest";
import { createMediaSourcePlayer } from "./messageSpeech";

/**
 * Minimal MediaSource / HTMLAudioElement doubles.
 *
 * The player only needs the ordering contract these fakes model: MSE has no
 * data until `appendBuffer` runs, so playback must not gate appending.
 */
class FakeSourceBuffer extends EventTarget {
  updating = false;
  appended: Uint8Array[] = [];

  appendBuffer(chunk: Uint8Array): void {
    this.appended.push(chunk);
    this.updating = true;
    void Promise.resolve().then(() => {
      this.updating = false;
      this.dispatchEvent(new Event("updateend"));
    });
  }
}

class FakeMediaSource extends EventTarget {
  readyState: ReadyState = "closed";
  sourceBuffer = new FakeSourceBuffer();
  ended = false;

  constructor() {
    super();
    void Promise.resolve().then(() => {
      this.readyState = "open";
      this.dispatchEvent(new Event("sourceopen"));
    });
  }

  addSourceBuffer(): FakeSourceBuffer {
    return this.sourceBuffer;
  }

  endOfStream(): void {
    this.ended = true;
  }
}

class FakeAudio extends EventTarget {
  preload = "";
  src = "";
  playbackRate = 1;
  preservesPitch = true;
  paused = true;
  playCalls = 0;
  playResult: Promise<void>;

  constructor(playResult: Promise<void> = new Promise<void>(() => undefined)) {
    super();
    this.playResult = playResult;
  }

  play(): Promise<void> {
    this.playCalls += 1;
    this.paused = false;
    return this.playResult;
  }

  pause(): void {
    this.paused = true;
  }

  removeAttribute(): void {
    this.src = "";
  }

  load(): void {}
}

function install(playResult?: Promise<void>) {
  const mediaSources: FakeMediaSource[] = [];
  const audios: FakeAudio[] = [];
  vi.stubGlobal(
    "MediaSource",
    class extends FakeMediaSource {
      static isTypeSupported = () => true;
      constructor() {
        super();
        mediaSources.push(this);
      }
    },
  );
  vi.stubGlobal(
    "Audio",
    class extends FakeAudio {
      constructor() {
        super(playResult);
        audios.push(this);
      }
    },
  );
  vi.stubGlobal("URL", Object.assign(URL, {
    createObjectURL: () => "blob:fake",
    revokeObjectURL: () => undefined,
  }));
  return { mediaSources, audios };
}

const originalObjectUrl = {
  createObjectURL: URL.createObjectURL,
  revokeObjectURL: URL.revokeObjectURL,
};

afterEach(() => {
  URL.createObjectURL = originalObjectUrl.createObjectURL;
  URL.revokeObjectURL = originalObjectUrl.revokeObjectURL;
  vi.unstubAllGlobals();
});

describe("createMediaSourcePlayer", () => {
  it("appends the first chunk even though playback is still pending", async () => {
    const { mediaSources, audios } = install();
    const player = createMediaSourcePlayer(1);
    const chunk = new Uint8Array([1, 2, 3]);

    await player.append(chunk);

    await vi.waitFor(() =>
      expect(mediaSources[0].sourceBuffer.appended).toEqual([chunk]),
    );
    expect(audios[0].playCalls).toBe(1);
    player.stop();
  });

  it("keeps appending while playback is blocked", async () => {
    const { mediaSources } = install();
    const player = createMediaSourcePlayer(1);

    await player.append(new Uint8Array([1]));
    await player.append(new Uint8Array([2]));

    await vi.waitFor(() =>
      expect(mediaSources[0].sourceBuffer.appended).toHaveLength(2),
    );
    player.stop();
  });
});
