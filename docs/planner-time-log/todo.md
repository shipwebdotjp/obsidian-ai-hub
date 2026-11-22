# プランナー時間ログ ToDo

仕様は [specification.md](specification.md) を正とする。

## レビュー指摘の解消

- [x] 1. 定期予定の安定ID: 明示 `id` を優先し、未設定時は同一性ハッシュ。時刻変更は同一ルール、重複IDは自動記録対象外。
- [x] 2. 自動記録の運用契約: `job_runner` の毎分サイクルに組み込み、`planner_record_state` のカーソルで停止後の未処理日を回収する。`jobs.local.yml` には依存しない。
- [x] 3. グリッドのJST日境界・日またぎ・終端なし: 共通 `GridItem` 変換、JST 00:00での日分割、終端なしは開始時刻マーカー、時刻なしは上部レーン。
- [x] 4. 未来予定のライフサイクル: `planner_time_plans` を記録と別テーブルにし、`planned → done | skipped | expired`。時刻経過では自動変換しない。
- [x] 1〜3 をテストで照合した。4 はB4実装時に状態遷移テストを追加する。

## 文書・決定

- [x] `docs/planner-time-log/specification.md` を作成する。
- [x] `docs/planner-time-log/todo.md` を作成する。
- [x] `ai_wiki/10-Decisions-Integrations.md` に ADR を追加し、`ai_wiki/00-Index.md` からリンクする。
- [x] 実装開始時に操作シナリオ契約をコードとテストへ照合する。
- [x] 実装完了時に `user-guide/docs/features/planner.md` と `user-guide/docs/reference/web-ui-map.md` を更新する。
- [x] `README.md` には詳細を追加しない。

## Phase A: 週タイムグリッド（読み取り専用）

- [x] `frontend/src/features/planner/timeGrid.ts` に共通 `GridItem` 変換を追加する: JST正規化、`block`/`marker`/`all_day`、開始日への帰属、JST 00:00での日またぎ分割、複数日all-day、`continuesBefore`/`continuesAfter`。
- [x] `timeGrid.ts` に純関数を追加する: 分→px、5分スナップ、重なりレイアウト、日合計、現在時刻の範囲判定。
- [x] `timeGrid.test.ts` を追加する（重なり3件、5分スナップ、範囲外、日合計、23:30–00:30の分割、終端なしマーカー、時刻なし上部レーン、JST正規化）。
- [x] timeline API の日時をJST `+09:00`に正規化する。日付のみは `YYYY-MM-DD` のまま返す。
- [x] 現在時刻線と日付判定を `Asia/Tokyo` の壁時計で計算する。
- [x] `WeekTimeGrid.tsx` を追加する: 時間軸、7列、終日レーン、時間グリッド、ブロック、現在時刻線。
- [x] 8:00–24:00 の既定と、範囲外の時刻付き項目がある週の自動拡張を実装する。
- [x] 現在時刻線を今日の列だけに表示し、1分ごとに更新する。範囲外はヘッダー表示にする。
- [x] 今日を含む週の初期スクロールを現在時刻−1時間（範囲内）にする。
- [x] 月表示は既存のチップ一覧を維持する。週表示だけ差し替える。
- [x] Apple予定・定期予定・Inbox保留・AI提案の既存レイヤーをグリッドに載せる。読み取り専用。
- [x] `recurring_events` に `source_ref` と `status` を追加し、月表示で `skipped` を隠す。
- [x] 既存の `PlannerPage.test.tsx` を更新し、月表示の回帰と週表示の描画を確認する。
- [x] `npm --prefix frontend test` を通す。
- [x] 画面を手動確認する（重なり、スクロール、現在時刻、狭い幅）。

## Phase B1: 手動ログ

- [x] migration v84: `planner_time_entries`（`source` のCHECKに `plan` を含む）と `planner_record_state`、索引を追加する。
- [x] migration v85: 旧v84の `status` CHECKを `deleted` 許可へ再構築する（新規v84はno-op）。
- [x] `src/obsidian_ai_hub/planner/time_entries.py` に store/service を追加する（作成・更新・削除・一覧・検証・重複警告・日合計）。
- [x] `src/obsidian_ai_hub/web/schemas.py` に `PlannerTimeEntry` / `PlannerTimeEntryCreate` / `PlannerTimeEntryUpdate` / `PlannerDailyTotal` を追加する。
- [x] `src/obsidian_ai_hub/web/services/planner.py` の timeline に `time_entries` と `daily_totals` を追加する。
- [x] `src/obsidian_ai_hub/web/routes/planner.py` に `POST /planner/time-entries`、`PATCH /planner/time-entries/{id}`、`DELETE /planner/time-entries/{id}` を追加する。
- [x] `frontend/src/api/types.ts` と `client.ts` に型・API関数を追加する。
- [x] `DayLogPanel.tsx` を追加する: 日別一覧、合計、追加・編集・削除、クイック時間、現在時刻、カテゴリ、重複警告、取り消しトースト。
- [x] 週グリッドの空きクリックで追加フォームを開く。記録ブロックのクリックで日パネルを開く。
- [x] 右パネルを「提案詳細」と「日ログ」で排他にする。既存の `SplitHandle` / `usePaneResize` を再利用する。
- [x] backend tests: CRUD、5分未満、未来、同日外、カテゴリ、重複警告、日合計（union）。
- [x] API tests: timeline の `time_entries` / `daily_totals`、認証、404/409。
- [x] frontend tests: `DayLogPanel` の作成・編集・削除、重複警告、合計表示。
- [x] `user-guide/docs/features/planner.md` に時間ログの操作を追記する。
- [x] `make restart` 後、隔離 sandbox で作成→編集→クイック時間→重複警告→削除→取り消し→日合計を確認し、`__opcheck_` データを削除する。

