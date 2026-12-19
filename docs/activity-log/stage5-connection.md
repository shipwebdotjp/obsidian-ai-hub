# 段階5A 本番接続の仕様と操作シナリオ契約

> 注記（2026-12-19）: 候補の入力源は段階6で `activity_segments` 区間正本へ
> 置き換わった。本書の確定・却下の操作シナリオ契約はそのまま有効だが、
> 15分観測フォールバック等の入力源の記述は [segment-log.md](segment-log.md) を正とする。

状態: 段階5A実装（2026-12-18）。カメラの日常撮影・ローカル推論の常設運用は5Bとして分離し、
ここではPC時間層（Activity pilot）＋15分画面要約の候補をプランナー活動候補UIへ接続する。

## スコープ

- 入力:
  - `logs/activity_pilot/*.jsonl`（Activity pilot の10秒サンプル、読み取り専用）
  - `activity_logs`（既存15分画面要約、読み取り専用）
  - 任意: `ACTIVITY_CAMERA_FACTS_DIR`（`activity_camera.storage.facts_dir`）の日別JSONL
    （採用属性 `person_present` / `object_use` のみ。カメラ取得は既定OFF・任意）
- 出力: プランナー timeline API の `activity_candidates`。候補表示は読み取り専用。
- 書き込み: 本人が確定・却下した場合のみ既存の `planner_time_entries` 経路へ書く。
- 並行活動・背景情報は候補APIの表示・根拠に含めるが、DBスキーマへ追加しない。
- `activity_logs`・Activity pilot ファイル・カメラ検証ファイルは書き換えない。

## 候補生成

- Activity pilot 区間がある日は `activity/shadow_candidates.py` の粗い候補ブロックを使う。
  - PC時間層（操作あり／前面表示／待機／ロック・離席の10秒区間）を時間軸にする。
  - 15分観測は同カテゴリ・30分ギャップ・末尾15分のセッションとして注釈する。
  - 5分未満のアプリ切り替えは候補にせず、根拠の短い切り替え件数に留める。
  - 画面注釈のない区間は `unknown`、PC `active_input` とカメラ `absent` の同時観測は
    `unknown_conflict` として表示する。
- Activity pilot 区間がない日は従来の15分観測セッションにフォールバックする（後方互換）。
- 候補IDは `act_<date>_<start HHMM>_<hash>`。ブロックIDから決定的に導出し、再取得で同じ
  候補は同じIDになる。確定済み・却下済みの `source_ref` がある候補、記録と50%以上重なる
  候補、未来の候補は出さない。
- 候補は既存項目に加えて次を返す:
  - `status`: `known` / `unknown` / `unknown_conflict`
  - `confidence`: `high` / `medium` / `low`
  - `concurrent_activities`: カメラ事実由来の使用中対象（表示のみ）
  - `background_info`: 背景情報（5Aでは空。時間集計・DB保存対象外）
  - `evidence`: `screen` / `pc` / `camera` / `unknown_reasons`

## 操作シナリオ契約

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 候補表示 | PC時間層ファイル・`activity_logs`（SELECTのみ）・任意のローカル `facts-v2`。正本は各観測ファイル/テーブル | `candidate_id` = `act_<date>_<HHMM>_<hash>`（ブロックから決定的） | なし | プランナー timeline API / 日ログパネル / 週グリッド | 入力欠落・不正観測は読み飛ばし。パイロット区間がない日は15分観測セッションへフォールバック。カメラ未設定でも候補生成を継続 | なし |
| 本人による確定 | `candidate_id` + 本人が編集した `title` / `category_id` / `start_at` / `end_at`（既存の任意 `note`）。カテゴリの正本はユーザー管理 `categories` | `candidate_id` と `source_ref`（`source='activity'`）、`entry_id`（`pte_`） | `planner_time_entries` に `source='activity'`, `status='recorded'` の1行 | timeline（確定記録として）、日ログパネル、日次サマリー | 候補再導出と不一致・既処理は404/409。未知カテゴリ、5分未満、未来、同じ候補への二重確定は409/400。カテゴリ・タイトル未入力の未確定候補は400。失敗時は1行も書かない | ローカルDBに記録1行（外部書き込みなし） |
| 確定後の表示 | `planner_time_entries` の recorded 行 | `entry_id` / `source_ref` | 既存行をそのまま参照 | timeline / 日ログパネル / 日次サマリー | 同一 `source_ref` は一意索引と状態検査で再作成しない。編集・削除・復元は既存契約に従う | なし |
| 候補の却下 | `candidate_id` | `source_ref`（`source='activity'`） | `planner_time_entries` に `status='skipped'` の1行 | timeline（非表示）、トーストの元に戻す | 既処理は409。対象なし404。`activity_logs` は変更しない | 非表示（restoreで解除） |
| 却下の復元 | `entry_id` | `entry_id` / `source_ref` | skipped行を削除 | timeline（候補が再表示） | 対象なし404 | 非表示の解除 |

### 継承する既存境界

- 確定・却下の書き込みは既存 `planner_time_entries` のみ。`activity_logs`、観測JSONL、
  カメラ画像・生レスポンス、他サービスは書き換えない。
- 新しいDBテーブル・列は追加しない。並行活動・背景情報は候補表示と根拠に含めるが、
  確定時は保存しない。
- 自動確定・自動却下はしない。確かさが低い候補や `unknown_conflict` も人間が明示的に
  カテゴリ・タイトルを入力して確定するまで記録を作らない。
- カメラは5Aでは任意。日常撮影・保存期間・削除手順・ローカル推論運用は5Bで決める。

## フォールバックと既存互換

- `ACTIVITY_PILOT_DIR`（既定: `logs/activity_pilot`）にその日のサンプルがない日は、
  従来の15分観測セッション候補を返す。既存テスト・既存データの振る舞いを壊さない。
- `activity_candidates` の既存フィールドは維持し、UIは追加フィールドを任意として扱う。
- 確認済み・却下済みの候補は従来どおり `source_ref` で非表示。候補確定後に編集して
  重ならなくなっても同じ候補は復活しない。

## 利用指標の測り方

5Aでは新しいテレメトリテーブルは作らず、既存データから導出できる範囲を測る。

- 確定行の `source_ref` から候補を再導出し、保存された `title` / `category_id` /
  `start_at` / `end_at` と比較して無修正採用・カテゴリ修正・時刻修正を数える。
- 却下行（`skipped`）と確定行の件数、手動記録（`source='manual'`）の活動追加時間を併記する。
- 並行活動・背景情報の追加行動は5Aでは永続化しないため、必要になったら5Bまたは別途の
  フィードバック計測で扱う。
