import React, { useEffect, useMemo, type MutableRefObject, type RefObject } from "react";
import { Link } from "react-router-dom";
import { FileText, Quote } from "lucide-react";
import type {
  AgentContextRef,
  AgentLiveToolCall,
  AgentMessage,
  AgentRun,
  AgentToolCall,
  AskUserAnswerRound,
} from "../../api/types";
import { ROUTES } from "../../constants/routes";
import MarkdownPreview from "../../components/MarkdownPreview";
import { CopyMessageButton } from "../../components/CopyMessageButton";
import { PlayMessageButton } from "../../components/PlayMessageButton";
import {
  WaitingRunQuestionCard,
  WaitingRunStatusPanel,
  type ActiveWaitingRun,
} from "../../components/InConversationQuestionCard";
import { AnsweredRequirementCard } from "../../components/AnsweredRequirementCard";
import { GeneratedMediaList } from "../media/GeneratedMediaList";
import { extractMediaIdsFromMarkdown } from "../media/generatedMedia";
import {
  buildNotebookSourceIndex,
  describeContextRef,
} from "../notebooks/notebookSourceRefs";
import NotebookAnswerSourceCards from "../notebooks/NotebookAnswerSourceCards";
import type { NotebookSourceItem } from "../notebooks/types";
import { formatDateTime } from "../../utils/date";
import type { QueuedAgentMessage } from "./agentSendQueue";
import { useMessageSpeech } from "./useMessageSpeech";
import {
  buildRunsByMessageId,
  buildRunsByUserMessageId,
  getLiveStatusClass,
  getLiveStatusLabel,
  truncateLiveResult,
} from "./agentViewUtils";

interface AgentMessageListProps {
  messages: AgentMessage[];
  isStreaming: boolean;
  runs: AgentRun[];
  answerHistory: AskUserAnswerRound[];
  activeWaitingRun: ActiveWaitingRun | null;
  streamingToolCalls: AgentLiveToolCall[];
  displayedStreamingPhase: "thinking" | "tool_preparing" | "tool_running" | null;
  streamingIteration: number | null;
  streamingText: string;
  hitlLinks: string[];
  chatError: string | null;
  copiedMessageId: string | null;
  onCopyMessage: (content: string, messageId: string) => void;
  onSubmitWaitingAnswers: (
    waiting: ActiveWaitingRun,
    answers: Record<string, { value: string; comment?: string }>,
  ) => Promise<void>;
  onCancelWaitingRun: (waiting: ActiveWaitingRun) => Promise<void>;
  queuedMessages: QueuedAgentMessage[];
  onRemoveQueuedMessage: (queueId: string) => void;
  onRetryQueuedMessage: (queueId: string) => void;
  messageRefs: MutableRefObject<Map<string, HTMLDivElement>>;
  messagesEndRef: RefObject<HTMLDivElement>;
  /** Stop progressive read-aloud and clear the page's sentence buffer. */
  onStopStreaming?: () => void;
  /** Notebook 会話だけ渡す。回答に付く参照を資料カードとして表示する。 */
  notebookSources?: NotebookSourceItem[];
}

/** 会話メッセージ一覧とストリーミング・待機中質問・リンク・エラー表示。 */
// sm未満ではp-4の内側いっぱいに広げて横スクロールを防ぎ、sm以上では自動幅に戻す。
const ASSISTANT_BUBBLE_WIDTH_CLASS = "w-full min-w-0 sm:w-auto";

/** ユーザーメッセージに付随した参照チップ。 */
function ContextRefChips({
  refs,
  dark,
  sourceIndex,
}: {
  refs: AgentContextRef[];
  dark: boolean;
  sourceIndex: Map<string, NotebookSourceItem> | null;
}) {
  if (!refs || refs.length === 0) return null;
  return (
    <div className="mb-1 flex flex-wrap gap-1.5">
      {refs.map((ref, index) => {
        const card = describeContextRef(ref, sourceIndex);
        const display =
          ref.kind === "notebook_source"
            ? card.label
            : `[${ref.vault_id ?? "main"}] ${ref.path}`;
        return (
          <span
            key={`${card.key}-${index}`}
            title={display}
            data-testid={
              ref.kind === "notebook_source"
                ? "message-notebook-source-chip"
                : "message-context-ref"
            }
            data-notebook-source-id={
              ref.kind === "notebook_source" ? ref.notebook_source_id : undefined
            }
            data-missing={card.missing || undefined}
            className={`inline-flex max-w-full items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] ${
              dark ? "bg-slate-800 text-slate-200" : "bg-slate-100 text-slate-600"
            }`}
          >
            {ref.kind === "notebook_source" ? (
              <Quote className="h-3 w-3 shrink-0" />
            ) : (
              <FileText className="h-3 w-3 shrink-0" />
            )}
            <span className="max-w-48 truncate">{display}</span>
          </span>
        );
      })}
    </div>
  );
}

