---
sidebar_position: 2
title: トラブルシューティング
---

# トラブルシューティング

## サーバーが起動しない

- `OBSIDIAN_AI_HUB_API_TOKEN` が空: 空だとサーバーは起動に失敗します。`.env` に設定してください。
- Vault 設定が不正: `config/config.yml` の `vaults` が不正だと Web は起動しません。`main` が必須で、唯一の `role: primary` にします。各パスは存在するディレクトリで、重複・入れ子は許されません。`ai_access` は `none` / `read` / `write` のいずれかです。
- 旧単一 Vault 設定が残っている: `.env` の `VAULT_PATH` と `config.yml` の `vault:` は Vault 構成として使われません。`vaults` を定義してください（`vault.dashboard` によるダッシュボードのフォルダ名上書きだけは残っています）。
- ポートが使用中: `--serve-port` で別ポートにするか、`lsof -ti :8765 | xargs kill` で解放します。LaunchAgent 登録後は `make restart-web` で再起動できます。
- フロントエンドが未ビルド（503）: `make build-web` を実行して `frontend/dist` を生成します。

`make status-web` に `starting` / `ready` / `failed` と最後のエラー理由が表示されます。まずここを確認します。

## ブラウザで「接続エラー」になる

ヘルスチェック `GET /health` に到達できていません。
サーバーが起動しているか、ホスト / ポートが一致しているかを確認し、再読み込みします。

## 認証・トークン

- 入力しても弾かれる場合は、`.env` の `OBSIDIAN_AI_HUB_API_TOKEN` と完全に一致しているか確認します（大文字小文字・空白）。
- 401 が返る場合は、トークンが失効または変更されています。設定画面で再入力してください。
- 設定の保存に失敗する場合は、トークンが無効です。設定画面の入力を確認してください。

## Vault 検索が使えない

- 索引が古い、または無効: Vault ID の `path` を変更した後は、その ID の既存索引は使われません。`uv run -m obsidian_ai_hub --rebuild-vault --vault <id>` が成功するまで検索対象に戻りません。
- 埋め込みモデルを変更した: `embedding.model` を変えると、Vault 索引と Retrieval 索引の両方が無効になります。`uv run -m obsidian_ai_hub --rebuild-vault` と `uv run -m obsidian_ai_hub --rebuild-retrieval-index` を実行してください。
- 埋め込みサービスが停止している: `make status-embedding` で状態を確認し、`curl -s http://127.0.0.1:8770/health` が応答するか確認します。停止している場合は `make restart-embedding` で起動します。ログは `/tmp/obsidian_embedding.log` と `/tmp/obsidian_embedding.err` にあります。
- 埋め込みサービスに接続できないと、Vault 検索はその Vault の結果を返しません。Retrieval 検索（長期記憶）は語句照合へ切り替わります。長期記憶の書込みは失敗として扱われ、正本は変更されません。
- AI からの検索に出ない: `ai_access: none` の Vault は AI の検索・読取り対象外です（人間の Web UI / CLI からは操作できます）。AI の書込みが拒否される場合は、`ai_access` が `write` か、`main` への汎用書込みでないかを確認します（`main` への汎用 AI 書込みは常に拒否されます）。

## Web Push 通知が届かない

- 購読ボタンが失敗する場合は、`vapid-public-key` の応答を確認します。`vapid_public_key` が空文字なら、`.env` の VAPID 鍵が未設定か、設定後に Web サーバーを再起動していません。鍵を設定して `make restart-web` を実行し、ボタンを押し直してください。
- 通知の許可が拒否されている場合は、ブラウザのサイト設定から通知を許可します。
- ブラウザが Web Push に対応していない場合は、設定画面にその旨が表示されます。
- VAPID 鍵を後から変更すると既存の購読は無効になります。各端末で購読し直してください。
- 通知が届かない場合は、設定画面の「Web Push 有効化」、カテゴリのチェックボックス、登録済み端末の一覧を確認します。端末側の通知設定も確認してください。
- 配信結果が「意図的スキップ」の場合は、チャネルまたはカテゴリが無効か、有効な購読端末がありません。理由コードは通知の詳細に表示されます。

