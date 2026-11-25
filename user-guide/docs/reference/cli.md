---
sidebar_position: 1
title: CLI リファレンス
---

# CLI リファレンス

すべてのコマンドは次の形で実行します。

```bash
uv run -m obsidian_ai_hub <flag> [options]
# または
python -m obsidian_ai_hub <flag> [options]
```

引数なしで実行するとヘルプが表示されます。

## サーバー

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--serve` | — | Web UI（FastAPI + React）を起動する。`OBSIDIAN_AI_HUB_API_TOKEN` が空だと起動に失敗する。 |
| `--serve-host` | 文字列 | 待ち受けアドレス。既定 `OBSIDIAN_AI_HUB_HOST` → `127.0.0.1`。 |
| `--serve-port` | 整数 | 待ち受けポート。既定 `OBSIDIAN_AI_HUB_PORT` → `8765`。 |
| `--debug` | — | 開発用。`--serve` と併用すると自動リロードと詳細ログを有効にする。 |

認証の仕組みは [Web UI マップ](web-ui-map.md#認証) を参照してください。

## デイリーノート

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--merge-inbox` | — | Inbox をデイリーノートへ取り込む。 |
| `--make-target` | — | 今日の目標を生成して書き込む。 |
| `--write-today-schedule` | — | カレンダー / リマインダーの予定を今日のノートへ書き出す。 |

## サマリ・レビュー

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--summerize-day` | — | 日次サマリを生成する。 |
| `--day-date` | `YYYY-MM-DD` | `--summerize-day` の対象日。 |
| `--summerize-week` | — | 週次サマリを生成する。 |
| `--week-date` | `YYYY-MM-DD` | `--summerize-week` の対象週に含まれる日。 |
| `--summerize-month` | — | 月次サマリを生成する（既定は前月）。 |
| `--month` | `YYYY-MM` | `--summerize-month` の対象月。 |
| `--review-draft` | — | 週次ノートへレビュー下書きを保存し、週次チェックインを HITL に登録する。 |
| `--review-week-date` | `YYYY-MM-DD` | `--review-draft` の対象週に含まれる日。 |

`--review-draft` は、週次ノートに空の `result::` 行があるときだけ下書きを保存します。

## 予定・通知

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--notify-today-schedule` | — | 今日の予定を LINE へ通知する。 |
| `--generate-planner-proposals` | — | AI プランナー提案を生成して保存・通知する。0件は正常。 |
| `--materialize-planner-recurring` | — | 終了済みの定期予定を時間ログへ自動記録する（通常は job_runner が実行）。 |
| `--planner-dry-run` | — | AI プランナー提案を検証だけ行い、候補と棄却理由を表示する（保存・通知しない）。 |

## バックアップ・同期

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--backup` | — | 指定フォルダを rsync でバックアップする。 |
| `--sync-vault` | — | Vault を md-hybrid-search インデックスへ同期する（`--vault` 未指定なら全 Vault を ID 順に同期）。 |
| `--rebuild-vault` | — | Vault インデックスを完全に再構築する（`--vault` 未指定なら全 Vault）。 |
| `--vault` | Vault ID（反復可） | `--sync-vault` / `--rebuild-vault` / `--vault-search` / `--vault-write` の対象 Vault。`--vault-write` には最大1件。 |
| `--sync-knowledge` | — | Vault を Open WebUI のナレッジベースへ同期する。 |
| `--sync-people` | — | 人物ノートの aliases に基づいて、未解決の人物候補を既知の人物へ統合する。 |

## リサーチ

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--research-agent` | — | テーマを即時リサーチして保存する。`--theme` が必須。 |
| `--add-research-theme` | — | リサーチ候補テーマに登録して即時調査し、成功時に Vault へ保存・承認する。`--theme` が必須。 |
| `--suggest-research-theme` | — | Task Agent にテーマ提案を投入する。 |
| `--theme` | 文字列 | `--research-agent` / `--add-research-theme` のテーマ。 |
| `--direction` | 文字列 | `--add-research-theme` の調査方向（任意）。 |
| `--context` | 文字列 | `--research-agent` の補足文脈。`project` 経路では使われない。 |
| `--output-style` | `short` / `medium` / `long` | `--research-agent` の出力長。 |
| `--research-mode` | `auto` / `internal` / `web` / `deep` / `project` | 調査モード（既定 `auto`）。`project` は `--project-id` が必要。`project` モードは対象リポジトリを読み取り専用でコード調査し、その結果を GPT Researcher の最終調査に渡す。 |
| `--project-id` | 整数 | `--coding` の新規セッション、または `--research-agent --research-mode project` の対象プロジェクト。 |

