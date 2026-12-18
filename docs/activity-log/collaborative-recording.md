# 段階 4 協調記録の表現仕様とローカル試作

## 目的と範囲

シャドー推薦の結果を、本人が確認・修正してプランナー記録にできる形へ整えるための
表現と操作を確認する。この段階ではローカル試作画面だけで確認し、確定・却下による
`planner_time_entries` への書き込みや本番 UI の変更は行わない。

## 候補の表現

1 つの候補は、プランナーの粗い時間ブロック（例: 15〜30 分）を単位とする。
その中に含まれる複数のカメラ観測は、ブロック全体の行動へ拡張せず、時刻付きの根拠として
並べる。

```json
{
  "candidate_id": "proto_2026-12-17T23:02",
  "date": "2026-12-17",
  "frame_ids": ["2026-12-17T23:02", "2026-12-17T23:27"],
  "time_label": "23:02〜23:30",
  "time_source": "current_candidate",
  "status": "mixed_observations | present | present_with_in_use | likely_away | unknown_conflict | presence_unknown | unknown_no_camera",
  "confidence": "high | medium | low",
  "primary_activity": {
    "category": "開発 または null",
    "title": "開発 / 離席の可能性 / 未確定 など",
    "suggested_screen_category": "画面候補のカテゴリ",
    "is_placeholder": false
  },
  "concurrent_activities": [
    {"label": "タブレット操作", "source": "camera.facts-v2", "removable": true}
  ],
  "background_info": [
    {"label": "YouTube（BGM）", "source": "screen_summary", "removable": true}
  ],
  "evidence": {
    "screens": [],
    "pcs": [],
    "cameras": [],
    "unknowns": []
  },
  "quick_choices": [],
  "headline": "確かさに応じた候補の説明"
}
```

### 粒度と時間の原則

- プランナーに記録する粒度は粗いブロックのまま。内訳（脱機時間、PC 操作時間、並行活動）は
  根拠・詳細として必要時に見せる。
- `concurrent_activities` は主活動と別枠。並行活動を時間集計する場合も、主活動の合計に
  二重計上せず「その活動を含む区間の長さ」として別集計する。
- `background_info`（BGM など）は時間集計に含めない。
- 同一ブロック内で複数フレームの在席・不在が混在する場合は `mixed_observations` とし、
  1 枚のフレームからブロック全体の離席・在席を断定しない。各観測時刻を根拠に残す。

### 確かさと表現

- `confidence` の目安:
  - `high`: 画面要約が撮影時刻に近く（5 分以内）、PC 状態が操作あり／前面表示、カメラで在席確認、
    追加の不明点がない
  - `medium`: 在席は確認できるが、画面との時間差・PC 状態・一部の対象の判別不能などがある
  - `low`: 離席の可能性、観測競合、在席不明、カメラ未確認、ブロック内で観測が混在
- 低い確かさや欠落時は、根拠を分けて表現する。
  - 画面のみの断定を弱める例: 「画面では設定画面が表示されていたが、撮影時に在席を確認できなかった」
  - 競合時: 「画面では…が表示され、PC状態はPC操作ありだったが、撮影時に在席を確認できず観測が競合している」
  - カメラ未確認: 画面事実と PC 状態だけを示し、カメラ観測がないことを明示する。
  - 在席・離席は単発フレームの時刻に限定し、区間全体を断定しない。

### 不在・未確定候補の選択肢

`likely_away`、`unknown_conflict`、`presence_unknown`、`unknown_no_camera`、
`mixed_observations` では、本人が短い操作で意味付けできる選択肢を出す。

- 入浴（カテゴリ `入浴`）
- 休憩（カテゴリ `趣味・休憩`）
- その他（カテゴリ `その他`）
- 記録しない（候補を却下）
- 画面候補を採用（競合・在席不明・カメラ未確認で画面候補カテゴリがある場合）

### 編集操作

- 主活動: カテゴリ選択で変更できる。未確定候補では選択肢ボタンから選べる。
- 並行活動: チップで表示し、追加・削除・「主活動にする」入れ替えができる。
- 背景情報: 追加・削除ができる。
- 候補を見て思い出した活動・補足: 自由メモ。
- 判断: `記録する` / `違う` / `あとで`。
- 試作では編集内容をブラウザの localStorage に保存し、フィードバック JSON を
  ダウンロードできる。DB へは書き込まない。

## ローカル試作画面の生成

段階 3 のシャドー推薦 JSON から、候補カードの JSON と自己完結 HTML を生成する。

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation collaborative-prototype \
  --run-label phase1 \
  --date 2026-12-17
```

出力:

```text
logs/activity_camera_validation/phase1/prototype/2026-12-17/
  candidate_cards.json
  collaborative_recording.html
```

HTML をブラウザで開き、候補を確認・編集して「フィードバックJSONをダウンロード」で
`collaborative-feedback-2026-12-17.json` を保存する。

## 試作で確認する観点と指標

フィードバック JSON の `metrics` で次を集計する。

- `cards_total`, `cards_modified`, `decisions`（record / dismiss / later）
- `primary_changes`, `swaps`
- `concurrent_added`, `concurrent_removed`
- `background_added`, `background_removed`
- `recalled_texts`（候補を見て思い出した活動・補足の入力数）

あわせて、次を主観的に確認する。

- 主活動・並行活動・根拠の修正内容は妥当か
- 推薦が細かすぎる／根拠が足りない／誤認があると感じた件数
- 候補を見て思い出して追加・修正できた活動があるか

## 段階 5 のスキーマ方針への反映（暫定）

- 初期の本番接続では、既存の `planner_time_entries` が持つ主カテゴリ・タイトル・時刻だけを
  既存の確定経路（`source_ref` 重複防止）で書き込む。
- 並行活動・背景情報の構造化保存は、この試作の利用結果で日常的に必要なことが確認されるまで
  DB スキーマに追加しない。候補の根拠・フィードバックとしてローカルに残す。
- 背景情報は時間集計に含めない。並行活動を将来保存する場合は、主活動と二重計上しない
  別枠の集計単位（区間の長さ）とし、主活動の入れ替え操作と矛盾しない構造にする。
- 既存のプランナー活動候補 UI へ載せる場合は、候補ブロックの詳細／日ログパネルに
  `主活動・並行活動・背景情報・根拠・確かさ` を表示し、確定・却下の書き込み経路は段階 5 の
  操作シナリオ契約と実装に含める。

## この段階でやらないこと

- `planner_time_entries` への確定・却下の書き込み
- 本番プランナー Web UI の変更
- 並行活動・背景情報の DB スキーマ追加
- 候補の自動確定、細かい切り替えの逐一記録
