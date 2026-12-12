---
sidebar_position: 13
title: ヘルスケア
---

# ヘルスケア

**ヘルスケア** 画面（`/healthcare`）では、Apple Health の生体指標の推移を概観できます。
Quantity 型（歩数・心拍・エネルギーなど）と Category 型（睡眠・スタンド）を日次で集計します。

取り込んだデータは HealthKit の全 Record type を共通の形式で保存し、指標ごとの専用スキーマには変換しません。画面向けの日次集計は別に行います。ECG はメタ情報だけを DB に保存し、波形は DB に格納しません。画面に波形を表示する機能はありません。

## データを取り込む

Apple Health のデータはメインのメモリ DB とは別の SQLite に保存されます。

```
~/.config/obsidian-ai-hub/healthcare.sqlite3
```

1. iPhone のヘルスケア App → プロフィール → **Export All Health Data** で `export.zip` を書き出します。

### Web UI から取り込む（`export.zip` のまま）

zip を展開する必要はありません。

1. **ヘルスケア** 画面（`/healthcare`）のヘッダーにある **インポート** を押します。
2. **zip をアップロード** を選び、書き出した `export.zip` をドロップゾーンへドラッグ＆ドロップします（クリックしてファイル選択もできます）。
3. **インポート** を押します。取り込み中は「取り込み中です…（完了まで数分かかることがあります）」と表示されます。
4. 完了すると新規件数・重複として除外した件数・ECG ファイル件数が表示されます。

アップロードできる zip は 4GiB までです。取り込みは同時に1つだけ実行され、実行中に開始するとエラーになります。巨大な zip でブラウザからのアップロードが重い場合は、**サーバー上のパスを指定** に切り替え、Mac 上の zip パス（例: `~/Downloads/export.zip`）を入力して取り込めます。

### CLI から取り込む（展開済みディレクトリ）

1. エクスポートした zip を展開します（例: `~/.config/obsidian-ai-hub/healthcare/apple_health_export`）。
2. 取り込みを実行します。

```bash
uv run -m obsidian_ai_hub --import-apple-health
```

オプションは次のとおりです。

```bash
uv run -m obsidian_ai_hub --import-apple-health \
  --healthcare-export-dir /path/to/apple_health_export \
  --healthcare-batch-size 10000
```

`--healthcare-batch-size` の既定値は 5000 です。

データを書き込まずに件数だけ確認する場合は、次のコマンドを実行します。

```bash
uv run -m obsidian_ai_hub --import-apple-health --healthcare-dry-run
```

取り込みは冪等で、再実行しても重複しません。既に取り込み済みの記録は重複として除外され、新しい記録だけが追加されます。

## 期間要約を作る

日次ジョブ `health_summaries`（既定 08:40）が、完了済みでまだ要約がない期間だけを作ります。通常の日は LLM を呼びません。手動で作る場合は次のコマンドを実行します。

```bash
# 未生成の期間だけ
uv run -m obsidian_ai_hub --health-summaries

# 2026-11 以降を対象にする
uv run -m obsidian_ai_hub --health-summaries --health-summaries-from 2026-11

# LLM を呼ばず、入力になる集計だけ確認する
uv run -m obsidian_ai_hub --health-summaries --health-summaries-dry-run
```

要約の作成には設定 `llm.healthcare_summary` の provider / model を使います（省略時は `make_today_target` と同じ）。出力は `healthcare.sqlite3` の `health_summaries` に保存され、再実行すると上書きされます。

## 画面で見る

画面上部の **取り込み状況** に、最後に取り込みが成功した日時（と経過日数）、DB に入っているデータの最新日、記録件数を表示します。しきい値（既定 30 日）を超えるとカードが警告表示に変わり、同じ条件で通知（リマインダー）が届きます。

- **集計期間:** **7日間** / **30日間** / **90日間** / **今年** / **期間指定**（開始日・終了日）。期間指定は10年（3660日）までです。
- **推移** タブではメトリクスカードと推移を表示します。粒度バッジは日別 / 週別 / 月別です。
- **相関** タブでは **X軸メトリック** と **Y軸メトリック** を選ぶと相関散布図（Pearson + 回帰）を表示します。常に日次で、両方の値がそろった日だけをプロットします。
- **要約** タブでは、暦月・四半期・年ごとの振り返り（本文とハイライト）を表示します。要約は集計値から作り、生の記録や端末名は外部へ送りません。四半期は3か月分、年次は4四半期分の要約をまとめて作ります。

データが無い場合は「ヘルスケアデータがまだありません」と表示され、インポートを促されます。期間内だけデータが無い場合は「この期間のデータがありません」と表示されます。

## 設定

```yaml
healthcare:
  sqlite_path: /Users/you/.config/obsidian-ai-hub/healthcare.sqlite3
  export_dir: /Users/you/.config/obsidian-ai-hub/healthcare/apple_health_export
  import_staging_dir: /Users/you/.config/obsidian-ai-hub/healthcare/staging
  import_stale_days: 30
```

環境変数 `HEALTHCARE_SQLITE_PATH` / `HEALTHCARE_EXPORT_DIR` / `HEALTHCARE_IMPORT_STAGING_DIR` でも上書きできます。`import_staging_dir` は zip の展開に使う一時領域です。

`summary_lookback_months` は、期間要約を初回にどこまで遡って作るか（既定 12 か月）です。年次要約は前年1年分の下位要約が必要なので、1月に実行すれば既定のままで足ります。

`import_stale_days`（環境変数 `HEALTHCARE_IMPORT_STALE_DAYS`）は、取り込み停滞のリマインダーを送るまでの日数です。既定は 30 日で、最後に**成功した**取り込みからの経過日数で判定します（export ファイルの更新日時ではありません）。同じ停滞について通知は 1 回だけで、成功すると解除されます。`uv run -m obsidian_ai_hub.healthcare.import_watchdog --dry-run` で判定だけ確認できます。

ヘルスケアのデータはメインのメモリ DB と別のファイルに保存されるため、バックアップには `healthcare.sqlite3` も含めます。

## 次に読む

- [設定](../settings/configuration.md)
- [サマリダッシュボード](summary-dashboard.md)
