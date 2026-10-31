import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createBufferedAudioPlayer,
  createManagedMediaSourcePlayer,
  createMediaSourcePlayer,
  createSpeechPlayer,
} from "./messageSpeech";

/**
 * Minimal MediaSource / HTMLAudioElement doubles.
 *
 * The player only needs the ordering contract these fakes model: MSE has no
 * data until `appendBuffer` runs, so playback must not gate appending.
 */
class FakeSourceBuffer extends EventTarget {
  updating = false;
  appended: Uint8Array[] = [];
  buffered = {
    length: 0,
    start: () => 0,
    end: () => 0,
  } as unknown as TimeRanges;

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

class FakeManagedMediaSource extends FakeMediaSource {
  static isTypeSupported = () => true;
  streaming = false;

  constructor() {
    super();
    void Promise.resolve().then(() => {
      this.streaming = true;
      this.dispatchEvent(new Event("startstreaming"));
    });
  }
}

class FakeAudio extends EventTarget {
  preload = "";
  src = "";
  disableRemotePlayback = false;
  defaultPlaybackRate = 1;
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

function install(playResult?: Promise<void>, options: { managed?: boolean } = {}) {
  const mediaSources: FakeMediaSource[] = [];
  const managedSources: FakeManagedMediaSource[] = [];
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
  if (options.managed) {
    vi.stubGlobal(
      "ManagedMediaSource",
      class extends FakeManagedMediaSource {
        constructor() {
          super();
          managedSources.push(this);
        }
      },
    );
  }
  vi.stubGlobal(
    "Audio",
    class extends FakeAudio {
      constructor() {
        super(playResult);
        audios.push(this);
      }
    },
  );
  const createObjectURL = vi.fn((_source: unknown) => "blob:fake");
  const revokeObjectURL = vi.fn();
  vi.stubGlobal("URL", Object.assign(URL, {
    createObjectURL,
    revokeObjectURL,
  }));
  return {
    mediaSources,
    managedSources,
    audios,
    createObjectURL,
    revokeObjectURL,
  };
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

describe("createSpeechPlayer", () => {
  it("uses MSE when audio/mpeg is supported", () => {
    const { mediaSources } = install();
    const player = createSpeechPlayer(1);

    expect(mediaSources).toHaveLength(1);
    player.stop();
  });

  it("falls back to buffered playback when MediaSource is missing", async () => {
    const { audios, createObjectURL } = install(Promise.resolve());
    vi.stubGlobal("MediaSource", undefined);

    const player = createSpeechPlayer(1);
    await player.append(new Uint8Array([1, 2]));
    const finished = player.finish();
    audios[0].dispatchEvent(new Event("ended"));
    await finished;

    const urlArg = createObjectURL.mock.calls.at(-1)?.[0];
    expect(urlArg).toBeInstanceOf(Blob);
    expect(audios[0].playCalls).toBe(1);
  });
});

describe("createBufferedAudioPlayer", () => {
  it("plays the buffered mp3 and resolves on ended", async () => {
    const { audios, createObjectURL } = install(Promise.resolve());
    const player = createBufferedAudioPlayer(1.5);

    await player.append(new Uint8Array([1, 2, 3]));
    const finished = player.finish();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(audios[0].src).toBe("blob:fake");
    expect(audios[0].playbackRate).toBe(1.5);

    audios[0].dispatchEvent(new Event("ended"));
    await expect(finished).resolves.toBeUndefined();
  });

  it("surfaces a blocked play() so auto-play can fall back", async () => {
    const blocked = new DOMException("blocked", "NotAllowedError");
    const { audios } = install(Promise.reject(blocked));
    const player = createBufferedAudioPlayer(1);

    await player.append(new Uint8Array([1]));
    await expect(player.finish()).rejects.toBe(blocked);
    expect(audios[0].playCalls).toBe(1);
  });

  it("stops playback and releases the object URL", async () => {
    const { revokeObjectURL } = install(new Promise<void>(() => undefined));
    const player = createBufferedAudioPlayer(1);
    await player.append(new Uint8Array([1]));
    const finished = player.finish();

    player.stop();

    await expect(finished).resolves.toBeUndefined();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake");
  });
});

describe("createManagedMediaSourcePlayer", () => {
  it("is chosen when MediaSource is missing but ManagedMediaSource exists", async () => {
    const { managedSources, audios } = install(Promise.resolve(), {
      managed: true,
    });
    vi.stubGlobal("MediaSource", undefined);

    const player = createSpeechPlayer(1);
    await player.append(new Uint8Array([1, 2]));

    await vi.waitFor(() =>
      expect(managedSources[0].sourceBuffer.appended).toHaveLength(1),
    );
    expect(audios[0].disableRemotePlayback).toBe(true);
    player.stop();
  });

  it("keeps a chunk when the browser reports quota and retries", async () => {
    const { managedSources } = install(Promise.resolve(), { managed: true });
    vi.stubGlobal("MediaSource", undefined);
    const player = createSpeechPlayer(1);
    const source = managedSources[0];
    const original = source.sourceBuffer.appendBuffer.bind(source.sourceBuffer);
    let failures = 1;
    source.sourceBuffer.appendBuffer = (chunk: Uint8Array) => {
      if (failures > 0) {
        failures -= 1;
        throw new DOMException("full", "QuotaExceededError");
      }
      original(chunk);
    };

    await player.append(new Uint8Array([9]));

    await vi.waitFor(
      () => expect(source.sourceBuffer.appended).toHaveLength(1),
      { timeout: 3000 },
    );
    player.stop();
  });
});
