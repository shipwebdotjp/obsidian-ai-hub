import { EditorSelection, type EditorState } from "@codemirror/state";
import { moveLineDown, moveLineUp } from "@codemirror/commands";
import type { EditorView } from "@codemirror/view";

const BULLET_PREFIX_RE = /^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*)$/;
const MD_LIST_LINE_RE = /^\s*(?:[-*+]|\d+[.)])(?:\s|$)/;
const TASK_LINE_RE = /^(\s*)([-*+]\s+)\[([ xX])\](\s*)(.*)$/;
const HEADING_RE = /^(\s*)(#{1,6})\s+(.*)$/;
const LEADING_INDENT_RE = /^(\s*)(.*)$/;

export function isMarkdownListLine(text: string): boolean {
  return MD_LIST_LINE_RE.test(text);
}

function indentText(text: string): string {
  return LEADING_INDENT_RE.exec(text)?.[1] ?? "";
}

function indentWidth(whitespace: string, tabSize: number): number {
  let width = 0;
  for (const char of whitespace) {
    width += char === "\t" ? tabSize : 1;
  }
  return width;
}

function selectedLineNumbers(state: EditorState): number[] {
  const result = new Set<number>();
  for (const range of state.selection.ranges) {
    const startLine = state.doc.lineAt(range.from).number;
    const endPos =
      range.to > range.from &&
      state.doc.lineAt(range.to).from === range.to
        ? range.to - 1
        : range.to;
    const endLine = state.doc.lineAt(endPos).number;
    for (let lineNumber = startLine; lineNumber <= endLine; lineNumber += 1) {
      result.add(lineNumber);
    }
  }
  return [...result].sort((a, b) => a - b);
}

function minimalLineChange(
  lineFrom: number,
  before: string,
  after: string,
): { from: number; to: number; insert: string } {
  let prefix = 0;
  while (
    prefix < before.length &&
    prefix < after.length &&
    before[prefix] === after[prefix]
  ) {
    prefix += 1;
  }
  let beforeEnd = before.length;
  let afterEnd = after.length;
  while (
    beforeEnd > prefix &&
    afterEnd > prefix &&
    before[beforeEnd - 1] === after[afterEnd - 1]
  ) {
    beforeEnd -= 1;
    afterEnd -= 1;
  }
  return {
    from: lineFrom + prefix,
    to: lineFrom + beforeEnd,
    insert: after.slice(prefix, afterEnd),
  };
}

function dispatchLineChanges(
  view: EditorView,
  lineNumbers: number[],
  transform: (text: string, lineCount: number) => string | null,
): boolean {
  const { state } = view;
  if (state.readOnly) return false;
  const changes: { from: number; to: number; insert: string }[] = [];
  for (const lineNumber of lineNumbers) {
    const line = state.doc.line(lineNumber);
    const next = transform(line.text, lineNumbers.length);
    if (next === null || next === line.text) continue;
    changes.push(minimalLineChange(line.from, line.text, next));
  }
  if (changes.length === 0) return true;
  const changeSet = state.changes(changes);
  const ranges = state.selection.ranges.map((range) =>
    EditorSelection.range(
      changeSet.mapPos(range.anchor, 1),
      changeSet.mapPos(range.head, 1),
    ),
  );
  view.dispatch({
    changes: changeSet,
    selection: EditorSelection.create(ranges, state.selection.mainIndex),
    scrollIntoView: true,
    userEvent: "input",
  });
  return true;
}

/**
 * Toggle a Markdown inline marker around the selection (or cursor).
 * Empty selections insert the marker pair and place the cursor inside;
 * pressing the same shortcut between existing markers removes them.
 */
function countStarsBefore(state: EditorState, position: number): number {
  let count = 0;
  let cursor = position;
  while (cursor > 0 && state.sliceDoc(cursor - 1, cursor) === "*") {
    count += 1;
    cursor -= 1;
  }
  return count;
}

function countStarsAfter(state: EditorState, position: number): number {
  let count = 0;
  let cursor = position;
  while (
    cursor < state.doc.length &&
    state.sliceDoc(cursor, cursor + 1) === "*"
  ) {
    count += 1;
    cursor += 1;
  }
  return count;
}

function leadingStarCount(text: string): number {
  let count = 0;
  while (count < text.length && text[count] === "*") count += 1;
  return count;
}

function trailingStarCount(text: string): number {
  let count = 0;
  while (count < text.length && text[text.length - 1 - count] === "*") {
    count += 1;
  }
  return count;
}

/**
 * Toggle a Markdown inline marker around the selection (or cursor).
 * Empty selections insert the marker pair and place the cursor inside;
 * pressing the same shortcut between existing markers removes them.
 */
export function toggleInlineMark(view: EditorView, marker: string): boolean {
  const { state } = view;
  if (state.readOnly) return false;
  const markerLength = marker.length;
  const transaction = state.changeByRange((range) => {
    const { from, to } = range;
    const selected = state.sliceDoc(from, to);

    if (marker === "*") {
      if (selected.length === 0) {
        const beforeStars = countStarsBefore(state, from);
        const afterStars = countStarsAfter(state, to);
        const adjacentToWord =
          (from >= 2 && /\S/.test(state.sliceDoc(from - 2, from - 1))) ||
          (to + 1 < state.doc.length &&
            /\S/.test(state.sliceDoc(to + 1, to + 2)));
        if (beforeStars === 1 && afterStars === 1) {
          if (adjacentToWord) return { range };
          return {
            changes: [
              { from: from - 1, to: from, insert: "" },
              { from: to, to: to + 1, insert: "" },
            ],
            range: EditorSelection.cursor(from - 1),
          };
        }
        return {
          changes: { from, insert: "**" },
          range: EditorSelection.cursor(from + 1),
        };
      }

      const beforeStars = countStarsBefore(state, from);
      const afterStars = countStarsAfter(state, to);
      const externalItalic =
        beforeStars > 0 &&
        afterStars > 0 &&
        (beforeStars % 2 === 1 || afterStars % 2 === 1);
      if (externalItalic) {
        return {
          changes: [
            { from: from - 1, to: from, insert: "" },
            { from: to, to: to + 1, insert: "" },
          ],
          range: EditorSelection.range(from - 1, to - 1),
        };
      }

      const lead = leadingStarCount(selected);
      const trail = trailingStarCount(selected);
      if (
        lead > 0 &&
        trail > 0 &&
        selected.length > lead + trail &&
        (lead % 2 === 1 || trail % 2 === 1)
      ) {
        return {
          changes: {
            from,
            to,
            insert: selected.slice(1, selected.length - 1),
          },
          range: EditorSelection.range(
            from,
            from + selected.length - 2,
          ),
        };
      }
      return {
        changes: [
          { from, insert: "*" },
          { from: to, insert: "*" },
        ],
        range: EditorSelection.range(from + 1, to + 1),
      };
    }

    if (selected.length === 0) {
      const before = state.sliceDoc(Math.max(0, from - markerLength), from);
      const after = state.sliceDoc(
        to,
        Math.min(state.doc.length, to + markerLength),
      );
      if (before === marker && after === marker) {
        return {
          changes: [
            { from: from - markerLength, to: from, insert: "" },
            { from: to, to: to + markerLength, insert: "" },
          ],
          range: EditorSelection.cursor(from - markerLength),
        };
      }
      return {
        changes: { from, insert: marker + marker },
        range: EditorSelection.cursor(from + markerLength),
      };
    }

    if (
      selected.startsWith(marker) &&
      selected.endsWith(marker) &&
      selected.length >= markerLength * 2
    ) {
      return {
        changes: {
          from,
          to,
          insert: selected.slice(markerLength, selected.length - markerLength),
        },
        range: EditorSelection.range(
          from,
          from + selected.length - markerLength * 2,
        ),
      };
    }

    const before = state.sliceDoc(Math.max(0, from - markerLength), from);
    const after = state.sliceDoc(
      to,
      Math.min(state.doc.length, to + markerLength),
    );
    if (before === marker && after === marker) {
      return {
        changes: [
          { from: from - markerLength, to: from, insert: "" },
          { from: to, to: to + markerLength, insert: "" },
        ],
        range: EditorSelection.range(from - markerLength, to - markerLength),
      };
    }
    return {
      changes: [
        { from, insert: marker },
        { from: to, insert: marker },
      ],
      range: EditorSelection.range(from + markerLength, to + markerLength),
    };
  });
  view.dispatch(transaction, { scrollIntoView: true, userEvent: "input" });
  return true;
}

export function toggleBulletList(view: EditorView): boolean {
  const { state } = view;
  const lineNumbers = selectedLineNumbers(state);
  const nonBlankLines = lineNumbers.filter(
    (lineNumber) => state.doc.line(lineNumber).text.trim() !== "",
  );
  const allBullets =
    nonBlankLines.length > 0 &&
    nonBlankLines.every((lineNumber) =>
      BULLET_PREFIX_RE.test(state.doc.line(lineNumber).text),
    );
  return dispatchLineChanges(view, lineNumbers, (text, lineCount) => {
    if (lineCount > 1 && text.trim() === "") return null;
    const match = BULLET_PREFIX_RE.exec(text);
    if (allBullets) {
      return match ? `${match[1]}${match[2]}` : null;
    }
    if (match) return null;
    const leading = LEADING_INDENT_RE.exec(text)!;
    return `${leading[1]}- ${leading[2]}`;
  });
}

export function toggleTaskList(view: EditorView): boolean {
  const { state } = view;
  const lineNumbers = selectedLineNumbers(state);
  const nonBlankLines = lineNumbers.filter(
    (lineNumber) => state.doc.line(lineNumber).text.trim() !== "",
  );
  const allTasks =
    nonBlankLines.length > 0 &&
    nonBlankLines.every((lineNumber) =>
      TASK_LINE_RE.test(state.doc.line(lineNumber).text),
    );
  return dispatchLineChanges(view, lineNumbers, (text, lineCount) => {
    if (lineCount > 1 && text.trim() === "") return null;
    const task = TASK_LINE_RE.exec(text);
    if (allTasks) {
      if (!task) return null;
      const nextMark = task[3] === " " ? "x" : " ";
      return `${task[1]}${task[2]}[${nextMark}]${task[4]}${task[5]}`;
    }
    if (task) return null;
    const bullet = BULLET_PREFIX_RE.exec(text);
    if (bullet) return `${bullet[1]}- [ ] ${bullet[2]}`;
    const leading = LEADING_INDENT_RE.exec(text)!;
    return `${leading[1]}- [ ] ${leading[2]}`;
  });
}

export function toggleHeading(view: EditorView, level: number): boolean {
  const { state } = view;
  const lineNumbers = selectedLineNumbers(state);
  const nonBlankLines = lineNumbers.filter(
    (lineNumber) => state.doc.line(lineNumber).text.trim() !== "",
  );
  const allAtLevel =
    nonBlankLines.length > 0 &&
    nonBlankLines.every((lineNumber) => {
      const match = HEADING_RE.exec(state.doc.line(lineNumber).text);
      return match !== null && match[2].length === level;
    });
  return dispatchLineChanges(view, lineNumbers, (text, lineCount) => {
    if (lineCount > 1 && text.trim() === "") return null;
    const match = HEADING_RE.exec(text);
    if (allAtLevel) {
      if (!match) return null;
      return `${match[1]}${match[3]}`;
    }
    if (match) {
      if (match[2].length === level) return null;
      return `${match[1]}${"#".repeat(level)} ${match[3]}`;
    }
    const leading = LEADING_INDENT_RE.exec(text)!;
    return `${leading[1]}${"#".repeat(level)} ${leading[2]}`;
  });
}

function isBlankLine(text: string): boolean {
  return text.trim() === "";
}

function findBlockEnd(
  state: EditorState,
  startLine: number,
  itemIndent: number,
): number {
  const tabSize = state.tabSize;
  let endLine = startLine;
  let lineNumber = startLine + 1;
  while (lineNumber <= state.doc.lines) {
    const line = state.doc.line(lineNumber);
    if (isBlankLine(line.text)) {
      let next = lineNumber + 1;
      while (next <= state.doc.lines && isBlankLine(state.doc.line(next).text)) {
        next += 1;
      }
      if (
        next <= state.doc.lines &&
        indentWidth(indentText(state.doc.line(next).text), tabSize) >
          itemIndent
      ) {
        endLine = next;
        lineNumber = next + 1;
        continue;
      }
      break;
    }
    if (indentWidth(indentText(line.text), tabSize) > itemIndent) {
      endLine = lineNumber;
      lineNumber += 1;
      continue;
    }
    break;
  }
  return endLine;
}

function findPreviousSibling(
  state: EditorState,
  startLine: number,
  itemIndent: number,
): number | null {
  for (let lineNumber = startLine - 1; lineNumber >= 1; lineNumber -= 1) {
    const line = state.doc.line(lineNumber);
    if (isBlankLine(line.text)) return null;
    const width = indentWidth(indentText(line.text), state.tabSize);
    if (width < itemIndent) return null;
    if (width === itemIndent) {
      return isMarkdownListLine(line.text) ? lineNumber : null;
    }
  }
  return null;
}

function findNextSibling(
  state: EditorState,
  endLine: number,
  itemIndent: number,
): number | null {
  for (
    let lineNumber = endLine + 1;
    lineNumber <= state.doc.lines;
    lineNumber += 1
  ) {
    const line = state.doc.line(lineNumber);
    if (isBlankLine(line.text)) return null;
    const width = indentWidth(indentText(line.text), state.tabSize);
    if (width < itemIndent) return null;
    if (width === itemIndent) {
      return isMarkdownListLine(line.text) ? lineNumber : null;
    }
  }
  return null;
}

/**
 * Move the current list item and its indented sublist up or down among
 * sibling items. Non-list lines fall back to CodeMirror's normal line move.
 */
export function moveListBlock(
  view: EditorView,
  direction: "up" | "down",
): boolean {
  const { state } = view;
  if (state.readOnly) return false;
  const currentLine = state.doc.lineAt(state.selection.main.head);
  if (!isMarkdownListLine(currentLine.text)) {
    return direction === "up" ? moveLineUp(view) : moveLineDown(view);
  }
  const itemIndent = indentWidth(
    indentText(currentLine.text),
    state.tabSize,
  );
  const startLine = currentLine.number;
  const endLine = findBlockEnd(state, startLine, itemIndent);
  const itemStartPos = state.doc.line(startLine).from;
  const itemEndPos = state.doc.line(endLine).to;
  const lineBreakLength = state.lineBreak.length;
  let rangeStart: number;
  let rangeEnd: number;
  let replacement: string;
  let itemDelta: number;
  let siblingStartPos: number;
  let siblingEndPos: number;
  let siblingDelta: number;

  if (direction === "up") {
    const previousStart = findPreviousSibling(state, startLine, itemIndent);
    if (previousStart === null) return true;
    const previousStartPos = state.doc.line(previousStart).from;
    const previousEndPos = state.doc.line(startLine - 1).to;
    const previousBlock = state.doc.sliceString(
      previousStartPos,
      previousEndPos,
    );
    const itemBlock = state.doc.sliceString(itemStartPos, itemEndPos);
    rangeStart = previousStartPos;
    rangeEnd = itemEndPos;
    replacement = `${itemBlock}${state.lineBreak}${previousBlock}`;
    itemDelta = previousStartPos - itemStartPos;
    siblingStartPos = previousStartPos;
    siblingEndPos = previousEndPos;
    siblingDelta = itemBlock.length + lineBreakLength;
  } else {
    const nextStart = findNextSibling(state, endLine, itemIndent);
    if (nextStart === null) return true;
    const nextEnd = findBlockEnd(state, nextStart, itemIndent);
    const nextStartPos = state.doc.line(nextStart).from;
    const nextEndPos = state.doc.line(nextEnd).to;
    const itemBlock = state.doc.sliceString(itemStartPos, itemEndPos);
    const nextBlock = state.doc.sliceString(nextStartPos, nextEndPos);
    rangeStart = itemStartPos;
    rangeEnd = nextEndPos;
    replacement = `${nextBlock}${state.lineBreak}${itemBlock}`;
    itemDelta = nextBlock.length + lineBreakLength;
    siblingStartPos = nextStartPos;
    siblingEndPos = nextEndPos;
    siblingDelta = itemStartPos - nextStartPos;
  }

  const changeSet = state.changes({
    from: rangeStart,
    to: rangeEnd,
    insert: replacement,
  });
  const mapPosition = (position: number): number => {
    if (position >= itemStartPos && position <= itemEndPos) {
      return position + itemDelta;
    }
    if (position >= siblingStartPos && position <= siblingEndPos) {
      return position + siblingDelta;
    }
    return changeSet.mapPos(position, 1);
  };
  const ranges = state.selection.ranges.map((range) =>
    EditorSelection.range(mapPosition(range.anchor), mapPosition(range.head)),
  );
  view.dispatch({
    changes: changeSet,
    selection: EditorSelection.create(ranges, state.selection.mainIndex),
    scrollIntoView: true,
    userEvent: "move",
  });
  return true;
}
