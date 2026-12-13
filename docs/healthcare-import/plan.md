# Apple Health Export インポート（現行仕様と将来拡張）

`src/obsidian_ai_hub/healthcare/store.py` が参照する schema v1 の仕様メモ。実装の詳細（DDL・
パイプライン・テスト）はコードと Git 履歴を正とする。決定理由は
`ai_wiki/10-Decisions-Integrations.md`「ヘルスケア: Apple Health export の分離DB・全種raw保存」を参照。

## 合意事項

- **分離DB**: `memory.sqlite3` とは別に `healthcare.sqlite3` を新設し、`PRAGMA user_version` を独立管理する
  （v1 起点）。`ENV=test` では `TEST_WORKSPACE/healthcare.sqlite3` に隔離する。
- **全種 raw 保存**: HealthKit の全 Record type を正規化せず保存する。将来の集計は VIEW / 追加テーブルで対応。
- **ECG サンプルは DB 非格納**: `electrocardiograms/*.csv` はメタのみ DB に持ち、波形は `file_path` から
  `read_ecg_samples()` で都度読む。

## 設定

- `HEALTHCARE_SQLITE_PATH` / `HEALTHCARE_EXPORT_DIR` / `HEALTHCARE_IMPORT_STAGING_DIR`
  （env または `config.yml: healthcare.*`）。既定は `~/.config/obsidian-ai-hub/healthcare.sqlite3`、
  `~/.config/obsidian-ai-hub/healthcare/apple_health_export`、
  `~/.config/obsidian-ai-hub/healthcare/staging`。
- `healthcare.import_stale_days`（既定 30、env `HEALTHCARE_IMPORT_STALE_DAYS`）: 停滞リマインダーのしきい値。
- CLI: `python -m obsidian_ai_hub --import-apple-health`
  （`--healthcare-export-dir` / `--healthcare-batch-size` / `--healthcare-dry-run`）。
- Web: `POST /api/v1/healthcare/import`（multipart。`file` か `path` の一方を必須）。

## Web からの差分インポート

`/healthcare` のインポートダイアログから Apple Health の `export.zip` を取り込む。

- 受領: D&D アップロード（上限 4GiB）またはサーバー側パス指定。同期リクエストで、
  ルートは `def` のため FastAPI threadpool 実行（event loop 非ブロック）。
- 展開: `healthcare/export_zip.py` が `export.xml` と `electrocardiograms/*.csv` のみを
  staging へ安全に展開（zip slip / zip bomb / symlink / 暗号化を拒否、非圧縮合計・entry 数・
  圧縮率を展開前に検証）。ネストした `apple_health_export/` prefix は strip。
- 取込: `importer.import_export_zip()` → 既存 `import_export()`。差分は
  `fingerprint UNIQUE` ＋ `INSERT OR IGNORE` で成立し、`stats_json` の
  `records_inserted` / `workouts_inserted` / `activity_summaries_inserted` と
  `ignored_duplicates` を UI に表示。失敗時は `rollback` 後に `failed` 記録して再raise。
- 後始末: アップロード zip と展開 staging は `finally` で削除。`Me`（生年月日）等の
  PII はログ出力しない。
- 同時実行: プロセス内ロックで直列化し、実行中は 409 を返す。

## スキーマ v1（テーブル一覧）

- `health_imports` — 取込実行の状態（`running` / `succeeded` / `failed`）、`stats_json`。
- `health_records` — 単一の Record テーブル。`fingerprint UNIQUE` で再取込を冪等化、`(type, start_date)` 索引。
- `health_record_metadata` / `health_hrv_beats` — Record 付随データ。
- `health_workouts` ＋ metadata / events / statistics / routes — Workout の正規化。
- `health_activity_summaries` — ActivitySummary を raw XML/JSON で保持。
- `health_ecg` — ECG メタ（`file_path UNIQUE`、sha256 / file_size）。波形はファイル参照。

