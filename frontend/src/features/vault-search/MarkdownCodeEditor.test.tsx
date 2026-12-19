import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EditorView } from "@codemirror/view";
import MarkdownCodeEditor from "./MarkdownCodeEditor";

function renderEditor(value = "", onTogglePreview = vi.fn()) {
  const onChange = vi.fn();
  const onSaveShortcut = vi.fn();
  render(
    <MarkdownCodeEditor
      value={value}
      onChange={onChange}
      ariaLabel="Markdown本文"
      testId="code-editor"
      onSaveShortcut={onSaveShortcut}
      onTogglePreview={onTogglePreview}
    />,
  );
  const content = screen.getByTestId("code-editor");
  const view = EditorView.findFromDOM(content);
  if (!view) throw new Error("editor view not found");
  return { view, content, onChange, onSaveShortcut, onTogglePreview };
}

function moveCursorTo(view: EditorView, position: number) {
  act(() => {
    view.dispatch({ selection: { anchor: position } });
    view.focus();
  });
}

function selectAll(view: EditorView) {
  act(() => {
    view.dispatch({
      selection: { anchor: 0, head: view.state.doc.length },
    });
    view.focus();
  });
}

function shortcut(
  content: HTMLElement,
  options: {
    key: string;
    code: string;
    metaKey?: boolean;
    ctrlKey?: boolean;
    altKey?: boolean;
    shiftKey?: boolean;
  },
) {
  fireEvent.keyDown(content, options);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("MarkdownCodeEditor", () => {
  it("inserts a literal tab on plain text", async () => {
    const user = userEvent.setup();
    const { view, onChange } = renderEditor("item");
    moveCursorTo(view, view.state.doc.length);

    await user.keyboard("{Tab}");
    expect(view.state.doc.toString()).toBe("item\t");
    expect(onChange).toHaveBeenLastCalledWith("item\t");
  });

  it("indents list lines from the line start with Tab", async () => {
    const user = userEvent.setup();
    for (const [before, after] of [
      ["- item", "\t- item"],
      ["- ", "\t- "],
    ] as const) {
      const { unmount } = render(
        <MarkdownCodeEditor
          value={before}
          onChange={vi.fn()}
          ariaLabel="Markdown本文"
          testId="code-editor"
        />,
      );
      const content = screen.getByTestId("code-editor");
      const activeView = EditorView.findFromDOM(content);
      if (!activeView) throw new Error("editor view not found");
      moveCursorTo(activeView, activeView.state.doc.length);
      await user.keyboard("{Tab}");
      expect(activeView.state.doc.toString()).toBe(after);
      unmount();
    }
  });

  it("outdents selected lines with Shift+Tab", async () => {
    const user = userEvent.setup();
    const { view } = renderEditor("\t- one\n\t- two");
    selectAll(view);

    await user.keyboard("{Shift>}{Tab}{/Shift}");
    expect(view.state.doc.toString()).toBe("- one\n- two");
  });

  it.each([
    ["- item", "- item\n- "],
    ["1. item", "1. item\n2. "],
    ["- [ ] task", "- [ ] task\n- [ ] "],
  ])("continues the list markup for %j on Enter", async (before, after) => {
    const user = userEvent.setup();
    const { view } = renderEditor(before);
    moveCursorTo(view, view.state.doc.length);
    await user.keyboard("{Enter}");
    expect(view.state.doc.toString()).toBe(after);
  });

  it("ends a list when Enter is pressed on an empty item", async () => {
    const user = userEvent.setup();
    const { view } = renderEditor("- item\n- ");
    moveCursorTo(view, view.state.doc.length);
    await user.keyboard("{Enter}");
    expect(view.state.doc.toString()).toBe("- item\n");
  });

  it("toggles bold and italic separately around the selection", () => {
    const { view, content } = renderEditor("word");
    selectAll(view);

    shortcut(content, { key: "b", code: "KeyB", metaKey: true });
    expect(view.state.doc.toString()).toBe("**word**");
    shortcut(content, { key: "b", code: "KeyB", metaKey: true });
    expect(view.state.doc.toString()).toBe("word");

    shortcut(content, { key: "i", code: "KeyI", metaKey: true });
    expect(view.state.doc.toString()).toBe("*word*");
    shortcut(content, { key: "i", code: "KeyI", metaKey: true });
    expect(view.state.doc.toString()).toBe("word");
  });

  it("inserts inline markers at an empty cursor and removes them on repeat", () => {
    const { view, content } = renderEditor("abc");
    moveCursorTo(view, 3);

    shortcut(content, { key: "b", code: "KeyB", ctrlKey: true });
    expect(view.state.doc.toString()).toBe("abc****");
    expect(view.state.selection.main.head).toBe(5);
    shortcut(content, { key: "b", code: "KeyB", ctrlKey: true });
    expect(view.state.doc.toString()).toBe("abc");
  });

  it("toggles italic inside bold without stacking marker pairs", () => {
    const { view, content } = renderEditor("**word**");
    act(() => {
      view.dispatch({ selection: { anchor: 2, head: 6 } });
      view.focus();
    });
    shortcut(content, { key: "i", code: "KeyI", metaKey: true });
    expect(view.state.doc.toString()).toBe("***word***");
    shortcut(content, { key: "i", code: "KeyI", metaKey: true });
    expect(view.state.doc.toString()).toBe("**word**");
  });

  it("does not corrupt a bold delimiter when italic is pressed inside it", () => {
    const { view, content } = renderEditor("**word**");
    moveCursorTo(view, 1);
    shortcut(content, { key: "i", code: "KeyI", metaKey: true });
    expect(view.state.doc.toString()).toBe("**word**");
  });

  it("does not move list items across blank-line separators", () => {
    const { view, content } = renderEditor("- A\n\n- B");
    moveCursorTo(view, view.state.doc.line(3).from + 2);
    shortcut(content, { key: "ArrowUp", code: "ArrowUp", altKey: true });
    expect(view.state.doc.toString()).toBe("- A\n\n- B");
    moveCursorTo(view, view.state.doc.line(1).from + 2);
    shortcut(content, { key: "ArrowDown", code: "ArrowDown", altKey: true });
    expect(view.state.doc.toString()).toBe("- A\n\n- B");
  });

  it("toggles highlight and strikethrough with Option-modified shortcuts", () => {
    const { view, content } = renderEditor("word");
    selectAll(view);

    shortcut(content, {
      key: "h",
      code: "KeyH",
      metaKey: true,
      altKey: true,
    });
    expect(view.state.doc.toString()).toBe("==word==");
    shortcut(content, {
      key: "-",
      code: "Minus",
      metaKey: true,
      altKey: true,
    });
    expect(view.state.doc.toString()).toBe("==~~word~~==");
  });

  it("toggles bullet lists on the current line and selected lines", () => {
    const { view, content } = renderEditor("one\ntwo");
    selectAll(view);
    shortcut(content, { key: ".", code: "Period", metaKey: true });
    expect(view.state.doc.toString()).toBe("- one\n- two");
    shortcut(content, { key: ".", code: "Period", metaKey: true });
    expect(view.state.doc.toString()).toBe("one\ntwo");
  });

  it("normalizes a mixed bullet selection before removing bullets", () => {
    const { view, content } = renderEditor("- one\ntwo");
    selectAll(view);
    shortcut(content, { key: ".", code: "Period", metaKey: true });
    expect(view.state.doc.toString()).toBe("- one\n- two");
    shortcut(content, { key: ".", code: "Period", metaKey: true });
    expect(view.state.doc.toString()).toBe("one\ntwo");
  });

  it("normalizes a mixed heading selection before removing headings", () => {
    const { view, content } = renderEditor("# A\nB");
    selectAll(view);
    shortcut(content, { key: "1", code: "Digit1", metaKey: true, altKey: true });
    expect(view.state.doc.toString()).toBe("# A\n# B");
    shortcut(content, { key: "1", code: "Digit1", metaKey: true, altKey: true });
    expect(view.state.doc.toString()).toBe("A\nB");
  });

  it("keeps cursor offsets in line text when toggling a line prefix", () => {
    const { view, content } = renderEditor("item");
    moveCursorTo(view, 2);
    shortcut(content, { key: ".", code: "Period", metaKey: true });
    expect(view.state.doc.toString()).toBe("- item");
    expect(view.state.selection.main.head).toBe(4);
  });

  it("creates a checkbox from an empty line", () => {
    const { view, content } = renderEditor("");
    moveCursorTo(view, 0);
    shortcut(content, { key: "l", code: "KeyL", metaKey: true });
    expect(view.state.doc.toString()).toBe("- [ ] ");
  });

  it("creates checkboxes and toggles checked state", () => {
    const { view, content } = renderEditor("task");
    moveCursorTo(view, 4);
    shortcut(content, { key: "l", code: "KeyL", metaKey: true });
    expect(view.state.doc.toString()).toBe("- [ ] task");
    shortcut(content, { key: "l", code: "KeyL", metaKey: true });
    expect(view.state.doc.toString()).toBe("- [x] task");
    shortcut(content, { key: "l", code: "KeyL", metaKey: true });
    expect(view.state.doc.toString()).toBe("- [ ] task");
  });

  it.each([
    ["1", "# Title"],
    ["2", "## Title"],
    ["3", "### Title"],
    ["4", "#### Title"],
  ])("sets heading level %s and toggles it off", (digit, expected) => {
    const { view, content } = renderEditor("Title");
    moveCursorTo(view, 3);
    shortcut(content, {
      key: digit,
      code: `Digit${digit}`,
      metaKey: true,
      altKey: true,
    });
    expect(view.state.doc.toString()).toBe(expected);
    shortcut(content, {
      key: digit,
      code: `Digit${digit}`,
      metaKey: true,
      altKey: true,
    });
    expect(view.state.doc.toString()).toBe("Title");
  });

  it("moves a list item together with its sublist with Alt+Arrow", () => {
    const { view, content } = renderEditor("- A\n  - A1\n  - A2\n- B");
    moveCursorTo(view, view.state.doc.line(4).from + 2);
    shortcut(content, { key: "ArrowUp", code: "ArrowUp", altKey: true });
    expect(view.state.doc.toString()).toBe("- B\n- A\n  - A1\n  - A2");
    expect(view.state.selection.main.head).toBe(2);

    shortcut(content, { key: "ArrowDown", code: "ArrowDown", altKey: true });
    expect(view.state.doc.toString()).toBe("- A\n  - A1\n  - A2\n- B");

    moveCursorTo(view, view.state.doc.line(1).from + 2);
    shortcut(content, { key: "ArrowDown", code: "ArrowDown", altKey: true });
    expect(view.state.doc.toString()).toBe("- B\n- A\n  - A1\n  - A2");
  });

  it("keeps normal line movement outside lists", () => {
    const { view, content } = renderEditor("line1\nline2");
    moveCursorTo(view, 1);
    shortcut(content, { key: "ArrowDown", code: "ArrowDown", altKey: true });
    expect(view.state.doc.toString()).toBe("line2\nline1");
  });

  it("requests edit/preview toggle with Cmd+Alt+E", () => {
    const onTogglePreview = vi.fn();
    const { content } = renderEditor("body", onTogglePreview);
    shortcut(content, {
      key: "e",
      code: "KeyE",
      metaKey: true,
      altKey: true,
    });
    expect(onTogglePreview).toHaveBeenCalledTimes(1);
  });

  it("runs the save shortcut", async () => {
    const user = userEvent.setup();
    const { view, onSaveShortcut } = renderEditor("body");
    act(() => view.focus());
    await user.keyboard("{Control>}s{/Control}");
    expect(onSaveShortcut).toHaveBeenCalledTimes(1);
  });

  it("does not emit changes while read-only", () => {
    const onChange = vi.fn();
    render(
      <MarkdownCodeEditor
        value="locked"
        onChange={onChange}
        readOnly
        ariaLabel="Read only"
        testId="readonly-editor"
      />,
    );
    const lockedContent = screen.getByTestId("readonly-editor");
    const lockedView = EditorView.findFromDOM(lockedContent);
    if (!lockedView) throw new Error("editor view not found");
    expect(lockedView.state.readOnly).toBe(true);
    fireEvent.keyDown(lockedContent, { key: "x" });
    expect(lockedView.state.doc.toString()).toBe("locked");
    expect(onChange).not.toHaveBeenCalled();
  });
});