`--research-agent` / `--add-research-theme` / `--suggest-research-theme` は相互に排他的です。
`--context` / `--output-style` / `--research-mode` は `--research-agent` とだけ併用できます。

## メモリ

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--memory-extract` | — | 対象週のデイリーノート・人物メモ・Web チャット会話から長期メモリ候補を抽出する。 |
| `--week` | `YYYY-MM-DD` | `--memory-extract` の対象週に含まれる日（省略時は直近の完了週）。 |
| `--memory-interview` | — | インタビュー質問を生成して HITL に登録する。 |
| `--memory-interview-week` | `YYYY-MM-DD` | `--memory-interview` の対象週に含まれる日（省略時は直近の完了週）。 |
| `--memory-review` | — | 候補をレビューする。`--id` と、`--approve` / `--reject` / `--edit` のうち1つが必須。 |
| `--id` | 文字列 | 対象メモリ ID。 |
| `--approve` / `--reject` | — | 承認 / 却下。 |
| `--edit` | — | 編集して承認する。`--content` が必要。 |
| `--content` | 文字列 | `--edit` の新しい本文。 |
| `--memory-delete` | — | メモリを完全削除する。`--id` が必要。`--yes` で確認を省略。`--memory-review` とは併用できない。 |
| `--yes` | — | 削除の確認プロンプトを省略する。 |
| `--memory-compile` | — | コンパイルされるメモリ文脈を確認する。`--for` が必要。 |
| `--for` | 文字列 | `--memory-compile` の用途（例 `make-target`）。 |
| `--render-copilot-profile` | — | Copilot プロファイル（7 ファイル）を生成・上書きする。 |
| `--memory-maintain` | — | 承認済みメモリのメンテナンスを手動実行する。 |
| `--rebuild-retrieval-index` | — | 長期記憶の Retrieval 検索インデックスを再構築する（初回・埋め込みモデル変更後）。 |

## システムメンテナンス

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--system-maintenance` | — | CLI 実行ログと LLM コール履歴の失敗を診断し、改善提案を HITL に登録する。 |

設定（対象プロジェクト ID など）は [システムメンテナンス診断](../features/system-maintenance.md) を参照してください。

## ヘルスケア

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--import-apple-health` | — | Apple Health エクスポートを取り込む。 |
| `--healthcare-export-dir` | パス | エクスポートディレクトリ。既定は設定 `healthcare.export_dir`。 |
| `--healthcare-batch-size` | 整数 | コミットのバッチサイズ（既定 5000）。 |
| `--healthcare-dry-run` | — | 書き込まずに件数だけ数える。 |

`--healthcare-*` は `--import-apple-health` と併用します。

## キャプチャ・活動・検索

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--screenshot` | — | macOS の画面をキャプチャして Inbox へ保存する。 |
| `--display` | 整数 | `--screenshot` のディスプレイ番号（既定 1）。 |
| `--scan-line-inbox` | — | 最前面の LINE から未読候補を抽出する。 |
| `--log-activity` | — | 活動ログを記録する。 |
| `--vault-search` | — | Vault を検索する。`--query` が必須（`--vault` 未指定なら全 Vault を横断検索）。 |
| `--query` | 文字列 | 検索クエリ。 |
| `--k` | 整数 | 結果件数（既定 10）。 |
| `--search-mode` | `similarity` / `keyword` / `hybrid` | 検索モード（既定 `hybrid`）。 |
| `--json` | — | JSON で出力する（`--vault-search` / `--coding`）。 |

## クリーンアップ

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--cleanup-line-webhooks` | — | 30 日より古い LINE webhook を削除する。 |
| `--cleanup-execution-logs` | — | 30 日より古い実行ログと、前日以前に作成され、メッセージがない「新しい会話」の Web chat セッション、最終更新から 24 時間経過した一時会話セッションを削除する。 |

## エージェント・コーディング

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--agent-chat` | — | 既存 AI エージェントへ 1 ターンのメッセージを送る。`--agent-id` が必須。他の実行フラグとは併用できない。 |
| `--agent-id` | 文字列 | 対象エージェント ID。 |
| `--agent-prompt` | 文字列 | メッセージ本文。省略時は stdin を使用。 |
| `--resume-session` | 文字列 | `--agent-chat` / `--coding` で再開するセッション ID。 |
| `--agent-output` | `text` / `json` | `--agent-chat` の出力形式（既定 `text`）。 |
| `--coding` | — | コーディングを単発実行する。新規は `--project-id`、再開は `--resume-session` が必要で、両方は併用できない。 |
| `prompt` | 位置引数 | コーディングのプロンプト。複数指定は空白で結合し、stdin と併用するときは空行で区切って連結する。 |
| `--task-agent` | 文字列 | 自由文の依頼を Task Agent に投入し、Task ID・状態・詳細 URL を表示して終了する。他の実行フラグとは併用できない。 |

