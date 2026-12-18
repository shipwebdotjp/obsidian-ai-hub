# Activity Log 改善の方向性と現行構成

状態: 段階5A・5B実装済み（2026-12-18）。

- 決定記録: [ai_wiki/10-Decisions-Integrations.md](../../ai_wiki/10-Decisions-Integrations.md)
- 段階5A 本番接続の仕様・操作シナリオ契約: [stage5-connection.md](stage5-connection.md)
- 段階5B カメラ観測常設化の仕様・操作シナリオ契約: [stage5-camera.md](stage5-camera.md)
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
| 画面・OCR・既存要約 | 作業内容の注釈 | 既存15分観測 `activity_logs` |
| PC時間層（Activity pilot） | 在席・操作・アプリ滞在・短い切り替えの時間軸 | `activity/sampler.py` → `logs/activity_pilot/*.jsonl` |
| カメラ観測（任意） | 在席・手元の端末・食事などの限定された事実 | `activity/camera_sampler.py` → `logs/activity_camera/*.jsonl` |
| プランナー | 本人の予定・確定記録 | `planner_time_entries`（正本） |
| 本人による確認・修正 | 意味付けと最終判断 | 常に残す。自動確定しない |

Activity pilot は名称こそ pilot だが、現在は5Aの候補生成で時間軸として使う現役の構成要素である。
`logs/activity_pilot` を削除すると該当日は従来の15分観測セッションへフォールバックする。

## 現行の処理経路

```text
logs/activity_pilot/*.jsonl（PC時間層） ─┐
activity_logs（15分画面要約・読取専用） ─┼─> activity/observations.py
logs/activity_camera/*.jsonl（任意）   ─┘         │
                                                  ▼
                                   activity/shadow_candidates.py
                                   （粗い候補ブロック・根拠・競合保持）
                                                  │
                                                  ▼
                                   planner/activity_candidates.py
                                                  │
                                                  ▼
                         プランナー timeline API の activity_candidates
                                                  │
                         本人の確認時のみ planner_time_entries へ確定・却下
```

- 候補生成・表示は読み取り専用。`activity_logs`・Activity pilot ファイル・カメラ事実は書き換えない。
- カメラが無効・未設定・失敗・ロック中の期間も、PC時間層＋画面要約だけで候補生成を継続する。
- カメラ事実は採用属性 `person_present` と `object_use` のみを使い、`head_direction` などは使わない。
  1枚のフレームから区間全体の活動を断定せず、競合は `unknown_conflict` として残す。
- カメラ画像は `SCREENSHOT_PATH/YYYY/MM/DD/camera_*.jpg`、事実は
  `logs/activity_camera/YYYY-MM-DD.jsonl` に保存する。画像・事実の自動保持期限・清掃は設けていない。
- カメラ推論は既定でローカル Ollama。外部送信は `opencode_go` かつ `allow_external: true` の
  明示設定時のみで、生レスポンスは保存しない。
- 並行活動・背景情報は候補表示・根拠に含めるが、5AではDB保存しない。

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
