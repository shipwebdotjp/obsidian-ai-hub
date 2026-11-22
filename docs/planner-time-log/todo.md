# プランナー時間ログ ToDo

仕様は [specification.md](specification.md) を正とする。

## 文書・決定

- [x] `docs/planner-time-log/specification.md` を作成する。
- [x] `docs/planner-time-log/todo.md` を作成する。
- [x] `ai_wiki/10-Decisions-Integrations.md` に ADR を追加し、`ai_wiki/00-Index.md` からリンクする。
- [ ] 実装開始時に操作シナリオ契約をコードとテストへ照合する。
- [ ] 実装完了時に `user-guide/docs/features/planner.md` と `user-guide/docs/reference/web-ui-map.md` を更新する。
- [ ] `README.md` には詳細を追加しない。

## Phase A: 週タイムグリッド（読み取り専用）

- [ ] `frontend/src/features/planner/timeGrid.ts` に純関数を追加する: 分→px、5分スナップ、重なりレイアウト、日合計、現在時刻の範囲判定。
- [ ] `timeGrid.test.ts` を追加する（重なり3件、5分スナップ、範囲外、日合計）。
- [ ] `WeekTimeGrid.tsx` を追加する: 時間軸、7列、終日レーン、時間グリッド、ブロック、現在時刻線。
- [ ] 8:00–24:00 の既定と、範囲外の時刻付き項目がある週の自動拡張を実装する。
- [ ] 現在時刻線を今日の列だけに表示し、1分ごとに更新する。範囲外はヘッダー表示にする。
- [ ] 今日を含む週の初期スクロールを現在時刻−1時間（範囲内）にする。
- [ ] 月表示は既存のチップ一覧を維持する。週表示だけ差し替える。
- [ ] Apple予定・定期予定・Inbox保留・AI提案の既存レイヤーをグリッドに載せる。読み取り専用。
- [ ] `recurring_events` に `source_ref` と `status` を追加し、月表示で `skipped` を隠す。
- [ ] 既存の `PlannerPage.test.tsx` を更新し、月表示の回帰と週表示の描画を確認する。
- [ ] `npm --prefix frontend test` を通す。
- [ ] 画面を手動確認する（重なり、スクロール、現在時刻、狭い幅）。

## Phase B1: 手動ログ

- [ ] migration v84: `planner_time_entries` と索引を追加する。
- [ ] `src/obsidian_ai_hub/planner/time_entries.py` に store/service を追加する（作成・更新・削除・一覧・検証・重複警告・日合計）。
- [ ] `src/obsidian_ai_hub/web/schemas.py` に `PlannerTimeEntry` / `PlannerTimeEntryCreate` / `PlannerTimeEntryUpdate` / `PlannerDailyTotal` を追加する。
- [ ] `src/obsidian_ai_hub/web/services/planner.py` の timeline に `time_entries` と `daily_totals` を追加する。
- [ ] `src/obsidian_ai_hub/web/routes/planner.py` に `POST /planner/time-entries`、`PATCH /planner/time-entries/{id}`、`DELETE /planner/time-entries/{id}` を追加する。
- [ ] `frontend/src/api/types.ts` と `client.ts` に型・API関数を追加する。
- [ ] `DayLogPanel.tsx` を追加する: 日別一覧、合計、追加・編集・削除、クイック時間、現在時刻、カテゴリ、重複警告、取り消しトースト。
- [ ] 週グリッドの空きクリックで追加フォームを開く。記録ブロックのクリックで日パネルを開く。
- [ ] 右パネルを「提案詳細」と「日ログ」で排他にする。既存の `SplitHandle` / `usePaneResize` を再利用する。
- [ ] backend tests: CRUD、5分未満、未来、同日外、カテゴリ、重複警告、日合計（union）。
- [ ] API tests: timeline の `time_entries` / `daily_totals`、認証、404/409。
- [ ] frontend tests: `DayLogPanel` の作成・編集・削除、重複警告、合計表示。
- [ ] `user-guide/docs/features/planner.md` に時間ログの操作を追記する。
- [ ] `make restart` 後、隔離 sandbox で作成→編集→削除→日合計を確認し、`__opcheck_` データを削除する。

## Phase B2: 定期予定の自動記録

- [ ] `planner/recurring.py` の返却 item に `rule_key` と `source_ref` を追加する（内容ハッシュ、日付付き）。
- [ ] `planner/time_entries.py` に materializer を追加する: 直近7日、`category=2`、時刻付き、終了済み、冪等 insert、all-day 除外、end なし除外。
- [ ] CLI `--materialize-planner-recurring` を追加し、job 定義（5分ごと）を追加する。
- [ ] `POST /planner/time-entries/skip` を追加する（未来の occurrence は source_ref で skipped 行を作る）。
- [ ] `POST /planner/time-entries/{id}/restore` を追加する。
- [ ] timeline の `recurring_events` の `status` を `planned` / `recorded` / `skipped` で返し、週ビューは `recorded` を `time_entries` 側で描画する。
- [ ] UI: 定期の自動記録に「定期」バッジ、ブロックの「やらなかった」、完全非表示、取り消しトースト。
- [ ] tests: materializer の冪等性、all-day/未来/endなし/`category=1` の除外、skip/restore、ルール変更後の過去不変、timeline の重複排除。
- [ ] 定期ルールを一時的に追加できるテスト fixture で、未来 skip → 時間経過 → 記録されないことを確認する。
- [ ] sandbox で既存の定期ルールの終了済み occurrence を自動記録し、skip と restore を確認する。生成行を削除する。
- [ ] `user-guide/docs/features/planner.md` に定期の自動記録と「やらなかった」を追記する。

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

- [ ] migration v85: `planner_time_templates` を追加する。
- [ ] テンプレートの CRUD API と `DayLogPanel` / 週ビュー下部のパレットを追加する。
- [ ] テンプレートのクリック追加と、過去時間へのドラッグ追加を実装する（5分スナップ）。
- [ ] 記録ブロックのドラッグ移動・リサイズを実装する（5分スナップ）。
- [ ] 未来のローカル予定は記録と別モデルで追加する（B4着手時にテーブル設計を確定）。
- [ ] 日次/週次サマリーに確定記録だけを渡す。候補・スキップ・未来予定は渡さない。
- [ ] tests: テンプレート CRUD、ドラッグの純関数、未来予定と記録の分離、サマリー入力の境界。
- [ ] `user-guide/docs/features/planner.md` とサマリーのガイドを更新する。
- [ ] sandbox でテンプレート追加→ドラッグ→記録、未来予定、サマリー入力の境界を確認する。

## 品質ゲート

- [ ] `uv run pytest tests/` を通す。
- [ ] `npm --prefix frontend test` を通す。
- [ ] `make restart` 後、`/planner` を手動確認する（月/週、追加・編集・削除、定期 skip、現在時刻、重なり、狭い幅）。
- [ ] `ocr review --audience agent -b "<機能の操作シナリオ・不可逆操作・正本/識別子・失敗時>" > /tmp/ocr_review.txt 2>&1` を実行し、正当な指摘を修正する（最大3回）。
- [ ] 指摘0または打ち切り後、意図を書いたコミットを行う。
- [ ] opcheck で作成したデータの ID/件数を報告し、残っていないことを確認する。
