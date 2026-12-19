import { useEffect, useRef } from "react";
import {
  Annotation,
  Compartment,
  EditorState,
  Prec,
  Transaction,
} from "@codemirror/state";
import { EditorView, keymap } from "@codemirror/view";
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentLess,
  indentMore,
  insertTab,
} from "@codemirror/commands";
import {
  deleteMarkupBackward,
  insertNewlineContinueMarkupCommand,
  markdown,
  markdownLanguage,
} from "@codemirror/lang-markdown";
import {
  HighlightStyle,
  indentUnit,
  syntaxHighlighting,
} from "@codemirror/language";
import { search, searchKeymap } from "@codemirror/search";
import { tags } from "@lezer/highlight";
import {
  isMarkdownListLine,
  moveListBlock,
  toggleBulletList,
  toggleHeading,
  toggleInlineMark,
  toggleTaskList,
} from "./markdownCommands";

const ExternalSync = Annotation.define<boolean>();

const ESCAPE_RELEASE_KEYS = new Set([
  "Escape",
  "Tab",
  "Shift",
  "Control",
  "Alt",
  "Meta",
]);

const markdownHighlightStyle = HighlightStyle.define([
  { tag: tags.heading, color: "#0f172a", fontWeight: "700" },
  { tag: tags.strong, color: "#0f172a", fontWeight: "700" },
  { tag: tags.emphasis, fontStyle: "italic" },
  { tag: tags.strikethrough, textDecoration: "line-through" },
  { tag: tags.link, color: "#1d4ed8", textDecoration: "underline" },
  { tag: tags.url, color: "#1d4ed8" },
  { tag: tags.monospace, color: "#0f766e" },
  { tag: tags.quote, color: "#475569" },
  { tag: tags.list, color: "#475569" },
  { tag: tags.meta, color: "#64748b" },
  { tag: tags.processingInstruction, color: "#64748b" },
  { tag: tags.contentSeparator, color: "#94a3b8" },
]);

const editorTheme = EditorView.theme({
  "&": {
    height: "100%",
    backgroundColor: "#ffffff",
    color: "#1e293b",
    fontSize: "0.875rem",
  },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": {
    overflow: "auto",
    fontFamily:
      'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace',
    lineHeight: "1.6",
  },
  ".cm-content": {
    padding: "0.5rem",
    minHeight: "16rem",
    caretColor: "#0f172a",
  },
  ".cm-line": { padding: "0 0.125rem" },
  ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": {
    backgroundColor: "#cbd5e1",
  },
  ".cm-panels": {
    backgroundColor: "#f8fafc",
    color: "#334155",
    borderColor: "#e2e8f0",
  },
  ".cm-panel.cm-search": { padding: "0.25rem 0.5rem" },
});

export interface MarkdownCodeEditorProps {
  value: string;
  onChange: (value: string) => void;
  readOnly?: boolean;
  ariaLabel: string;
  testId: string;
  autoFocus?: boolean;
  onBlur?: (event: FocusEvent) => void;
  onSaveShortcut?: () => void;
  onTogglePreview?: () => void;
}

/**
 * CodeMirror 6 Markdown source editor.
 *
 * Tab inserts a literal tab (Shift+Tab outdents). Escape followed by Tab
 * temporarily releases Tab so keyboard focus can leave the editor.
 */