/** 回答に付く参照を資料カードとして表示する（Notebook 会話のみ）。 */
function AnswerSourceCards({
  refs,
  sourceIndex,
}: {
  refs: AgentContextRef[];
  sourceIndex: Map<string, NotebookSourceItem> | null;
}) {
  if (refs.length === 0) return null;
  return (
    <div
      className="flex flex-wrap gap-1.5"
      data-testid="answer-source-cards"
      aria-label="回答に使用した参照資料"
    >
      {refs.map((ref, index) => {
        const card = describeContextRef(ref, sourceIndex);
        return (
          <span
            key={`${card.key}-${index}`}
            data-testid="answer-source-card"
            data-kind={card.kind}
            data-notebook-source-id={
              ref.kind === "notebook_source" ? ref.notebook_source_id : undefined
            }
            data-missing={card.missing ? "true" : "false"}
            title={card.detail ? `${card.label} (${card.detail})` : card.label}
            className={`inline-flex max-w-full items-center gap-1.5 rounded border px-2 py-1 text-[10px] ${
              card.missing
                ? "border-amber-200 bg-amber-50 text-amber-700"
                : "border-slate-200 bg-white text-slate-600"
            }`}
          >
            {card.kind === "notebook_source" ? (
              <Quote className="h-3 w-3 shrink-0 text-slate-400" />
            ) : (
              <FileText className="h-3 w-3 shrink-0 text-slate-400" />
            )}
            <span className="max-w-64 truncate font-medium">{card.label}</span>
            {card.detail && (
              <span className="shrink-0 text-slate-400">{card.detail}</span>
            )}
          </span>
        );
      })}
    </div>
  );
}
export function AgentMessageList({
  messages,
  isStreaming,
  runs,
  answerHistory,
  activeWaitingRun,
  streamingToolCalls,
  displayedStreamingPhase,
  streamingIteration,
  streamingText,
  hitlLinks,
  chatError,
  copiedMessageId,
  onCopyMessage,
  onSubmitWaitingAnswers,
  onCancelWaitingRun,
  queuedMessages,
  onRemoveQueuedMessage,
  onRetryQueuedMessage,
  messageRefs,
  messagesEndRef,
  onStopStreaming,
  notebookSources,
}: AgentMessageListProps) {
  const speech = useMessageSpeech();
  const sessionKey = messages.length > 0 ? messages[0].session_id : null;
  const notebookSourceIndex = useMemo(
    () => buildNotebookSourceIndex(notebookSources),
    [notebookSources],
  );

  // Leaving the conversation stops playback; the request is aborted so the
  // server does not finish synthesizing audio nobody will hear.
  useEffect(() => () => speech.stop(), [speech.stop]);

  // Switching sessions keeps this component mounted, so the unmount cleanup
  // never fires: stop here or the previous conversation keeps speaking.
  useEffect(() => {
    speech.stop();
  }, [sessionKey, speech.stop]);

  // Memoize assistant_message_id -> run & user_message_id -> run
  const runsByMessageId = useMemo(() => buildRunsByMessageId(runs), [runs]);
  const runsByUserMessageId = useMemo(() => buildRunsByUserMessageId(runs), [runs]);

  // 回答の直前に送られたユーザーメッセージの参照を、回答側の資料カードに使う。
  const answerSourceRefs = useMemo(() => {
    const map = new Map<string, AgentContextRef[]>();
    let userRefs: AgentContextRef[] = [];
    for (const m of messages) {
      if (m.role === "user") {
        userRefs = m.context_refs ?? [];
      } else if (m.role === "assistant" && userRefs.length > 0) {
        map.set(m.message_id, userRefs);
      }
    }
    return map;
  }, [messages]);

  // Media ids already embedded in each assistant body. Tool-result cards for
  // the same ids are suppressed so the artifact shows once, inline.
  const bodyMediaIdsByMessageId = useMemo(() => {
    const byId = new Map<string, Set<string>>();
    for (const m of messages) {
      if (m.role !== "assistant" || !m.content) continue;
      const ids = extractMediaIdsFromMarkdown(m.content);
      if (ids.size > 0) byId.set(m.message_id, ids);
    }
    return byId;
  }, [messages]);
  const streamingBodyMediaIds = useMemo(
    () => extractMediaIdsFromMarkdown(streamingText),
    [streamingText],
  );

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
      {messages.length === 0 && !isStreaming ? (
        <div className="flex h-full items-center justify-center text-xs text-slate-400">
          メッセージを入力して会話を開始してください。
        </div>
      ) : (
        messages.map((m) => {
          const relatedRun =
            m.role === "assistant"
              ? runsByMessageId.get(m.message_id) ?? null
              : null;
          const toolCalls: AgentToolCall[] = relatedRun?.tool_calls || [];
          const isAssistant = m.role === "assistant";
          const bodyMediaIds = isAssistant
            ? bodyMediaIdsByMessageId.get(m.message_id)
            : undefined;
          const answerRefs =
            isAssistant && notebookSources !== undefined
              ? answerSourceRefs.get(m.message_id) ?? []
              : [];
          const userRounds = m.role === "user"
            ? answerHistory.filter((h) => h.user_message_id === m.message_id)
            : [];
          return (
            <React.Fragment key={m.message_id}>
              <div
                ref={(element) => {
                  if (element) {
                    messageRefs.current.set(m.message_id, element);
                  } else {
                    messageRefs.current.delete(m.message_id);
                  }
                }}
                data-message-id={m.message_id}
                className="space-y-1"
              >
              {/* Tool calls (chronological: before the assistant's final response) */}
              {toolCalls.length > 0 && (
                <div className="flex justify-start">
                  <div className="max-w-xl w-full space-y-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                      ツール呼び出し {toolCalls.length}件
                    </div>
                    {toolCalls.map((tc) => (
                      <details
                        key={tc.id}
                        className="rounded border border-slate-200 bg-white text-xs overflow-hidden group"
                      >
                        <summary className="cursor-pointer list-none flex items-center justify-between gap-2 px-3 py-1.5 bg-slate-50 hover:bg-slate-100">
                          <span className="flex items-center gap-1.5 min-w-0">
                            <span className="font-semibold truncate text-slate-800">{tc.tool_name}</span>
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold border ${
                                tc.status === "succeeded"
                                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                                  : "bg-rose-50 text-rose-700 border-rose-200"
                              }`}
                            >
                              {tc.status === "succeeded" ? "成功" : "失敗"}
                            </span>
                            {tc.hitl_run_id && (
                              <span className="text-[10px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-1 truncate">
                                HITL: {tc.hitl_run_id}
                              </span>
                            )}
                          </span>
                          <span className="text-[10px] text-slate-400 group-open:rotate-180 transition-transform shrink-0">▼</span>
                        </summary>
                        <div className="border-t border-slate-200 p-3 space-y-2 bg-white">
                          {tc.sources && tc.sources.length > 0 && (
                            <NotebookAnswerSourceCards
                              sources={tc.sources}
                              testId="tool-call-source-card"
                            />
                          )}
                          <div>
                            <div className="text-[10px] font-bold text-slate-500 uppercase tracking-wider mb-1">引数</div>
                            <pre className="max-h-40 overflow-auto rounded bg-slate-50 border border-slate-200 p-2 text-[11px] font-mono whitespace-pre-wrap break-all">
                              {(() => {
                                try {
                                  return JSON.stringify(tc.args, null, 2);
                                } catch {
                                  return String(tc.args);
                                }
                              })()}
                            </pre>
                          </div>
                          <div>
                            <div className="text-[10px] font-bold text-slate-500 uppercase tracking-wider mb-1">結果</div>
                            <pre className="max-h-64 overflow-auto rounded bg-slate-50 border border-slate-200 p-2 text-[11px] font-mono whitespace-pre-wrap break-all">
                              {tc.result || "-"}
                            </pre>
                          </div>
                          <GeneratedMediaList value={tc.result} excludeMediaIds={bodyMediaIds} />
                          {tc.error && (
                            <div className="text-[11px] text-rose-700 bg-rose-50 border border-rose-200 rounded px-2 py-1 break-all">
                              {tc.error}
                            </div>
                          )}
                        </div>
                      </details>
                    ))}
                  </div>
                </div>
              )}
              {/* Attached refs as source cards above the answer (Notebook chat). */}
              {answerRefs.length > 0 && (
                <div className="flex justify-start">
                  <div className="max-w-xl w-full sm:w-auto">
                    <AnswerSourceCards
                      refs={answerRefs}
                      sourceIndex={notebookSourceIndex}
                    />
                  </div>
                </div>
              )}
              {/* Message bubble (user: plain text, assistant: Markdown) */}
              <div
                className={`flex ${
                  m.role === "user" ? "justify-end" : "justify-start"
                }`}
              >
                <div
                  className={`max-w-xl rounded-2xl px-4 py-2.5 text-xs shadow-sm ${
                    isAssistant
                      ? `${ASSISTANT_BUBBLE_WIDTH_CLASS} bg-white border border-slate-200 text-slate-800`
                      : "bg-slate-900 text-white whitespace-pre-wrap"
                  }`}
                >
                  {isAssistant ? (
                    <MarkdownPreview content={m.content} />
                  ) : (
                    <div className="space-y-2">
                      {(() => {
                        const userRun = runsByUserMessageId.get(m.message_id);
                        if (userRun?.slash_invocation?.name) {
                          return (
                            <div className="mb-1">
                              <span
                                className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-200"
                                data-testid={`skill-badge-${m.message_id}`}
                              >
                                /{userRun.slash_invocation.name}
                              </span>
                            </div>
                          );
                        }
                        return null;
                      })()}
                      {m.attachments && m.attachments.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {m.attachments.map((att, attIndex) => (
                            <img
                              key={`${att.name}-${attIndex}`}
                              src={`data:${att.mime_type};base64,${att.data}`}
                              alt={att.name}
                              className="max-h-40 max-w-[12rem] rounded border border-slate-700 object-cover"
                            />
                          ))}
                        </div>
                      )}
                      <ContextRefChips
                        refs={m.context_refs ?? []}
                        dark
                        sourceIndex={notebookSourceIndex}
                      />
                      {m.content && <div>{m.content}</div>}
                    </div>
                  )}
                </div>
              </div>
              {/* Footer: copy button + timestamp */}
              <div
                className={`flex items-center gap-2 text-[10px] text-slate-400 ${
                  m.role === "user" ? "justify-end" : "justify-start"
                }`}
              >
                {isAssistant && (
                  <PlayMessageButton
                    sessionId={m.session_id}
                    messageId={m.message_id}
                    state={speech.state}
                    onToggle={speech.toggle}
                    onCycleRate={speech.cycleRate}
                  />
                )}
                <CopyMessageButton
                  content={m.content}
                  messageId={m.message_id}
                  copiedMessageId={copiedMessageId}
                  onCopy={onCopyMessage}
                />
                <span aria-label="送信時刻">{formatDateTime(m.created_at)}</span>
              </div>
              </div>
              {userRounds.map((round) => (
                <AnsweredRequirementCard key={`${round.hitl_run_id}-${round.tool_call_id}`} round={round} />
              ))}
            </React.Fragment>
          );
        })
      )}

      {/* In-Conversation Active Question Card (message flow bottom) */}
      {activeWaitingRun && activeWaitingRun.questions.length > 0 && (
        <WaitingRunQuestionCard
          key={activeWaitingRun.hitlRunId}
          hitlRunId={activeWaitingRun.hitlRunId}
          questions={activeWaitingRun.questions}
          onSubmit={(answers) => onSubmitWaitingAnswers(activeWaitingRun, answers)}
          onCancel={() => onCancelWaitingRun(activeWaitingRun)}
        />
      )}
      {activeWaitingRun && activeWaitingRun.questions.length === 0 && (
        <WaitingRunStatusPanel
          key={`${activeWaitingRun.hitlRunId}-status`}
          hitlRunId={activeWaitingRun.hitlRunId}
          status={activeWaitingRun.hitlStatus}
          errorMessage={activeWaitingRun.hitlError}
          onCancel={() => onCancelWaitingRun(activeWaitingRun)}
        />
      )}

      {/* Live Streaming Response Chunk */}
      {isStreaming && (
        <div className="space-y-3">
          {speech.state.mode === "stream" &&
            (speech.state.status === "connecting" ||
              speech.state.status === "playing") && (
              <div className="flex justify-start">
                <button
                  type="button"
                  onClick={onStopStreaming ?? speech.stop}
                  className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-white px-2 py-0.5 text-[10px] text-slate-600 hover:bg-slate-50 cursor-pointer"
                  aria-label="読み上げを停止"
                  data-testid="streaming-speech-stop"
                >
                  読み上げを停止
                </button>
              </div>
            )}
          {(displayedStreamingPhase || streamingToolCalls.length > 0) && (
            <div className="flex justify-start">
              <div className="max-w-xl w-full space-y-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
                {displayedStreamingPhase === "thinking" && streamingToolCalls.length === 0 && (
                  <div className="flex items-center gap-2 text-xs text-slate-600">
                    <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-blue-500" />
                    LLMが考え中…{streamingIteration ? ` (iter ${streamingIteration})` : ""}
                  </div>
                )}
                {displayedStreamingPhase === "thinking" && streamingToolCalls.length > 0 && (
                  <div className="flex items-center gap-2 text-[11px] text-slate-500">
                    <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-blue-500" />
                    ツール結果を踏まえて次の応答を生成中…
                  </div>
                )}
                {displayedStreamingPhase === "tool_preparing" && (
                  <div className="flex items-center gap-2 text-xs text-blue-700">
                    <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-blue-500" />
                    ツール呼び出しを準備中…
                  </div>
                )}
                {displayedStreamingPhase === "tool_running" && (
                  <div className="flex items-center gap-2 text-xs text-amber-700">
                    <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-500" />
                    ツールを実行中…
                  </div>
                )}
                {streamingToolCalls.length > 0 && (
                  <>
                    <div className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                      ツール呼び出し {streamingToolCalls.length}件
                    </div>
                    {streamingToolCalls.map((tc) => (
                      <details
                        key={tc.id}
                        className="rounded border border-slate-200 bg-white text-xs overflow-hidden group"
                      >
                        <summary className="cursor-pointer list-none flex items-center justify-between gap-2 px-3 py-1.5 bg-slate-50 hover:bg-slate-100">
                          <span className="flex items-center gap-1.5 min-w-0">
                            <span className="font-semibold truncate text-slate-800">{tc.tool_name}</span>
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold border ${getLiveStatusClass(tc.status)}`}
                            >
                              {getLiveStatusLabel(tc.status)}
                            </span>
                            {tc.hitl_run_id && (
                              <span className="text-[10px] text-amber-700 bg-amber-50 border border-amber-200 rounded px-1 truncate">
                                HITL: {tc.hitl_run_id}
                              </span>
                            )}
                          </span>
                          <span className="text-[10px] text-slate-400 group-open:rotate-180 transition-transform shrink-0">▼</span>
                        </summary>
                        <div className="border-t border-slate-200 p-3 space-y-2 bg-white">
                          {tc.status === "preparing" ? (
                            <div className="flex items-center gap-2 text-[11px] text-blue-700">
                              <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-blue-200 border-t-blue-600" />
                              ツール呼び出しを準備中…
                            </div>
                          ) : (
                            <>
                              <div>
                                <div className="text-[10px] font-bold text-slate-500 uppercase tracking-wider mb-1">引数</div>
                                <pre className="max-h-40 overflow-auto rounded bg-slate-50 border border-slate-200 p-2 text-[11px] font-mono whitespace-pre-wrap break-all">
                                  {(() => {
                                    try {
                                      return JSON.stringify(tc.args, null, 2);
                                    } catch {
                                      return String(tc.args);
                                    }
                                  })()}
                                </pre>
                              </div>
                              {tc.status !== "running" && (
                                <div>
                                  <div className="text-[10px] font-bold text-slate-500 uppercase tracking-wider mb-1">結果</div>
                                  <pre className="max-h-64 overflow-auto rounded bg-slate-50 border border-slate-200 p-2 text-[11px] font-mono whitespace-pre-wrap break-all">
                                    {truncateLiveResult(tc.result) || "-"}
                                  </pre>
                                </div>
                              )}
                              {tc.status !== "running" && (
                                <GeneratedMediaList value={tc.result} excludeMediaIds={streamingBodyMediaIds} />
                              )}
                            </>
                          )}
                          {tc.status === "running" && (
                            <div className="flex items-center gap-2 text-[11px] text-amber-700">
                              <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-amber-300 border-t-amber-600" />
                              実行中…
                            </div>
                          )}
                          {tc.error && (
                            <div className="text-[11px] text-rose-700 bg-rose-50 border border-rose-200 rounded px-2 py-1 break-all">
                              {tc.error}
                            </div>
                          )}
                        </div>
                      </details>
                    ))}
                  </>
                )}
                {streamingToolCalls.length === 0 && displayedStreamingPhase === "tool_preparing" && (
                  <div className="text-[11px] text-slate-400">ツール呼び出しを準備中…</div>
                )}
              </div>
            </div>
          )}
          <div className="flex justify-start">
            <div className={`max-w-xl rounded-2xl border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-800 shadow-sm ${ASSISTANT_BUBBLE_WIDTH_CLASS}`}>
              {streamingText ? (
                <MarkdownPreview content={streamingText} />
              ) : displayedStreamingPhase === "thinking" ? (
                <span className="flex items-center gap-2 text-slate-500">
                  <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-slate-300 border-t-slate-600" />
                  考え中…
                </span>
              ) : displayedStreamingPhase === "tool_preparing" ? (
                <span className="text-slate-500">ツール呼び出しを準備しています…</span>
              ) : displayedStreamingPhase === "tool_running" ? (
                <span className="text-slate-500">ツールの実行結果を待っています…</span>
              ) : (
                "考え中…"
              )}
            </div>
          </div>
        </div>
      )}

      {/* Queued messages waiting for the current turn to finish */}
      {queuedMessages.length > 0 && (
        <div className="space-y-2" data-testid="agent-queued-messages">
          {queuedMessages.map((item) => (
            <div key={item.queue_id} className="flex justify-end">
              <div className="max-w-xl rounded-2xl border border-dashed border-slate-300 bg-white px-4 py-2.5 text-xs text-slate-700 shadow-sm">
                <div className="mb-1 flex items-center gap-2">
                  <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-500">
                    送信待ち
                  </span>
                  {item.slash_invocation?.name && (
                    <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-200">
                      /{item.slash_invocation.name}
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => onRemoveQueuedMessage(item.queue_id)}
                    className="ml-auto inline-flex h-4 w-4 items-center justify-center rounded-full text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer"
                    aria-label="送信待ちメッセージを削除"
                  >
                    ×
                  </button>
                </div>
                {item.attachments.length > 0 && (
                  <div className="mb-1 flex flex-wrap gap-1.5">
                    {item.attachments.map((att, attIndex) => (
                      <img
                        key={`${att.name}-${attIndex}`}
                        src={`data:${att.mime_type};base64,${att.data}`}
                        alt={att.name}
                        className="max-h-40 max-w-[12rem] rounded border border-slate-200 object-cover"
                      />
                    ))}
                  </div>
                )}
                <ContextRefChips
                  refs={item.context_refs}
                  dark={false}
                  sourceIndex={notebookSourceIndex}
                />
                {item.content && <div className="whitespace-pre-wrap">{item.content}</div>}
                {item.status === "error" && (
                  <div className="mt-1 flex items-center gap-2 text-[11px] text-rose-600">
                    <span data-testid="agent-queued-error">
                      {item.error_message ?? "送信に失敗しました。"}
                    </span>
                    <button
                      type="button"
                      onClick={() => onRetryQueuedMessage(item.queue_id)}
                      className="rounded border border-rose-300 px-1.5 py-0.5 font-semibold text-rose-700 hover:bg-rose-50 cursor-pointer"
                    >
                      再送
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* HITL Run Links Alert */}
      {hitlLinks.length > 0 && (
        <div className="rounded-lg border border-yellow-200 bg-yellow-50 p-3 text-xs text-yellow-800">
          <div className="font-semibold mb-1">
            承認待ちの登録申請が作成されました
          </div>
          <p className="mb-2 text-[11px]">
            エージェントがカレンダー／リマインダー作成提案を登録しました。確認待ち画面で確認・承認を行ってください。
          </p>
          <Link
            to={ROUTES.HITL}
            className="inline-flex items-center gap-1 font-semibold text-yellow-900 underline hover:text-yellow-700 cursor-pointer"
          >
            → 確認待ち画面へ移動する
          </Link>
        </div>
      )}

      {/* Chat Error */}
      {chatError && (
        <div className="rounded-lg bg-red-50 p-3 text-xs text-red-600">
          {chatError}
        </div>
      )}

      <div ref={messagesEndRef} />
    </div>
  );
}
