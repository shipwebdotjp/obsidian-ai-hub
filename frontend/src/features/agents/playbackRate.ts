/**
 * Playback speed for message read-aloud.
 *
 * Speed is applied at playback time (`playbackRate`), never baked into the
 * generated audio, so one cached file serves every speed. The choice is a
 * browser preference, not server configuration.
 */

export const PLAYBACK_RATES = [1, 1.25, 1.5, 1.75, 2] as const;

export const DEFAULT_PLAYBACK_RATE = 1.5;

const STORAGE_KEY = "agent-tts-playback-rate";

function coerce(rate: unknown): number | null {
  const value = typeof rate === "string" ? Number.parseFloat(rate) : rate;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return (PLAYBACK_RATES as readonly number[]).includes(value) ? value : null;
}

export function loadPlaybackRate(): number {
  try {
    const stored = coerce(window.localStorage.getItem(STORAGE_KEY));
    return stored ?? DEFAULT_PLAYBACK_RATE;
  } catch {
    return DEFAULT_PLAYBACK_RATE;
  }
}

export function savePlaybackRate(rate: number): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(rate));
  } catch {
    // Private mode / storage disabled: keep the in-memory value only.
  }
}

export function cyclePlaybackRate(current: number): number {
  const index = (PLAYBACK_RATES as readonly number[]).indexOf(current);
  const next = index < 0 ? 0 : (index + 1) % PLAYBACK_RATES.length;
  return PLAYBACK_RATES[next];
}

export function formatPlaybackRate(rate: number): string {
  return `${rate}x`;
}
