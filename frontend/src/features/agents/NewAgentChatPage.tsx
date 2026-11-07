import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { createAgentSession } from "../../api/client";
import { getErrorMessage } from "../../utils/error";
import { AGENT_HANDOFF_REFS_PARAM, ROUTES } from "../../constants/routes";
import { parseAgentHandoffRefsParam } from "./agentViewUtils";

/** Creates one empty conversation for a shortcut URL, then opens it normally. */
export default function NewAgentChatPage() {
  const { agentId } = useParams<{ agentId: string }>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  // ?prompt=... があれば新規セッション遷移時に引き継ぐ（自動送信はしない）。
  const promptParam = searchParams.get("prompt") ?? "";
  // ?refs=... は画面間の参照引き継ぎ。セッション作成前に検証する。
  const refsParam = searchParams.get(AGENT_HANDOFF_REFS_PARAM);
  // ?ephemeral=1 があれば履歴を残さない一時会話として作成する。
  const ephemeralParam = searchParams.get("ephemeral") === "1";
  // One in-flight/finished creation per agent id so StrictMode's remount and
  // same-mount revisits (A -> B -> A) reuse the promise instead of creating
  // a duplicate empty session. Same type as createAgentSession's return.
  const pendingByAgentRef = useRef(
    new Map<string, ReturnType<typeof createAgentSession>>(),
  );
  const [error, setError] = useState<string | null>(null);
  // 不正な引き継ぎで空セッションを作らない。検証はセッション作成より前に行う。
  const invalidRefs =
    refsParam !== null && parseAgentHandoffRefsParam(refsParam) === null;

  useEffect(() => {
    if (!agentId) {
      setError("エージェントが指定されていません。");
      return;
    }
    if (invalidRefs) {
      const params = new URLSearchParams({
        [AGENT_HANDOFF_REFS_PARAM]: refsParam ?? "",
      });
      if (promptParam) params.set("prompt", promptParam);
      navigate(`${ROUTES.AGENT_HANDOFF}?${params.toString()}`, { replace: true });
      return;
    }
    // React Router reuses this component when only the param changes
    // (/agents/new/A -> /agents/new/B). Key the guard by the full carried
    // payload too, so a different handoff never reuses a session created for
    // another prompt/refs combination (StrictMode remounts still match).
    const pendingKey = JSON.stringify([agentId, ephemeralParam, promptParam, refsParam]);
    let pending = pendingByAgentRef.current.get(pendingKey) ?? null;
    if (!pending) {
      pending = ephemeralParam
        ? createAgentSession(agentId, { ephemeral: true })
        : createAgentSession(agentId);
      pendingByAgentRef.current.set(pendingKey, pending);
    }

    let cancelled = false;
    const carriedPrompt = promptParam;
    const carriedRefs = refsParam;
    void pending
      .then(({ session }) => {
        // Drop the resolved entry so revisiting this shortcut URL starts a
        // fresh conversation; StrictMode remounts re-enter while the request
        // is still in flight and keep reusing the pending promise.
        pendingByAgentRef.current.delete(pendingKey);
        if (cancelled) return;
        const targetParams = new URLSearchParams({ session_id: session.session_id });
        if (carriedPrompt) targetParams.set("prompt", carriedPrompt);
        if (carriedRefs) {
          targetParams.set(AGENT_HANDOFF_REFS_PARAM, carriedRefs);
        }
        navigate(`${ROUTES.AGENTS}?${targetParams.toString()}`, {
          replace: true,
          state: { focusChatInput: true },
        });
      })
      .catch((cause: unknown) => {
        // Drop the cached failure so revisiting this URL retries creation.
        pendingByAgentRef.current.delete(pendingKey);
        if (cancelled) return;
        setError(getErrorMessage(cause, "新しい会話を作成できませんでした。"));
      });
    return () => {
      cancelled = true;
    };
  }, [agentId, navigate, promptParam, refsParam, ephemeralParam, invalidRefs]);

  if (error) {
    const backParams = new URLSearchParams();
    if (refsParam) backParams.set(AGENT_HANDOFF_REFS_PARAM, refsParam);
    if (promptParam) backParams.set("prompt", promptParam);
    const backTarget = refsParam
      ? `${ROUTES.AGENT_HANDOFF}?${backParams.toString()}`
      : ROUTES.AGENTS;
    return (
      <div className="flex h-full items-center justify-center bg-slate-50 p-6">
        <div className="max-w-md space-y-3 rounded-2xl bg-white p-6 text-center shadow">
          <p className="text-sm text-rose-600">{error}</p>
          <button
            type="button"
            onClick={() => navigate(backTarget, { replace: true })}
            className="rounded bg-slate-900 px-4 py-2 text-sm text-white"
          >
            戻る
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full items-center justify-center text-sm text-slate-500">
      新しい会話を準備中…
    </div>
  );
}