`--coding` は `--json` を付けると結果を JSON で出力します。

## Workflow 操作

エージェントやスクリプトから Workflow を HTTP なしで操作します。結果は JSON で stdout に
出力されます。`--workflow-import/validate/publish/run` は同時に指定できません。

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--workflow-import` | パス | 定義 package（JSON / YAML）を新規 Workflow + draft として取り込む。検証エラーがあると終了コード 1。 |
| `--workflow-validate` | Revision ID | 静的検証を実行し `errors` / `warnings` を表示する。 |
| `--workflow-publish` | Revision ID | 検証済み draft を公開する。 |
| `--workflow-run` | Revision ID | 公開済み Revision から Run を作成する。`completed` のときだけ終了コード 0。 |
| `--workflow-input` | `NAME=VALUE` | Run 入力（複数可）。値は JSON として解釈し、解釈できない場合は文字列として渡す。 |
| `--workflow-approve` | — | 作成した Run を承認して `queued` にする。 |
| `--workflow-wait` | — | 終端または人間待ちになるまでポーリングする。 |
| `--workflow-execute` | — | Run をこのプロセスで実行する（隔離環境向け。対象 Run だけを claim する）。 |
| `--workflow-timeout` | 秒 | `--workflow-wait` の最大待機秒（既定 1800）。 |

```bash
uv run -m obsidian_ai_hub --workflow-import /tmp/wf.json
uv run -m obsidian_ai_hub --workflow-validate wrev_xxx
uv run -m obsidian_ai_hub --workflow-publish wrev_xxx
uv run -m obsidian_ai_hub --workflow-run wrev_xxx \
  --workflow-input focus=all --workflow-approve --workflow-wait
```

`--workflow-input` / `--workflow-approve` / `--workflow-wait` / `--workflow-execute` は `--workflow-run` が必要です。
`--workflow-timeout` は `--workflow-wait` が必要です。

## Agent 作成 / Vault 書き込み

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--agent-create` | JSON パス | Agent を作成する（`name` / `system_prompt` 必須、`tool_ids` / `provider` / `model` / `default_vault_ids` など任意）。 |
| `--vault-write` | 相対パス | Vault 内の Markdown を書き込む（`.md` のみ、Vault 外・`..` は拒否。`--vault` 未指定なら primary Vault）。 |
| `--vault-content` | ファイル | 内容ファイル。`-` または未指定で stdin。 |
| `--vault-overwrite` | — | 既存ファイルを上書きする（未指定時は既存があると失敗）。 |

`--agent-create` / `--vault-write` は `--workflow-*` と併用できません。`--agent-create` は
`--vault-write` とも併用できません。

## Gmail 認可

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--gmail-authorize` | — | Gmail OAuth 認可をローカルブラウザで対話的に実行し、トークンを保存する（単独実行専用）。他の実行フラグと位置引数は併用できない。 |

## 承認待ち（HITL）

| フラグ | 引数 | 説明 |
| --- | --- | --- |
| `--hitl-dispatch` | — | 実行可能な HITL を 1 回スキャンして処理する（手動復旧用）。 |
| `--hitl-worker` | — | 常駐 HITL ワーカーを起動する（ハートビート更新と停止時のドレインを含む）。 |

## テストモード

`ENV=test` を付けると、設定に `config/config.test.yml` を使い、書き込み先を一時ワークスペースへ移します。LLM や外部サービスへの接続は既定でブロックされます。

```bash
ENV=test uv run -m obsidian_ai_hub --merge-inbox
```

テストモードの特性と注意点は [CLI の基本](../daily/cli-basics.md#テストモードで安全に試す) を参照してください。

## 次に読む

- [ジョブのスケジュール](job-schedules.md)
- [Web UI マップ](web-ui-map.md)
