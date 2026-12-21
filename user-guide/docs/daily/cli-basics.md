---
sidebar_position: 1
title: CLI の基本
---

# CLI の基本

CLI は 1 回限りの処理を実行するためのコマンドです。多くのコマンドでは、実行結果が実行ログ（`/execution-logs/logs`）にも記録されます。

## 呼び出し方

```bash
uv run -m obsidian_ai_hub inbox merge
```

`グループ コマンド` の形で実行します。引数なしで実行するとグループ一覧、
`<group> --help` でそのグループのコマンド一覧が出ます。

```bash
uv run -m obsidian_ai_hub
uv run -m obsidian_ai_hub memory --help
```

## テストモードで安全に試す

データを書き込む操作を試すときは `ENV=test` を付けます。
本番の設定・秘密情報・データベースを使わず、一時ディレクトリへ隔離されます。

```bash
ENV=test uv run -m obsidian_ai_hub inbox merge
```

テストモードには次の特性があります。

- 設定は `config/config.test.yml` を使用する。
- 本番の `.env` を読み込まず、アプリの秘密情報環境変数を取り除く。
- 書き込み先（メモリ DB、ヘルスケア DB、Vault インデックス、`last_run.json` など）を一時ワークスペースへリダイレクトする。
- 本番の `jobs/jobs.local.yml` は読まず、テスト用のジョブ定義（`jobs.test.yml`）だけを使う。
- LLM や外部サービスへの接続は既定でブロックされる（`.env.test` の `ALLOW_EXTERNAL_IN_TEST=1` で許可可能）。

## コマンドのカテゴリ

代表的なコマンドだけを挙げます。全一覧は [CLI リファレンス](../reference/cli.md) を参照してください。

| カテゴリ | 例 |
| --- | --- |
| デイリーノート | `inbox merge`、`daily target`、`daily schedule-write` |
| サマリ | `summary day`、`summary week`、`summary month`、`summary review-draft`、`summary search` |
| 予定・提案 | `daily schedule-notify`、`planner proposals`、`planner dry-run`、`planner materialize` |
| バックアップ・同期 | `backup run`、`sync vault`、`sync knowledge`、`sync people`、`vault rebuild`、`sync retrieval-index` |
| リサーチ | `research run`、`research theme-add`、`research theme-suggest` |
| メモリ | `memory extract`、`memory interview`、`memory review`、`memory search`、`memory propose`、`memory compile`、`memory delete`、`memory maintain`、`memory profile` |
| ヘルスケア | `health import` |
| キャプチャ・活動 | `screenshot capture`、`line scan-inbox`、`activity log`、`activity prune-screenshots` |
| Vault | `vault search`、`vault write` |
| クリーンアップ | `line cleanup-webhooks`、`ops cleanup-execution-logs` |
| エージェント | `agent chat`、`agent create`、`coding run`、`task run` |
| ワークフロー | `workflow import`、`workflow validate`、`workflow publish`、`workflow run` |
| 承認待ち | `hitl dispatch`、`hitl worker` |
| システム | `ops system-maintenance`、`gmail authorize` |
| サーバー | `ops serve` |

:::note[コマンド名]
サマリ系は `summary day` / `summary week` / `summary month` です。旧フラグの
`--summerize-*` という綴りは廃止しました。
:::

## 次のページ

- [Inbox とデイリーノート](inbox-and-daily-note.md)
- [サマリ](summaries.md)
- [予定・目標・バックアップ](schedule-target-backup.md)