export default function MarkdownCodeEditor({
  value,
  onChange,
  readOnly = false,
  ariaLabel,
  testId,
  autoFocus = false,
  onBlur,
  onSaveShortcut,
  onTogglePreview,
}: MarkdownCodeEditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const readOnlyCompartmentRef = useRef(new Compartment());
  const valueRef = useRef(value);
  const onChangeRef = useRef(onChange);
  const onBlurRef = useRef(onBlur);
  const onSaveShortcutRef = useRef(onSaveShortcut);
  const onTogglePreviewRef = useRef(onTogglePreview);
  const readOnlyRef = useRef(readOnly);
  const lastEmittedRef = useRef(value);

  useEffect(() => {
    valueRef.current = value;
    onChangeRef.current = onChange;
    onBlurRef.current = onBlur;
    onSaveShortcutRef.current = onSaveShortcut;
    onTogglePreviewRef.current = onTogglePreview;
    readOnlyRef.current = readOnly;
  });

  useEffect(() => {
    if (!hostRef.current) return;
    let escapePressed = false;
    let editorView: EditorView | null = null;
    const tabKeymap = Prec.high(
      keymap.of([
        {
          key: "Escape",
          run: () => {
            escapePressed = true;
            return false;
          },
        },
        {
          key: "Tab",
          run: (view) => {
            if (escapePressed) {
              escapePressed = false;
              return false;
            }
            const { state } = view;
            if (state.selection.ranges.every((range) => range.empty)) {
              const line = state.doc.lineAt(state.selection.main.head);
              if (isMarkdownListLine(line.text)) return indentMore(view);
            }
            return insertTab(view);
          },
          shift: (view) => {
            if (escapePressed) {
              escapePressed = false;
              return false;
            }
            return indentLess(view);
          },
        },
        {
          key: "Mod-s",
          run: () => {
            onSaveShortcutRef.current?.();
            return true;
          },
        },
        {
          key: "Enter",
          run: insertNewlineContinueMarkupCommand({ nonTightLists: false }),
        },
        { key: "Backspace", run: deleteMarkupBackward },
      ]),
    );
    const releaseEscape = EditorView.domEventHandlers({
      blur: (event) => {
        escapePressed = false;
        if (event instanceof FocusEvent) onBlurRef.current?.(event);
        return false;
      },
    });
    const customShortcuts = Prec.highest(
      EditorView.domEventHandlers({
        keydown: (event) => {
          if (
            !editorView ||
            event.defaultPrevented ||
            event.isComposing ||
            event.getModifierState?.("AltGraph")
          ) {
            return false;
          }
          const target =
            event.target instanceof HTMLElement ? event.target : null;
          if (target?.closest("input, textarea, select")) return false;
          if (!ESCAPE_RELEASE_KEYS.has(event.key)) {
            escapePressed = false;
          }
          const mod = event.metaKey || event.ctrlKey;
          const alt = event.altKey;
          const shift = event.shiftKey;
          const code = event.code;
          const view = editorView;
          let handled = false;
          if (mod && !alt && !shift) {
            if (code === "KeyB") {
              handled = toggleInlineMark(view, "**");
            } else if (code === "KeyI") {
              handled = toggleInlineMark(view, "*");
            } else if (code === "KeyL") {
              handled = toggleTaskList(view);
            } else if (code === "Period") {
              handled = toggleBulletList(view);
            }
          } else if (mod && alt && !shift) {
            if (code === "KeyE") {
              if (onTogglePreviewRef.current) {
                onTogglePreviewRef.current();
                handled = true;
              }
            } else if (code === "KeyH") {
              handled = toggleInlineMark(view, "==");
            } else if (code === "Minus" || code === "NumpadSubtract") {
              handled = toggleInlineMark(view, "~~");
            } else {
              const digit = /^(?:Digit|Numpad)([1-4])$/.exec(code);
              if (digit) handled = toggleHeading(view, Number(digit[1]));
            }
          } else if (!mod && !shift && alt) {
            if (code === "ArrowUp") {
              handled = moveListBlock(view, "up");
            } else if (code === "ArrowDown") {
              handled = moveListBlock(view, "down");
            }
          }
          if (!handled) return false;
          event.preventDefault();
          return true;
        },
      }),
    );
    const defaultMarkdownKeymap = defaultKeymap.filter(
      (binding) =>
        binding.key !== "Mod-i" &&
        binding.key !== "Alt-ArrowUp" &&
        binding.key !== "Alt-ArrowDown",
    );
    const view = new EditorView({
      parent: hostRef.current,
      state: EditorState.create({
        doc: valueRef.current,
        extensions: [
          customShortcuts,
          tabKeymap,
          releaseEscape,
          history(),
          EditorState.tabSize.of(4),
          indentUnit.of("\t"),
          EditorView.lineWrapping,
          markdown({
            base: markdownLanguage,
            addKeymap: false,
            completeHTMLTags: false,
            pasteURLAsLink: false,
          }),
          syntaxHighlighting(markdownHighlightStyle),
          search({ top: true }),
          keymap.of([
            ...defaultMarkdownKeymap,
            ...historyKeymap,
            ...searchKeymap,
          ]),
          readOnlyCompartmentRef.current.of([
            EditorState.readOnly.of(readOnlyRef.current),
            EditorView.editable.of(!readOnlyRef.current),
          ]),
          EditorView.contentAttributes.of({
            "aria-label": ariaLabel,
            "data-testid": testId,
          }),
          EditorView.updateListener.of((update) => {
            if (!update.docChanged) return;
            const text = update.state.doc.toString();
            lastEmittedRef.current = text;
            const external = update.transactions.some((transaction) =>
              transaction.annotation(ExternalSync),
            );
            if (!external) onChangeRef.current(text);
          }),
          editorTheme,
        ],
      }),
    });
    editorView = view;
    viewRef.current = view;
    if (autoFocus) view.focus();
    return () => {
      editorView = null;
      view.destroy();
      viewRef.current = null;
    };
    // The editor is mounted once per edit session; callbacks and values are
    // kept current through refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (value === lastEmittedRef.current) return;
    const view = viewRef.current;
    if (!view) return;
    const current = view.state.doc.toString();
    if (current === value) {
      lastEmittedRef.current = value;
      return;
    }
    view.dispatch({
      changes: { from: 0, to: current.length, insert: value },
      annotations: [Transaction.addToHistory.of(false), ExternalSync.of(true)],
    });
    lastEmittedRef.current = value;
  }, [value]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    view.dispatch({
      effects: readOnlyCompartmentRef.current.reconfigure([
        EditorState.readOnly.of(readOnly),
        EditorView.editable.of(!readOnly),
      ]),
    });
  }, [readOnly]);

  return (
    <div
      ref={hostRef}
      data-testid={`${testId}-root`}
      className={`min-h-[16rem] flex-1 overflow-hidden rounded border border-slate-300 bg-white focus-within:border-slate-500 ${
        readOnly ? "opacity-70" : ""
      }`}
    />
  );
}
