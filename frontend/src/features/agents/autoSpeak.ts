/**
 * Per-session "read replies aloud" preference.
 *
 * The choice belongs to the conversation, not to the agent: the same agent can
 * be a silent inbox reader in one session and a hands-free voice partner in
 * another. It is a browser preference (localStorage), like playback speed.
 *
 * Stored as one namespaced map of `session_id -> last enabled at` so deleted
 * sessions cannot leave an unbounded number of separate keys behind. The map is
 * pruned to the newest entries.
 */

const STORAGE_KEY = "agent-auto-speak-sessions:v1";
const MAX_SESSIONS = 200;

type StoredSessions = Record<string, number>;

function readStored(): StoredSessions {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const stored: StoredSessions = {};
    for (const [sessionId, enabledAt] of Object.entries(
      parsed as Record<string, unknown>,
    )) {
      if (sessionId && typeof enabledAt === "number" && Number.isFinite(enabledAt)) {
        stored[sessionId] = enabledAt;
      }
    }
    return stored;
  } catch {
    return {};
  }
}

function writeStored(sessions: StoredSessions): void {
  try {
    if (Object.keys(sessions).length === 0) {
      window.localStorage.removeItem(STORAGE_KEY);
      return;
    }
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(sessions));
  } catch {
    // Private mode / storage disabled: keep the in-memory state only.
  }
}

function prune(sessions: StoredSessions): StoredSessions {
  const entries = Object.entries(sessions);
  if (entries.length <= MAX_SESSIONS) return sessions;
  entries.sort((a, b) => b[1] - a[1]);
  return Object.fromEntries(entries.slice(0, MAX_SESSIONS));
}

/** Read the preference. Unknown, broken, or unavailable storage means OFF. */
export function loadAutoSpeak(sessionId: string | null | undefined): boolean {
  if (!sessionId) return false;
  const sessions = readStored();
  return typeof sessions[sessionId] === "number";
}

/** Turn the preference on or off for one session. Never throws. */
export function saveAutoSpeak(sessionId: string, enabled: boolean): void {
  if (!sessionId) return;
  const sessions = readStored();
  if (enabled) {
    sessions[sessionId] = Date.now();
  } else {
    delete sessions[sessionId];
  }
  writeStored(prune(sessions));
}

export interface AutoSpeakDecisionInput {
  /** "応答を自動で読み上げる" is ON for the displayed session. */
  toggleEnabled: boolean;
  /** The run was started from a voice transcription. */
  voiceOrigin: boolean;
  /** The finished run belongs to the conversation currently displayed. */
  sameSession: boolean;
  tabVisible: boolean;
  recording: boolean;
}

/**
 * Whether a finished reply should start reading itself.
 *
 * Auto-play is best-effort: it never interrupts other audio and is skipped in
 * the background. The manual button stays the recovery path.
 */
export function shouldAutoPlayReply(input: AutoSpeakDecisionInput): boolean {
  if (!input.sameSession || !input.tabVisible || input.recording) return false;
  return input.toggleEnabled || input.voiceOrigin;
}
