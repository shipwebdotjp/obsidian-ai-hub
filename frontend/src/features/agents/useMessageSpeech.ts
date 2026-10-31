import { useCallback, useSyncExternalStore } from "react";
import { cyclePlaybackRate } from "./playbackRate";
import { messageSpeechController } from "./messageSpeech";

/**
 * Subscribe to the shared read-aloud controller.
 *
 * The controller is a module-level singleton so exactly one message plays at a
 * time regardless of which component triggered it.
 */
export function useMessageSpeech() {
  const state = useSyncExternalStore(
    messageSpeechController.subscribe,
    messageSpeechController.getState,
    messageSpeechController.getState,
  );

  const toggle = useCallback((sessionId: string, messageId: string) => {
    messageSpeechController.toggle(sessionId, messageId);
  }, []);

  const playIfIdle = useCallback((sessionId: string, messageId: string) => {
    messageSpeechController.playIfIdle(sessionId, messageId);
  }, []);

  const startStreaming = useCallback((sessionId: string) => {
    return messageSpeechController.startStreaming(sessionId);
  }, []);

  const enqueueSegment = useCallback((text: string) => {
    messageSpeechController.enqueueSegment(text);
  }, []);

  const finishStreaming = useCallback((messageId?: string | null) => {
    messageSpeechController.finishStreaming(messageId);
  }, []);

  const stop = useCallback(() => {
    messageSpeechController.stop();
  }, []);

  const setRate = useCallback((rate: number) => {
    messageSpeechController.setRate(rate);
  }, []);

  const cycleRate = useCallback(() => {
    messageSpeechController.setRate(cyclePlaybackRate(state.rate));
  }, [state.rate]);

  return {
    state,
    toggle,
    playIfIdle,
    startStreaming,
    enqueueSegment,
    finishStreaming,
    stop,
    setRate,
    cycleRate,
  };
}