## ntfy 通知が届かない

- 設定画面の「ntfy 通知」で「ntfy 有効化」とカテゴリのチェックボックスがオンか確認します。
- `NTFY_TOPIC` が設定されているか、設定後に Web サーバーを再起動したかを確認します。未設定の場合は設定画面に警告が表示されます。
- スマホ・デスクトップの ntfy アプリが同じトピックを購読しているか、通知許可が有効かを確認します。
- 設定画面の「テスト通知を送る」で送信結果を確認します。「設定不足」の場合は `NTFY_TOPIC` を、「送信失敗」の場合は `NTFY_URL` とネットワークを確認します。
- 公開 ntfy.sh ではトピック名が実質的なパスワードです。トピック名を変更した場合は、アプリ側の購読も変更してください。
- 通知の詳細に「意図的スキップ」と表示される場合は、ntfy が無効、カテゴリが無効、または `NTFY_TOPIC` が未設定です。理由コードを確認します。

## LINE 通知・Webhook

- LINE 通知がスキップされる場合は、`LINE_MESSAGING_TOKEN`、`LINE_TARGET_ID`、`OBSIDIAN_AI_HUB_WEB_URL` がすべて設定されているか確認します。
- Webhook が 503 を返す場合は、`LINE_CHANNEL_SECRET` と `LINE_ALLOWED_USER_IDS` が設定されているか確認します。
- Webhook が 401 を返す場合は、`X-Line-Signature` がないか、署名が一致していません。LINE 側のチャネルシークレットと、リバースプロキシが本文を書き換えていないかを確認します。
- 許可したユーザー以外のイベントは記録されません。`LINE_ALLOWED_USER_IDS` に対象ユーザーの ID を追加します。
- Tailscale Funnel 経由で LINE Developers の Webhook 検証が失敗する場合は、次の順で切り分けます。
  1. 公開 DNS で名前解決できるか確認します（`dig @1.1.1.1 <ホスト名>`）。
  2. Tailscale IP への直接アクセスと、公開リレー IP 経由のアクセスを両方試します。
  3. ローカル・証明書・ACL が正常で、リレー経由だけ TLS が通らない場合は、Tailscale アプリを最新版へ更新します。
  4. リバースプロキシのログにリクエストが残らない場合は、リクエストがプロキシに届いていません。Funnel リレーから tailscaled までの経路を疑います。

## 読み上げが失敗する

- 設定画面の読み上げ、またはメッセージ横の再生ボタンでエラーになる場合は、まず MLX を使っていれば `make status-tts` で音声エンジンの状態を確認します。停止している場合は `make restart-tts` で起動します。ログは `/tmp/obsidian_tts.log` と `/tmp/obsidian_tts.err` にあります。
- `503` が返る場合は、読み上げが無効（`tts.enabled`）か、接続先の設定が不正です。`openai_compatible` では `tts.base_url` が HTTPS（loopback のみ HTTP 可）で、資格情報入りの URL でないことを確認します。`TTS_API_KEY` は `.env` に置きます。
- Safari で `TypeError: Load failed` と表示される場合は、最初の音声を受け取る前に取得が失敗しています。TTS サービスの状態、接続先、タイムアウトを確認します。
- コードブロックと表だけのメッセージは読み上げ対象になりません（409）。長い応答は `tts.max_chars`（既定 12000 文字）で打ち切られます。

## ジョブが実行されない

- `tasks/` が残っている: runner は起動を拒否します。`uv run -m obsidian_ai_hub.job_runner --migrate-tasks-to-jobs` で移行してください。
- 設定 YAML が壊れている: 破損した `jobs.local.yml` は空として扱われず、明示的にエラーになります。内容を修正してください。
- arming のため遡って実行されない: 追加・再有効化・コマンド/スケジュール変更時は保存時刻で arming されます。次の該当枠を待つか、`last_run` を確認してください。
- 失敗が繰り返される: 終了コードが 0 以外でもスケジュール上は実行済みとして扱われ、自動では再試行されません。コマンドと job runner のログを確認し、必要なら **今すぐ実行** で再実行します。実行ファイルが見つからないなど起動に失敗した場合は `last_run` が更新されず、後続サイクルで再試行されます。
- 常駐 HITL ワーカーと二重になる場合は、常駐ワーカー稼働中に `hitl_dispatch` を定期ジョブにしないでください。

