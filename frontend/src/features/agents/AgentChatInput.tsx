import { useEffect, useMemo, useRef, type MutableRefObject } from "react";
import {
  FileText,
  FolderSearch,
  Loader2,
  Mic,
  Paperclip,
  Plus,
  Quote,
  SendHorizontal,
  Square,
  X,
} from "lucide-react";
import type {
  Agent,
  AgentPromptTemplate,
  SlashCandidate,
  SlashInvocation,
} from "../../api/types";
import {
  getChatInputPlaceholder,
  isMobileSendButtonOnly,
  shouldSendOnEnter,
  useChatSendMode,
} from "../settings/chatSendMode";
import NotebookSourcePicker from "../notebooks/NotebookSourcePicker";
import {
  buildNotebookSourceIndex,
  describeContextRef,
  isSelectableNotebookSource,
} from "../notebooks/notebookSourceRefs";
import type { NotebookSourceItem } from "../notebooks/types";
import { AgentVaultFilePicker } from "./AgentVaultFilePicker";
import type { AgentVoiceInputControls, VoiceInputStatus } from "./useAgentVoiceInput";
import {
  AGENT_ATTACHMENT_ACCEPT,
  MAX_AGENT_ATTACHMENTS,
  MAX_AGENT_CONTEXT_REFS,
  MAX_AGENT_IMAGE_BYTES,
  isImageAttachment,
  type PendingAttachment,
  type PendingContextRef,
} from "./agentViewUtils";
import {
  DOCUMENT_UPLOAD_MAX_BYTES,
  DOCUMENT_UPLOAD_TEXT_MAX_BYTES,
} from "../../utils/documentFiles";

interface AgentChatInputProps {
  inputText: string;
  onInputTextChange: (text: string) => void;
  isStreaming: boolean;
  queuedCount: number;
  selectedSessionId: string | null;
  activeAgent: Agent | undefined;
  isDragOver: boolean;
  pendingAttachments: PendingAttachment[];
  onRemoveAttachment: (index: number) => void;
  pendingContextRefs: PendingContextRef[];
  onRemoveContextRef: (index: number) => void;
  onToggleContextRef: (path: string, vaultId?: string) => void;
  vaultPickerOpen: boolean;
  onOpenVaultPicker: () => void;
  onCloseVaultPicker: () => void;
  /** Notebook 会話のときだけ渡す。未指定なら資料ピッカーは出さない。 */
  notebookSources?: NotebookSourceItem[];
  notebookSourcesError?: string | null;
  notebookPickerOpen?: boolean;
  onOpenNotebookPicker?: () => void;
  onCloseNotebookPicker?: () => void;
  onToggleNotebookSource?: (source: NotebookSourceItem) => void;
  selectedSkill: SlashInvocation | null;
  onClearSkill: () => void;
  isPaletteActive: boolean;
  filteredCandidates: SlashCandidate[];
  skillCandidates: SlashCandidate[];
  templateCandidates: SlashCandidate[];
  paletteOrderedCandidates: SlashCandidate[];
  paletteSelectedIndex: number;
  onPaletteSelectedIndexChange: React.Dispatch<React.SetStateAction<number>>;
  hasSkillsTool: boolean;
  onSelectCandidate: (candidate: SlashCandidate) => void;
  onSelectTemplate: (content: string) => void;
  plusMenuOpen: boolean;
  onTogglePlusMenu: () => void;
  onOpenTemplateSelector: () => void;
  templateSelectorOpen: boolean;
  promptTemplates: AgentPromptTemplate[];
  attachmentReadsPending: number;
  imageInputRef: MutableRefObject<HTMLInputElement | null>;
  onClosePlusMenu: () => void;
  onFilesSelected: (files: FileList | File[] | null) => void;
  onSend: () => void;
  onCancelRun: () => void;
  voice: AgentVoiceInputControls;
  onDismissPalette: () => void;
  onPaste: (e: React.ClipboardEvent<HTMLTextAreaElement>) => void;
  onFormDragOver: (e: React.DragEvent<HTMLFormElement>) => void;
  onFormDragLeave: (e: React.DragEvent<HTMLFormElement>) => void;
  onFormDrop: (e: React.DragEvent<HTMLFormElement>) => void;
  shouldAutoFocus?: boolean;
  onAutoFocusComplete?: () => void;
}

