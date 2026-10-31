import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  loadAutoSpeak,
  saveAutoSpeak,
  shouldAutoPlayReply,
} from "../autoSpeak";

const STORAGE_KEY = "agent-auto-speak-sessions:v1";

beforeEach(() => {
  window.localStorage.clear();
});

describe("auto-speak preference", () => {
  it("is off by default", () => {
    expect(loadAutoSpeak("asess_1")).toBe(false);
    expect(loadAutoSpeak(null)).toBe(false);
  });

  it("persists per session", () => {
    saveAutoSpeak("asess_1", true);
    expect(loadAutoSpeak("asess_1")).toBe(true);
    expect(loadAutoSpeak("asess_2")).toBe(false);

    saveAutoSpeak("asess_1", false);
    expect(loadAutoSpeak("asess_1")).toBe(false);
  });

  it("treats broken storage as off", () => {
    window.localStorage.setItem(STORAGE_KEY, "{not-json");
    expect(loadAutoSpeak("asess_1")).toBe(false);

    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(["asess_1"]));
    expect(loadAutoSpeak("asess_1")).toBe(false);

    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ asess_1: "yes", asess_2: 12 }),
    );
    expect(loadAutoSpeak("asess_1")).toBe(false);
    expect(loadAutoSpeak("asess_2")).toBe(true);
  });

  it("keeps the newest entries when the map grows", () => {
    const stored: Record<string, number> = {};
    for (let i = 0; i < 205; i += 1) stored[`old_${i}`] = i + 1;
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));

    saveAutoSpeak("fresh", true);

    const next = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<
      string,
      number
    >;
    expect(Object.keys(next)).toHaveLength(200);
    expect(next.fresh).toBeDefined();
    expect(next.old_0).toBeUndefined();
  });

  it("never throws when storage is unavailable", () => {
    const getItem = vi
      .spyOn(window.localStorage, "getItem")
      .mockImplementation(() => {
        throw new Error("storage disabled");
      });
    expect(loadAutoSpeak("asess_1")).toBe(false);
    getItem.mockRestore();

    const setItem = vi
      .spyOn(window.localStorage, "setItem")
      .mockImplementation(() => {
        throw new Error("storage disabled");
      });
    expect(() => saveAutoSpeak("asess_1", true)).not.toThrow();
    setItem.mockRestore();
  });
});

describe("shouldAutoPlayReply", () => {
  const base = {
    toggleEnabled: false,
    voiceOrigin: false,
    sameSession: true,
    tabVisible: true,
    recording: false,
  };

  it("reads replies that came from voice even when the toggle is off", () => {
    expect(shouldAutoPlayReply({ ...base, voiceOrigin: true })).toBe(true);
  });

  it("reads typed replies when the session toggle is on", () => {
    expect(shouldAutoPlayReply({ ...base, toggleEnabled: true })).toBe(true);
  });

  it("stays silent for typed replies with the toggle off", () => {
    expect(shouldAutoPlayReply(base)).toBe(false);
  });

  it("never speaks for a conversation that is not displayed", () => {
    expect(
      shouldAutoPlayReply({ ...base, toggleEnabled: true, sameSession: false }),
    ).toBe(false);
    expect(
      shouldAutoPlayReply({ ...base, voiceOrigin: true, sameSession: false }),
    ).toBe(false);
  });

  it("does not speak in a background tab", () => {
    expect(
      shouldAutoPlayReply({ ...base, voiceOrigin: true, tabVisible: false }),
    ).toBe(false);
  });

  it("does not speak while the mic is in use", () => {
    expect(
      shouldAutoPlayReply({ ...base, voiceOrigin: true, recording: true }),
    ).toBe(false);
  });
});