## 実行ログが `running` のまま残る

プロセス強制終了などで終了状態が記録されなかった実行は、job runner の各サイクルで `failed`（例外種別 `StaleRunning`）へ回収されます。
長時間 `running` のまま残ることはありません。回収までの猶予は `system_maintenance.stale_running_hours`（既定 6 時間）です。

## データベースがロックされる

`database is locked` は、ほかのプロセスが SQLite の書き込みロックを保持しているときに発生します。
接続は WAL モードで、ロックの待機時間は 30 秒です。

- Web サーバーと job_runner は同じ DB を使うため、両方の起動は正常です。同じ役割のプロセスを二重に起動していないか確認します。
- 長時間のトランザクションや、本番 DB に対する一時的なスクリプトを停止します。動作確認には隔離サンドボックス（`make opcheck-start`）を使ってください。
- 解消しない場合は `make restart-web` と `make restart` で常駐プロセスを再起動します。

## LLM API の一時的な失敗（5xx / 429 / タイムアウト）

- プロバイダ側の 5xx（例: `InternalServerError`）、429（レート制限）、接続タイムアウトは自動で再試行されます（上限 4 回、指数バックオフ＋ジッター、待機は最大 30 秒）。
- 上限まで失敗した場合はコマンド自体が失敗として記録されます。日次要約などは「対象日・処理段階」を含むエラーになり、同日の既存サマリーは上書きされません。
- 失敗した LLM コールの詳細には、プロバイダへ問い合わせるための情報（HTTP ステータス、リクエスト ID、試行回数、応答本文の要約）が `[llm-diagnostics]` として保存されます（API キー等の機密情報は伏せ字）。実行ログ → ログの LLM 詳細で確認できます。
- 同じ失敗が繰り返される場合は、プロバイダの障害情報・モデル提供状況・認証情報の設定を確認してください。

## Task / ワークフローが進まない

- Web サーバーが停止していると進みません。Task はキューに残り、Run も実行されません。
- `interrupted` の Task は「再計画」、`interrupted` の Run は「再開」で戻します。
- ワークフローの承認待ち・HITL 待ち・attention 待ちは、それぞれの画面で処理します（[Run・承認・復旧](workflow/runs.md)）。

## ワークフローの検証・実行エラー

[制約とトラブルシューティング](workflow/limits.md) を参照してください。
とくに「実行には公開が必要」「公開済み Revision は編集不可」はよくあるつまずきです。

## リサーチのコードベース調査が使えない

`project` モードは有効な Git リポジトリのプロジェクトのみ選べます。
プロジェクト管理でプロジェクトを登録・確認してください。

## ENV=test で外部サービスにつながらない

テストモードでは LLM・LINE・カレンダー・Web 検索などが既定でブロックされます。
必要な場合のみ `.env.test` に `ALLOW_EXTERNAL_IN_TEST=1` を設定してください。

## Apple 連携のエラー

プランナー画面に「Apple連携でエラーが発生しました」と表示される場合、
`APPLE_CALENDAR_NAME` の設定、カレンダー / リマインダーへのアクセス権限を確認してください。

## 旧 URL が使えない

- Web UI: 旧 `/tasks` は `/jobs` へ移動しました。未定義のパスは `/memories` へリダイレクトされます。
- API: `/api/v1/task-config` は `/api/v1/scheduler-jobs`（recurring: `recurring-jobs`、one-shot: `one-shot-jobs`）へ移動しました。旧 URL は 404 を返します。

## 参考

- [運用](operations.md)
- [ワークフローの制約](workflow/limits.md)
- [CLI リファレンス](reference/cli.md)
