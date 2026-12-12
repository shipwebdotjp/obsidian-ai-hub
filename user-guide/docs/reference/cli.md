---
sidebar_position: 1
title: CLI リファレンス
---

# CLI リファレンス

コマンドは `グループ コマンド` の形で実行します。

```bash
uv run -m obsidian_ai_hub <group> <command> [options]
# インストール済みなら
aihub <group> <command> [options]
```

引数なしで実行するとグループ一覧、`<group> --help` でそのグループのコマンド一覧が出ます。

> 以前のフラグ形式（`--merge-inbox` など）も引き続き動作します。ジョブ定義や LaunchAgent は
> そのまま動きますが、新しい操作はサブコマンドで追加しています。対応は
> [旧フラグとの対応](#旧フラグとの対応) を参照してください。

## 出力と `--json`

機械可読な出力が必要なコマンドは `--json` を持ちます。`--json` を付けると、標準出力は
**JSON 1 個だけ**になり、`[START]` / `[END]` やログは標準エラーへ移ります。

```bash
uv run -m obsidian_ai_hub memory search --query "リモートワーク" --limit 5 --json
```

失敗時は標準エラーに `{"error": "...", "code": "..."}` を出し、終了コード 1（引数の誤りは 2）
で終わります。

## サーバーと保守

| コマンド | 説明 |
| --- | --- |
| `ops serve` | Web UI（FastAPI + React）を起動する。`OBSIDIAN_AI_HUB_API_TOKEN` が空だと起動に失敗する。 |
| `ops serve --host` / `--port` | 待ち受けアドレス / ポート。既定は `127.0.0.1` / `8765`。 |
| `ops serve --debug` | 自動リロードと詳細ログを有効にする。 |
| `ops system-maintenance` | 実行ログと LLM コール履歴の失敗を診断し、改善提案を HITL に登録する。 |
| `ops cleanup-execution-logs` | 30 日より古い実行ログと一時セッションを削除する。 |

認証の仕組みは [Web UI マップ](web-ui-map.md#認証) を参照してください。

## デイリーノート

| コマンド | 説明 |
| --- | --- |
| `inbox merge` | Inbox をデイリーノートへ取り込む。 |
| `daily target` | 今日の目標を生成して書き込む。 |
| `daily schedule-write` | カレンダー / リマインダーの予定を今日のノートへ書き出す。 |
| `daily schedule-notify` | 今日の予定を LINE へ通知する。 |

## サマリ・レビュー

| コマンド | 説明 |
| --- | --- |
| `summary day [--date YYYY-MM-DD]` | 日次サマリを生成する。 |
| `summary week [--date YYYY-MM-DD]` | 週次サマリを生成する。 |
| `summary month [--month YYYY-MM]` | 月次サマリを生成する（既定は前月）。 |
| `summary review-draft [--date YYYY-MM-DD]` | 週次ノートへレビュー下書きを保存し、週次チェックインを HITL に登録する。 |
| `summary search --from D --to D [--query Q] [--topics a,b] [--json]` | 期間内のサマリを検索する。 |

`summary review-draft` は、週次ノートに空の `result::` 行があるときだけ下書きを保存します。

## 予定・提案

| コマンド | 説明 |
| --- | --- |
| `planner proposals` | AI プランナー提案を生成して保存・通知する。0件は正常。 |
| `planner dry-run` | 提案を検証だけ行い、候補と棄却理由を表示する（保存・通知しない）。 |
| `planner materialize` | 終了済みの定期予定を時間ログへ自動記録する（通常は job_runner が実行）。 |

## バックアップ・同期

| コマンド | 説明 |
| --- | --- |
| `backup run` | 指定フォルダを rsync でバックアップする。 |
| `sync vault [--vault ID]` | Vault を md-hybrid-search インデックスへ同期する（未指定なら全 Vault）。 |
| `sync knowledge` | Vault を Open WebUI のナレッジベースへ同期する。 |
| `sync people` | 人物ノートの aliases に基づいて人物候補を既知の人物へ統合する。 |
| `sync retrieval-index` | 長期記憶の Retrieval 検索インデックスを再構築する。 |
| `vault rebuild [--vault ID]` | Vault インデックスを完全に再構築する。 |

`--vault` は反復指定できます。

## Vault

| コマンド | 説明 |
| --- | --- |
| `vault search --query Q [--k N] [--mode M] [--vault ID] [--json]` | Vault を検索する。`--mode` は `similarity` / `keyword` / `hybrid`（既定 `hybrid`）。 |
| `vault write PATH [--content FILE] [--overwrite] [--vault ID]` | Vault 内の Markdown を書き込む（`.md` のみ、Vault 外・`..` は拒否）。 |
| `vault rebuild [--vault ID]` | 索引を再構築する。 |

`vault write` の `--content` は `-` または未指定で stdin を読みます。`--vault` は最大 1 件です。

## リサーチ

| コマンド | 説明 |
| --- | --- |
| `research run --theme T [--context C] [--output-style S] [--mode M] [--project-id ID]` | テーマを即時リサーチして保存する。 |
| `research theme-add --theme T [--direction D]` | 候補テーマに登録して即時調査し、成功時に Vault へ保存・承認する。 |
| `research theme-suggest` | Task Agent にテーマ提案を投入する。 |

`--mode` は `auto` / `internal` / `web` / `deep` / `project`（既定 `auto`）。`project` は
`--project-id` が必要で、対象リポジトリを読み取り専用で調査した結果を最終調査に渡します。

## メモリ

| コマンド | 説明 |
| --- | --- |
| `memory extract [--week YYYY-MM-DD]` | 対象週のノート・人物メモ・Web チャットから長期記憶候補を抽出する。 |
| `memory interview [--week YYYY-MM-DD]` | インタビュー質問を生成して HITL に登録する。 |
| `memory review ID (--approve\|--reject\|--edit) [--content C]` | 候補を承認・却下・編集承認する。 |
| `memory delete ID [--yes]` | メモリを完全削除する。 |
| `memory compile --for PURPOSE` | コンパイルされるメモリ文脈を確認する（例 `make-target`）。 |
| `memory maintain` | 承認済みメモリのメンテナンスを手動実行する。 |
| `memory profile` | Copilot プロファイル（7 ファイル）を生成・上書きする。 |
| `memory search --query Q [--kind K] [--limit N] [--json]` | 承認済みの長期記憶を検索する。 |
| `memory propose --content C --kind K [--client C] [--session S] [--topics a,b] [--tags a,b] [--rationale R] [--json]` | 外部エージェントとして候補を提案する。 |

`memory search` は**承認済み**の記憶だけを返します。`memory propose` は候補を作るだけで、
人間が承認するまで検索に出ません。`--kind` は `preference` / `decision_policy` / `fact` /
`commitment` / `pattern` / `episode` です。

外部エージェントからの提案は来歴が `external_agent` として記録され、メモリ画面で出所を
確認できます。

## 活動ログ

| コマンド | 説明 |
| --- | --- |
| `activity log` | 活動ログを記録する（画面・OCR・要約）。 |
| `activity search [--query Q] [--from D] [--to D] [--category C] [--limit N] [--json]` | 活動を期間・キーワード・カテゴリで検索する。 |

## ヘルスケア

| コマンド | 説明 |
| --- | --- |
| `health import [--export-dir P] [--batch-size N] [--dry-run]` | Apple Health エクスポートを取り込む。 |
| `health summaries [--from YYYY-MM] [--force] [--dry-run]` | 未生成の期間要約（暦月・四半期・年）を作成する。 |

`--export-dir` の既定は設定 `healthcare.export_dir`、`--batch-size` の既定は 5000 です。

## キャプチャ・LINE

| コマンド | 説明 |
| --- | --- |
| `screenshot capture [--display N]` | macOS の画面をキャプチャして Inbox へ保存する。 |
| `line scan-inbox` | 最前面の LINE から未読候補を抽出する。 |
| `line cleanup-webhooks` | 30 日より古い LINE webhook を削除する。 |

## エージェント・コーディング

| コマンド | 説明 |
| --- | --- |
| `agent chat --agent-id ID [--prompt P] [--resume S] [--output text\|json]` | 既存エージェントへ 1 ターンのメッセージを送る。 |
| `agent create PATH` | JSON ファイルから Agent を作成する。 |
| `coding run (--project-id ID \| --resume SESSION) [--json] [PROMPT...]` | コーディングを単発実行する。 |
| `task run TEXT` | 自由文の依頼を Task Agent に投入し、Task ID・状態・詳細 URL を表示して終了する。 |

`agent chat` の `--prompt` を省略すると stdin を読みます。`coding run` のプロンプトは位置引数で
渡し、複数指定は空白で結合します（stdin 併用時は空行で区切って連結）。

## Workflow

エージェントやスクリプトから Workflow を HTTP なしで操作します。結果は JSON で stdout に
出力されます。

| コマンド | 説明 |
| --- | --- |
| `workflow import PATH` | 定義 package（JSON / YAML）を新規 Workflow + draft として取り込む。検証エラーがあると終了コード 1。 |
| `workflow validate REVISION` | 静的検証を実行し `errors` / `warnings` を表示する。 |
| `workflow publish REVISION` | 検証済み draft を公開する。 |
| `workflow run REVISION [--input NAME=VALUE] [--approve] [--wait] [--execute] [--timeout S]` | 公開済み Revision から Run を作成する。`completed` のときだけ終了コード 0。 |

```bash
uv run -m obsidian_ai_hub workflow import /tmp/wf.json
uv run -m obsidian_ai_hub workflow validate wrev_xxx
uv run -m obsidian_ai_hub workflow publish wrev_xxx
uv run -m obsidian_ai_hub workflow run wrev_xxx \
  --input focus=all --approve --wait
```

`--input` の値は JSON として解釈し、解釈できない場合は文字列として渡します。

## Gmail 認可

| コマンド | 説明 |
| --- | --- |
| `gmail authorize` | OAuth 認可をローカルブラウザで対話的に実行し、トークンを保存する（単独実行専用）。 |

## 承認待ち（HITL）

| コマンド | 説明 |
| --- | --- |
| `hitl dispatch` | 実行可能な HITL を 1 回スキャンして処理する（手動復旧用）。 |
| `hitl worker` | 常駐 HITL ワーカーを起動する（ハートビート更新と停止時のドレインを含む）。 |

## テストモード

`ENV=test` を付けると、設定に `config/config.test.yml` を使い、書き込み先を一時ワークスペースへ移します。LLM や外部サービスへの接続は既定でブロックされます。

```bash
ENV=test uv run -m obsidian_ai_hub inbox merge
```

テストモードの特性と注意点は [CLI の基本](../daily/cli-basics.md#テストモードで安全に試す) を参照してください。

## 旧フラグとの対応

旧フラグは引き続き動作します。代表的な対応は次のとおりです。

| 旧フラグ | サブコマンド |
| --- | --- |
| `--merge-inbox` | `inbox merge` |
| `--make-target` | `daily target` |
| `--summerize-day --day-date D` | `summary day --date D` |
| `--summerize-week --week-date D` | `summary week --date D` |
| `--summerize-month --month M` | `summary month --month M` |
| `--review-draft --review-week-date D` | `summary review-draft --date D` |
| `--backup` | `backup run` |
| `--sync-vault` / `--rebuild-vault` | `sync vault` / `vault rebuild` |
| `--vault-search --query Q` | `vault search --query Q` |
| `--vault-write PATH` | `vault write PATH` |
| `--research-agent --theme T` | `research run --theme T` |
| `--memory-extract` / `--memory-interview` | `memory extract` / `memory interview` |
| `--memory-review --id ID --approve` | `memory review ID --approve` |
| `--import-apple-health` | `health import` |
| `--health-summaries` | `health summaries` |
| `--hitl-worker` | `hitl worker` |
| `--serve` | `ops serve` |
| `--task-agent TEXT` | `task run TEXT` |
| `--workflow-run REV` | `workflow run REV` |

## 次に読む

- [ジョブのスケジュール](job-schedules.md)
- [Web UI マップ](web-ui-map.md)
