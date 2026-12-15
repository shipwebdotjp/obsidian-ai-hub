import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useLocation,
  useNavigate,
  useSearchParams,
  type SetURLSearchParams,
} from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { readPromptDraft, useSessionPromptDraft } from "../../hooks/useSessionPromptDraft";
import { AgentSidebar } from "./AgentSidebar";
import { AgentFormPanel } from "./AgentFormPanel";
import {
  AgentWorkspaceHeader,
  AutoSpeakToggle,
} from "./AgentWorkspaceHeader";
import { AgentMessageList } from "./AgentMessageList";
import { AgentChatInput } from "./AgentChatInput";
import { AgentModals } from "./AgentModals";
import { useAgentsCatalog } from "./useAgentsCatalog";
import { useAgentSessions } from "./useAgentSessions";
import SplitHandle from "../../components/SplitHandle";
import { usePaneResize } from "../../hooks/usePaneResize";
import {
  AGENT_HANDOFF_REFS_PARAM,
  ROUTES,
  agentNewChatPath,
} from "../../constants/routes";
import { getNotebook } from "../notebooks/notebookApi";
import { toNotebookSourceRef } from "../notebooks/notebookSourceRefs";
import type { NotebookSourceItem } from "../notebooks/types";
import { parseAgentHandoffRefsParam } from "./agentViewUtils";
import { useAgentChat } from "./useAgentChat";
import { useAgentVoiceInput } from "./useAgentVoiceInput";
import { useAgentTemplates } from "./useAgentTemplates";
import { useAgentsUiState } from "./useAgentsUiState";
import { loadAutoSpeak, saveAutoSpeak, shouldAutoPlayReply } from "./autoSpeak";
import { useMessageSpeech } from "./useMessageSpeech";
import { SentenceSplitter } from "./sentenceStream";

/** 埋め込み時にURLを更新しないためのno-op。 */
const noopSetSearchParams: SetURLSearchParams = () => {};

export type AgentChatWorkspaceProps =
  | { variant: "full" }
  | {
      /**
       * 埋め込みバリアント。セッション解決はマウント時に行うため、
       * `sessionId` を変える場合は呼び出し側で `key` による再マウントが必要。
       */
      variant: "embedded";
      sessionId: string;
      notebookId: string;
      notebookSources: NotebookSourceItem[] | undefined;
      notebookSourcesError: string | null;
    };

/** 埋め込み会話の読み込み中／読み込めなかった状態表示。 */
function EmbeddedChatStatus({
  unavailable,
  error,
}: {
  unavailable: boolean;
  error: string | null;
}) {
  return (
    <div
      data-testid="embedded-chat-unavailable"
      className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center text-sm text-slate-500"
    >
      <p>
        {unavailable ? "この会話を読み込めませんでした。" : "会話を読み込み中…"}
      </p>
      {unavailable && error && (
        <p className="text-xs text-rose-600">{error}</p>
      )}
    </div>
  );
}

/** Notebook 会話ペイン埋め込み用の小型ヘッダー。 */
function EmbeddedChatHeader({
  agentName,
  autoSpeakEnabled,
  autoSpeakAvailable,
  onToggleAutoSpeak,
}: {
  agentName: string;
  autoSpeakEnabled: boolean;
  autoSpeakAvailable: boolean;
  onToggleAutoSpeak: () => void;
}) {
  return (
    <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2">
      <span className="min-w-0 truncate text-sm font-semibold text-slate-900">
        {agentName}
      </span>
      <AutoSpeakToggle
        compact
        enabled={autoSpeakEnabled}
        available={autoSpeakAvailable}
        onToggle={onToggleAutoSpeak}
      />
    </div>
  );
}

/**
 * エージェント会話のワークスペース。
 * full は `/agents` 画面全体、embedded は Notebook 会話ペインへの埋め込み
 * （サイドバー・フォーム・モーダル・URLパラメータ処理なし）。
 */
