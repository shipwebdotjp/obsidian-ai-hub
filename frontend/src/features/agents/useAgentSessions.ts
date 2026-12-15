import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { getErrorMessage } from "../../utils/error";
import type { SetURLSearchParams } from "react-router-dom";
import {
  createAgentSession,
  deleteAgentSession,
  getAgentSessionDetail,
  getHitlRun,
  cancelHitlRun,
  submitHitlAnswer,
  listAgentSessions,
  searchAgentMessages,
  updateAgentSession,
} from "../../api/client";
import type {
  AgentMessage,
  AgentMessageSearchResult,
  AgentRun,
  AgentSession,
  AskUserAnswerRound,
} from "../../api/types";
import {
  toQuestionItems,
  waitForHitlSettled,
  type ActiveWaitingRun,
} from "../../components/InConversationQuestionCard";
import {
  clearLastViewedSessionId,
  readLastViewedSessionId,
  writeLastViewedSessionId,
} from "./lastViewedSession";
import { removeAgentSendQueue } from "./agentSendQueue";
import { removeAgentImageDraft } from "./useAgentImageDraft";
import { removeAgentContextRefDraft } from "./useAgentContextRefDraft";
import { removePromptDraftFor } from "../../hooks/useSessionPromptDraft";

interface UseAgentSessionsOptions {
  selectedAgentId: string | null;
  setSelectedAgentId: React.Dispatch<React.SetStateAction<string | null>>;
  selectedSessionIdRef: MutableRefObject<string | null>;
  onActionError: (message: string | null) => void;
  onChatError: (message: string | null) => void;
  setSearchParams: SetURLSearchParams;
  pendingSessionIdRef: MutableRefObject<string | null>;
  pendingSourceRef: MutableRefObject<"deeplink" | "storage" | null>;
  storageRestoreIdRef: MutableRefObject<string | null>;
  closeMobileDrawer: () => void;
  /**
   * 詳細ロード成功時に最終表示セッションへ記録するか。
   * Notebook 埋め込み会話は通常の `/agents` 復元対象にしないため false を渡す。既定は true。
   */
  recordLastViewed?: boolean;
}

/** 会話履歴の1ページあたりの件数（サイドバーの無限スクロール）。 */
const SESSIONS_PAGE_SIZE = 30;

