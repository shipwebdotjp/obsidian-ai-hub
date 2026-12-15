import AgentChatWorkspace from "./AgentChatWorkspace";

/** `/agents` 画面。会話ワークスペース本体は埋め込み用バリアントと共有する。 */
export default function AgentsPage() {
  return <AgentChatWorkspace variant="full" />;
}
