// Keep in sync with src/obsidian_ai_hub/activity/categories.py (v1 shares the
// work taxonomy with the activity-log classifier). The planner also supports
// life categories, which are deliberately not passed to the screen-activity
// classifier: naps, bathing, and getting ready cannot be inferred from screen
// content.
export const ACTIVITY_CATEGORIES = [
  "開発",
  "調査・リサーチ",
  "事務・記録",
  "コミュニケーション",
  "インプット・読書",
  "創作・執筆",
  "学習",
  "趣味・休憩",
  "その他",
] as const;

export const LIFE_CATEGORIES = [
  "睡眠・昼寝",
  "食事",
  "入浴",
  "身支度",
] as const;

export const PLANNER_CATEGORIES = [
  "開発",
  "調査・リサーチ",
  "事務・記録",
  "コミュニケーション",
  "インプット・読書",
  "創作・執筆",
  "学習",
  "趣味・休憩",
  ...LIFE_CATEGORIES,
  "その他",
] as const;

export type ActivityCategory = (typeof ACTIVITY_CATEGORIES)[number];
export type PlannerCategory = (typeof PLANNER_CATEGORIES)[number];
