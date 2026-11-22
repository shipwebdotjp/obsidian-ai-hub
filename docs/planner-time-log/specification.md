# プランナー時間ログ仕様 v1

## 目的

プランナーの週タブを、チップ一覧から時間軸のある週タイムグリッドへ変える。過去の時間の使い方を振り返るために、人が申告した時間ログを正本として追加する。Apple カレンダー / リマインダーは引き続き読み取り専用の文脈として扱い、外部への書き込みは行わない。

現状の週タブは7列のチップ一覧で、予定の重なり・空き・現在時刻が分からない。既存の `activity_logs` は15分ごとの観測として存在するが、申告ではない。本仕様では、**手動入力の記録**を正本とし、活動ログは後段で候補としてのみ使う。終了済みの時刻付き定期予定は、入力の手間を省くため既定で自動記録し、イレギュラーだけ「やらなかった」で外す。

決定の背景は [ai_wiki/10-Decisions-Integrations.md](../../ai_wiki/10-Decisions-Integrations.md#プランナーの時間ログと週タイムグリッドスキーマ-v84) を参照。

## スコープ

### Phase A: 週タイムグリッド（読み取り専用）

- 8:00–24:00 の時間軸、7列、終日/時刻なしレーン、現在時刻線。
- Apple予定、定期予定、Inbox保留、AI提案をブロックとして表示。
- 既存の月表示は維持する。

### Phase B1: 手動ログ

- 記録の作成・編集・削除、日別一覧、日合計。
- 5分を最小単位とし、保存は分単位。UIのドラッグ・リサイズは5分スナップ（ドラッグ自体はB4）。
- 未来のローカル予定は作らない。

### Phase B2: 定期予定の自動記録

- 終了済みの時刻付き定期予定（`category=2`）を自動記録。
- 「やらなかった」はその日だけ完全非表示。内部には復活防止の中止記録を残す。
- 定期ルールの変更・削除で過去の記録は変わらない。

### Phase B3: 活動ログ候補

- `activity_logs` からセッション候補を導出し、破線で表示。
- 人が確定したものだけ記録に昇格。却下は非表示。
- 活動ログは書き換えない。

### Phase B4: テンプレート・未来の予定・サマリー

- テンプレートのCRUDとパレット、ドラッグでの記録作成・移動・リサイズ。
- 未来のローカル予定（記録とは別モデル）。
- 日次/週次サマリーに確定記録だけを渡す。

### 非対象

- Appleへの書き込み、HITLの変更。
- AIによる時間ログの自動確定。
- 未来のローカル予定をv1で作ること。
- モバイル専用の編集UI（v1はデスクトップ優先）。
- 複数ユーザー・共有・権限管理。

## 用語

| 用語 | 意味 |
| --- | --- |
| 文脈 | Apple予定、未来の定期予定、Inbox保留、AI提案。読み取り専用。 |
| 記録 | 人が申告した確定済みの時間。`planner_time_entries.status='recorded'`。 |
| 自動記録 | 終了済みの定期予定を、既定値として記録に落としたもの。 |
| 候補 | 活動ログから導出した未確認の時間。確定するまで記録ではない。 |
| やらなかった | 定期予定のその日の occurrence を非表示にした状態。`status='skipped'`。 |
| occurrence | 定期ルールをある日付に展開した1回分。 |

## 時間軸と週ビュー

### 表示範囲

- 既定は 8:00–24:00（16時間）。
- その週に範囲外の時刻付き項目がある場合は、その項目を含むように開始/終了を拡張する（最大 0:00–24:00）。拡張した週はヘッダーに範囲を表示する。
- 24:00 を超える項目は 24:00 でクリップし、「翌日」表示を付ける。日をまたぐ手動記録は作れない。
- 終日項目、時刻なしのリマインダー、日付だけのAI提案は、時間軸の外の上部レーンに表示する。

### 目盛りとスナップ

- 1時間 = 64px を既定とする。
- 目盛り線は15分・30分・60分のみ。5分の線は引かない。
- 保存は分単位（秒は切り捨て）。UIのドラッグ・リサイズ・クイック選択は5分にスナップする。
- 最小継続時間は5分。
- Apple予定など外部由来の時刻は丸めず、実時刻の位置に描画する。

### 現在時刻

- 今日の列にだけ、赤い横線と時刻バッジを表示する。1分ごとに更新する。
- 現在時刻が表示範囲外のときは線を出さず、ヘッダーに現在時刻を表示する。
- 今日を含む週を開いたときは、現在時刻の1時間前（範囲内）へ初期スクロールする。今日を含まない週は8:00へスクロールする。
- 現在時刻線は「未来の予定」と「過去の記録」の境界として扱う。

### 重なり

- 同じ層の中（例: Apple予定同士、記録同士）は横に分割する。
- 層をまたぐもの（例: Apple予定と記録）は半透明で重ねる。
- 描画順は、文脈（背面）→ 候補 → 記録（前面）。AI提案は紫の破線で文脈の上に表示する。
- 記録同士の重なりは許可するが、日ヘッダーに警告を出し、日合計は重複を除いた実時間で出す。

### 色とバッジ

- 記録はカテゴリ色の塗りブロック。カテゴリ未設定はグレー。
- 自動記録は同じ塗りに「定期」バッジを付ける。
- Apple予定は青い枠線と薄い塗り。読み取り専用。
- Inbox保留は琥珀の破線。AI提案は紫の破線。
- 活動ログ候補はグレーの破線またはハッチ。
- 今日の日付ヘッダーを強調し、日合計（例: `記録 2h30m`）を表示する。

### 初期リリースの操作

- 空き時間のクリックで追加フォームを開く。既定は30分。
- 記録ブロックのクリックで日ログパネルを開く。
- ドラッグでの作成・移動・リサイズはB4。B1ではフォームとクイック時間ボタンで編集する。

## 記録モデル

### ソースごとの既定値

| ソース | 既定 | 例外 | 表示 |
| --- | --- | --- | --- |
| 手動入力 | 記録 | 編集・削除 | 塗りブロック |
| 定期予定（終了済み） | 自動記録 | やらなかった（非表示） | 塗りブロック＋定期バッジ |
| 活動ログ | 候補 | 記録する / 違う | 破線 |
| テンプレート | 入力の雛形 | なし | 下部パレット |

### `planner_time_entries`

| 列 | 型 | 内容 |
| --- | --- | --- |
| `entry_id` | TEXT PK | `pte_` + UUID hex |
| `entry_date` | TEXT | JSTの日付 `YYYY-MM-DD`。`start_at` から導出 |
| `start_at` | TEXT | ISO 8601（`+09:00`） |
| `end_at` | TEXT | ISO 8601（`+09:00`） |
| `title` | TEXT | 表示名。1–200文字 |
| `category` | TEXT NULL | `ACTIVITY_CATEGORIES` のいずれか。任意 |
| `note` | TEXT NULL | 任意。最大2000文字 |
| `source` | TEXT | `manual` / `recurring` / `activity` |
| `source_ref` | TEXT NULL | 定期は `rule_key:YYYY-MM-DD`、活動は候補ID |
| `status` | TEXT | `recorded` / `skipped` |
| `created_at` | TEXT | ISO 8601 JST |
| `updated_at` | TEXT | ISO 8601 JST |

- `CHECK (source IN ('manual','recurring','activity'))`
- `CHECK (status IN ('recorded','skipped'))`
- `CHECK (start_at < end_at)`
- 一意索引 `(source, source_ref) WHERE source_ref IS NOT NULL`。定期・活動の重複生成を防ぐ。
- 索引 `(entry_date, start_at)`。
- `skipped` 行はタイムライン・日合計・サマリーの対象外。UIにも出さない。復活防止と復元のためだけに保持する。

### 日付と時刻

- すべてJST。`entry_date` は開始日のJST日付。
- 手動記録は同一日以内。終了が翌日00:00の場合は開始日に帰属する。
- 日をまたぐ定期 occurrence は、開始日の24:00でクリップして記録する。翌日分は自動記録しない。
- 未来の手動記録は作れない（開始・終了とも現在時刻以前）。

### 検証

- タイトル必須、前後空白を除去。
- カテゴリは任意。指定時は `ACTIVITY_CATEGORIES` のみ。
- 継続時間は5分以上。
- 開始 < 終了。
- 重なりは許可する。作成・更新の応答に重複一覧を含め、UIが警告する。

### 手動記録の削除

- `source=manual` のみ物理削除。
- 削除直後にクライアント側で「元に戻す」トーストを出し、同じ内容を再作成できるようにする。
- 定期・活動の記録は削除ではなく「やらなかった / 違う」を使う。

### 定期予定の自動記録

- 対象は `category=2`（予定）かつ開始・終了時刻を持つ occurrence。終日・時刻なし・`category=1`（タスク）は対象外。
- `rule_key = sha1(canonical_rule_fields)[:12]`、`source_ref = rule_key:YYYY-MM-DD`。
- `expand_recurring` の返却 item に `rule_key` と `source_ref` を追加する。
- materializer は直近7日を対象に、終了済みで未登録の occurrence を冪等に insert する。既存行は上書きしない。
- 実行は CLI `--materialize-planner-recurring`、ジョブは5分ごと。失敗時はログを残し、次回実行で再試行する。
- ルールの変更・削除で過去の行は変わらない。変更後の未来分は新しい `rule_key` で展開される。
- 自動記録のカテゴリは未設定（null）。既存の `category` 1/2 はタスク/予定の種別であり、時間ログのカテゴリとは別。

### やらなかった

- その日の occurrence を完全に非表示にする。日合計にも入れない。
- 内部では `status='skipped'` の行を残し、materializer が復活させないようにする。
- 未来の occurrence を先に「やらなかった」にした場合も、同じ `source_ref` の skipped 行を作る。
- 取り消しは復元APIで行う。未来の occurrence は skipped 行を削除して予定に戻し、過去の occurrence は `status='recorded'` に戻す。

### 活動ログ候補（B3）

- `activity_logs` を日付順に読み、同一カテゴリで30分以内の間隔のサンプルを1セッションにまとめる。
- セッションの終了は最終サンプル + 15分。開始は最初のサンプル。
- 未来のセッション、確定記録と50%以上重なるセッションは出さない。
- 候補IDは `act_<date>_<start HHMM>_<category hash>`。開始時刻をキーにするため、セッションが後ろに伸びても同じIDを保つ。
- 確定時は `source='activity'`、`status='recorded'` の行を作る。初期タイトルはカテゴリ名、時間は候補の範囲。ユーザーが編集できる。
- 却下時は `source='activity'`、`status='skipped'` の行を作り、再導出で同じIDを出さない。
- `activity_logs` は読み取り専用。候補の確定・却下で書き換えない。

### テンプレート（B4）

- `planner_time_templates` に `template_id`、`title`、`category`、`default_duration_min`、`color`、`sort_order`、`archived`、`created_at`、`updated_at` を持つ。
- `default_duration_min` は5分以上、5分単位。
- テンプレートは入力の雛形であり、記録はコピー。テンプレート削除は過去の記録に影響しない。
- パレットのクリックで選択時刻（未選択なら現在時刻）に記録を作る。ドラッグで過去の時間に落とすと、その時刻の記録を作る（B4）。
- 未来の時間に落とす操作は「予定」であり、記録とは別モデルにする。B4で設計する。

## 画面

### 週ビュー

- 左に時間軸、右に月〜日の7列。
- 上部に日ヘッダーと終日/時刻なしレーン。
- 時間軸部分だけを縦スクロールし、日ヘッダーと時間軸ラベルは固定する。
- 横スクロールが必要な幅では、時間軸を左に固定したまま7列をスクロールする。
- 空きクリックで追加フォーム、記録クリックで日ログパネル。Apple予定は読み取り専用で、クリックしても編集しない。
- AI提案クリックは既存の提案詳細パネルを開く。

### 日ログパネル

- 選択日の記録を開始時刻順に一覧表示する。
- 各行に時刻、タイトル、カテゴリ、ソース（手動/定期/活動）、継続時間、編集・削除・やらなかったを出す。
- 上部に日合計と重複警告。
- 追加フォームはタイトル、カテゴリ、開始、終了、メモ、クイック時間（15/30/60/90分）、現在時刻ボタンを持つ。
- テンプレートパレットを下部に置く（B4）。
- デスクトップは右ペイン。既存の `SplitHandle` / `usePaneResize` を再利用する。
- 「提案詳細」と「日ログ」は同時に開かない。片方を開くともう片方を閉じる。
- モバイルはv1では週グリッドの横スクロールまで。日ログパネルのモバイル最適化はB4。

### 月ビュー

- 既存のチップ一覧を維持する。
- `skipped` の定期予定は月ビューでも表示しない。
- 日合計の小さなバッジは任意。v1では必須にしない。

## API

既存のBearer認証を使う。エラーは既存のJSON形式に合わせる。

### `GET /api/v1/planner/timeline`

- 既存の `apple_events`、`apple_reminders`、`recurring_events`、`inbox_pending`、`ai_proposals` を維持する。
- `recurring_events` の各itemに `source_ref` と `status`（`planned` / `recorded` / `skipped`）を追加する。
- `time_entries`（`status='recorded'` のみ）を追加する。
- `daily_totals` を追加する: `date`、`recorded_minutes`（重複除去）、`overlap_minutes`。
- `recurring_events` は全occurrenceを返す。月ビューは `planned`/`recorded` を表示し、`skipped` を隠す。週ビューは `planned` を文脈ブロックとして表示し、`recorded` は `time_entries` 側で描画し、`skipped` を隠す。

### `POST /api/v1/planner/time-entries`

手動記録を作成する。

```json
{
  "title": "開発",
  "category": "開発",
  "start_at": "2026-11-22T09:00:00+09:00",
  "end_at": "2026-11-22T10:30:00+09:00",
  "note": "プランナー週ビュー"
}
```

- `201` で `{ "entry": ..., "overlaps": [...] }` を返す。
- 5分未満、未来、同日外、不正カテゴリは `400`。保存しない。

### `PATCH /api/v1/planner/time-entries/{entry_id}`

- 記録のタイトル・カテゴリ・開始・終了・メモを更新する。
- `source` は変更しない。
- `manual` / `recurring` / `activity` の `recorded` 行を編集できる。
- 応答は作成と同じ `{ "entry": ..., "overlaps": [...] }`。
- 対象なし `404`、検証失敗 `400`。

### `DELETE /api/v1/planner/time-entries/{entry_id}`

- `source=manual` の行だけ物理削除する。
- `204`。対象なし `404`、`source≠manual` は `409`（skipを使う）。

### `POST /api/v1/planner/time-entries/skip`

定期 occurrence または活動候補を非表示にする。

```json
{
  "source": "recurring",
  "source_ref": "rec_ab12cd34ef56:2026-11-22",
  "title": "週日の集会",
  "start_at": "2026-11-22T19:00:00+09:00",
  "end_at": "2026-11-22T20:45:00+09:00"
}
```

- 定期の場合は、指定日の展開結果に `source_ref` が実在するか検証する。不一致は `400`。
- 既存行があれば `status='skipped'` に更新、なければ skipped 行を作る。
- 活動候補の場合は、再導出した候補IDと一致するか検証する（B3）。
- 応答は更新後のentry。UIは完全非表示にし、トーストで取り消しを出す。

### `POST /api/v1/planner/time-entries/{entry_id}/restore`

- `skipped` 行を復元する。
- 定期でoccurrenceが未来なら行を削除して予定に戻す。過去なら `status='recorded'` に戻す。
- 活動候補なら行を削除して候補に戻す。
- 対象なし `404`、`status≠skipped` は `409`。

### B3/B4のAPI

- `POST /api/v1/planner/activity-candidates/{candidate_id}/confirm`
- `POST /api/v1/planner/activity-candidates/{candidate_id}/dismiss`
- `GET/POST/PATCH/DELETE /api/v1/planner/time-templates`
- これらは各Phaseで契約を追加する。v1（A+B1+B2）では実装しない。

## データベース

### migration v84（B1）

- `planner_time_entries` と索引を作成する。
- 既存テーブルは変更しない。
- `PRAGMA user_version = 84`。

### migration v85（B4）

- `planner_time_templates` を作成する。
- `PRAGMA user_version = 85`。

### 書き込み

- 書き込みは `BEGIN IMMEDIATE` を使い、既存の `planner/store.py` のパターンに合わせる。
- materializer は一意索引と `INSERT ... ON CONFLICT DO NOTHING` で冪等にする。
- 同時実行のmaterializerは、一方がinsertし、他方は無視する。

## 集計

- 日合計は、その日の `status='recorded'` の区間を開始時刻でソートし、重なりをマージした union の分数。
- `overlap_minutes = 各区間の合計 - union`。
- カテゴリ別合計は参考値。重なりがある日は「参考値」と表示する。
- 週合計は日合計の合計（日をまたぐ記録はv1では存在しない）。
- `skipped`、活動候補、未来の予定は合計に入れない。
- 日次/週次サマリーはB4で `status='recorded'` の行だけを入力にする。

## 操作シナリオ契約

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 手動記録の作成 | フォームの title/category/start/end/note、JST正規化 | `entry_id` (`pte_`) | `planner_time_entries` | timeline / 日ログパネル | 5分未満・未来・同日外・不正カテゴリは400で保存しない | なし |
| 手動記録の編集 | `entry_id` + 更新フィールド | `entry_id` | 同行を更新 | timeline / 日ログパネル | 対象なし404、検証失敗400 | なし |
| 手動記録の削除 | `entry_id` | `entry_id` | 行を物理削除 | timeline / 日ログパネル | 対象なし404、source≠manualは409 | 削除（取り消しはクライアントが再作成） |
| 定期の自動記録 | 終了済みoccurrence、`source_ref` | `source_ref` = `rule_key:date` | 行を冪等insert | timeline | ジョブ失敗はログし次回再試行。既存行は上書きしない | なし |
| やらなかった（既存行） | `entry_id` / `source_ref` + status | `entry_id` / `source_ref` | `status='skipped'` | timeline（非表示） | 対象なし404、occurrence不一致400 | 非表示（restore可） |
| やらなかった（未来のoccurrence） | `source=recurring` + `source_ref` + 時刻 | `source_ref` | skipped行をupsert | materializer | occurrenceが正本と一致しない場合は400 | 非表示（restore可） |
| 復元 | `entry_id` | `entry_id` | 過去はrecorded、未来の定期は行削除 | timeline / 日ログパネル | 対象なし404、status不正409 | 非表示の解除 |
| timeline取得 | start/end | - | なし（読み取り専用） | React | 取得失敗はエラー表示、既存表示を保持 | なし |
| 活動候補の確定（B3） | candidate ID + 編集内容 | `source_ref` | recorded行を作成 | timeline | 候補が再導出と一致しない場合は409 | なし |
| 活動候補の却下（B3） | candidate ID | `source_ref` | skipped行を作成 | timeline（非表示） | 同上 | 非表示（restore可） |
| テンプレート削除（B4） | `template_id` | `template_id` | 行削除 | パレット | 対象なし404 | 過去記録に影響なし |

- 表示名・タイトルは内部IDとして使わない。`source_ref` は内容ハッシュと日付から作る。
- 入力はAPI境界で一度だけ正規化し、以降は正規化済みの値を使う。
- 外部書き込みはない。失敗時に部分保存しない。
- 状態遷移は `recorded → skipped → recorded` と `skipped → 削除（未来の定期/活動）` に限る。
- 同じ `source_ref` の自動記録は一意索引で1行に固定する。

## 段階と完了条件

### Phase A

- 週ビューが時間軸で描画され、既存の4レイヤーがブロックとして見える。
- 現在時刻線、重なり、終日レーン、初期スクロールが動く。
- 月ビューが回帰しない。
- `timeGrid` の純関数テストと `PlannerPage` の週表示テストが通る。
- 画面を手動確認する。

### Phase B1

- 手動記録のCRUDと日合計が動く。
- 5分未満・未来・同日外・不正カテゴリが保存されない。
- 重複警告と取り消しトーストが動く。
- backend/API/frontendのテストが通る。
- ユーザーガイドを更新する。
- sandboxで作成→編集→削除→日合計を確認し、確認データを削除する。

### Phase B2

- 終了済みの時刻付き定期予定が自動記録される。
- やらなかった occurrence が完全非表示になり、復元できる。
- ルール変更で過去の記録が変わらない。
- materializer、skip、restore、timelineのテストが通る。
- ユーザーガイドを更新する。
- sandboxで自動記録とskip/restoreを確認し、生成行を削除する。

### Phase B3

- 活動ログ候補が破線で表示され、確定・却下できる。
- 確定記録と重なる候補が出ない。
- `activity_logs` が書き換わらない。
- テストとユーザーガイド更新。
- sandboxで確認。

### Phase B4

- テンプレートのCRUDとパレット、ドラッグでの記録作成が動く。
- 未来の予定が記録と分離されている。
- 日次/週次サマリーが確定記録だけを読む。
- テストとユーザーガイド更新。
- sandboxで確認。

## テストと確認

- Backend: `uv run pytest tests/`。pytestの隔離DBを使い、本番DBを触らない。
- Frontend: `npm --prefix frontend test`。
- ブラウザE2Eは追加しない。画面は手動確認する。
- 実DB確認は隔離sandbox（`make opcheck-start`）を優先する。実DBを使う場合は `__opcheck_` 接頭辞を付け、作成IDを控え、終了後に削除して残っていないことを確認する。
- `make restart` でLaunchAgentを再起動し、`scripts/opcheck_wait_ready.sh <port>` で起動を待つ。
- OCRレビューは `ocr review --audience agent -b "<操作シナリオ・不可逆操作・正本/識別子・失敗時>" > /tmp/ocr_review.txt 2>&1` を10分以上で実行し、最大3回。正当な指摘だけ修正し、コミットする。

## 前提

- カテゴリは既存の `ACTIVITY_CATEGORIES` を再利用する。独自カテゴリはB3以降で必要になったら拡張する。
- 未来のローカル予定のモデルはB4で決める。v1では未来の記録を作らない。
- テンプレートのドラッグとモバイルの日ログパネルはB4。
- 活動ログのセッション化は30分ギャップ / 末尾+15分を既定とし、実データで調整する。
