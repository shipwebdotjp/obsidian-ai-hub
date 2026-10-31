import type { AgentVoiceInputControls } from "../useAgentVoiceInput";

/** AgentChatInput の voice prop 用スタブ（マイク非表示が既定）。 */
export function makeVoiceControls(
  overrides: Partial<AgentVoiceInputControls> = {},
): AgentVoiceInputControls {
  return {
    available: false,
    status: "idle",
    isBusy: false,
    elapsedSeconds: 0,
    partialText: "",
    maxDurationSeconds: 300,
    start: async () => {},
    stop: () => {},
    discard: () => {},
    ...overrides,
  };
}