function formatRecordingClock(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function renderVoiceIcon(status: VoiceInputStatus) {
  if (status === "requesting" || status === "transcribing") {
    return <Loader2 className="h-4 w-4 animate-spin" />;
  }
  if (status === "recording") return <Square className="h-3.5 w-3.5" />;
  return <Mic className="h-4 w-4" />;
}

function voiceButtonLabel(status: VoiceInputStatus): string {
  if (status === "recording") return "録音を停止して送信";
  if (status === "transcribing") return "文字起こしを中止";
  if (status === "requesting") return "録音の開始を中止";
  return "音声入力";
}

function voiceButtonTitle(status: VoiceInputStatus): string {
  if (status === "recording") return "停止して送信";
  if (status === "transcribing") return "中止";
  if (status === "requesting") return "中止";
  return "録音してそのまま送信";
}

/** チャット入力フッター（添付・スキルチップ・パレット・送信操作）。 */
export function AgentChatInput({
  inputText,
  onInputTextChange,
  isStreaming,
  queuedCount,
  selectedSessionId,
  activeAgent,
  isDragOver,
  pendingAttachments,
  onRemoveAttachment,
  pendingContextRefs,
  onRemoveContextRef,
  onToggleContextRef,
  vaultPickerOpen,
  onOpenVaultPicker,
  onCloseVaultPicker,
  notebookSources,
  notebookSourcesError,
  notebookPickerOpen = false,
  onOpenNotebookPicker,
  onCloseNotebookPicker,
  onToggleNotebookSource,
  selectedSkill,
  onClearSkill,
  isPaletteActive,
  filteredCandidates,
  skillCandidates,
  templateCandidates,
  paletteOrderedCandidates,
  paletteSelectedIndex,
  onPaletteSelectedIndexChange,
  hasSkillsTool,
  onSelectCandidate,
  onSelectTemplate,
  plusMenuOpen,
  onTogglePlusMenu,
  onOpenTemplateSelector,
  templateSelectorOpen,
  promptTemplates,
  attachmentReadsPending,
  imageInputRef,
  onClosePlusMenu,
  onFilesSelected,
  onSend,
  onCancelRun,
  voice,
  onDismissPalette,
  onPaste,
  onFormDragOver,
  onFormDragLeave,
  onFormDrop,
  shouldAutoFocus,
  onAutoFocusComplete,
}: AgentChatInputProps) {
  const [chatSendMode] = useChatSendMode();
  const chatInputRef = useRef<HTMLTextAreaElement>(null);
  const plusMenuRef = useRef<HTMLDivElement | null>(null);
  const vaultPickerRef = useRef<HTMLDivElement | null>(null);
  const notebookPickerRef = useRef<HTMLDivElement | null>(null);
  const notebookSourceIndex = useMemo(
    () => buildNotebookSourceIndex(notebookSources),
    [notebookSources],
  );
  // onAutoFocusComplete is an inline prop from AgentsPage; keep it in a ref so
  // the auto-focus effect does not re-run on every parent re-render.
  const onAutoFocusCompleteRef = useRef(onAutoFocusComplete);
  onAutoFocusCompleteRef.current = onAutoFocusComplete;

  const focusInputSoon = () => {
    setTimeout(() => {
      chatInputRef.current?.focus();
    }, 0);
  };

  const handleSelectCandidateAndFocus = (candidate: SlashCandidate) => {
    onSelectCandidate(candidate);
    focusInputSoon();
  };

  const handleSelectTemplateAndFocus = (content: string) => {
    onSelectTemplate(content);
    focusInputSoon();
  };

  const handleSendMessage = (e: React.FormEvent) => {
    e.preventDefault();
    if (voice.isBusy) return;
    void onSend();
  };

  // `@` を行頭または空白直後で打つと Vault 参照ピッカーを開く。
  // IME変換中・ペースト時は発火させない。`@` 自体は入力から取り除く。
  const handleTextareaChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const value = e.target.value;
    const caret = e.target.selectionStart ?? value.length;
    const nativeEvent = e.nativeEvent as InputEvent;
    const isFreshAtInsert =
      nativeEvent.inputType === "insertText" && nativeEvent.data === "@";
    const before = value.slice(0, caret);
    if (
      !vaultPickerOpen &&
      isFreshAtInsert &&
      !nativeEvent.isComposing &&
      /(^|\s)@$/.test(before)
    ) {
      onInputTextChange(value.slice(0, caret - 1) + value.slice(caret));
      onOpenVaultPicker();
      return;
    }
    onInputTextChange(value);
  };

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;

    if (isPaletteActive) {
      if (
        e.key === "Enter" &&
        (e.metaKey || e.ctrlKey) &&
        !isMobileSendButtonOnly()
      ) {
        e.preventDefault();
        if (!voice.isBusy) void onSend();
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (
          paletteOrderedCandidates.length > 0 &&
          paletteSelectedIndex >= 0 &&
          paletteSelectedIndex < paletteOrderedCandidates.length
        ) {
          handleSelectCandidateAndFocus(paletteOrderedCandidates[paletteSelectedIndex]);
        }
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (paletteOrderedCandidates.length > 0) {
          onPaletteSelectedIndexChange((prev) => (prev + 1) % paletteOrderedCandidates.length);
        }
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        if (paletteOrderedCandidates.length > 0) {
          onPaletteSelectedIndexChange(
            (prev) => (prev - 1 + paletteOrderedCandidates.length) % paletteOrderedCandidates.length,
          );
        }
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        onDismissPalette();
        return;
      }    }

    if (shouldSendOnEnter(e, chatSendMode)) {
      e.preventDefault();
      if (!voice.isBusy) void onSend();
    }
  };

  useEffect(() => {
    const el = chatInputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [inputText]);

  useEffect(() => {
    if (!shouldAutoFocus || !selectedSessionId) return;
    chatInputRef.current?.focus();
    onAutoFocusCompleteRef.current?.();
  }, [selectedSessionId, shouldAutoFocus]);

  // Close the plus menu and template selector when clicking outside of them.
  // onClosePlusMenu is an inline prop; keep it in a ref so the listener is
  // not re-subscribed on every parent render while the menu is open.
  const onClosePlusMenuRef = useRef(onClosePlusMenu);
  onClosePlusMenuRef.current = onClosePlusMenu;
  const onCloseVaultPickerRef = useRef(onCloseVaultPicker);
  onCloseVaultPickerRef.current = onCloseVaultPicker;
  const onCloseNotebookPickerRef = useRef(onCloseNotebookPicker);
  onCloseNotebookPickerRef.current = onCloseNotebookPicker;
  useEffect(() => {
    if (!plusMenuOpen && !templateSelectorOpen && !vaultPickerOpen && !notebookPickerOpen) return;
    const onClick = (e: MouseEvent) => {
      if (!(e.target instanceof Node)) return;
      if (plusMenuRef.current && !plusMenuRef.current.contains(e.target)) {
        onClosePlusMenuRef.current();
      }
      if (vaultPickerRef.current && !vaultPickerRef.current.contains(e.target)) {
        onCloseVaultPickerRef.current();
      }
      if (
        notebookPickerRef.current &&
        !notebookPickerRef.current.contains(e.target)
      ) {
        onCloseNotebookPickerRef.current?.();
      }
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [plusMenuOpen, templateSelectorOpen, vaultPickerOpen, notebookPickerOpen]);

  const inputPlaceholder = !selectedSessionId
    ? "左側の「＋ 新しい会話」をクリックして会話を開始してください"
    : getChatInputPlaceholder(chatSendMode);

  return (
    <form
      onSubmit={handleSendMessage}
      onDragEnter={onFormDragOver}
      onDragOver={onFormDragOver}
      onDragLeave={onFormDragLeave}
      onDrop={onFormDrop}
      className="border-t border-slate-200 bg-white p-3 flex flex-col gap-2 relative"
    >
      {isDragOver && (
        <div
          className="absolute inset-1 z-20 flex items-center justify-center rounded-lg border-2 border-dashed border-blue-600 bg-blue-600/10 pointer-events-none"
          data-testid="agent-drop-overlay"
        >
          <span className="rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white">
            ここにファイルをドロップ
          </span>
        </div>
      )}
      {pendingContextRefs.length > 0 && (
        <div className="flex flex-wrap gap-1.5" aria-label="送信前の参照コンテキスト">
          {pendingContextRefs.map((ref, index) => {
            const card = describeContextRef(ref, notebookSourceIndex);
            const isNotebookSource = ref.kind === "notebook_source";
            const display = isNotebookSource
              ? card.label
              : `[${card.detail ?? "main"}] ${card.label}`;
            return (
              <span
                key={`${card.key}-${index}`}
                className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-slate-800 py-1 pl-3 pr-1.5 text-xs text-white shadow-sm"
                data-testid={
                  isNotebookSource ? "notebook-source-chip" : "context-ref-chip"
                }
                data-notebook-source-id={
                  isNotebookSource ? ref.notebook_source_id : undefined
                }
                data-missing={card.missing || undefined}
              >
                {isNotebookSource ? (
                  <Quote className="h-3 w-3 shrink-0 text-slate-300" />
                ) : (
                  <FileText className="h-3 w-3 shrink-0 text-slate-300" />
                )}
                <span className="max-w-48 truncate font-mono" title={display}>
                  {display}
                </span>
                <button
                  type="button"
                  onClick={() => onRemoveContextRef(index)}
                  className="inline-flex h-4 w-4 shrink-0 cursor-pointer items-center justify-center rounded-full text-slate-300 hover:bg-slate-700 hover:text-white"
                  aria-label={
                    isNotebookSource
                      ? `${card.label} の参照を取り除く`
                      : `${ref.path} の参照を取り除く`
                  }
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            );
          })}
        </div>
      )}
      {pendingContextRefs.length >= MAX_AGENT_CONTEXT_REFS && (
        <p
          data-testid="context-ref-limit-notice"
          className="text-[11px] text-amber-600"
        >
          参照は最大{MAX_AGENT_CONTEXT_REFS}件までです。
        </p>
      )}
      {pendingAttachments.length > 0 && (
        <div
          className="flex flex-wrap gap-2 border border-slate-200 rounded-lg p-2 bg-slate-50/50"
          aria-label="送信前の添付ファイル"
        >
          {pendingAttachments.map((att, index) =>
            isImageAttachment(att) ? (
              <div
                key={`${att.name}-${index}`}
                className="relative h-16 w-16 rounded border border-slate-300 overflow-hidden bg-white"
              >
                <img
                  src={att.previewUrl}
                  alt={att.name}
                  className="h-full w-full object-cover"
                />
                <button
                  type="button"
                  onClick={() => onRemoveAttachment(index)}
                  className="absolute top-0 right-0 inline-flex h-4 w-4 items-center justify-center rounded-bl bg-slate-900/80 text-[10px] text-white hover:bg-slate-900 cursor-pointer"
                  aria-label={`${att.name} を取り除く`}
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            ) : (
              <div
                key={`${att.name}-${index}`}
                className="relative flex max-w-[14rem] items-center gap-1.5 rounded border border-slate-300 bg-white py-1 pl-2 pr-6 text-xs text-slate-700"
              >
                <FileText className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                <span className="truncate" title={att.name}>
                  {att.name}
                </span>
                <button
                  type="button"
                  onClick={() => onRemoveAttachment(index)}
                  className="absolute right-0 top-0 inline-flex h-4 w-4 items-center justify-center rounded-bl bg-slate-900/80 text-[10px] text-white hover:bg-slate-900 cursor-pointer"
                  aria-label={`${att.name} を取り除く`}
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            )
          )}
        </div>
      )}
      {/* Skill Chip directly above textarea */}
      {selectedSkill && (
        <div
          className="flex items-center gap-1.5 self-start rounded-full bg-slate-800 px-3 py-1 text-xs text-white shadow-sm"
          data-testid="skill-chip"
        >
          <span className="font-mono font-semibold">/{selectedSkill.name}</span>
          <button
            type="button"
            onClick={onClearSkill}
            className="ml-1 inline-flex h-4 w-4 items-center justify-center rounded-full hover:bg-slate-700 text-slate-300 hover:text-white cursor-pointer"
            aria-label="スキル選択を解除"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      )}

      {/* Command Palette directly above textarea */}
      {isPaletteActive && (
        <div
          data-testid="agent-command-palette"
          className="absolute bottom-full left-3 right-3 mb-2 max-h-64 overflow-y-auto rounded-lg border border-slate-200 bg-white shadow-lg z-20"
        >
          {filteredCandidates.length === 0 ? (
            <div className="p-3 text-center text-xs text-slate-400">
              該当する候補がありません
            </div>
          ) : (
            <div>
              {hasSkillsTool && skillCandidates.length > 0 && (
                <div>
                  <div className="bg-slate-50 px-3 py-1 text-[10px] font-semibold text-slate-500 uppercase tracking-wider border-b border-slate-100">
                    スキル
                  </div>
                  {skillCandidates.map((c) => {
                    const flatIndex = paletteOrderedCandidates.indexOf(c);
                    return (
                      <button
                        key={`skill-${c.name}`}
                        type="button"
                        onClick={() => handleSelectCandidateAndFocus(c)}
                        onMouseEnter={() => onPaletteSelectedIndexChange(flatIndex)}
                        className={`w-full text-left px-3 py-2 text-xs border-b border-slate-50 last:border-0 cursor-pointer ${
                          flatIndex === paletteSelectedIndex ? "bg-slate-100 font-medium" : "hover:bg-slate-50"
                        }`}
                      >
                        <div className="flex items-center gap-1.5 font-medium text-slate-800 truncate">
                          <span className="rounded bg-indigo-50 px-1 py-0.5 text-[10px] text-indigo-600 font-mono">/{c.name}</span>
                        </div>
                        <div className="text-[11px] text-slate-500 line-clamp-1 truncate">
                          {c.description}
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
              {templateCandidates.length > 0 && (
                <div>
                  <div className="bg-slate-50 px-3 py-1 text-[10px] font-semibold text-slate-500 uppercase tracking-wider border-b border-slate-100">
                    テンプレート
                  </div>
                  {templateCandidates.map((c) => {
                    const flatIndex = paletteOrderedCandidates.indexOf(c);
                    return (
                      <button
                        key={`template-${c.template_id || c.name}`}
                        type="button"
                        onClick={() => handleSelectCandidateAndFocus(c)}
                        onMouseEnter={() => onPaletteSelectedIndexChange(flatIndex)}
                        className={`w-full text-left px-3 py-2 text-xs border-b border-slate-50 last:border-0 cursor-pointer ${
                          flatIndex === paletteSelectedIndex ? "bg-slate-100 font-medium" : "hover:bg-slate-50"
                        }`}
                      >
                        <div className="font-medium text-slate-800 truncate">{c.name}</div>
                        <div className="text-[11px] text-slate-500 line-clamp-2 whitespace-pre-wrap break-words">
                          {c.description.length > 80 ? c.description.slice(0, 80) + "…" : c.description}
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {/* Progressive transcript while recording (best-effort preview). */}
      {voice.available && voice.status === "recording" && voice.partialText && (
        <p
          data-testid="agent-voice-partial"
          aria-live="polite"
          className="mb-1 line-clamp-2 text-[11px] leading-relaxed text-slate-500"
        >
          {voice.partialText}
        </p>
      )}
      {/* Row 1: textarea */}
      <textarea
        ref={chatInputRef}
        rows={1}
        value={inputText}
        onChange={handleTextareaChange}
        onKeyDown={handleInputKeyDown}
        onPaste={onPaste}
        disabled={!selectedSessionId}
        placeholder={inputPlaceholder}
        className="w-full resize-none rounded-lg border border-slate-300 p-2 text-xs leading-relaxed focus:border-slate-500 focus:outline-none disabled:bg-slate-100 disabled:opacity-50 disabled:cursor-not-allowed"
      />
      {vaultPickerOpen && selectedSessionId && (
        <div ref={vaultPickerRef}>
          <AgentVaultFilePicker
            selected={pendingContextRefs}
            onToggle={onToggleContextRef}
            onClose={onCloseVaultPicker}
          />
        </div>
      )}
      {notebookPickerOpen &&
        selectedSessionId &&
        notebookSources &&
        onToggleNotebookSource && (
          <div ref={notebookPickerRef}>
            <NotebookSourcePicker
              sources={notebookSources}
              error={notebookSourcesError}
              selected={pendingContextRefs}
              onToggle={onToggleNotebookSource}
              onClose={onCloseNotebookPicker ?? (() => {})}
            />
          </div>
        )}
      {/* Row 2: tools + model + send */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <div ref={plusMenuRef} className="relative">
            <button
              type="button"
              disabled={!activeAgent || !selectedSessionId}
              onClick={onTogglePlusMenu}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              aria-label="追加メニュー"
            >
              <Plus className="h-4 w-4" />
            </button>
            {plusMenuOpen && (
              <div className="absolute bottom-full left-0 mb-2 w-48 rounded-lg border border-slate-200 bg-white shadow-lg z-10 overflow-hidden">
                <button
                  type="button"
                  disabled={promptTemplates.length === 0}
                  onClick={onOpenTemplateSelector}
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <FileText className="h-3.5 w-3.5 text-slate-500" />
                  テンプレート
                </button>
                <button
                  type="button"
                  disabled={
                    !activeAgent ||
                    !selectedSessionId ||
                    pendingContextRefs.length >= MAX_AGENT_CONTEXT_REFS
                  }
                  onClick={() => {
                    onOpenVaultPicker();
                    onClosePlusMenu();
                  }}
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <FolderSearch className="h-3.5 w-3.5 text-slate-500" />
                  Vault ファイル
                  {pendingContextRefs.length > 0 && (
                    <span className="ml-auto text-[10px] text-slate-400">
                      {pendingContextRefs.length}/{MAX_AGENT_CONTEXT_REFS}
                    </span>
                  )}
                </button>
                {notebookSources !== undefined && (
                  <button
                    type="button"
                    disabled={
                      !activeAgent ||
                      !selectedSessionId ||
                      pendingContextRefs.length >= MAX_AGENT_CONTEXT_REFS
                    }
                    onClick={() => {
                      onOpenNotebookPicker?.();
                      onClosePlusMenu();
                    }}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <Quote className="h-3.5 w-3.5 text-slate-500" />
                    Notebook資料
                    {notebookSources.length > 0 && (
                      <span className="ml-auto text-[10px] text-slate-400">
                        {notebookSources.filter(isSelectableNotebookSource).length}件
                      </span>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  disabled={
                    !activeAgent ||
                    !selectedSessionId ||
                    attachmentReadsPending > 0 ||
                    pendingAttachments.length >= MAX_AGENT_ATTACHMENTS
                  }
                  onClick={() => {
                    imageInputRef.current?.click();
                    onClosePlusMenu();
                  }}
                  title={`画像（最大${Math.floor(MAX_AGENT_IMAGE_BYTES / (1024 * 1024))}MB）・TXT/Markdown（最大${Math.floor(DOCUMENT_UPLOAD_TEXT_MAX_BYTES / (1024 * 1024))}MB）・PDF/DOCX（最大${Math.floor(DOCUMENT_UPLOAD_MAX_BYTES / (1024 * 1024))}MB）`}
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <Paperclip className="h-3.5 w-3.5 text-slate-500" />
                  {attachmentReadsPending > 0 ? "読込中…" : "ファイルを添付"}
                </button>
              </div>
            )}
            {templateSelectorOpen && promptTemplates.length > 0 && (
              <div
                data-testid="agent-template-selector"
                className="absolute bottom-full left-0 mb-2 w-72 max-h-64 overflow-y-auto rounded-lg border border-slate-200 bg-white shadow-lg z-10"
              >
                <div className="p-2 border-b border-slate-100 text-[11px] font-medium text-slate-500">
                  登録済みテンプレート（選択で入力を置き換え）
                </div>
                {promptTemplates.map((t) => (
                  <button
                    key={t.template_id}
                    type="button"
                    onClick={() => handleSelectTemplateAndFocus(t.content)}
                    className="w-full text-left px-3 py-2 text-xs hover:bg-slate-50 border-b border-slate-50 last:border-0"
                  >
                    <div className="font-medium text-slate-800 truncate">{t.name}</div>
                    <div className="text-[11px] text-slate-500 line-clamp-2 whitespace-pre-wrap break-words">
                      {t.content.length > 80 ? t.content.slice(0, 80) + "…" : t.content}
                    </div>
                  </button>
                ))}
              </div>
            )}
            <input
              ref={imageInputRef}
              type="file"
              accept={AGENT_ATTACHMENT_ACCEPT}
              multiple
              data-testid="agent-attachment-input"
              className="hidden"
              onChange={(e) => {
                void onFilesSelected(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {activeAgent && (
            <span className="text-[11px] text-slate-400 truncate max-w-[12rem]">
              {activeAgent.model || activeAgent.provider || "既定"}
            </span>
          )}
        </div>
        {/* 送信まわりは右端に寄せ、マイクは送信ボタンの左隣に置く。 */}
        <div className="flex shrink-0 items-center gap-2">
          {queuedCount > 0 && (
            <span
              className="text-[11px] text-slate-500"
              data-testid="agent-queued-count"
            >
              待機 {queuedCount}件
            </span>
          )}
          {isStreaming && (
            <button
              type="button"
              onClick={onCancelRun}
              className="inline-flex h-8 items-center rounded-lg bg-rose-600 px-3 text-xs font-medium text-white hover:bg-rose-700 cursor-pointer"
              aria-label="実行をキャンセル"
            >
              キャンセル
            </button>
          )}
          {voice.available && voice.status === "recording" && (
            <>
              <span
                className="inline-flex items-center gap-1 text-[11px] font-medium text-rose-600 tabular-nums"
                data-testid="agent-voice-elapsed"
              >
                <span className="h-2 w-2 animate-pulse rounded-full bg-rose-600" />
                {formatRecordingClock(voice.elapsedSeconds)} /{" "}
                {formatRecordingClock(voice.maxDurationSeconds)}
              </span>
              <button
                type="button"
                onClick={voice.discard}
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 cursor-pointer"
                aria-label="録音を破棄"
              >
                <X className="h-4 w-4" />
              </button>
            </>
          )}
          {voice.available && (
            <button
              type="button"
              onClick={() => {
                if (voice.status === "idle") void voice.start();
                else if (voice.status === "recording") voice.stop();
                else voice.discard();
              }}
              disabled={!selectedSessionId}
              data-testid="agent-voice-button"
              aria-label={voiceButtonLabel(voice.status)}
              title={voiceButtonTitle(voice.status)}
              className={`inline-flex h-8 w-8 items-center justify-center rounded-lg disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer ${
                voice.status === "recording"
                  ? "bg-rose-600 text-white hover:bg-rose-700"
                  : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {renderVoiceIcon(voice.status)}
            </button>
          )}
          <button
            type="submit"
            disabled={
              voice.isBusy ||
              attachmentReadsPending > 0 ||
              (!inputText.trim() &&
                pendingAttachments.length === 0 &&
                pendingContextRefs.length === 0 &&
                !selectedSkill) ||
              !selectedSessionId
            }
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            aria-label="送信"
          >
            <SendHorizontal className="h-4 w-4" />
          </button>
        </div>
      </div>
    </form>
  );
}
