---
sidebar_position: 2
title: ジョブのスケジュール
---

# ジョブのスケジュール

定期実行ジョブの `schedule` は `minutely` / `hourly` / `daily` / `weekly` / `monthly` の5種類です。
cron 式やインターバル（`interval`）は指定できません。

## スケジュール種別とフィールド

| `type` | 使用できるフィールド（既定値） |
| --- | --- |
| `minutely` | `second`（0） |
| `hourly` | `second`（0）、`minute`（0） |
| `daily` | `second`、`minute`、`hour`（0） |
| `weekly` | `second`、`minute`、`hour`、`weekday`（`*`、月=0） |
| `monthly` | `second`、`minute`、`hour`、`day`（1） |

`weekday` は 0（月）から 6（日）、`day` は 1 から 31 です。`schedule` には `type` と、
その `type` の行にあるフィールドだけを書けます。ほかのキーはエラーになります。

フィールドの値は次の形式で書けます。

- 単一の数値: `minute: 0`
- リスト: `minute: [0, 30]`
- カンマ区切り文字列: `minute: "0,30"`
- 範囲: `hour: "8-18"`（昇順で書きます。`"18-8"` はエラー）
- 開始値と間隔: `minute: "10/5"`（10 分から 5 分おき）
- ステップ付き範囲: `minute: "*/15"`、`hour: "8-18/2"`
- `*`: すべての値

## ジョブの形

```yaml
- id: hourly_example
  enabled: true
  schedule:
    type: hourly
    minute: 0
  command: echo "hello"
```

`id` は必須で、保存時にファイル内の重複が検査されます。`enabled` は真偽値で、省略すると
`true` になります。実行対象は `command` / `workflow` / `task_agent` のいずれか1つです。
2つ以上を同時に指定すると検証でエラーになります。

## 例

毎分 0 秒に実行する例です（Inbox のほぼリアルタイム処理）。

```yaml
- id: merge_inbox
  enabled: true
  schedule:
    type: minutely
    second: 0
  command: uv --directory /path/to/obsidian-ai-hub run -m obsidian_ai_hub --merge-inbox
```

平日 8 時から 18 時台まで 15 分おきで実行する例です。

```yaml
- id: weekday_check
  enabled: true
  schedule:
    type: weekly
    weekday: "0-4"
    hour: "8-18"
    minute: "*/15"
  command: echo "weekday"
```

毎日 7:00 に Task Agent へ依頼を投入する例です。

```yaml
- id: nightly_briefing
  enabled: true
  schedule:
    type: daily
    hour: 7
    minute: 0
  task_agent:
    prompt: "今週の予定を集計してサマリを作る"
```

## コマンドの実行規則

- コマンドはシェルを介さず、`&&` で区切って `shlex` でトークン化されます。
- `cd /path && ...` で作業ディレクトリを変更できます。
- パイプ・リダイレクト・環境変数展開などのシェル演算子は解釈されません。
- 空のコマンド、空のセグメント、末尾の `&&` はエラーです。
- 区切ったコマンドは前の終了コードで止めず、すべて順に実行します。

## Workflow 対象

`command` の代わりに `workflow: {workflow_id, inputs}` を指定すると、発火時に最新の公開 Revision で Run を作成します。

- 入力は発火時の `inputs_schema` で検証されます。不整合・公開版不在では Run を作らず、当該枠を消費します。
- 固定入力は平文で保存されます。秘密値を含めないでください。
- 発火枠は `workflow_schedule_dispatches` に記録され、同一枠で Run は高々 1 件です。

## Task Agent 対象

`task_agent: {prompt}` を指定すると、発火のたびに Task Agent へ依頼文を投入します。

- 依頼文は平文で保存されます。秘密値を含めないでください。
- Task の投入に成功すると枠を消費します。Task 自体の成否はタスクエージェント画面で確認します。
- 投入は job runner が行い、Task の計画・実行は Web サーバーの Task worker が行います。Web サーバーが停止している間は Task が進みません。

## 実行時刻とタイムゾーン

- 時刻は job runner を動かすマシンのローカル時刻として解釈されます。タイムゾーンを指定するフィールドはありません。
- 各サイクルでは、直近に到来した枠が1回だけ実行されます。runner が遅れて動いても、過ぎた複数の枠をまとめて実行しません。
- 追加・再有効化・対象（`command` / `workflow` / `task_agent` と入力）/スケジュール変更時は、保存時刻で arming され、過去の枠を遡って実行しません。
- LaunchAgent は 60 秒ごとに runner を起動します。

## ジョブファイルと状態

| ファイル | 用途 |
| --- | --- |
| `jobs/jobs.local.yml` | 優先して読みます。Web UI で保存した内容の書き込み先でもあります。 |
| `jobs/jobs.yml` | `jobs.local.yml` がないときだけ読みます。 |
| `jobs/last_run.json` | ジョブ ID ごとの最終実行時刻を保存します。 |

`jobs/jobs.local.sample.yml` をコピーして `jobs.local.yml` を作るのが出発点です。
設定の保存は一時ファイルと置き換えで原子的に行われ、`jobs.local.yml` のコメントは保持されません。

`ENV=test` では本番のジョブファイルを読まず、一時ワークスペースの `jobs/jobs.test.yml` だけを
参照します。詳しくは [CLI の基本](../daily/cli-basics.md#テストモードで安全に試す) を参照してください。

## 失敗と再試行

- コマンドの起動に失敗した場合（実行ファイルが見つからないなど）は `last_run.json` を更新せず、後続のサイクルで再試行します。
- コマンドの終了コードが 0 以外でも、例外にならなければ実行済みとして扱い、自動では再試行しません。終了コードと出力は実行ログで確認してください。
- Workflow の発火失敗（公開版不在・入力不整合）は枠を消費し、次回枠で最新の公開版を評価し直します。
- Task Agent の投入が例外になった場合は、状態を更新せず再試行します。

## Agent 所有のジョブ

Agent が `register_recurring_job` で登録したジョブには `agent_source`（`agent_id` / `session_id` / `run_id` と UTC の登録時刻）が付きます。

- 所有 Agent は `set_recurring_job_enabled` で有効 / 無効を切り替えられます。人間も `/jobs` から切り替えられますが、その場合は所有権が外れます。
- 人間が ID・対象・スケジュール・`enabled` を変更すると `agent_source` が削除され、人間が管理するジョブになります。
- Web UI から `agent_source` を設定することはできません。

## 旧 `tasks/` からの移行

`tasks/` に旧ファイルが残っていると runner は起動を拒否します。次のコマンドで移行します。

```bash
uv run -m obsidian_ai_hub.job_runner --migrate-tasks-to-jobs
```

## 次に読む

- [ジョブ管理](../features/jobs.md)
- [CLI リファレンス](cli.md)
