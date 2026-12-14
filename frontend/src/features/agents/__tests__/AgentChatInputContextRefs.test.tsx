import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ComponentProps } from "react";
import { describe, it, expect, vi } from "vitest";
import { AgentChatInput } from "../AgentChatInput";
import type { NotebookSourceItem } from "../../notebooks/types";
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

function setup(overrides: Partial<ChatInputProps> = {}) {
  const props = baseProps(overrides);
  const spies = {
    onInputTextChange: vi.fn(),
    onOpenVaultPicker: vi.fn(),
    onRemoveContextRef: vi.fn(),
  };
  props.onInputTextChange = spies.onInputTextChange;
  props.onOpenVaultPicker = spies.onOpenVaultPicker;
  props.onRemoveContextRef = spies.onRemoveContextRef;
  render(<AgentChatInput {...props} />);
  return spies;
}

describe("AgentChatInput context refs", () => {
  it("opens the vault picker and strips @ typed at the start", async () => {
    const user = userEvent.setup();
    const props = setup();
    const textarea = screen.getByRole("textbox");
    await user.click(textarea);
    await user.keyboard("@");
    expect(props.onOpenVaultPicker).toHaveBeenCalledTimes(1);
    expect(props.onInputTextChange).toHaveBeenCalledWith("");
  });

  it("opens the picker for @ after whitespace but not inside a word", async () => {
    const user = userEvent.setup();
    const onOpenVaultPicker = vi.fn();
    function Wrapper() {
      const [text, setText] = useState("hello ");
      return (
        <AgentChatInput
          {...baseProps({ inputText: text, onInputTextChange: setText, onOpenVaultPicker })}
        />
      );
    }
    render(<Wrapper />);
    const textarea = screen.getByRole("textbox");
    await user.click(textarea);
    await user.keyboard("@");
    expect(onOpenVaultPicker).toHaveBeenCalledTimes(1);
    expect((textarea as HTMLTextAreaElement).value).toBe("hello ");
    // 語中の @（直前が空白でない）は発火しない
    await user.keyboard("user@");
    expect(onOpenVaultPicker).toHaveBeenCalledTimes(1);
    expect((textarea as HTMLTextAreaElement).value).toBe("hello user@");
  });

  it("renders selected refs as chips with a remove action", async () => {
    const user = userEvent.setup();
    const props = setup({
      pendingContextRefs: [{ kind: "vault_file", path: "a/b.md" }],
    });
    expect(screen.getByTestId("context-ref-chip")).toHaveTextContent("a/b.md");
    await user.click(screen.getByRole("button", { name: "a/b.md の参照を取り除く" }));
    expect(props.onRemoveContextRef).toHaveBeenCalledWith(0);
  });

  it("opens the picker from the plus menu", async () => {
    const user = userEvent.setup();
    const props = setup({ plusMenuOpen: true });
    await user.click(screen.getByRole("button", { name: /Vault ファイル/ }));
    expect(props.onOpenVaultPicker).toHaveBeenCalledTimes(1);
  });
});

const NOTEBOOK_SOURCES: NotebookSourceItem[] = [
  {
    notebook_source_id: "nsrc_1",
    source: {
      source_id: "src_1",
      provider_kind: "vectorsearch",
      canonical_key: "doc-1",
      normalized_url: null,
      title: "講演の抜粋",
      language: "ja",
    },
    representation: { kind: "excerpt", status: "ready" },
    context_policy: "manual",
    added_at: "2026-01-01T00:00:00Z",
  },
];

describe("AgentChatInput notebook source refs", () => {
  it("renders a notebook source chip with its title and removes it", async () => {
    const user = userEvent.setup();
    const props = setup({
      notebookSources: NOTEBOOK_SOURCES,
      pendingContextRefs: [
        { kind: "notebook_source", notebook_source_id: "nsrc_1" },
      ],
    });
    const chip = screen.getByTestId("notebook-source-chip");
    expect(chip).toHaveAttribute("data-notebook-source-id", "nsrc_1");
    expect(chip).toHaveTextContent("講演の抜粋");
    await user.click(
      screen.getByRole("button", { name: "講演の抜粋 の参照を取り除く" }),
    );
    expect(props.onRemoveContextRef).toHaveBeenCalledWith(0);
  });

  it("opens the notebook source picker from the plus menu", async () => {
    const user = userEvent.setup();
    const onOpenNotebookPicker = vi.fn();
    setup({
      plusMenuOpen: true,
      notebookSources: NOTEBOOK_SOURCES,
      onOpenNotebookPicker,
    });
    await user.click(screen.getByRole("button", { name: /Notebook資料/ }));
    expect(onOpenNotebookPicker).toHaveBeenCalledTimes(1);
  });

  it("renders the notebook source picker when open", () => {
    setup({
      notebookSources: NOTEBOOK_SOURCES,
      notebookPickerOpen: true,
      onToggleNotebookSource: () => {},
    });
    expect(screen.getByTestId("notebook-source-picker")).toBeInTheDocument();
    expect(screen.getByText("講演の抜粋")).toBeInTheDocument();
  });

  it("shows the shared ref limit message at five refs", () => {
    setup({
      pendingContextRefs: Array.from({ length: 5 }, (_, i) => ({
        kind: "vault_file" as const,
        path: `note-${i}.md`,
      })),
    });
    expect(screen.getByTestId("context-ref-limit-notice")).toBeInTheDocument();
  });

  it("does not submit the composer when filtering notebook sources", async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    render(
      <AgentChatInput
        {...baseProps({
          notebookSources: NOTEBOOK_SOURCES,
          notebookPickerOpen: true,
          onToggleNotebookSource: () => {},
          onSend,
        })}
      />,
    );
    await user.type(screen.getByLabelText("Notebook資料を検索"), "講演{Enter}");
    expect(onSend).not.toHaveBeenCalled();
  });
});
