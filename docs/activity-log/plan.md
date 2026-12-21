# Activity Log 改善の方向性と現行構成

状態: 段階6区間化まで実装済み（2026-12-19）。

- 決定記録: [ai_wiki/10-Decisions-Integrations.md](../../ai_wiki/10-Decisions-Integrations.md)
- 段階6 区間正本の仕様・操作シナリオ契約: [segment-log.md](segment-log.md)
- 段階5A 本番接続の仕様・操作シナリオ契約（候補入力源は段階6に置き換え）: [stage5-connection.md](stage5-connection.md)
- 段階5B カメラ観測常設化の仕様・操作シナリオ契約: [stage5-camera.md](stage5-camera.md)
- 画面スクリーンショットの取得範囲・保持ルール: [screenshot-retention.md](screenshot-retention.md)
- 段階3-1 共通観測レコードと粗い候補ブロック（履歴資料）: [shadow-candidates.md](shadow-candidates.md)
- 関連: [Activity pilot](../activity-pilot/README.md)、
  [プランナー時間ログ仕様](../planner-time-log/specification.md)

## 目指すもの

Activity Log の主目的は、活動カテゴリを正確に当てることではなく、
**自分の時間がどこに消えているかを可視化し、プランナーへの記録を楽にすること**に置く。
特に、本人の記憶に残らない隙間時間（AI の応答待ちに開いた X、意図せず続いた YouTube、
手元の端末での並行活動、離席中に画面だけ表示されていた時間）を拾うことを重視する。

成功は次の 3 点で判断する。

1. **昨日の時間の使い方を説明できる**
   - 何にどれくらい時間を使ったか、記憶に残っていない時間がどれくらいあるか
   - どの程度が推定で、どこが不明か
2. **プランナーへの記録が楽になる**
   - 一から思い出さず、推薦候補を確認・修正するだけで済む
   - 細かい活動を逐一入力しなくてよい
3. **時間の使い方を改善するヒントが得られる**
   - 脱線のきっかけ、作業への復帰、隙間時間の量と変化

本人の注意・意図・目的の自動確定は目標にしない。必要な部分は本人の確認・補足で埋める。

## 観測と解釈を分ける

| 情報源 | 役割 | 現行の置き場所 |
| --- | --- | --- |
| 画面証拠 | 区間判断の材料（変化点のスクリーンショット・OCR・クリップボード） | `activity/evidence.py` → `logs/activity_evidence/*.jsonl` |
| PC時間層（Activity pilot） | 在席・操作・アプリ滞在・短い切り替えの時間軸 | `activity/sampler.py` → `logs/activity_pilot/*.jsonl` |
| カメラ観測（任意） | 在席（ローカルVision）・手元の端末・食事などの限定された事実 | `activity/camera_sampler.py` → `logs/activity_camera/*.jsonl` |
| 活動区間（正本） | 決定論的な時間会計＋LLM解釈の区間レコード | `activity_segments` テーブル |
| プランナー | 本人の予定・確定記録 | `planner_time_entries`（正本） |
| 本人による確認・修正 | 意味付けと最終判断 | 常に残す。自動確定しない |

旧15分観測 `activity_logs` は実行経路から外れた。テーブルとデータは
削除せず残置するが、互換ビュー・フォールバックには使わない。

## 現行の処理経路

```text
logs/activity_pilot/*.jsonl（PC時間層） ─┐
logs/activity_evidence/*.jsonl（画面証拠）─┼─> activity/timeline.py（決定論的な区間会計・区間化）
logs/activity_camera/*.jsonl（任意）     ─┘         │
  presence/*.jsonl（ローカルVision在席）              ▼
                                   activity/interpretation.py（翌日バッチで区間解釈）
                                                  │
                                                  ▼
                                   activity_segments（活動ログ正本）
                                                  │
                                                  ▼
                         planner/activity_candidates.py → timeline API の activity_candidates
                                                  │
                         本人の確認時のみ planner_time_entries へ確定・却下
```

- 候補生成・表示は読み取り専用。区間レコード・観測ファイル・カメラ事実は書き換えない。
- カメラが無効・未設定・失敗・ロック中の期間も、区間は unknown のまま成立する（フォールバックはしない）。
- カメラ事実は採用属性 `person_present` と `object_use` のみを使い、`head_direction` などは使わない。
  1枚のフレームから区間全体の活動を断定せず、競合は `unknown_conflict` として残す。
- 画面スクリーンショットはフォーカスウィンドウだけをJPEGで保存し（失敗時は
  フォーカスディスプレイ）、7日未満は全量、7〜29日は1時間に1枚、30日以上は
  1日最大4枚へ間引く。保持PNGは7日以上でJPEG化する。証拠JSONL・区間DBは
  書き換えない（詳細は [screenshot-retention.md](screenshot-retention.md)）。
- カメラ画像は `SCREENSHOT_PATH/YYYY/MM/DD/camera_*.jpg`、事実は
  `logs/activity_camera/YYYY-MM-DD.jsonl`、在席は `logs/activity_camera/presence/` に保存する。
  カメラ画像・事実の自動保持期限・清掃は設けていない（画面スクリーンショットの
  保持ルールの対象外）。
- カメラ推論は既定で設定されたプロバイダー境界に従う。外部送信は `opencode_go` かつ
  `allow_external: true` の明示設定時のみで、生レスポンスは保存しない。在席検出はローカルVisionのみ。
- 並行活動は区間レコードの解釈フィールドとして保存し、候補表示・根拠に含める。

## 経緯

- **段階1**: Activity pilot サンプルの区間化、短い切り替え・遷移・未申告時間・15分観測との突き合わせを実装。
- **段階2**: カメラ事実抽出 facts-v2 を少数フレームで検証し、在席と `object_use` を採用属性として選定。
- **段階3-1**: 3ソース共通の `Observation` 型と粗い候補ブロック生成を実装。
- **段階3-2 / 段階4改善**: 追加比較と試作改善は省略し、5Aの限定接続へ判断。
- **段階5A**: PC時間層＋画面要約＋任意カメラ事実をプランナー候補へ接続。確認・却下のみ既存
  `planner_time_entries` 経路へ保存。
- **段階5B**: 任意設定のカメラ常駐sampler、日別事実JSONL、ローカル/明示外部プロバイダー境界を実装。
- **検証コード整理**: 本番共有部分を `activity/camera.py`・`camera_facts.py`・`camera_systemone.py` へ
  移設し、検証専用 `activity/camera_validation/` と旧検証フォルダ読み込み経路を削除。
  検証データ・手順書も削除した（経緯は Git 履歴と ADR を参照）。
- **段階6**: 活動ログ正本を区間レコード（`activity_segments`）へ完全置換。時間会計と
  区間化は決定論的に計算し、1分ビンのペナルティ付き最適分割で粗い区間へ統合する。
  当日は固定ラグ付きで確定済みプレフィックスを凍結し、末尾の進行中区間を provisional
  としてプランナーに表示する。LLM は確定区間の意味付けだけを増分の小バッチで判断する。
  カメラ在席はローカルVisionで高頻度化し、画面証拠は変化トリガーで取得する。
  旧 `activity_logs` は削除せず実行経路から外す。新しい常駐プロセスは増やさない。
