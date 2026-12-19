import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EditorView } from "@codemirror/view";
import MarkdownCodeEditor from "./MarkdownCodeEditor";

function renderEditor(value = "") {
  const onChange = vi.fn();
  const onSaveShortcut = vi.fn();
  render(
    <MarkdownCodeEditor
      value={value}
      onChange={onChange}
      ariaLabel="Markdown本文"
      testId="code-editor"
      onSaveShortcut={onSaveShortcut}
    />,
  );
  const content = screen.getByTestId("code-editor");
  const view = EditorView.findFromDOM(content);
  if (!view) throw new Error("editor view not found");
  return { view, content, onChange, onSaveShortcut };
}

function moveCursorToEnd(view: EditorView) {
  act(() => {
    view.dispatch({
      selection: { anchor: view.state.doc.length },
    });
    view.focus();
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("MarkdownCodeEditor", () => {
  it("inserts a literal tab", async () => {
    const user = userEvent.setup();
    const { view, onChange } = renderEditor("item");
    moveCursorToEnd(view);

    await user.keyboard("{Tab}");
    expect(view.state.doc.toString()).toBe("item\t");
    expect(onChange).toHaveBeenLastCalledWith("item\t");
  });

  it("outdents selected lines with Shift+Tab", async () => {
    const user = userEvent.setup();
    const { view } = renderEditor("\t- one\n\t- two");
    act(() => {
      view.dispatch({
        selection: { anchor: 0, head: view.state.doc.length },
      });
      view.focus();
    });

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
    moveCursorToEnd(view);
    await user.keyboard("{Enter}");
    expect(view.state.doc.toString()).toBe(after);
  });

  it("ends a list when Enter is pressed on an empty item", async () => {
    const user = userEvent.setup();
    const { view } = renderEditor("- item\n- ");
    moveCursorToEnd(view);
    await user.keyboard("{Enter}");
    expect(view.state.doc.toString()).toBe("- item\n");
  });

  it("runs the save shortcut", async () => {
    const user = userEvent.setup();
    const { view, content, onSaveShortcut } = renderEditor("body");
    act(() => view.focus());
    await user.keyboard("{Control>}s{/Control}");
    if (onSaveShortcut.mock.calls.length === 0) {
      fireEvent.keyDown(content, { key: "s", keyCode: 83, metaKey: true });
    }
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
