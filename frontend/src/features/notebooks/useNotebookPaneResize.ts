import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import {
  PANE_HANDLE_WIDTH,
  type PaneResizeHandleProps,
} from "../../hooks/usePaneResize";

export const SOURCES_PANE_DEFAULT_WIDTH = 320;
export const SOURCES_PANE_MIN_WIDTH = 240;
export const SOURCES_PANE_MAX_WIDTH = 480;
export const CHATS_PANE_DEFAULT_WIDTH = 360;
export const CHATS_PANE_MIN_WIDTH = 300;
export const CHATS_PANE_MAX_WIDTH = 560;
/** 3ペイン時に中央（ノート）が確保する最小幅。 */
export const CENTER_PANE_MIN_WIDTH = 400;

const WIDTHS_STORAGE_KEY = "notebooks:pane-widths";
const KEYBOARD_STEP = 16;

export interface NotebookPaneWidths {
  sources: number;
  chats: number;
}

interface UseNotebookPaneResizeOptions {
  /** 詳細コンテナの実測幅。3ペイン以外（計測前含む）は null を渡す。 */
  wideContainerWidth: number | null;
  sourcesOpen: boolean;
  chatsOpen: boolean;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

function readStoredWidths(): NotebookPaneWidths {
  const fallback: NotebookPaneWidths = {
    sources: SOURCES_PANE_DEFAULT_WIDTH,
    chats: CHATS_PANE_DEFAULT_WIDTH,
  };
  try {
    const raw = window.localStorage.getItem(WIDTHS_STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<NotebookPaneWidths>;
    return {
      sources:
        typeof parsed.sources === "number"
          ? clamp(
              parsed.sources,
              SOURCES_PANE_MIN_WIDTH,
              SOURCES_PANE_MAX_WIDTH,
            )
          : fallback.sources,
      chats:
        typeof parsed.chats === "number"
          ? clamp(parsed.chats, CHATS_PANE_MIN_WIDTH, CHATS_PANE_MAX_WIDTH)
          : fallback.chats,
    };
  } catch {
    return fallback;
  }
}

function persistWidths(widths: NotebookPaneWidths): void {
  try {
    window.localStorage.setItem(WIDTHS_STORAGE_KEY, JSON.stringify(widths));
  } catch {
    // Storage が使えない環境でもリサイズ自体は機能させる。
  }
}

/**
 * 資料（左）・会話（右）の2ペイン幅をドラッグで調整する。
 * 保存するのはユーザーの希望幅であり、コンテナ縮小時のクランプは表示時にだけ適用する
 * （一時的な狭幅で希望幅を上書きしない）。中央ペインが最小幅を下回らないよう、
 * コンテナ幅から上限を導く。
 */
export function useNotebookPaneResize({
  wideContainerWidth,
  sourcesOpen,
  chatsOpen,
}: UseNotebookPaneResizeOptions) {
  const [widths, setWidths] = useState<NotebookPaneWidths>(readStoredWidths);
  const [draggingSide, setDraggingSide] = useState<"sources" | "chats" | null>(
    null,
  );
  const widthsRef = useRef(widths);
  widthsRef.current = widths;
  const containerWidthRef = useRef(wideContainerWidth);
  containerWidthRef.current = wideContainerWidth;
  const openRef = useRef({ sources: sourcesOpen, chats: chatsOpen });
  openRef.current = { sources: sourcesOpen, chats: chatsOpen };
  const dragStateRef = useRef<{
    side: "sources" | "chats";
    startX: number;
    startSources: number;
    startChats: number;
    startDesiredSources: number;
    startDesiredChats: number;
  } | null>(null);
  const prevBodyStylesRef = useRef<{ cursor: string; userSelect: string } | null>(
    null,
  );
  // ドラッグ中のpointermoveをrAFへ間引くための保留座標。
  const pendingClientXRef = useRef<number | null>(null);
  const dragRafRef = useRef<number | null>(null);

  const maxForSide = useCallback(
    (side: "sources" | "chats", current: NotebookPaneWidths): number => {
      const containerWidth = containerWidthRef.current;
      const rangeMax = side === "sources" ? SOURCES_PANE_MAX_WIDTH : CHATS_PANE_MAX_WIDTH;
      if (containerWidth === null) return rangeMax;
      const { sources: sourcesIsOpen, chats: chatsIsOpen } = openRef.current;
      let otherWidth = 0;
      if (side === "sources") {
        if (chatsIsOpen) otherWidth = current.chats;
      } else if (sourcesIsOpen) {
        otherWidth = current.sources;
      }
      const handleTotal =
        (sourcesIsOpen ? PANE_HANDLE_WIDTH : 0) + (chatsIsOpen ? PANE_HANDLE_WIDTH : 0);
      const byCenter =
        containerWidth - otherWidth - CENTER_PANE_MIN_WIDTH - handleTotal;
      return Math.max(
        side === "sources" ? SOURCES_PANE_MIN_WIDTH : CHATS_PANE_MIN_WIDTH,
        Math.min(rangeMax, byCenter),
      );
    },
    [],
  );

  const clampWidths = useCallback(
    (
      current: NotebookPaneWidths,
      containerWidth: number,
    ): NotebookPaneWidths => {
      const { sources: sourcesIsOpen, chats: chatsIsOpen } = openRef.current;
      const handleTotal =
        (sourcesIsOpen ? PANE_HANDLE_WIDTH : 0) + (chatsIsOpen ? PANE_HANDLE_WIDTH : 0);
      const maxTotal =
        containerWidth - CENTER_PANE_MIN_WIDTH - handleTotal;
      const sourcesContribution = sourcesIsOpen ? current.sources : 0;
      const chatsContribution = chatsIsOpen ? current.chats : 0;
      if (sourcesContribution + chatsContribution <= maxTotal) return current;
      let overflow =
        sourcesContribution + chatsContribution - maxTotal;
      let { sources, chats } = current;
      if (chatsIsOpen) {
        const reducible = chats - CHATS_PANE_MIN_WIDTH;
        const reduction = Math.min(reducible, overflow);
        chats -= reduction;
        overflow -= reduction;
      }
      if (overflow > 0 && sourcesIsOpen) {
        sources = Math.max(
          SOURCES_PANE_MIN_WIDTH,
          sources - overflow,
        );
      }
      return { sources, chats };
    },
    [],
  );

  // 表示幅は希望幅をその場でクランプしたもの。保存対象は希望幅のまま保持する。
  const displayWidths =
    wideContainerWidth === null
      ? widths
      : clampWidths(widths, wideContainerWidth);
  const displayWidthsRef = useRef(displayWidths);
  displayWidthsRef.current = displayWidths;

  const restoreBodyStyles = useCallback(() => {
    const prev = prevBodyStylesRef.current;
    if (!prev) return;
    document.body.style.cursor = prev.cursor;
    document.body.style.userSelect = prev.userSelect;
    prevBodyStylesRef.current = null;
  }, []);

  const applyDrag = useCallback(
    (clientX: number) => {
      const drag = dragStateRef.current;
      if (!drag) return;
      const desired = widthsRef.current;
      const displayed = displayWidthsRef.current;
      let nextWidths: NotebookPaneWidths;
      if (drag.side === "sources") {
        nextWidths = {
          sources: clamp(
            drag.startSources + (clientX - drag.startX),
            SOURCES_PANE_MIN_WIDTH,
            maxForSide("sources", displayed),
          ),
          chats: desired.chats,
        };
      } else {
        nextWidths = {
          sources: desired.sources,
          chats: clamp(
            drag.startChats - (clientX - drag.startX),
            CHATS_PANE_MIN_WIDTH,
            maxForSide("chats", displayed),
          ),
        };
      }
      // pointerup直前のdeltaを取りこぼさないよう、refを同期的に進める。
      widthsRef.current = nextWidths;
      setWidths(nextWidths);
    },
    [maxForSide],
  );

  const flushPendingDrag = useCallback(() => {
    if (dragRafRef.current !== null) {
      cancelAnimationFrame(dragRafRef.current);
      dragRafRef.current = null;
    }
    const pendingX = pendingClientXRef.current;
    pendingClientXRef.current = null;
    if (pendingX !== null) applyDrag(pendingX);
  }, [applyDrag]);

  const handleWindowMove = useCallback(
    (event: PointerEvent) => {
      pendingClientXRef.current = event.clientX;
      if (dragRafRef.current !== null) return;
      dragRafRef.current = requestAnimationFrame(() => {
        dragRafRef.current = null;
        const pendingX = pendingClientXRef.current;
        pendingClientXRef.current = null;
        if (pendingX !== null) applyDrag(pendingX);
      });
    },
    [applyDrag],
  );

  const handleWindowUp = useCallback(() => {
    const drag = dragStateRef.current;
    if (!drag) return;
    flushPendingDrag();
    dragStateRef.current = null;
    setDraggingSide(null);
    const finalWidths = widthsRef.current;
    if (
      finalWidths.sources !== drag.startDesiredSources ||
      finalWidths.chats !== drag.startDesiredChats
    ) {
      persistWidths(finalWidths);
    }
    window.removeEventListener("pointermove", handleWindowMove);
    window.removeEventListener("pointerup", handleWindowUp);
    window.removeEventListener("pointercancel", handleWindowUp);
    restoreBodyStyles();
  }, [flushPendingDrag, handleWindowMove, restoreBodyStyles]);

  useEffect(() => {
    return () => {
      if (dragRafRef.current !== null) {
        cancelAnimationFrame(dragRafRef.current);
        dragRafRef.current = null;
      }
      pendingClientXRef.current = null;
      dragStateRef.current = null;
      window.removeEventListener("pointermove", handleWindowMove);
      window.removeEventListener("pointerup", handleWindowUp);
      window.removeEventListener("pointercancel", handleWindowUp);
      restoreBodyStyles();
    };
  }, [handleWindowMove, handleWindowUp, restoreBodyStyles]);

  const makePointerDown =
    (side: "sources" | "chats") =>
    (event: ReactPointerEvent<HTMLElement>) => {
      if (!event.isPrimary) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      event.currentTarget.focus?.({ preventScroll: true });
      const desired = widthsRef.current;
      const displayed = displayWidthsRef.current;
      dragStateRef.current = {
        side,
        startX: event.clientX,
        startSources: displayed.sources,
        startChats: displayed.chats,
        startDesiredSources: desired.sources,
        startDesiredChats: desired.chats,
      };
      setDraggingSide(side);
      prevBodyStylesRef.current = {
        cursor: document.body.style.cursor,
        userSelect: document.body.style.userSelect,
      };
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
      window.addEventListener("pointermove", handleWindowMove);
      window.addEventListener("pointerup", handleWindowUp);
      window.addEventListener("pointercancel", handleWindowUp);
    };

  const makeKeyDown =
    (side: "sources" | "chats") =>
    (event: ReactKeyboardEvent<HTMLElement>) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const direction = event.key === "ArrowRight" ? 1 : -1;
      const desired = widthsRef.current;
      const displayed = displayWidthsRef.current;
      // 左ペインは右方向で拡大、右ペインは左方向で拡大する。
      const delta =
        side === "sources" ? direction * KEYBOARD_STEP : -direction * KEYBOARD_STEP;
      if (side === "sources") {
        const next = clamp(
          displayed.sources + delta,
          SOURCES_PANE_MIN_WIDTH,
          maxForSide("sources", displayed),
        );
        if (next === displayed.sources) return;
        const updated = { sources: next, chats: desired.chats };
        widthsRef.current = updated;
        setWidths(updated);
        persistWidths(updated);
      } else {
        const next = clamp(
          displayed.chats + delta,
          CHATS_PANE_MIN_WIDTH,
          maxForSide("chats", displayed),
        );
        if (next === displayed.chats) return;
        const updated = { sources: desired.sources, chats: next };
        widthsRef.current = updated;
        setWidths(updated);
        persistWidths(updated);
      }
    };

  const makeHandleProps = (
    side: "sources" | "chats",
  ): PaneResizeHandleProps => ({
    onPointerDown: makePointerDown(side),
    onKeyDown: makeKeyDown(side),
    role: "separator",
    "aria-orientation": "vertical",
    "aria-valuenow":
      wideContainerWidth === null
        ? undefined
        : Math.round(
            ((side === "sources"
              ? displayWidths.sources
              : displayWidths.chats) /
              wideContainerWidth) *
              100,
          ),
    "aria-valuemin": 0,
    "aria-valuemax": 100,
    tabIndex: 0,
  });

  return {
    sourcesWidth: displayWidths.sources,
    chatsWidth: displayWidths.chats,
    sourcesHandleProps: makeHandleProps("sources"),
    chatsHandleProps: makeHandleProps("chats"),
    sourcesDragging: draggingSide === "sources",
    chatsDragging: draggingSide === "chats",
  };
}
