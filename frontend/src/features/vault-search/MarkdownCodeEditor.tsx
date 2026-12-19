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
}: MarkdownCodeEditorProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const readOnlyCompartmentRef = useRef(new Compartment());
  const valueRef = useRef(value);
  const onChangeRef = useRef(onChange);
  const onBlurRef = useRef(onBlur);
  const onSaveShortcutRef = useRef(onSaveShortcut);
  const readOnlyRef = useRef(readOnly);
  const lastEmittedRef = useRef(value);

  useEffect(() => {
    valueRef.current = value;
    onChangeRef.current = onChange;
    onBlurRef.current = onBlur;
    onSaveShortcutRef.current = onSaveShortcut;
    readOnlyRef.current = readOnly;
  });

  useEffect(() => {
    if (!hostRef.current) return;
    let escapePressed = false;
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
      keydown: (event) => {
        if (!ESCAPE_RELEASE_KEYS.has(event.key)) {
          escapePressed = false;
        }
        return false;
      },
      blur: (event) => {
        escapePressed = false;
        if (event instanceof FocusEvent) onBlurRef.current?.(event);
        return false;
      },
    });
    const view = new EditorView({
      parent: hostRef.current,
      state: EditorState.create({
        doc: valueRef.current,
        extensions: [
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
          keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap]),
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
    viewRef.current = view;
    if (autoFocus) view.focus();
    return () => {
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