fingerprint は `SHA256(type|syncId)`（syncId 存在時）、無ければ
`SHA256(type|source|version|start|end|value|unit)`。Workout は別途
`SHA256(activityType|source|version|start|end)`。`INSERT OR IGNORE` により再取込で重複しない。

## 運用・プライバシー

- `Me`（生年月日）や `HKDevice` は個人識別情報を含むためログ出力しない。LLM への送信は既定 OFF。
- 分離DBのため、バックアップ対象は `memory.sqlite3` とは別に `healthcare.sqlite3` を含める必要がある。
- 初回 import は 3〜5 分想定（batch 5000、WAL、`iterparse` でメモリ <100MB）。

## 取込の鮮度と停滞リマインダー（実装済み）

- 鮮度の正本は `health_imports` の最新 `status='succeeded'` の `finished_at`。`export.xml` の mtime や
  `export_date` は鮮度に使わない（古いアーカイブを今日取り込むと最新に見えるため）。
- `GET /api/v1/healthcare/import-status` が最終成功取込・経過日数・データ最新日・記録数・しきい値を返し、
  `/healthcare` の「取り込み状況」カードに表示する。
- `obsidian_ai_hub.healthcare.import_watchdog`（daily 09:00、ジョブ `healthcare_import_watchdog`）が
  しきい値超過を `reminder` カテゴリで1回だけ通知する。抑止単位は「停滞エピソード（同じ最終成功取込）」で、
  state は `jobs/healthcare_import_watchdog_state.json`。成功取込が無いときは初回実行から猶予する。
- しきい値は `healthcare.import_stale_days`（既定 30、`HEALTHCARE_IMPORT_STALE_DAYS` で上書き）。
  実績間隔が 26/39/42 日なので、通知が多い場合は 40 に上げる。`--dry-run` で判定だけ確認できる。

## 期間要約（実装済み・スキーマ v2）

- 期間は暦の month / quarter / year（week は作らない）。daily ジョブ（`health_summaries`、08:40）が
  「完了済みで未生成の期間」だけを month → quarter → year の順に埋める。子の要約が欠けていれば上位は
  生成せず翌日リトライする（不完全な上位要約を作らない）。
- 入力は LLM へ渡す前に SQL で集計する（11指標の `days_with_data` / `mean` / `median` / `min` / `max` /
  `total` / `days_missing`、ワークアウトは種別とセッション数・時間）。直近30日で 52,153 行 ≒ 120 万
  トークン超のため生レコードは渡さない。四半期・年次は子の要約（narrative・highlights・指標の要約）を
  入力にする。
- 保存先は `healthcare.sqlite3` の `health_summaries`（`UNIQUE(period_type, period_key)`、`input_json` を
  保持）。再生成は上書き。
- 外部 LLM へ送るのは集計 JSON のみ。`Me`・`HKDevice`・ECG 波形・生レコードは送らない。
- しきい値と遡及は `healthcare.summary_lookback_months`（既定 12）。年次は前年全年の子が必要なので、
  1月の実行では既定の12か月で足りる。取りこぼしても子が保存済みなら後から生成できる。
- モデル出力は JSON として検証し、narrative が空・非 JSON のときは保存しない。再試行は1回で、
  打ち切りの主因が max_tokens 超過なので **予算を倍にして** 再試行する（上限 8192）。ある期間が
  失敗しても他の期間の生成は止めず、失敗した期間だけを次回リトライする。
- 手動実行: `uv run -m obsidian_ai_hub --health-summaries [--health-summaries-from YYYY-MM]
  [--health-summaries-dry-run] [--health-summaries-force]`。LLM は `llm.healthcare_summary`
  （既定は `make_today_target` と同じ provider/model）。

## 未実装の将来拡張

- `health_daily_metrics` の VIEW / refresh ジョブ（睡眠・歩数・心拍の日次集計）。
- `export_cda.xml` の `health_clinical_records` 対応（現状は `stats_json.cda_skipped=true`）。
- ダッシュボード / `summerize_day` への健康集計の自動注入（集計のみ・opt-in）。
- `job_runner` への定期差分 import 登録。
