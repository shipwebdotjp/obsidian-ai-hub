import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { AgentChatInput } from "../AgentChatInput";
import { makeVoiceControls } from "./voiceControls";

type ChatInputProps = ComponentProps<typeof AgentChatInput>;

function baseProps(overrides: Partial<ChatInputProps> = {}): ChatInputProps {
  return {
    inputText: "",
    onInputTextChange: () => {},
    isStreaming: false,
    queuedCount: 0,
    selectedSessionId: "asess_1",
    activeAgent: { agent_id: "a1", name: "A", model: "m" } as ChatInputProps["activeAgent"],
    isDragOver: false,
    pendingAttachments: [],
    onRemoveAttachment: () => {},
    pendingContextRefs: [],
    onRemoveContextRef: () => {},
    onToggleContextRef: () => {},
    vaultPickerOpen: false,
    onOpenVaultPicker: () => {},
    onCloseVaultPicker: () => {},
    selectedSkill: null,
    onClearSkill: () => {},
    isPaletteActive: false,
    filteredCandidates: [],
    skillCandidates: [],
    templateCandidates: [],
    paletteOrderedCandidates: [],
    paletteSelectedIndex: 0,
    onPaletteSelectedIndexChange: () => {},
    hasSkillsTool: false,
    onSelectCandidate: () => {},
    onSelectTemplate: () => {},
    plusMenuOpen: false,
    onTogglePlusMenu: () => {},
    onOpenTemplateSelector: () => {},
    templateSelectorOpen: false,
    promptTemplates: [],
    attachmentReadsPending: 0,
    imageInputRef: { current: null },
    onClosePlusMenu: () => {},
    onFilesSelected: () => {},
    onSend: () => {},
    onCancelRun: () => {},
    voice: makeVoiceControls(),
    onDismissPalette: () => {},
    onPaste: () => {},
    onFormDragOver: () => {},
    onFormDragLeave: () => {},
    onFormDrop: () => {},
    ...overrides,
  };
}

const sendButton = () => screen.getByRole("button", { name: "送信" });

describe("AgentChatInput voice input", () => {
  it("STT が無効ならマイクを表示しない", () => {
    render(<AgentChatInput {...baseProps({ voice: makeVoiceControls({ available: false }) })} />);
    expect(screen.queryByTestId("agent-voice-button")).toBeNull();
  });

  it("待機中はマイクを押すと録音を開始する", async () => {
    const start = vi.fn(async () => {});
    render(
      <AgentChatInput
        {...baseProps({
          inputText: "下書き",
          voice: makeVoiceControls({ available: true, start }),
        })}
      />,
    );
    await userEvent.click(screen.getByTestId("agent-voice-button"));
    expect(start).toHaveBeenCalledTimes(1);
    expect(sendButton()).not.toBeDisabled();
  });

  it("録音中は送信を無効化し、停止と破棄を提供する", async () => {
    const stop = vi.fn();
    const discard = vi.fn();
    const onSend = vi.fn();
    render(
      <AgentChatInput
        {...baseProps({
          inputText: "下書き",
          onSend,
          voice: makeVoiceControls({
            available: true,
            status: "recording",
            isBusy: true,
            elapsedSeconds: 5,
            stop,
            discard,
          }),
        })}
      />,
    );

    expect(sendButton()).toBeDisabled();
    expect(screen.getByTestId("agent-voice-elapsed")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "録音を停止して送信" }));
    expect(stop).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "録音を破棄" }));
    expect(discard).toHaveBeenCalledTimes(1);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("録音中は暫定の文字起こしを表示する", () => {
    render(
      <AgentChatInput
        {...baseProps({
          voice: makeVoiceControls({
            available: true,
            status: "recording",
            isBusy: true,
            partialText: "今日は良い天気",
          }),
        })}
      />,
    );

    expect(screen.getByTestId("agent-voice-partial").textContent).toContain(
      "今日は良い天気",
    );
  });

  it("文字起こし中も送信を無効化する", () => {
    render(
      <AgentChatInput
        {...baseProps({
          inputText: "下書き",
          voice: makeVoiceControls({
            available: true,
            status: "transcribing",
            isBusy: true,
          }),
        })}
      />,
    );
    expect(sendButton()).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "文字起こしを中止" }),
    ).toBeEnabled();
  });

  it("録音中は Enter でも送信しない", async () => {
    const onSend = vi.fn();
    render(
      <AgentChatInput
        {...baseProps({
          inputText: "下書き",
          onSend,
          voice: makeVoiceControls({
            available: true,
            status: "recording",
            isBusy: true,
          }),
        })}
      />,
    );

    const textarea = screen.getByRole("textbox");
    await userEvent.type(textarea, "{Enter}");
    expect(onSend).not.toHaveBeenCalled();
  });
});
