---
sidebar_position: 3
title: サマリ
---

# サマリ

デイリーノートと構造化データから、日次・週次・月次のサマリを生成します。
生成結果は SQLite に保存され、Web UI の **サマリダッシュボード** で閲覧・編集・再生成できます。

## 日次サマリ

現在のデイリーノートを対象に生成します。日付を指定する場合は `--day-date`（`YYYY-MM-DD`）を使います。
プランナーで確定した時間記録（`status='recorded'`）がある場合は、その日の実績としてプロンプトに渡します。活動ログ候補、やらなかった記録、削除済みの記録、未来の予定は渡しません。

```bash
uv run -m obsidian_ai_hub --summerize-day
uv run -m obsidian_ai_hub --summerize-day --day-date 2026-07-15
```

## 週次サマリ

指定した週のサマリを生成します。`--week-date` にはその週の任意の日付（`YYYY-MM-DD`）を渡します。

```bash
uv run -m obsidian_ai_hub --summerize-week
uv run -m obsidian_ai_hub --summerize-week --week-date 2026-06-15
```

## 月次サマリ

前月分を生成します。`--month` で `YYYY-MM` を指定できます。

```bash
uv run -m obsidian_ai_hub --summerize-month
uv run -m obsidian_ai_hub --summerize-month --month 2026-07
```

対象月を覆う週次サマリが1件もない場合、月次サマリは生成せずに入力不足エラーで終了します。
空の月次レコードは作りません。先に対象週の週次サマリを生成してください。

生成結果に `summary` が含まれない、または空・空白のみの場合は、自動で限定回数だけ再生成します。
再生成しても有効な `summary` が得られない場合は保存せずに失敗します。

## 週次レビューの下書き（review draft）

週次ノートの `result::` 行が空のものに対して、レビュー下書きを生成し、週次ノートに保存します（LINE への通知は送りません）。
下書きは `result::` の直下に保存されます。
週次ノートは、その週の月曜日が属する月のフォルダに保存・参照されます（年と週番号は ISO 年・ISO 週番号のままです）。

下書きの生成後、同じ実行で週次チェックインの HITL Run が作成され、LINE へはチェックインへのリンクだけが通知されます。チェックインでは「今週の振り返り」（自由記述：今週の様子1問＋来週試したいこと1問）と「来週の扱い」（続ける／小さくする／別の Focus へ／休むの4択）に答えると、Coach の週次 Reflection として記録されます。回答期限は作成から7日間で、期限切れの週は記録なし（欠測）として扱われます。

Coach の Goal（`status='active'`）および Focus（`status` が `active` または `paused`）が存在する場合、振り返りの視点（レンズ）として自動的に読み込まれます。Coach 情報が存在するときは `## Focus との関係` が `## 来週の一歩` の直前に含まれる 6 見出し形式で生成されます。Coach 情報がない（または取得失敗時）場合は従来の 5 見出し形式で作成されます。Goal / Focus は達成度の採点や評価用ではなく、出来事を思い出すための視点として扱われます。

```bash
uv run -m obsidian_ai_hub --review-draft
uv run -m obsidian_ai_hub --review-draft --review-week-date 2026-07-12
```

日曜夜のレビュー下書きを自動化するには、ジョブ `review_draft_sunday_evening` の例を
プロジェクトパスに合わせて有効化します（[ジョブ管理](../features/jobs.md) を参照）。

## 長期メモリの利用

`--make-target`、`--generate-planner-proposals`、`--summerize-day`、`--summerize-week`、
`--summerize-month`、`--review-draft` を実行すると、用途別に選ばれた承認済みメモリが
プロンプトへ自動的に付加されます。どの種類が使われるか（`--for` の対応）は
[長期メモリ](../features/memory.md#生成処理での利用) を参照してください。

## Web UI で扱う

**サマリダッシュボード**（`/summary-dashboard`）では次のタブがあります。

- **ホーム** — 今月の月次、最新の週次、昨日の日次をカードで表示する。未生成のものは「未生成」と表示される。
- **一覧** — 期間ごとにサマリを閲覧し、**再生成**・**編集**・**削除** を行う。未生成の期間は作成できる。
- **統計** — 期間プリセット（7日間 / 30日間 / 90日間 / 今年 / 期間指定）でトピックやキーワードを集計する。

:::warning[再生成は手編集を上書きします]
**再生成** は「手編集した内容も含め、現在のサマリを新しい生成結果で上書きします」。
必要な内容は再生成前に退避してください。削除は取り消せません。
:::

## 次に読む

- [予定・目標・バックアップ](schedule-target-backup.md)
- [サマリダッシュボード](../features/summary-dashboard.md)
