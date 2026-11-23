export type PlannerViewMode = "month" | "week";

const STORAGE_KEY = "obsidian-ai-hub:planner-view-mode";

function readStoredMode(): string | null {
  try {
    if (typeof window === "undefined") return null;
    return window.localStorage?.getItem(STORAGE_KEY) ?? null;
  } catch {
    // ストレージがブロックされている環境では保存値なしとして扱う。
    return null;
  }
}

/**
 * 最後に開いていた表示（月／週）。未保存・不正値のときは月を返す。
 */
export function getPlannerViewMode(): PlannerViewMode {
  return readStoredMode() === "week" ? "week" : "month";
}

export function setPlannerViewMode(mode: PlannerViewMode): void {
  try {
    if (typeof window === "undefined") return;
    window.localStorage?.setItem(STORAGE_KEY, mode);
  } catch {
    // 保存できなくても表示の切り替えは続行する。
  }
}