## Phase B2: 定期予定の自動記録

- [x] `planner/recurring.py` に明示 `id`（末尾dict）のパース、`rule_id`（明示IDまたは `auto_<identity_hash>`）、`source_ref` を追加する。同一性は種別・曜日/日付パターン・offset・title・category で、時刻は含めない。重複IDはログして自動記録対象外にする。
- [x] `planner/time_entries.py` に materializer と `planner_record_state` カーソルを追加する: 初回は直近7日、以降はカーソルから今日までを日単位で処理、`category=2`・時刻付き・終了済みのみ、冪等 insert、all-day/endなし除外、成功した日だけカーソル更新。
- [x] `job_runner._run_cycle_locked` の毎分サイクルに materializer を組み込む。例外はログしてサイクルを止めない。`jobs.local.yml` は変更しない。
- [x] CLI `--materialize-planner-recurring` を手動再実行用に追加する（job定義には登録しない）。
- [x] `POST /planner/time-entries/skip` を追加する（未来の occurrence は source_ref で skipped 行を作る）。
- [x] `POST /planner/time-entries/{id}/restore` を追加する。
- [x] timeline の `recurring_events` の `status` を `planned` / `recorded` / `skipped` で返し、週ビューは `recorded` を `time_entries` 側で描画する。終了済み未記録は `planned` のまま「自動記録待ち」と表示し、timeline は書き込みしない。
- [x] UI: 定期の自動記録に「定期」バッジ、ブロックの「やらなかった」、完全非表示、取り消しトースト。
- [x] tests: 明示ID/fallback、時刻変更で同一ID、タイトル変更で新ID、重複ID、日またぎ/終端なし/未来/`category=1`/all-day の除外、カーソル回収、冪等性、失敗時にカーソルが進まない、job_runner hook、skip/restore、ルール変更後の過去不変、timeline の重複排除。
- [x] 定期ルールを一時的に追加できるテスト fixture で、未来 skip → 時間経過 → 記録されないことを確認する。
- [x] sandbox/本番の既存ルールで終了済み occurrence の自動記録を確認し、skip と restore を本番APIで往復確認した（最終状態は recorded）。
- [x] `user-guide/docs/features/planner.md` に定期の自動記録と「やらなかった」を追記する。

## Phase B3: 活動ログ候補

- [ ] `planner/activity_candidates.py` を追加する: 30分ギャップでセッション化、末尾+15分、未来除外、記録と50%以上重なる候補を除外。
- [ ] timeline に `activity_candidates` を追加する。
- [ ] `POST /planner/activity-candidates/{candidate_id}/confirm` と `.../dismiss` を追加する（candidate は再導出で検証）。
- [ ] `source=activity` の recorded/skipped 行で候補の確定・却下を永続化する。
- [ ] UI: 破線の候補ブロック、日パネルで「記録する」「違う」、確定時のタイトル・時間編集。
- [ ] tests: セッション化、重複抑制、確定・却下、再導出、`activity_logs` 非破壊。
- [ ] sandbox で活動ログ候補の表示・確定・却下を確認する。確認用の記録を削除する。
- [ ] `user-guide/docs/features/planner.md` に候補の説明を追記する。

## Phase B4: テンプレート・未来の予定・サマリー

- [ ] migration v86: `planner_time_templates` と `planner_time_plans` を追加する。
- [ ] テンプレートの CRUD API と `DayLogPanel` / 週ビュー下部のパレットを追加する。
- [ ] テンプレートのクリック追加と、過去時間へのドラッグ追加を実装する（5分スナップ）。
- [ ] 記録ブロックのドラッグ移動・リサイズを実装する（5分スナップ）。
- [ ] 未来のローカル予定を `planner_time_plans` の別テーブルで追加する。`planned → done | skipped | expired`、時刻経過では自動変換しない、未確認は7日で expired。
- [ ] 予定の confirm（記録作成＋リンク）、skip、expire、記録リンク付き削除の409、記録削除時の予定復帰を実装する。
- [ ] 日次/週次サマリーに確定記録だけを渡す。候補・スキップ・未来予定は渡さない。
- [ ] tests: テンプレート CRUD、ドラッグの純関数、予定の状態遷移、二重確定、期限切れ、リンク/削除、未来予定と記録の分離、サマリー入力の境界。
- [ ] `user-guide/docs/features/planner.md` とサマリーのガイドを更新する。
- [ ] sandbox でテンプレート追加→ドラッグ→記録、未来予定、サマリー入力の境界を確認する。

## 品質ゲート

- [x] `uv run pytest tests/` を通す。
- [x] `npm --prefix frontend test` を通す。
- [x] `make restart` 後、`/planner` を手動確認する（月/週、追加・編集・削除、定期 skip、現在時刻、重なり、狭い幅）。
- [x] `ocr review --audience agent` を3回実行し、正当な指摘を修正した（soft delete、auto_record 伝播、日付ドリフト防止、再skipスナップショット等）。
- [x] 指摘0または打ち切り後、意図を書いたコミットを行う。
- [x] opcheck で作成した `__opcheck_soft` / `__opcheck_開発` 系の行を削除し、残っていないことを確認した（0件）。
