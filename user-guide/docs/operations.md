---
sidebar_position: 1
title: 運用
---

# 運用

## サーバーの起動と停止

Web サーバーは job_runner・hitl-worker と同様に LaunchAgent で常駐させます。
初回のみ `make install-all` で登録します。`make install-all` は job_runner、hitl-worker、Web サーバー、
埋め込みサービスを登録します。Web サーバーだけを登録する場合は `make install-web` を使います。

```bash
make start / make stop    # job_runner
make restart              # job_runner + Web サーバー + hitl-worker + 埋め込みサービスを再起動
make restart-web          # Web サーバーのみ再起動（コード変更時）
make status-web           # Web サーバーの状態
make logs-web / make errorlogs-web
make reload-web           # plist 再読み込み（設定変更時）
```

`make restart` は Web サーバーと埋め込みサービスの再起動に失敗しても、job_runner と
hitl-worker の再起動を完了させます。個別に状態を確認するときは `make status-web` を使います。

Vault 検索と長期記憶の意味検索に使う埋め込みモデルは、Web サーバーとは別の
ローカルサービス（`obsidian_ai_hub.embedding_server`）が保持します。`make install-all` と
`make restart` に含まれ、`127.0.0.1:8770` でのみ待ち受けます。モデルは初回利用時に読み込まれ、
未使用が続くと解放されるため、使っていない間はメモリを占有しません
（[埋め込みモデル](settings/configuration.md#埋め込みモデル)）。

```bash
make install-embedding    # 初回のみ（LaunchAgent 登録）
make restart-embedding    # モデル・設定変更時
make status-embedding     # 状態
make logs-embedding / make errorlogs-embedding
curl -s http://127.0.0.1:8770/health
```

メッセージの読み上げでローカルの MLX エンジン（`tts.provider: mlx_audio`）を使う場合だけ、
音声エンジンも常駐させます
（[AIエージェント](features/agents.md#応答を読み上げる)）。
`openai_compatible` を使う場合、MLX のセットアップと LaunchAgent は不要です。
`make install-all` と通常の `make restart` は MLX LaunchAgent を登録・再起動しません。

デスクカメラ観測（`activity_camera.enabled: true`）を使う場合だけ、カメラ用の LaunchAgent を
任意で登録します。既定の `make install-all` には含まれません。

```bash
make install-activity-camera   # 使う場合の初回登録（plist書き込みとLaunchAgent登録）
make restart-activity-camera   # コード・設定変更時
make reload-activity-camera    # plist変更時の再登録
make status-activity-camera    # 状態
make logs-activity-camera      # ログ
```

カメラ画像は既存スクリーンショットと同じ保存先に置かれ、自動清掃はありません。詳細な設定は
[設定](settings/configuration.md#活動カメラ観測任意) を参照してください。

活動ログの画面スクリーンショットはフォーカスウィンドウのJPEGで保存されます。古い画像は
`uv run -m obsidian_ai_hub activity prune-screenshots` で確認し、`--apply` を付けると
7日以上前の画像を間引いて古いPNGをJPEGへ変換します（カメラ画像は対象外）。
通常の定期実行では日付指定のない `activity log` ジョブが1日1回同じ処理を適用します。

```bash
make setup-tts            # 初回のみ（mlx-audio の venv・辞書）
make install-tts          # MLX を使う場合の初回登録
make restart-tts          # モデル・設定変更時
make status-tts           # 状態
make logs-tts / make errorlogs-tts
```

MLX の音声エンジンは `127.0.0.1:8768` でのみ待ち受け、認証を持ちません。tailnet や
リバースプロキシの背後に置かないでください。停止していても Web サーバーは動作し、
読み上げボタンを押したときだけエラーになります。

OpenAI 互換プロバイダを使う場合は、接続先・model・voice を
[設定](settings/configuration.md#読み上げ任意)の YAML に、`TTS_API_KEY` を `.env` に
置きます。非 loopback は HTTPS が必須です。

フロントエンドを変更した場合は `make npm-build` で `dist` を更新してから
`make restart-web` を実行します。

開発時にフォアグラウンドで動かす場合のみ（人間の端末専用）:

```bash
make serve            # 起動（uv run -m obsidian_ai_hub ops serve）
make serve-debug      # 自動リロード + 詳細ログ
```

:::warning[`make serve` はエージェント向きではありません]
`make serve` / `make serve-restart` は端末を占有するフォアグラウンドのプロセスです。
エージェントのシェルから起動してもプロセスが残らないため、常駐確認には
LaunchAgent の `make restart-web` を使ってください。
:::

## 常駐ワーカー

次のワーカーは Web サーバーの FastAPI lifespan に同居します。

- Task worker: Task の計画・実行。
- Workflow worker: ワークフロー Run の実行。
- Agent worker: Agent の実行。
- Coding worker: コーディングの実行。

:::warning[サーバー停止中は処理が進みません]
Web サーバー停止中は新しい計画・実行が進まず、Task や Run はキューに残ります。
停止時に `running` だったものは `interrupted` になり、自動再実行されません。
再開後、Task は「再計画」、Run は「再開」で明示的に戻してください。
:::

HITL は別の常駐ワーカーで動かします。

```bash
make restart-hitl-worker
make logs-hitl-worker / make errorlogs-hitl-worker
```

## ログ

LaunchAgent の標準出力・標準エラーは次のファイルに集まります。`make logs-*` は `tail -f` で表示します。

| サービス | 標準ログ | エラーログ |
| --- | --- | --- |
| job_runner | `/tmp/obsidian_merge.log` | `/tmp/obsidian_merge.err` |
| Web サーバー | `/tmp/obsidian_web.log` | `/tmp/obsidian_web.err` |
| hitl-worker | `/tmp/obsidian_hitl_worker.log` | `/tmp/obsidian_hitl_worker.err` |
| 埋め込みサービス | `/tmp/obsidian_embedding.log` | `/tmp/obsidian_embedding.err` |
| MLX 音声エンジン | `/tmp/obsidian_tts.log` | `/tmp/obsidian_tts.err` |

## ジョブ実行

- job runner は LaunchAgent から 60 秒ごとに起動します。
- 手動で 1 サイクル実行するには `uv run -m obsidian_ai_hub.job_runner` を使います。
- 終了時や再起動後は、未実行のワンショットジョブが `interrupted` として扱われ、自動再試行されません。
- 定期・ワンショット Job は公開 Workflow を対象にでき、発火ごとに Workflow Run を 1 件作成します。作成された Run の実行は Web サーバーの Workflow worker が担います。
- 発火枠は `workflow_schedule_dispatches` に記録され、runner 再起動でも Run は二重作成されません。承認待ち Run は自動失効しないため、必要に応じて Run 詳細で取消するか Job を無効化します。

## データの保存先

| データ | 既定の場所 |
| --- | --- |
| メモリ / Task / ワークフロー / 実行ログ / 通知受信箱 / Web Push 購読 / ntfy 設定 | `~/.config/obsidian-ai-hub/memory.sqlite3` |
| ヘルスケア | `~/.config/obsidian-ai-hub/healthcare.sqlite3` |
| ジョブの最終実行時刻 | `jobs/last_run.json` |
| Vault 検索インデックス | `vault_index.sqlite_path` の親ディレクトリを基準に、`<基準>/<vault_id>/` |
| Notebook の資料本文キャッシュ | `content_store.root`（環境変数 `OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT`）。既定は `~/.config/obsidian-ai-hub/content-store` |
| 読み上げ音声のキャッシュ | `~/.config/obsidian-ai-hub/tts-cache` |
| 生成画像 | `image_generation.output_dir`（既定 `~/.config/obsidian-ai-hub/media`） |
| Web の起動状態 | `~/.config/obsidian-ai-hub/web_status.json` |

Vault のバックアップは `uv run -m obsidian_ai_hub backup run` で実行します。対象と rsync の設定は
[予定・目標・バックアップ](daily/schedule-target-backup.md#バックアップ) を参照してください。

Notebook の資料本文キャッシュは、Notebook のアーカイブや資料・ノートの関連解除では削除されません。
初期版にはキャッシュをまとめて削除する UI はありません（[Notebook](features/notebooks.md)）。
`content_store.root` を Vault と混同しないよう、バックアップ対象を決めるときはこの場所を確認してください。

## 保持期間

- 終端 Task・Plan・Event: 終端化から 30 日後に削除。
- 終端 Workflow Run・Node・Activation・Event: 30 日後に削除。
- ワンショットジョブの終端履歴: 30 日後に削除。
- LINE webhook / 実行ログ: `line cleanup-webhooks` / `ops cleanup-execution-logs` で 30 日より古いものを削除。
- 空の Web chat セッション: `ops cleanup-execution-logs` 実行時に、タイトルが「新しい会話」で前日以前に作成され、メッセージがないものを削除。
- 一時会話セッション: `ops cleanup-execution-logs` 実行時に、最終更新から 24 時間経過したものを削除（メッセージの有無を問わない）。

非終端のものは削除されません。

## 実行ログを見る

- 実行ログ → ログ（`/execution-logs/logs`）: 過去 30 日の CLI 実行ログと LLM コール履歴（閲覧専用）。開始日時・終了日時は日本時間の日付で絞り込み、開始日・終了日ともその日全体を含みます（両方に同じ日を指定するとその日 1 日分が表示されます）。LLM 詳細ではそのコールで実際に送信されたシステムプロンプトとプロンプト全文を展開して確認できます（システムプロンプトは既定で折りたたみ。対象は新規に記録されたログのみ）。要求した Tool 名・引数・実行結果（状態、エラー、伏せ字済み JSON 等）も横断的に監査できます（1 tool call あたりの実行結果保存上限は 20,000 文字で、超過時は打ち切りが明示されます）。失敗した LLM コールには HTTP ステータス・リクエスト ID・試行回数・応答本文の要約（`[llm-diagnostics]`）が保存され、プロバイダへの問い合わせに使えます。
  Workflow Run 詳細の Agent 子 Run からは、その Agent Run に帰属する LLM コールへ直接リンクできます（`?llm_call_id=...`）。帰属機能より前の Run と 30 日を過ぎたログにはリンクが表示されません。
- 画像生成・編集の呼び出し（`image.generate` / `image.edit`）も同じログに command run として記録されます。プロンプト、モデル、サイズ、品質、生成された `media_id`、成功/失敗を確認できます。画像の実体は保存されません。
- 実行ログ → ジョブ状態（`/execution-logs/job-states`）: 定期・高頻度ジョブの最終確認・空振り・成功/スキップ/失敗。
- プロセス強制終了などで終了状態が記録されなかった実行は、job runner の各サイクルで `failed`（例外種別 `StaleRunning`）へ回収されます。長時間 `running` のまま残ることはありません（猶予は `system_maintenance.stale_running_hours`、既定 6 時間）。

## ネットワークとセキュリティ

- Web UI と管理 API は Bearer トークン認証を要求します。ループバックでも免除されません。例外は `/health` と LINE Webhook で、LINE Webhook は `X-Line-Signature` の署名で検証します。
- 外部公開する場合は `ops serve-host` で待ち受け、TLS をリバースプロキシ等で終端してください。
- 実行ログや HITL には機密情報が含まれうるため、公開範囲に注意してください。

## テスト環境

`ENV=test` で本番データを触らずにコマンドを試せます。
テストを実行する場合は `uv run pytest tests/` を使います。
`tests/conftest.py` が本番の `.env` を読み込まず、書き込み先を一時領域へ隔離します。

ワークフローや Agent の動作確認には、隔離サンドボックスを使えます。サンドボックスは
`127.0.0.1:8767` で起動し、`.opcheck/` 配下に専用の DB・Vault・インデックスを持ちます。

```bash
make opcheck-start    # バックグラウンドで起動し、/health の応答を待つ
make opcheck-stop     # PID を確認して停止
```

CLI からサンドボックスへ接続する場合は、先に `.opcheck/env.sh` を読み込みます。

## 次に読む

- [トラブルシューティング](troubleshooting.md)
- [ジョブ管理](features/jobs.md)
