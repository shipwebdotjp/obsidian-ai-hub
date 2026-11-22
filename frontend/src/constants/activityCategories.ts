// Keep in sync with src/obsidian_ai_hub/activity/categories.py (v1 shares the activity taxonomy).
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

export type ActivityCategory = (typeof ACTIVITY_CATEGORIES)[number];