/** 会話セッション一覧・選択・詳細・検索・HITL・タイトル変更を管理する。 */
export function useAgentSessions({
  selectedAgentId,
  setSelectedAgentId,
  selectedSessionIdRef,
  onActionError,
  onChatError,
  setSearchParams,
  pendingSessionIdRef,
  pendingSourceRef,
  storageRestoreIdRef,
  closeMobileDrawer,
  recordLastViewed = true,
}: UseAgentSessionsOptions) {
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [hasMoreSessions, setHasMoreSessions] = useState(false);
  const [isLoadingMoreSessions, setIsLoadingMoreSessions] = useState(false);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [answerHistory, setAnswerHistory] = useState<AskUserAnswerRound[]>([]);
  const [activeWaitingRun, setActiveWaitingRun] = useState<ActiveWaitingRun | null>(null);
  const [loadedSessionId, setLoadedSessionId] = useState<string | null>(null);
  const [isEphemeralSession, setIsEphemeralSession] = useState(false);
  // 一時会話セッションは一覧 API に含まれないため、選択維持のために
  // session_id -> agent_id をここで保持する。
  const ephemeralSessionAgentsRef = useRef(new Map<string, string>());
  // loadSessions の非同期解決が古くならないようにするトークン。
  const loadSessionsTokenRef = useRef(0);
  // 追加読み込み中の多重発火を防ぎ、サーバー側の次ページ位置を保持する。
  // 表示配列は新規会話の先頭追加や重複除去で件数がずれるため、offset は
  // 取得済みのサーバー行数で管理する。
  const loadingMoreSessionsRef = useRef(false);
  const sessionsOffsetRef = useRef(0);
  // 会話がどのエージェントに属するかのキャッシュ。一覧の先頭ページに無い
  // 選択中会話を維持してよいか、詳細取得なしで判定するために使う。
  const sessionAgentIdsRef = useRef(new Map<string, string>());
  // 一覧の先頭ページに無い選択中会話もサイドバーに表示できるよう、
  // 取得済みのセッション情報を保持する。
  const sessionObjectsRef = useRef(new Map<string, AgentSession>());
  const [sessionSearchQuery, setSessionSearchQuery] = useState("");
  const [sessionSearchResults, setSessionSearchResults] = useState<AgentMessageSearchResult[]>([]);
  const [isSessionSearchLoading, setIsSessionSearchLoading] = useState(false);
  const [sessionSearchError, setSessionSearchError] = useState<string | null>(null);

  // Session title edit & action menu
  const [sessionToDelete, setSessionToDelete] = useState<AgentSession | null>(null);
  const [activeSessionMenuId, setActiveSessionMenuId] = useState<string | null>(null);
  const [sessionToEditTitle, setSessionToEditTitle] = useState<AgentSession | null>(null);
  const [editTitleText, setEditTitleText] = useState("");
  const [editTitleError, setEditTitleError] = useState<string | null>(null);

  const messageElementRefs = useRef(new Map<string, HTMLDivElement>());
  const pendingSearchTargetRef = useRef<{ sessionId: string; messageId: string } | null>(null);

  // 一時会話は一覧に載らないため、選択中の同エージェントのものは維持する。
  const keepEphemeralSelection = (agentId: string): boolean => {
    const current = selectedSessionIdRef.current;
    return !!current && ephemeralSessionAgentsRef.current.get(current) === agentId;
  };

  /**
   * 一覧の先頭ページに無い選択中の会話も、サイドバーの選択表示を保つために
   * 一覧へ加える。一時会話は一覧 API の対象外なので加えない。順序を誤解させ
   * ないよう、先頭ではなく読み込み済みページの末尾に追加する。
   */
  const ensureSelectedSessionVisible = (session: AgentSession) => {
    if (session.is_ephemeral) return;
    setSessions((prev) =>
      prev.some((s) => s.session_id === session.session_id) ? prev : [...prev, session],
    );
  };

  /**
   * 一覧の読み込み後に選択を確定する。選択中の会話が一覧の先頭ページに
   * 無くても、同じエージェントの会話なら維持する（古い会話を検索から開いて
   * 続けたときに、応答後の一覧更新で別の会話へ飛ばされるのを防ぐ）。
   * 維持できない場合だけ先頭の会話へフォールバックする。
   */
  const resolveSelectionAfterLoad = async (
    agentId: string,
    list: AgentSession[],
    loadToken: number,
  ): Promise<void> => {
    const current = selectedSessionIdRef.current;
    if (!current) {
      if (list.length > 0) {
        setSelectedSessionId(list[0].session_id);
      } else {
        setSelectedSessionId(null);
        setMessages([]);
      }
      return;
    }
    if (list.some((s) => s.session_id === current)) return;
    // 一時会話は一覧に載らないが、同エージェントのものは維持する。
    if (ephemeralSessionAgentsRef.current.get(current) === agentId) return;
    const knownAgentId = sessionAgentIdsRef.current.get(current);
    if (knownAgentId === agentId) {
      const retained = sessionObjectsRef.current.get(current);
      if (retained) ensureSelectedSessionVisible(retained);
      return;
    }
    if (knownAgentId && knownAgentId !== agentId) {
      if (list.length > 0) {
        setSelectedSessionId(list[0].session_id);
      } else {
        setSelectedSessionId(null);
        setMessages([]);
      }
      return;
    }

    try {
      const detail = await getAgentSessionDetail(current);
      if (loadToken !== loadSessionsTokenRef.current) return;
      // 詳細取得中にユーザーが別の会話を選んだ場合は、その選択を優先する。
      if (selectedSessionIdRef.current !== current) return;
      sessionAgentIdsRef.current.set(current, detail.session.agent_id);
      sessionObjectsRef.current.set(current, detail.session);
      if (detail.session.agent_id === agentId) {
        if (detail.session.is_ephemeral) {
          ephemeralSessionAgentsRef.current.set(current, agentId);
          setIsEphemeralSession(true);
        } else {
          ensureSelectedSessionVisible(detail.session);
        }
        return;
      }
    } catch (e: unknown) {
      if (loadToken !== loadSessionsTokenRef.current) return;
      if (selectedSessionIdRef.current !== current) return;
      // 詳細取得に失敗しただけなら選択を維持する（所有エージェントの
      // 不一致とは区別し、勝手に別の会話へ切り替えない）。
      onActionError(getErrorMessage(e, "会話の読み込みに失敗しました。"));
      return;
    }

    if (list.length > 0) {
      setSelectedSessionId(list[0].session_id);
    } else {
      setSelectedSessionId(null);
      setMessages([]);
    }
  };

  const loadSessions = async (agentId: string) => {
    const loadToken = ++loadSessionsTokenRef.current;
    onActionError(null);
    try {
      const res = await listAgentSessions(agentId, { limit: SESSIONS_PAGE_SIZE, offset: 0 });
      if (loadToken !== loadSessionsTokenRef.current) return;
      setSessions(res.sessions);
      sessionsOffsetRef.current = res.sessions.length;
      for (const session of res.sessions) {
        sessionAgentIdsRef.current.set(session.session_id, agentId);
        sessionObjectsRef.current.set(session.session_id, session);
      }
      setHasMoreSessions(res.has_more ?? res.sessions.length === SESSIONS_PAGE_SIZE);
      const target = pendingSessionIdRef.current;
      const targetSource = pendingSourceRef.current;
      if (target && res.sessions.some((s) => s.session_id === target)) {
        setSelectedSessionId(target);
      } else if (target) {
        // Target session is not on the first page: it may be ephemeral
        // (excluded from the list) or an old conversation further down.
        // Accept it when it exists and belongs to this agent; otherwise fall
        // back as before.
        let resolvedToTarget = false;
        const selectionBefore = selectedSessionIdRef.current;
        try {
          const detail = await getAgentSessionDetail(target);
          if (loadToken !== loadSessionsTokenRef.current) return;
          if (selectedSessionIdRef.current !== selectionBefore) return;
          if (
            detail.session.agent_id === agentId &&
            detail.session.session_id === target
          ) {
            sessionAgentIdsRef.current.set(target, agentId);
            sessionObjectsRef.current.set(target, detail.session);
            setSelectedSessionId(target);
            resolvedToTarget = true;
            if (detail.session.is_ephemeral) {
              ephemeralSessionAgentsRef.current.set(target, agentId);
              // 一覧に載らない分、詳細ロード完了前から ephemeral 扱いにする。
              setIsEphemeralSession(true);
            } else {
              ensureSelectedSessionVisible(detail.session);
            }
          }
        } catch {
          // Falls through to the invalid-target fallback below.
          if (loadToken !== loadSessionsTokenRef.current) return;
        }
        pendingSessionIdRef.current = null;
        pendingSourceRef.current = null;
        if (!resolvedToTarget) {
          if (targetSource === "storage") {
            // Stored session is gone from this agent: erase it. There is no URL
            // param to clean on an ID-less entry.
            clearLastViewedSessionId();
            storageRestoreIdRef.current = null;
          } else {
            setSearchParams(
              (prev) => {
                const next = new URLSearchParams(prev);
                next.delete("session_id");
                return next;
              },
              { replace: true },
            );
          }
          if (keepEphemeralSelection(agentId)) {
            // 選択中の一時会話は維持し、解決不能な指定だけ掃除したことにする。
          } else if (res.sessions.length > 0) {
            setSelectedSessionId(res.sessions[0].session_id);
          } else {
            setSelectedSessionId(null);
            setMessages([]);
          }
        }
      } else {
        await resolveSelectionAfterLoad(agentId, res.sessions, loadToken);
        if (loadToken !== loadSessionsTokenRef.current) return;
      }
      pendingSessionIdRef.current = null;
      pendingSourceRef.current = null;
    } catch (e: unknown) {
      onActionError(getErrorMessage(e, "会話履歴の読み込みに失敗しました。"));
    }
  };

  /** 一覧の末尾までスクロールしたときに、古い会話を追加で読み込む。 */
  const loadMoreSessions = async (agentId: string) => {
    if (loadingMoreSessionsRef.current || !hasMoreSessions) return;
    const loadToken = loadSessionsTokenRef.current;
    const offset = sessionsOffsetRef.current;
    loadingMoreSessionsRef.current = true;
    setIsLoadingMoreSessions(true);
    try {
      const res = await listAgentSessions(agentId, {
        limit: SESSIONS_PAGE_SIZE,
        offset,
      });
      if (loadToken !== loadSessionsTokenRef.current) return;
      sessionsOffsetRef.current = offset + res.sessions.length;
      for (const session of res.sessions) {
        sessionAgentIdsRef.current.set(session.session_id, agentId);
        sessionObjectsRef.current.set(session.session_id, session);
      }
      setSessions((prev) => {
        const seen = new Set(prev.map((s) => s.session_id));
        return [...prev, ...res.sessions.filter((s) => !seen.has(s.session_id))];
      });
      setHasMoreSessions(res.has_more ?? res.sessions.length === SESSIONS_PAGE_SIZE);
    } catch (e: unknown) {
      if (loadToken !== loadSessionsTokenRef.current) return;
      onActionError(getErrorMessage(e, "会話履歴の読み込みに失敗しました。"));
    } finally {
      if (loadToken === loadSessionsTokenRef.current) {
        loadingMoreSessionsRef.current = false;
        setIsLoadingMoreSessions(false);
      }
    }
  };

  /** エージェント切替時のセッション追従（購読破棄・ストリーミング初期化は呼び出し側）。 */
  const handleAgentChanged = async (agentId: string | null) => {
    // 切替直後に前エージェントのページ位置を引き継がない。
    setHasMoreSessions(false);
    sessionsOffsetRef.current = 0;
    loadingMoreSessionsRef.current = false;
    setIsLoadingMoreSessions(false);
    if (!agentId) {
      setSessions([]);
      setSelectedSessionId(null);
      setMessages([]);
      setLoadedSessionId(null);
      return;
    }
    await loadSessions(agentId);
  };

  const loadSessionDetail = async (
    sessionId: string,
    options?: { preserveChatError?: boolean },
  ) => {
    onActionError(null);
    try {
      const detail = await getAgentSessionDetail(sessionId);
      // Stale response: never apply state for a superseded load.
      if (selectedSessionIdRef.current !== sessionId) return;
      // The selection is confirmed: this session is actually displayed, so
      // record it as the last-viewed session. Ephemeral (temporary) sessions
      // are never recorded for restoration.
      if (!detail.session.is_ephemeral && recordLastViewed) {
        writeLastViewedSessionId(sessionId);
      }
      sessionAgentIdsRef.current.set(sessionId, detail.session.agent_id);
      sessionObjectsRef.current.set(sessionId, detail.session);
      if (storageRestoreIdRef.current === sessionId) {
        storageRestoreIdRef.current = null;
      }
      setIsEphemeralSession(!!detail.session.is_ephemeral);
      setMessages(detail.messages);
      const sessionRuns = detail.runs || [];
      setRuns(sessionRuns);
      setAnswerHistory(detail.ask_user_answer_history || []);
      setLoadedSessionId(sessionId);
      if (!options?.preserveChatError) {
        onChatError(null);
      }

      // Check if latest run is waiting_user and fetch its active question set
      const waitingRun = [...sessionRuns].reverse().find((r) => r.status === "waiting_user");
      if (waitingRun && waitingRun.hitl_run_id) {
        try {
          const hitlDetail = await getHitlRun(waitingRun.hitl_run_id);
          const activeQuestions = toQuestionItems(hitlDetail.questions || []);
          setActiveWaitingRun({
            hitlRunId: waitingRun.hitl_run_id,
            questions: activeQuestions,
            hitlStatus: (hitlDetail.status as string | null) ?? null,
            hitlError: (hitlDetail.error_message as string | null) ?? null,
          });
        } catch (e: unknown) {
          console.error("Failed to load HITL question set", e);
          setActiveWaitingRun(null);
          onChatError(getErrorMessage(e, "確認質問の読み込みに失敗しました。"));
        }
      } else {
        setActiveWaitingRun(null);
      }
    } catch (e: unknown) {
      // A storage-restored session that no longer loads is unrestorable:
      // erase the stored value and silently fall back to the first session,
      // mirroring the invalid deep-link fallback. A retained ephemeral session
      // removed by the TTL purge behaves the same way. Normal selections keep
      // the existing error display.
      const wasEphemeralRetained = ephemeralSessionAgentsRef.current.delete(sessionId);
      sessionAgentIdsRef.current.delete(sessionId);
      if (storageRestoreIdRef.current === sessionId || wasEphemeralRetained) {
        storageRestoreIdRef.current = null;
        if (wasEphemeralRetained) {
          setIsEphemeralSession(false);
          if (readLastViewedSessionId() === sessionId) {
            clearLastViewedSessionId();
          }
        } else {
          clearLastViewedSessionId();
        }
        if (sessions.length > 0) {
          setSelectedSessionId(sessions[0].session_id);
        } else {
          setSelectedSessionId(null);
          setMessages([]);
        }
        return;
      }
      const message =
        getErrorMessage(e, "セッション詳細の読み込みに失敗しました。");
      onChatError(message);
    }
  };

  // Submit answers sequentially so a partial failure surfaces instead of
  // silently leaving questions pending. Skip state updates when the selection
  // moved to another session mid-operation (its own detail load owns the UI).
  const handleSubmitWaitingAnswers = async (
    waiting: ActiveWaitingRun,
    answers: Record<string, { value: string; comment?: string }>,
  ) => {
    const opSessionId = selectedSessionId;
    const opHitlRunId = waiting.hitlRunId;
    try {
      for (const [qKey, ans] of Object.entries(answers)) {
        await submitHitlAnswer(opHitlRunId, qKey, ans.value, ans.comment);
      }
      if (selectedSessionIdRef.current !== opSessionId) return;
      // Switch to the resume-pending panel immediately so the answered
      // choices never linger as an empty card frame.
      setActiveWaitingRun({ hitlRunId: opHitlRunId, questions: [], hitlStatus: "ready_to_resume" });
      // Wait for HITL dispatch to settle before reloading; the active-run
      // restore then resubscribes the same run ID from the existing cursor.
      const settled = await waitForHitlSettled(opHitlRunId);
      if (selectedSessionIdRef.current !== opSessionId) return;
      if (settled) {
        setActiveWaitingRun((prev) =>
          prev && prev.hitlRunId === opHitlRunId
            ? { hitlRunId: opHitlRunId, questions: [], hitlStatus: settled.status }
            : prev,
        );
      }
      if (opSessionId) {
        await loadSessionDetail(opSessionId);
      }
    } catch (e: unknown) {
      if (selectedSessionIdRef.current !== opSessionId) return;
      onChatError(getErrorMessage(e, "回答の送信に失敗しました"));
    }
  };

  const handleCancelWaitingRun = async (waiting: ActiveWaitingRun) => {
    const opSessionId = selectedSessionId;
    try {
      await cancelHitlRun(waiting.hitlRunId);
      if (selectedSessionIdRef.current !== opSessionId) return;
      setActiveWaitingRun(null);
      if (opSessionId) {
        await loadSessionDetail(opSessionId);
      }
    } catch (e: unknown) {
      if (selectedSessionIdRef.current !== opSessionId) return;
      onChatError(getErrorMessage(e, "質問の取消に失敗しました"));
    }
  };

  const resetForEmptySession = () => {
    setMessages([]);
    setLoadedSessionId(null);
    setIsEphemeralSession(false);
  };

  // Session Actions
  const handleCreateSession = async (
    ephemeral: boolean = false,
    options?: { clearNotebookId?: boolean },
  ): Promise<string | null> => {
    if (!selectedAgentId) return null;
    onActionError(null);
    try {
      const res = await createAgentSession(
        selectedAgentId,
        ephemeral ? { ephemeral: true } : undefined,
      );
      // 一時会話は一覧 API に含まれないため、表示リストには加えない。
      if (!res.session.is_ephemeral) {
        setSessions((prev) => [res.session, ...prev]);
        // サーバー側も先頭に1件増えるため、次の追加読み込み位置を合わせる。
        sessionsOffsetRef.current += 1;
      } else {
        ephemeralSessionAgentsRef.current.set(res.session.session_id, selectedAgentId);
      }
      sessionAgentIdsRef.current.set(res.session.session_id, selectedAgentId);
      sessionObjectsRef.current.set(res.session.session_id, res.session);
      setIsEphemeralSession(!!res.session.is_ephemeral);
      setSelectedSessionId(res.session.session_id);
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set("session_id", res.session.session_id);
          if (options?.clearNotebookId) next.delete("notebook_id");
          return next;
        },
        { replace: true },
      );
      return res.session.session_id;
    } catch (e: unknown) {
      onActionError("セッション作成に失敗しました: " + (e instanceof Error ? e.message : String(e)));
      return null;
    }
  };

  const handleSelectSession = (
    sessionId: string,
    options?: { clearNotebookId?: boolean },
  ) => {
    setSelectedSessionId(sessionId);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("session_id", sessionId);
        if (options?.clearNotebookId) next.delete("notebook_id");
        return next;
      },
      { replace: true },
    );
  };

  const handleSelectSearchResult = (
    result: AgentMessageSearchResult,
    options?: { clearNotebookId?: boolean },
  ) => {
    const isCurrentSession =
      selectedSessionId === result.session_id && loadedSessionId === result.session_id;
    if (isCurrentSession) {
      closeMobileDrawer();
      messageElementRefs.current
        .get(result.message_id)
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }

    pendingSearchTargetRef.current = {
      sessionId: result.session_id,
      messageId: result.message_id,
    };
    sessionAgentIdsRef.current.set(result.session_id, result.agent_id);
    // The session list reloads when the agent changes. Reuse the existing
    // deep-link target so that reload cannot replace this search selection.
    pendingSessionIdRef.current =
      result.agent_id === selectedAgentId ? null : result.session_id;
    // Search origin is neither a deep link nor a storage restore; keep the
    // existing invalid-target handling (URL param cleanup).
    pendingSourceRef.current = null;
    setSelectedAgentId(result.agent_id);
    setSelectedSessionId(result.session_id);
    closeMobileDrawer();
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("session_id", result.session_id);
        if (options?.clearNotebookId) next.delete("notebook_id");
        return next;
      },
      { replace: true },
    );
  };

  const handleDeleteSessionConfirm = async () => {
    if (!sessionToDelete) return;
    const deletedId = sessionToDelete.session_id;
    const wasSelected = selectedSessionId === deletedId;
    onActionError(null);
    try {
      await deleteAgentSession(deletedId);
      removeAgentSendQueue(deletedId);
      // 一時会話の残渣を残さない：選択維持マップと全下書きを掃除する。
      // （通常会話のキー削除は no-op のため分岐しない）
      ephemeralSessionAgentsRef.current.delete(deletedId);
      sessionAgentIdsRef.current.delete(deletedId);
      removePromptDraftFor("agents", deletedId);
      removeAgentImageDraft(deletedId);
      removeAgentContextRefDraft(deletedId);
      if (readLastViewedSessionId() === deletedId) {
        clearLastViewedSessionId();
      }
      const remaining = sessions.filter((s) => s.session_id !== deletedId);
      setSessions((prev) => prev.filter((s) => s.session_id !== deletedId));
      // サーバー側の行が1件減るため、次の追加読み込み位置を詰める。
      sessionsOffsetRef.current = Math.max(0, sessionsOffsetRef.current - 1);
      setSessionToDelete(null);
      if (wasSelected) {
        const nextId = remaining.length > 0 ? remaining[0].session_id : null;
        setSelectedSessionId(nextId);
        if (nextId) {
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev);
              next.set("session_id", nextId);
              // 削除後の選択は Notebook 会話とは限らないため文脈を解除する。
              next.delete("notebook_id");
              return next;
            },
            { replace: true },
          );
        } else {
          setSearchParams(
            (prev) => {
              const next = new URLSearchParams(prev);
              next.delete("session_id");
              next.delete("notebook_id");
              return next;
            },
            { replace: true },
          );
        }
      }
    } catch (e: unknown) {
      onActionError("セッション削除に失敗しました: " + (e instanceof Error ? e.message : String(e)));
      setSessionToDelete(null);
    }
  };

  const handleOpenEditTitle = (session: AgentSession) => {
    setSessionToEditTitle(session);
    setEditTitleText(session.title);
    setEditTitleError(null);
    setActiveSessionMenuId(null);
  };

  const handleSaveSessionTitle = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sessionToEditTitle) return;
    const cleanTitle = editTitleText.trim();
    if (!cleanTitle) {
      setEditTitleError("会話タイトルを入力してください。");
      return;
    }
    setEditTitleError(null);
    try {
      const res = await updateAgentSession(sessionToEditTitle.session_id, {
        title: cleanTitle,
      });
      setSessions((prev) =>
        prev.map((s) => (s.session_id === res.session.session_id ? res.session : s))
      );
      setSessionToEditTitle(null);
      if (selectedAgentId) {
        await loadSessions(selectedAgentId);
      }
    } catch (err: unknown) {
      const message =
        getErrorMessage(err, "会話タイトルの更新に失敗しました。");
      setEditTitleError(message);
    }
  };

  const handleToggleSessionPin = async (session: AgentSession, e: React.MouseEvent) => {
    e.stopPropagation();
    onActionError(null);
    try {
      await updateAgentSession(session.session_id, { pinned: !session.pinned_at });
      if (selectedAgentId) {
        // 並び順が変わるため先頭ページから読み直す（offset/has_more も揃える）。
        await loadSessions(selectedAgentId);
      }
    } catch (err: unknown) {
      const message = getErrorMessage(err, "ピン留めの更新に失敗しました。");
      onActionError(message);
    }
  };

  useEffect(() => {
    const query = sessionSearchQuery.trim();
    if (!query) {
      setSessionSearchResults([]);
      setSessionSearchError(null);
      setIsSessionSearchLoading(false);
      return;
    }

    let cancelled = false;
    setIsSessionSearchLoading(true);
    setSessionSearchError(null);
    const timer = window.setTimeout(() => {
      void searchAgentMessages(query)
        .then((res) => {
          if (!cancelled) setSessionSearchResults(res.results);
        })
        .catch((error: unknown) => {
          if (!cancelled) {
            setSessionSearchResults([]);
            setSessionSearchError(
              getErrorMessage(error, "会話履歴の検索に失敗しました。"),
            );
          }
        })
        .finally(() => {
          if (!cancelled) setIsSessionSearchLoading(false);
        });
    }, 200);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [sessionSearchQuery]);

  useEffect(() => {
    const target = pendingSearchTargetRef.current;
    if (!target || loadedSessionId !== target.sessionId) return;

    const messageElement = messageElementRefs.current.get(target.messageId);
    if (!messageElement) return;
    messageElement.scrollIntoView({ behavior: "smooth", block: "center" });
    pendingSearchTargetRef.current = null;
  }, [loadedSessionId, messages]);

  return {
    sessions,
    setSessions,
    hasMoreSessions,
    isLoadingMoreSessions,
    loadMoreSessions,
    selectedSessionId,
    setSelectedSessionId,
    messages,
    setMessages,
    runs,
    setRuns,
    answerHistory,
    activeWaitingRun,
    setActiveWaitingRun,
    loadedSessionId,
    setLoadedSessionId,
    isEphemeralSession,
    sessionSearchQuery,
    setSessionSearchQuery,
    sessionSearchResults,
    isSessionSearchLoading,
    sessionSearchError,
    sessionToDelete,
    setSessionToDelete,
    activeSessionMenuId,
    setActiveSessionMenuId,
    sessionToEditTitle,
    setSessionToEditTitle,
    editTitleText,
    setEditTitleText,
    editTitleError,
    messageElementRefs,
    loadSessions,
    loadSessionDetail,
    handleAgentChanged,
    resetForEmptySession,
    handleSubmitWaitingAnswers,
    handleCancelWaitingRun,
    handleCreateSession,
    handleSelectSession,
    handleSelectSearchResult,
    handleDeleteSessionConfirm,
    handleOpenEditTitle,
    handleSaveSessionTitle,
    handleToggleSessionPin,
  };
}
