import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Pin } from "lucide-react";
import { listAgents } from "../../api/client";
import type { Agent } from "../../api/types";
import { getErrorMessage } from "../../utils/error";
import {
  AGENT_HANDOFF_REFS_PARAM,
  ROUTES,
  agentNewChatHandoffPath,
} from "../../constants/routes";
import { parseAgentHandoffRefsParam } from "./agentViewUtils";

/**
 * 他画面から渡された Vault 参照を、どのエージェントで引き継ぐか選ぶ画面。
 *
 * 常に新しい会話を開始する。参照は送信前のチップとして入り、自動送信はしない。
 * `refs` は JSON 配列で受け取り、1〜5件の `.md` だけを対象にする。
 */
export default function AgentHandoffPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const refsRaw = searchParams.get(AGENT_HANDOFF_REFS_PARAM);
  const refs = useMemo(() => parseAgentHandoffRefsParam(refsRaw), [refsRaw]);
  const promptParam = searchParams.get("prompt") ?? undefined;

  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!refs) {
      setAgents([]);
      setLoading(false);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void listAgents()
      .then((res) => {
        if (!cancelled) setAgents(res.agents);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(
            getErrorMessage(cause, "エージェント一覧の読み込みに失敗しました。"),
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refs, reloadKey]);

  if (!refs) {
    return (
      <div className="flex h-full items-center justify-center bg-slate-50 p-6">
        <div className="max-w-md space-y-3 rounded-2xl bg-white p-6 text-center shadow">
          <p className="text-sm text-rose-600">
            引き継ぎ元の参照が見つかりません。
          </p>
          <Link
            to={ROUTES.AGENTS}
            className="inline-block rounded bg-slate-900 px-4 py-2 text-sm text-white hover:bg-slate-800"
          >
            エージェント画面へ
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="h-full overflow-y-auto bg-slate-50">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-5 px-4 py-6">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">
            エージェントに引き継ぐ
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            選んだエージェントとの新しい会話を開始します。参照は送信前のチップとして入り、自動送信はしません。
          </p>
        </div>

        <section className="rounded border border-slate-200 bg-white p-3">
          <h2 className="text-xs font-semibold text-slate-700">
            引き継ぐ参照
          </h2>
          <ul className="mt-2 space-y-1">
            {refs.map((ref) => {
              const vaultId = ref.vault_id ?? "main";
              return (
                <li
                  key={`${vaultId}:${ref.path}`}
                  data-testid="agent-handoff-ref"
                  className="flex min-w-0 items-center gap-2 rounded bg-slate-50 px-2 py-1.5 text-xs text-slate-700"
                >
                  <span className="shrink-0 rounded bg-slate-200 px-1.5 py-0.5 text-[10px] text-slate-600">
                    {vaultId}
                  </span>
                  <span className="truncate" title={ref.path}>
                    {ref.path}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>

        <section className="space-y-2">
          <h2 className="text-xs font-semibold text-slate-700">
            相談するエージェント
          </h2>
          {loading ? (
            <p className="rounded border border-slate-200 bg-white p-3 text-sm text-slate-500">
              エージェントを読み込み中…
            </p>
          ) : error ? (
            <div className="space-y-2 rounded border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
              <p>{error}</p>
              <button
                type="button"
                onClick={() => setReloadKey((value) => value + 1)}
                className="rounded bg-slate-900 px-3 py-1 text-xs text-white hover:bg-slate-800 cursor-pointer"
              >
                再読み込み
              </button>
            </div>
          ) : agents.length === 0 ? (
            <div className="space-y-2 rounded border border-slate-200 bg-white p-3 text-sm text-slate-600">
              <p>エージェントがありません。先にエージェントを作成してください。</p>
              <Link to={ROUTES.AGENTS} className="text-blue-700 underline">
                エージェント画面へ
              </Link>
            </div>
          ) : (
            <ul className="space-y-2">
              {agents.map((agent) => (
                <li key={agent.agent_id}>
                  <button
                    type="button"
                    data-testid={`agent-handoff-agent-${agent.agent_id}`}
                    onClick={() =>
                      navigate(
                        agentNewChatHandoffPath(agent.agent_id, refs, promptParam),
                      )
                    }
                    className="flex w-full cursor-pointer items-center justify-between gap-3 rounded border border-slate-200 bg-white px-3 py-2.5 text-left hover:bg-slate-50"
                  >
                    <span className="min-w-0">
                      <span className="flex items-center gap-1.5">
                        {agent.pinned_at && (
                          <Pin className="h-3.5 w-3.5 shrink-0 text-amber-500" />
                        )}
                        <span className="truncate text-sm font-medium text-slate-800">
                          {agent.name}
                        </span>
                      </span>
                      {agent.model && (
                        <span className="mt-0.5 block truncate text-[11px] text-slate-500">
                          {agent.model}
                        </span>
                      )}
                    </span>
                    <span className="shrink-0 text-xs text-slate-500">
                      このエージェントで始める
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div>
          <Link to={ROUTES.AGENTS} className="text-sm text-slate-600 underline">
            キャンセル
          </Link>
        </div>
      </div>
    </div>
  );
}