function AgentChatWorkspace(props: AgentChatWorkspaceProps) {
  const isEmbedded = props.variant === "embedded";
  const embeddedSessionId =
    props.variant === "embedded" ? props.sessionId : null;
  const embeddedNotebookId =
    props.variant === "embedded" ? props.notebookId : null;
  const embeddedNotebookSources =
    props.variant === "embedded" ? props.notebookSources : undefined;
  const embeddedNotebookSourcesError =
    props.variant === "embedded" ? props.notebookSourcesError : null;
  const [searchParams, realSetSearchParams] = useSearchParams();
  const setSearchParams = isEmbedded
    ? noopSetSearchParams
    : realSetSearchParams;
  const location = useLocation();
  const navigate = useNavigate();
  const sessionIdParam = isEmbedded
    ? embeddedSessionId
    : searchParams.get("session_id");
  const promptParam = isEmbedded ? null : searchParams.get("prompt");
  const refsParam = isEmbedded
    ? null
    : searchParams.get(AGENT_HANDOFF_REFS_PARAM);
  // Notebook 会話の入口は notebook_id を付けてくる。資料チップの候補に使う。
  const notebookIdParam = isEmbedded
    ? embeddedNotebookId
    : searchParams.get("notebook_id");
  // 資料チップは、Notebook 画面から開いた会話（notebook_id + session_id）だけで有効。
  const notebookContextActive = Boolean(notebookIdParam && sessionIdParam);
  const pendingHandoffRedirect = Boolean(refsParam) && !sessionIdParam;
  const [actionError, setActionError] = useState<string | null>(null);
  const [chatError, setChatError] = useState<string | null>(null);
  const [notebookSources, setNotebookSources] = useState<
    NotebookSourceItem[] | undefined
  >(undefined);
  const [notebookSourcesError, setNotebookSourcesError] = useState<
    string | null
  >(null);
  const [shortcutUrlCopied, setShortcutUrlCopied] = useState(false);
  // 「＋ 新しい会話」を一時会話として作成するトグル。
  const [ephemeralNew, setEphemeralNew] = useState(false);
  const shortcutUrlResetRef = useRef<number | null>(null);
  const focusChatInput = Boolean(
    (location.state as { focusChatInput?: boolean } | null)?.focusChatInput,
  );

  // Holds the session_id to honor after sessions are loaded for the resolved agent.
  // Cleared after consumption so subsequent agent switches do not re-select it.
  const pendingSessionIdRef = useRef<string | null>(null);
  // Origin of the pending session_id: deep links use the URL param, storage
  // restores use localStorage. Invalid IDs are handled per origin (URL param
  // removal vs. stored value erasure) so the two causes are never confused.
  const pendingSourceRef = useRef<"deeplink" | "storage" | null>(null);
  // Storage-restore target until its detail load settles. Used to erase an
  // unrestorable stored value and fall back without touching normal selections.
  const storageRestoreIdRef = useRef<string | null>(null);
  // Async question-card operations must not leak into the newly selected
  // session after a switch; track the current selection in a ref.
  const selectedSessionIdRef = useRef<string | null>(null);
  // ?prompt=... の消費キー。同一セッションへの再適用を一度だけにする。
  const consumedPromptRef = useRef<string | null>(null);
  // ?refs=... の消費キー。同一セッションへの再適用を一度だけにする。
  const consumedRefParamRef = useRef<string | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);
  // Vault ピッカーを開く前のパレット破棄状態。閉じる時に復元する。
  const paletteDismissedBeforePickerRef = useRef(false);

  const catalog = useAgentsCatalog({
    sessionIdParam,
    setSearchParams,
    pendingSessionIdRef,
    pendingSourceRef,
    storageRestoreIdRef,
    onActionError: setActionError,
    loadPromptTemplates: (...args) => templates.loadPromptTemplates(...args),
    onCreateFormOpened: () => templates.resetForCreate(),
  });

  const sessions = useAgentSessions({
    selectedAgentId: catalog.selectedAgentId,
    setSelectedAgentId: catalog.setSelectedAgentId,
    selectedSessionIdRef,
    onActionError: setActionError,
    onChatError: setChatError,
    setSearchParams,
    pendingSessionIdRef,
    pendingSourceRef,
    storageRestoreIdRef,
    closeMobileDrawer: () => ui.setLeftPaneOpen(false),
    // Notebook 会話を `/agents` の最終表示セッションとして記録しない。
    recordLastViewed: !isEmbedded,
  });

  useEffect(() => {
    selectedSessionIdRef.current = sessions.selectedSessionId;
  }, [sessions.selectedSessionId]);

  useEffect(() => {
    setShortcutUrlCopied(false);
    if (shortcutUrlResetRef.current !== null) {
      window.clearTimeout(shortcutUrlResetRef.current);
      shortcutUrlResetRef.current = null;
    }
  }, [catalog.selectedAgentId]);

  useEffect(() => {
    return () => {
      if (shortcutUrlResetRef.current !== null) {
        window.clearTimeout(shortcutUrlResetRef.current);
        shortcutUrlResetRef.current = null;
      }
    };
  }, []);

  // Chat stream state
  // プロンプト下書きはセッションごとに sessionStorage へデバウンス保存・復元する。
  // 保存対象は入力テキストのみ（添付画像・APIキー等の秘密情報は含めない）。
  const {
    draft: inputText,
    setDraft: setInputText,
    setLocalDraft: setPromptInputLocal,
    saveDraftFor: savePromptDraftFor,
    removeDraftFor: removePromptDraftFor,
  } = useSessionPromptDraft(
    "agents",
    sessions.selectedSessionId,
    undefined,
    !sessions.isEphemeralSession,
  );

  // ?prompt=... があれば、確定済みセッションの入力欄へ一度だけ流し込む。
  // 自動送信はしない。既存の入力・保存済み下書きは上書きしない。
  // 消費後はクエリから除去し、履歴や共有 URL に残さない。
  useEffect(() => {
    if (!promptParam) return;
    const sid = sessions.selectedSessionId;
    if (!sid || sessions.loadedSessionId !== sid) return;
    const key = `${sid}\u0000${promptParam}`;
    if (consumedPromptRef.current !== key) {
      consumedPromptRef.current = key;
      if (inputText === "" && readPromptDraft("agents", sid) === "") {
        setInputText(promptParam);
      }
    }
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("prompt");
        return next;
      },
      { replace: true },
    );
  }, [
    promptParam,
    sessions.selectedSessionId,
    sessions.loadedSessionId,
    inputText,
    setInputText,
    setSearchParams,
  ]);

  // ?ephemeral= は作成時の指定であり、セッション行が正本のため URL から除去する。
  useEffect(() => {
    if (!searchParams.has("ephemeral")) return;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("ephemeral");
        return next;
      },
      { replace: true },
    );
  }, [searchParams, setSearchParams]);

  // Notebook 会話の資料チップ候補。Notebook 詳細（資料一覧）を正本にする。
  // 埋め込み時は親が資料一覧をそのまま渡すため、再取得しない。
  useEffect(() => {
    if (isEmbedded) return;
    if (!notebookIdParam) {
      setNotebookSources(undefined);
      setNotebookSourcesError(null);
      return;
    }
    let cancelled = false;
    // 別 Notebook へ切り替えた瞬間に前の資料名を出さない。
    setNotebookSources(undefined);
    setNotebookSourcesError(null);
    getNotebook(notebookIdParam)
      .then((res) => {
        if (cancelled) return;
        setNotebookSources(res.sources);
        setNotebookSourcesError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setNotebookSources([]);
        setNotebookSourcesError(
          err instanceof Error && err.message
            ? err.message
            : "Notebookの資料一覧を取得できませんでした。",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [notebookIdParam, isEmbedded]);

  const speech = useMessageSpeech();

  // --- 応答の自動読み上げ（P0） ---
  // 設定はセッション単位のブラウザ設定。音声入力由来のRunはトグルに関係なく読む。
  const [autoSpeakEnabled, setAutoSpeakEnabled] = useState(false);
  useEffect(() => {
    setAutoSpeakEnabled(loadAutoSpeak(sessions.selectedSessionId));
  }, [sessions.selectedSessionId]);
  const autoSpeakRef = useRef(false);
  autoSpeakRef.current = autoSpeakEnabled;
  // 録音・文字起こし中は自動読み上げを試さない（マイクへの回り込みと競合を避ける）。
  const voiceBusyRef = useRef(false);
  const splitter = useMemo(() => new SentenceSplitter(), []);
  const progressiveRef = useRef<{ sessionId: string; runId: string } | null>(null);

  const shouldAutoSpeak = useCallback(
    (sessionId: string, voiceOrigin: boolean) =>
      shouldAutoPlayReply({
        toggleEnabled: autoSpeakRef.current,
        voiceOrigin,
        sameSession: selectedSessionIdRef.current === sessionId,
        tabVisible:
          typeof document === "undefined" ||
          document.visibilityState === "visible",
        recording: voiceBusyRef.current,
      }),
    [],
  );

  const handleAssistantStart = useCallback(
    (info: { sessionId: string; runId: string; voiceOrigin: boolean }) => {
      // A new run ends whatever was playing (message or previous reply).
      speech.stop();
      splitter.reset();
      progressiveRef.current = null;
      if (!shouldAutoSpeak(info.sessionId, info.voiceOrigin)) return;
      if (!speech.startStreaming(info.sessionId)) return;
      progressiveRef.current = { sessionId: info.sessionId, runId: info.runId };
    },
    [shouldAutoSpeak, splitter, speech.startStreaming, speech.stop],
  );

  const handleAssistantDelta = useCallback(
    (delta: string, sessionId: string, runId: string) => {
      const progressive = progressiveRef.current;
      if (
        !progressive ||
        progressive.sessionId !== sessionId ||
        progressive.runId !== runId
      ) {
        return;
      }
      for (const candidate of splitter.push(delta)) {
        speech.enqueueSegment(candidate);
      }
    },
    [splitter, speech.enqueueSegment],
  );

  const handleAssistantStopped = useCallback(() => {
    if (!progressiveRef.current) return;
    progressiveRef.current = null;
    splitter.reset();
    speech.stop();
  }, [splitter, speech.stop]);

  const handleAssistantDone = useCallback(
    (info: {
      sessionId: string;
      messageId: string;
      runId: string;
      voiceOrigin: boolean;
    }) => {
      const progressive = progressiveRef.current;
      if (
        progressive &&
        progressive.sessionId === info.sessionId &&
        progressive.runId === info.runId
      ) {
        // Progressive playback owns this reply; suppress the done-time start.
        progressiveRef.current = null;
        for (const candidate of splitter.flush()) {
          speech.enqueueSegment(candidate);
        }
        speech.finishStreaming(info.messageId);
        return;
      }
      if (!shouldAutoSpeak(info.sessionId, info.voiceOrigin)) return;
      // Never interrupts other audio; once per message (see playIfIdle).
      speech.playIfIdle(info.sessionId, info.messageId);
    },
    [
      shouldAutoSpeak,
      splitter,
      speech.enqueueSegment,
      speech.finishStreaming,
      speech.playIfIdle,
    ],
  );

  const handleToggleAutoSpeak = useCallback(() => {
    const sessionId = sessions.selectedSessionId;
    if (!sessionId) return;
    // Derive from the in-memory value: when storage is unavailable the write is
    // a no-op, and reading it back would pin the toggle to its current value.
    const next = !autoSpeakRef.current;
    saveAutoSpeak(sessionId, next);
    setAutoSpeakEnabled(next);
  }, [sessions.selectedSessionId]);

  const chat = useAgentChat({
    selectedSessionId: sessions.selectedSessionId,
    selectedAgentId: catalog.selectedAgentId,
    activeAgent: catalog.activeAgent,
    onChatError: setChatError,
    loadSessions: sessions.loadSessions,
    loadSessionDetail: sessions.loadSessionDetail,
    messages: sessions.messages,
    setMessages: sessions.setMessages,
    runs: sessions.runs,
    loadedSessionId: sessions.loadedSessionId,
    activeWaitingRun: sessions.activeWaitingRun,
    setActiveWaitingRun: sessions.setActiveWaitingRun,
    setSessions: sessions.setSessions,
    inputText,
    savePromptDraftFor,
    setPromptInputLocal,
    removePromptDraftFor,
    imageInputRef,
    persistDrafts: !sessions.isEphemeralSession,
    onAssistantDone: handleAssistantDone,
    onAssistantStart: handleAssistantStart,
    onAssistantDelta: handleAssistantDelta,
    onAssistantStopped: handleAssistantStopped,
  });

  // 録音停止で即送信する。失敗しても composer の内容は変更されない。
  const voice = useAgentVoiceInput({
    sessionId: sessions.selectedSessionId,
    onTranscript: chat.submitVoiceTranscript,
    onError: setChatError,
    // 録音開始前に再生を止め、スピーカー音がマイクに入らないようにする。
    onRecordingStart: speech.stop,
  });
  voiceBusyRef.current = voice.status !== "idle";

  const templates = useAgentTemplates({
    selectedSessionIdRef,
    setSelectedSkill: chat.setSelectedSkill,
    setInputText,
    selectedAgentId: catalog.selectedAgentId,
    activeAgent: catalog.activeAgent,
    isCreatingAgent: catalog.isCreatingAgent,
    isEditingAgent: catalog.isEditingAgent,
    selectedSessionId: sessions.selectedSessionId,
    isStreaming: chat.isStreaming,
    inputText,
  });

  const ui = useAgentsUiState({
    messages: sessions.messages,
    streamingText: chat.streamingText,
    streamingToolCalls: chat.streamingToolCalls,
    streamingPhase: chat.streamingPhase,
    streamingIteration: chat.streamingIteration,
    activeWaitingRun: sessions.activeWaitingRun,
    activeSessionMenuId: sessions.activeSessionMenuId,
    setActiveSessionMenuId: sessions.setActiveSessionMenuId,
    setAgentToDelete: catalog.setAgentToDelete,
    setSessionToDelete: sessions.setSessionToDelete,
    setSessionToEditTitle: sessions.setSessionToEditTitle,
    agentToDelete: catalog.agentToDelete,
    sessionToDelete: sessions.sessionToDelete,
    sessionToEditTitle: sessions.sessionToEditTitle,
    isFormOpen: catalog.isCreatingAgent || catalog.isEditingAgent,
    onCloseForm: catalog.closeAgentForm,
  });

  // 引き継ぎ元が refs だけを渡してきた場合は、最後の会話を開かずに
  // エージェント選択画面へ委ねる。session_id 付きは「その会話へ足す」
  // 明示的な指定として、下の参照適用に回す。
  useEffect(() => {
    if (!pendingHandoffRedirect || !refsParam) return;
    const params = new URLSearchParams({ [AGENT_HANDOFF_REFS_PARAM]: refsParam });
    if (promptParam) params.set("prompt", promptParam);
    navigate(`${ROUTES.AGENT_HANDOFF}?${params.toString()}`, { replace: true });
  }, [pendingHandoffRedirect, refsParam, promptParam, navigate]);

  // Load sessions when selected agent changes
  // ?refs=... があれば、確定済みセッションの参照チップへ一度だけ流し込む。
  // 自動送信はしない。既存チップは上書きせず、上限を超える場合は追加しない。
  // 消費後はクエリから除去し、履歴や共有 URL に残さない。不正なクエリも無視して除去する。
  useEffect(() => {
    if (!refsParam || !sessionIdParam) return;
    const sid = sessions.selectedSessionId;
    if (!sid || sid !== sessionIdParam || sessions.loadedSessionId !== sid) return;
    const parsed = parseAgentHandoffRefsParam(refsParam);
    const key = `${sid}\u0000${refsParam}`;
    if (consumedRefParamRef.current !== key) {
      consumedRefParamRef.current = key;
      if (parsed) {
        chat.handleAddContextRefs(parsed);
      }
    }
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete(AGENT_HANDOFF_REFS_PARAM);
        return next;
      },
      { replace: true },
    );
  }, [
    refsParam,
    sessionIdParam,
    sessions.selectedSessionId,
    sessions.loadedSessionId,
    chat.handleAddContextRefs,
    setSearchParams,
  ]);

  useEffect(() => {
    chat.abortSubscriptionAndReset();
    void sessions.handleAgentChanged(catalog.selectedAgentId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalog.selectedAgentId]);

  // Load session detail messages when session changes
  // Subscription-only abort: switching sessions never cancels the run.
  useEffect(() => {
    chat.abortSubscriptionAndReset();

    if (!sessions.selectedSessionId) {
      sessions.resetForEmptySession();
      setInputText("");
      if (imageInputRef.current) {
        imageInputRef.current.value = "";
      }
      templates.syncForSession(null);
      return;
    }
    sessions.setLoadedSessionId(null);
    void sessions.loadSessionDetail(sessions.selectedSessionId);
    chat.setHitlLinks([]);
    // 入力テキスト・添付画像の下書きは各 hook がセッション切替時に復元する。
    if (imageInputRef.current) {
      imageInputRef.current.value = "";
    }
    templates.syncForSession(sessions.selectedSessionId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessions.selectedSessionId]);

  const clearNotebookSources = useCallback(() => {
    setNotebookSources(undefined);
  }, []);

  const handleSelectAgentRow = (agentId: string) => {
    catalog.selectAgent(agentId);
    ui.setLeftPaneOpen(false);
    // Switching agents invalidates the current session; clear the URL param.
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("session_id");
        next.delete("notebook_id");
        return next;
      },
      { replace: true },
    );
    clearNotebookSources();
  };

  const handleSelectSession = (sessionId: string) => {
    // 別セッションへ移ったら Notebook の資料候補は解除する（Notebook 境界を守る）。
    const switching = sessionId !== sessions.selectedSessionId;
    if (switching) clearNotebookSources();
    sessions.handleSelectSession(sessionId, { clearNotebookId: switching });
    ui.setLeftPaneOpen(false);
  };

  const handleSelectSearchResult = (result: Parameters<
    typeof sessions.handleSelectSearchResult
  >[0]) => {
    // 同一セッション内のヒットは選択も URL も変わらないため、資料候補を消さない。
    const switching = result.session_id !== sessions.selectedSessionId;
    if (switching) clearNotebookSources();
    sessions.handleSelectSearchResult(result, { clearNotebookId: switching });
  };

  // 「＋ 新しい会話」ボタンからの作成成功後は、読み込み完了時に入力欄へフォーカスする。
  // ref ではなく state で保持し、設定時に確実に再レンダーを起こす。
  const [focusAfterCreate, setFocusAfterCreate] = useState(false);
  const handleCreateSessionAndFocus = () => {
    void sessions
      .handleCreateSession(ephemeralNew, { clearNotebookId: true })
      .then((createdId) => {
        if (createdId) {
          // 新規会話は Notebook 所属ではないため、資料候補の文脈を引き継がない。
          clearNotebookSources();
          setFocusAfterCreate(true);
          // 一時指定は作成時にのみ適用し、次回作成への持ち越しはしない。
          setEphemeralNew(false);
        }
      });
  };

  // 一時会話の終了ボタン：確認モーダルを経て削除する。本文は表示しない。
  const handleEndEphemeralSession = () => {
    const sid = sessions.selectedSessionId;
    if (!sid || !activeAgent) return;
    const now = new Date().toISOString();
    sessions.setSessionToDelete({
      session_id: sid,
      agent_id: activeAgent.agent_id,
      title: "一時会話",
      created_at: now,
      updated_at: now,
    });
  };

  const handleOpenEditForm = (agent: Parameters<typeof catalog.handleOpenEditForm>[0]) => {
    catalog.handleOpenEditForm(agent);
    templates.resetForEdit();
  };

  const handleCopyShortcutUrl = async (agentId: string) => {
    setActionError(null);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("clipboard unavailable");
      }
      await navigator.clipboard.writeText(
        new URL(agentNewChatPath(agentId), window.location.origin).toString(),
      );
      setShortcutUrlCopied(true);
      if (shortcutUrlResetRef.current !== null) {
        window.clearTimeout(shortcutUrlResetRef.current);
      }
      shortcutUrlResetRef.current = window.setTimeout(() => {
        setShortcutUrlCopied(false);
        shortcutUrlResetRef.current = null;
      }, 2000);
    } catch (error) {
      console.error("Failed to copy agent shortcut URL:", error);
      setShortcutUrlCopied(false);
      setActionError("ショートカットURLのコピーに失敗しました。");
    }
  };

  const handleAutoFocusComplete = () => {
    setFocusAfterCreate(false);
    if (isEmbedded) return;
    navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  };

  const { activeAgent } = catalog;
  const isFormOpen = catalog.isCreatingAgent || catalog.isEditingAgent;

  let chatNotebookSourcesForMessages: NotebookSourceItem[] | undefined;
  let chatNotebookSourcesForInput: NotebookSourceItem[] | undefined;
  let chatNotebookSourcesError: string | null = null;
  if (isEmbedded) {
    chatNotebookSourcesForMessages = embeddedNotebookSources;
    chatNotebookSourcesForInput = embeddedNotebookSources;
    chatNotebookSourcesError = embeddedNotebookSourcesError;
  } else if (notebookContextActive) {
    chatNotebookSourcesForInput = notebookSources;
    chatNotebookSourcesError = notebookSourcesError;
    if (!notebookSourcesError) {
      chatNotebookSourcesForMessages = notebookSources;
    }
  }
  // 埋め込みで指定セッションと別のセッションが解決された場合は、誤った会話を表示しない。
  // 詳細ロード完了前でも選択がずれた時点で気づけるよう、選択中セッションも見る。
  const embeddedMismatch =
    isEmbedded &&
    ((sessions.selectedSessionId !== null &&
      sessions.selectedSessionId !== embeddedSessionId) ||
      (sessions.loadedSessionId !== null &&
        sessions.loadedSessionId !== embeddedSessionId));
  // 指定セッションの詳細が揃うまでは、会話UIを見せず読み込み中／失敗として扱う。
  const embeddedNotReady =
    isEmbedded && sessions.loadedSessionId !== embeddedSessionId;
  const embeddedUnavailable =
    embeddedMismatch ||
    (embeddedNotReady && (!!chatError || !!actionError));
  const embeddedResolving = isEmbedded && catalog.isLoadingAgents;

  const { containerRef, paneRef, containerStyle, isDragging, handleProps } = usePaneResize({
    defaultSize: "16rem",
    minSize: 220,
    minOther: 400,
    storageKey: "agents",
  });

  if (pendingHandoffRedirect) {
    return (
      <div className="flex h-full items-center justify-center bg-slate-50 text-sm text-slate-500">
        エージェント選択画面へ移動中…
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      style={containerStyle}
      className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50 lg:flex-row"
    >
      {!isEmbedded && (
      <>
      <AgentSidebar
        desktopPaneRef={paneRef}
        agents={catalog.agents}
        selectedAgentId={catalog.selectedAgentId}
        isCreatingAgent={catalog.isCreatingAgent}
        isEditingAgent={catalog.isEditingAgent}
        actionError={actionError}
        onOpenCreateForm={catalog.handleOpenCreateForm}
        onSelectAgentRow={handleSelectAgentRow}
        onToggleAgentPin={catalog.handleToggleAgentPin}
        sessions={sessions.sessions}
        hasMoreSessions={sessions.hasMoreSessions}
        isLoadingMoreSessions={sessions.isLoadingMoreSessions}
        onLoadMoreSessions={() => {
          if (catalog.selectedAgentId) {
            void sessions.loadMoreSessions(catalog.selectedAgentId);
          }
        }}
        selectedSessionId={sessions.selectedSessionId}
        onSelectSession={handleSelectSession}
        onCreateSession={handleCreateSessionAndFocus}
        ephemeralNew={ephemeralNew}
        onEphemeralNewChange={setEphemeralNew}
        sessionSearchQuery={sessions.sessionSearchQuery}
        onSessionSearchQueryChange={sessions.setSessionSearchQuery}
        sessionSearchResults={sessions.sessionSearchResults}
        isSessionSearchLoading={sessions.isSessionSearchLoading}
        sessionSearchError={sessions.sessionSearchError}
        onSelectSearchResult={handleSelectSearchResult}
        activeSessionMenuId={sessions.activeSessionMenuId}
        onToggleSessionMenu={(id) =>
          sessions.setActiveSessionMenuId((current) => (current === id ? null : id))
        }
        onToggleSessionPin={(s, e) => {
          sessions.setActiveSessionMenuId(null);
          sessions.handleToggleSessionPin(s, e);
        }}
        onOpenEditTitle={sessions.handleOpenEditTitle}
        onDeleteSessionTarget={(s) => {
          sessions.setActiveSessionMenuId(null);
          sessions.setSessionToDelete(s);
        }}
        leftPaneOpen={ui.leftPaneOpen}
        onCloseDrawer={() => ui.setLeftPaneOpen(false)}
        mobileDrawerCloseRef={ui.mobileDrawerCloseRef}
        mobileDrawerRef={ui.mobileDrawerRef}
        leftPaneCollapsed={ui.leftPaneCollapsed}
        onCollapsePane={() => ui.setLeftPaneCollapsed(true)}
      />

      {!ui.leftPaneCollapsed && (
        <SplitHandle handleProps={handleProps} isDragging={isDragging} />
      )}
      </>
      )}

      {/* Main Content Area */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        {!isEmbedded && isFormOpen ? (
          /* Agent Create / Edit Form */
          <AgentFormPanel
            isCreatingAgent={catalog.isCreatingAgent}
            isEditingAgent={catalog.isEditingAgent}
            activeAgent={activeAgent}
            selectedAgentId={catalog.selectedAgentId}
            onDeleteAgentTarget={catalog.setAgentToDelete}
            onCloseForm={catalog.closeAgentForm}
            formError={catalog.formError}
            onSaveAgent={catalog.handleSaveAgent}
            formName={catalog.formName}
            onFormNameChange={catalog.setFormName}
            formPrompt={catalog.formPrompt}
            onFormPromptChange={catalog.setFormPrompt}
            formProvider={catalog.formProvider}
            onFormProviderChange={catalog.setFormProvider}
            formModel={catalog.formModel}
            onFormModelChange={catalog.setFormModel}
            isAdvancedOpen={catalog.isAdvancedOpen}
            onAdvancedOpenChange={catalog.setIsAdvancedOpen}
            formMaxTokens={catalog.formMaxTokens}
            onFormMaxTokensChange={catalog.setFormMaxTokens}
            formReasoningEffort={catalog.formReasoningEffort}
            onFormReasoningEffortChange={catalog.setFormReasoningEffort}
            availableTools={catalog.availableTools}
            formToolIds={catalog.formToolIds}
            onFormToolIdsChange={catalog.setFormToolIds}
            agents={catalog.agents}
            formDelegateAgentIds={catalog.formDelegateAgentIds}
            onFormDelegateAgentIdsChange={catalog.setFormDelegateAgentIds}
            formDefaultVaultIds={catalog.formDefaultVaultIds}
            onFormDefaultVaultIdsChange={catalog.setFormDefaultVaultIds}
            copiedAgentId={catalog.copiedAgentId}
            agentIdCopyError={catalog.agentIdCopyError}
            onCopyAgentId={catalog.handleCopyAgentId}
            promptTemplates={templates.promptTemplates}
            templateLoading={templates.templateLoading}
            templateError={templates.templateError}
            editingTemplateId={templates.editingTemplateId}
            onEditTemplate={templates.handleEditTemplate}
            onDeleteTemplate={templates.handleDeleteTemplate}
            onCreateOrUpdateTemplate={templates.handleCreateOrUpdateTemplate}
            templateFormName={templates.templateFormName}
            onTemplateFormNameChange={templates.setTemplateFormName}
            templateFormContent={templates.templateFormContent}
            onTemplateFormContentChange={templates.setTemplateFormContent}
            onCancelEditTemplate={() => {
              templates.setEditingTemplateId(null);
              templates.setTemplateFormName("");
              templates.setTemplateFormContent("");
              templates.setTemplateError(null);
            }}
          />
        ) : activeAgent ? (
          /* Active Agent Workspace */
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {embeddedNotReady || embeddedMismatch ? (
              <EmbeddedChatStatus
                unavailable={embeddedUnavailable}
                error={chatError || actionError}
              />
            ) : (
              <>
            {isEmbedded ? (
              <EmbeddedChatHeader
                agentName={activeAgent.name}
                autoSpeakEnabled={autoSpeakEnabled}
                autoSpeakAvailable={sessions.selectedSessionId !== null}
                onToggleAutoSpeak={handleToggleAutoSpeak}
              />
            ) : (
            <AgentWorkspaceHeader
              activeAgent={activeAgent}
              leftPaneCollapsed={ui.leftPaneCollapsed}
              onExpandPane={() => ui.setLeftPaneCollapsed(false)}
              mobileDrawerTriggerRef={ui.mobileDrawerTriggerRef}
              onOpenDrawer={() => ui.setLeftPaneOpen(true)}
              onOpenEditForm={handleOpenEditForm}
              onCopyShortcutUrl={handleCopyShortcutUrl}
              shortcutUrlCopied={shortcutUrlCopied}
              isEphemeralSession={sessions.isEphemeralSession}
              onEndEphemeralSession={handleEndEphemeralSession}
              autoSpeakEnabled={autoSpeakEnabled}
              autoSpeakAvailable={sessions.selectedSessionId !== null}
              onToggleAutoSpeak={handleToggleAutoSpeak}
            />
            )}

            {/* Chat Messages View */}
            <AgentMessageList
              messages={sessions.messages}
              isStreaming={chat.isStreaming}
              runs={sessions.runs}
              answerHistory={sessions.answerHistory}
              activeWaitingRun={sessions.activeWaitingRun}
              streamingToolCalls={chat.streamingToolCalls}
              displayedStreamingPhase={chat.displayedStreamingPhase}
              streamingIteration={chat.streamingIteration}
              streamingText={chat.streamingText}
              hitlLinks={chat.hitlLinks}
              chatError={chatError}
              copiedMessageId={chat.copiedMessageId}
              onCopyMessage={chat.handleCopyMessage}
              onSubmitWaitingAnswers={sessions.handleSubmitWaitingAnswers}
              onCancelWaitingRun={sessions.handleCancelWaitingRun}
              queuedMessages={chat.queuedMessages}
              onRemoveQueuedMessage={chat.handleRemoveQueuedMessage}
              onRetryQueuedMessage={chat.handleRetryQueuedMessage}
              messageRefs={sessions.messageElementRefs}
              messagesEndRef={ui.messagesEndRef}
              onStopStreaming={handleAssistantStopped}
              notebookSources={chatNotebookSourcesForMessages}
            />

            {/* Input Footer */}
            <AgentChatInput
              inputText={inputText}
              onInputTextChange={setInputText}
              isStreaming={chat.isStreaming}
              queuedCount={chat.queuedMessages.length}
              selectedSessionId={sessions.selectedSessionId}
              activeAgent={activeAgent}
              isDragOver={chat.isDragOver}
              pendingAttachments={chat.pendingAttachments}
              onRemoveAttachment={chat.handleRemoveAttachment}
              pendingContextRefs={chat.pendingContextRefs}
              onRemoveContextRef={chat.handleRemoveContextRef}
              onToggleContextRef={chat.handleToggleContextRef}
              vaultPickerOpen={chat.vaultPickerOpen}
              onOpenVaultPicker={() => {
                paletteDismissedBeforePickerRef.current =
                  templates.isCommandPaletteDismissed;
                templates.setIsCommandPaletteDismissed(true);
                chat.setNotebookPickerOpen(false);
                chat.setVaultPickerOpen(true);
              }}
              onCloseVaultPicker={() => {
                chat.setVaultPickerOpen(false);
                templates.setIsCommandPaletteDismissed(
                  paletteDismissedBeforePickerRef.current,
                );
              }}
              notebookSources={chatNotebookSourcesForInput}
              notebookSourcesError={chatNotebookSourcesError}
              notebookPickerOpen={chat.notebookPickerOpen}
              onOpenNotebookPicker={() => {
                paletteDismissedBeforePickerRef.current =
                  templates.isCommandPaletteDismissed;
                templates.setIsCommandPaletteDismissed(true);
                chat.setVaultPickerOpen(false);
                chat.setNotebookPickerOpen(true);
              }}
              onCloseNotebookPicker={() => {
                chat.setNotebookPickerOpen(false);
                templates.setIsCommandPaletteDismissed(
                  paletteDismissedBeforePickerRef.current,
                );
              }}
              onToggleNotebookSource={(source) =>
                chat.handleToggleNotebookSource(toNotebookSourceRef(source))
              }
              selectedSkill={chat.selectedSkill}
              onClearSkill={() => chat.setSelectedSkill(null)}
              isPaletteActive={templates.isPaletteActive}
              filteredCandidates={templates.filteredCandidates}
              skillCandidates={templates.skillCandidates}
              templateCandidates={templates.templateCandidates}
              paletteOrderedCandidates={templates.paletteOrderedCandidates}
              paletteSelectedIndex={templates.paletteSelectedIndex}
              onPaletteSelectedIndexChange={templates.setPaletteSelectedIndex}
              hasSkillsTool={templates.hasSkillsTool}
              onSelectCandidate={templates.handleSelectCandidate}
              onSelectTemplate={templates.handleSelectTemplate}
              plusMenuOpen={templates.plusMenuOpen}
              onTogglePlusMenu={() => {
                templates.setPlusMenuOpen((v) => !v);
                templates.setTemplateSelectorOpen(false);
              }}
              onOpenTemplateSelector={() => {
                templates.setTemplateSelectorOpen(true);
                templates.setPlusMenuOpen(false);
              }}
              templateSelectorOpen={templates.templateSelectorOpen}
              promptTemplates={templates.promptTemplates}
              attachmentReadsPending={chat.attachmentReadsPending}
              imageInputRef={imageInputRef}
              onClosePlusMenu={() => {
                templates.setPlusMenuOpen(false);
                templates.setTemplateSelectorOpen(false);
              }}
              onFilesSelected={chat.handleFilesSelected}
              onSend={chat.submitMessageViaRun}
              onCancelRun={() => void chat.handleCancelAgentRun()}
              voice={voice}
              onDismissPalette={() => templates.setIsCommandPaletteDismissed(true)}
              onPaste={chat.handleInputPaste}
              onFormDragOver={chat.handleFormDragOver}
              onFormDragLeave={chat.handleFormDragLeave}
              onFormDrop={chat.handleFormDrop}
              shouldAutoFocus={
                (focusChatInput || focusAfterCreate) &&
                sessions.selectedSessionId !== null &&
                sessions.loadedSessionId === sessions.selectedSessionId
              }
              onAutoFocusComplete={handleAutoFocusComplete}
            />
              </>
            )}
          </div>
        ) : isEmbedded ? (
          <EmbeddedChatStatus
            unavailable={!embeddedResolving}
            error={chatError || actionError}
          />
        ) : (
          /* Empty State */
          <div className="flex h-full flex-col items-center justify-center gap-3 text-xs text-slate-500">
            <p>左側のメニューからエージェントを選択するか、「＋ 新規作成」ボタンを押してください。</p>
            {ui.leftPaneCollapsed && (
              <button
                type="button"
                onClick={() => ui.setLeftPaneCollapsed(false)}
                className="hidden items-center gap-1 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 cursor-pointer lg:inline-flex"
                aria-label="サイドバーを展開"
              >
                <ChevronRight className="h-3.5 w-3.5" />
                エージェントを選択
              </button>
            )}
            <button
              type="button"
              onClick={() => ui.setLeftPaneOpen(true)}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 cursor-pointer lg:hidden"
            >
              エージェントを選択
            </button>
          </div>
        )}
      </div>

      {!isEmbedded && (
      <AgentModals
        agentToDelete={catalog.agentToDelete}
        onCloseDeleteAgent={() => catalog.setAgentToDelete(null)}
        onConfirmDeleteAgent={catalog.handleDeleteAgentConfirm}
        sessionToEditTitle={sessions.sessionToEditTitle}
        onCloseEditTitle={() => sessions.setSessionToEditTitle(null)}
        editTitleError={sessions.editTitleError}
        editTitleText={sessions.editTitleText}
        onEditTitleTextChange={sessions.setEditTitleText}
        onSaveSessionTitle={sessions.handleSaveSessionTitle}
        sessionToDelete={sessions.sessionToDelete}
        onCloseDeleteSession={() => sessions.setSessionToDelete(null)}
        onConfirmDeleteSession={sessions.handleDeleteSessionConfirm}
      />
      )}
    </div>
  );
}

// Notebook詳細ペインのリサイズ等で親が再描画されても、同一propsでは本体を再描画しない。
export default memo(AgentChatWorkspace);
