import { useEffect, useMemo, useState } from "react";
import { MessageSquarePlus } from "lucide-react";
import { listAgents } from "../../api/client";
import type { Agent } from "../../api/types";
import { formatDateTime } from "../../utils/date";
import { createNotebookChat } from "./notebookApi";
import type { Notebook, NotebookChatItem } from "./types";

export interface ChatsTabProps {
  notebook: Notebook;
  chats: NotebookChatItem[];
  onChanged: () => Promise<void> | void;
  onOpenChat: (sessionId: string) => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export default function ChatsTab({
  notebook,
  chats,
  onChanged,
  onOpenChat,
}: ChatsTabProps) {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentsError, setAgentsError] = useState<string | null>(null);
  const [agentId, setAgentId] = useState("");
  const [title, setTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isArchived = notebook.status === "archive";

  useEffect(() => {
    let cancelled = false;
    listAgents()
      .then((res) => {
        if (cancelled) return;
        setAgents(res.agents);
        setAgentsError(null);
        setAgentId((current) => current || res.agents[0]?.agent_id || "");
      })
      .catch((err) => {
        if (!cancelled) {
          setAgentsError(errorMessage(err, "エージェント一覧の取得に失敗しました。"));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    setAgentId(agents[0]?.agent_id ?? "");
    setTitle("");
    setError(null);
  }, [notebook.notebook_id, agents]);

  const agentNames = useMemo(() => {
    const map = new Map<string, string>();
    for (const agent of agents) map.set(agent.agent_id, agent.name);
    return map;
  }, [agents]);

  const handleCreate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (creating || !agentId) return;
    setCreating(true);
    setError(null);
    try {
      const res = await createNotebookChat(notebook.notebook_id, {
        agent_id: agentId,
        title: title.trim() || undefined,
      });
      setTitle("");
      await onChanged();
      onOpenChat(res.session.session_id);
    } catch (err) {
      setError(errorMessage(err, "会話の作成に失敗しました。"));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="h-full space-y-4 overflow-y-auto p-4">
      <section className="rounded-lg border border-slate-200 bg-white p-3">
        <h3 className="mb-2 text-xs font-bold text-slate-700">新しい会話を開始</h3>
        {isArchived && (
          <p className="mb-2 rounded border border-amber-200 bg-amber-50 p-2 text-[11px] text-amber-700">
            アーカイブ済みのNotebookでは新しい会話を作成できません。既存の会話は閲覧できます。
          </p>
        )}
        {agentsError && (
          <p className="mb-2 rounded border border-rose-200 bg-rose-50 p-2 text-[11px] text-rose-700">
            {agentsError}
          </p>
        )}
        {error && (
          <p className="mb-2 rounded border border-rose-200 bg-rose-50 p-2 text-[11px] text-rose-700">
            {error}
          </p>
        )}
        <form onSubmit={handleCreate} className="flex flex-wrap items-center gap-2">
          <select
            value={agentId}
            onChange={(e) => setAgentId(e.target.value)}
            aria-label="会話に使うエージェント"
            data-testid="chat-agent-select"
            disabled={isArchived || agents.length === 0}
            className="min-w-0 cursor-pointer rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-50"
          >
            {agents.length === 0 && <option value="">エージェント未取得</option>}
            {agents.map((agent) => (
              <option key={agent.agent_id} value={agent.agent_id}>
                {agent.name}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="会話タイトル（任意）"
            aria-label="会話タイトル"
            data-testid="chat-title"
            disabled={isArchived}
            className="min-w-0 flex-1 rounded border border-slate-300 px-2 py-1 text-sm focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={creating || isArchived || !agentId}
            data-testid="chat-create"
            className="inline-flex cursor-pointer items-center gap-1 rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" />
            {creating ? "作成中…" : "会話を開始"}
          </button>
        </form>
        <p className="mt-2 text-[10px] text-slate-400">
          会話を選ぶとこのペインで開きます（エージェント画面で開くこともできます）。通常の会話履歴には混ざりません。入力欄の「＋」から、VaultノートとこのNotebookの資料を参照できます。
        </p>
      </section>

      <section>
        <h3 className="mb-2 text-xs font-bold text-slate-700">
          Notebookの会話 ({chats.length})
        </h3>
        {chats.length === 0 ? (
          <p className="rounded border border-dashed border-slate-200 p-4 text-xs text-slate-500">
            このNotebookの会話はまだありません。
          </p>
        ) : (
          <ul className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200 bg-white">
            {chats.map((chat) => (
              <li key={chat.session_id}>
                <button
                  type="button"
                  onClick={() => onOpenChat(chat.session_id)}
                  data-testid="chat-row"
                  className="flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50"
                >
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-medium text-slate-800">
                      {chat.title || "(無題の会話)"}
                    </span>
                    <span className="block text-[10px] text-slate-400">
                      {agentNames.get(chat.agent_id) ?? chat.agent_id}
                    </span>
                  </span>
                  <span className="shrink-0 font-mono text-[10px] text-slate-400">
                    {formatDateTime(chat.updated_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
