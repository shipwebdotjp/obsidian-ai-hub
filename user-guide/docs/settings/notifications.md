---
sidebar_position: 4
title: 通知基盤
---

# 通知基盤 (Web Push / ntfy / LINE)

Obsidian AI Hub は要対応イベントと処理失敗イベントを通知します。
通知はアプリ内の通知受信箱に必ず残り、有効にした外部チャネル（Web Push / ntfy / LINE）へも配信されます。

## チャネルと対応イベント

- アプリ内: サイドバーの「通知」にある通知受信箱。外部チャネルの設定に関係なく記録されます。
- Web Push: ブラウザの Service Worker 経由で届きます。
- ntfy: ntfy.sh（または自前の ntfy）のトピックへ publish し、スマホ・デスクトップの ntfy アプリで受信します。
- LINE: LINE Messaging API の push メッセージで届きます。

どの通知からも該当する画面（HITL、タスク、ワークフロー等）を開けます。通知の URL に Bearer トークンや秘密情報は含まれません。

対象カテゴリは次の 3 つです。

- 要対応（`action_required`）: HITL 確認、Task の承認・再承認待ち、Workflow の承認・attention 待ち、Agent / Coding の質問（`waiting_user`）、Planner 提案、リサーチ提案、定期記録のリマインダー。
- 失敗（`failure`）: failed、interrupted、incomplete（Task / Workflow）、Coding の `timed_out`。
- リマインダー（`reminder`）: 成功が止まっている定期処理の促し。例として、ヘルスケアの取り込みが `healthcare.import_stale_days`（既定 30 日）以上行われていないとき。

開始・成功・キャンセルのイベントは通知されません。チャネルごとに、配信するカテゴリを設定画面で選べます。

## 環境設定（`.env`）

```env
# Web Push VAPID 鍵
WEB_PUSH_VAPID_PUBLIC_KEY=your_vapid_public_key
WEB_PUSH_VAPID_PRIVATE_KEY=your_vapid_private_key
WEB_PUSH_VAPID_SUBJECT=mailto:admin@example.com

# LINE 通知（LINE Messaging API）
LINE_MESSAGING_TOKEN=your_line_channel_access_token
LINE_TARGET_ID=your_line_user_id

# ntfy 通知（公開トピック）
NTFY_URL=https://ntfy.sh
NTFY_TOPIC=your_long_random_topic
# NTFY_TOKEN=your_ntfy_access_token  # 自前 ntfy / 保護トピックを使う場合のみ

# 外部リンクの基底 URL（通知の深いリンクに使用）
OBSIDIAN_AI_HUB_WEB_URL=https://aihub.example.com
```

LINE 通知には `LINE_MESSAGING_TOKEN`、`LINE_TARGET_ID`、`OBSIDIAN_AI_HUB_WEB_URL` の 3 つが必要です。
どれかが空の場合、LINE への配信は設定不足としてスキップされます。

ntfy 通知には `NTFY_TOPIC` が必要です。`NTFY_URL` を省略すると `https://ntfy.sh` を使います。
`NTFY_TOPIC` が空の場合、ntfy への配信は設定不足としてスキップされます（HTTP 送信は行いません）。
`OBSIDIAN_AI_HUB_WEB_URL` は通知をタップしたときのリンクに使います。未設定でも通知自体は送信されます。

## VAPID 鍵の生成

`WEB_PUSH_VAPID_PUBLIC_KEY` と `WEB_PUSH_VAPID_PRIVATE_KEY` はペアで新規生成します。
どちらか一方だけの設定や、公開鍵と秘密鍵の組み合わせ違いでは購読に失敗します。

リポジトリの venv を使って生成できます（npm 不要）。

```bash
uv run python -c "from py_vapid import Vapid; v=Vapid(); v.generate_keys(); from py_vapid.utils import b64urlencode; from cryptography.hazmat.primitives import serialization; priv=int(v.private_key.private_numbers().private_value).to_bytes(32,'big'); pub=v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint); print('PUBLIC='+str(b64urlencode(pub))); print('PRIVATE='+str(b64urlencode(priv)))"
```

`web-push` コマンドでも生成できます。

```bash
npx --yes web-push generate-vapid-keys
```

出力された公開鍵を `WEB_PUSH_VAPID_PUBLIC_KEY`、秘密鍵を `WEB_PUSH_VAPID_PRIVATE_KEY` に設定します。
`WEB_PUSH_VAPID_SUBJECT` は Push サービス側に表示される連絡先で、`mailto:` か `https:` の URL を指定します。

設定後は Web サーバーを再起動し、公開鍵が配信されていることを確認します。

```bash
make restart-web
curl -H "Authorization: Bearer $OBSIDIAN_AI_HUB_API_TOKEN" \
  http://127.0.0.1:8765/api/v1/notifications/vapid-public-key
```

## ntfy トピックの準備

1. スマホまたはデスクトップに ntfy アプリをインストールします。
2. 推測されにくいトピック名を決めます（例: `openssl rand -hex 16`）。
3. アプリで `https://ntfy.sh/<topic>` を購読します。
4. `.env` の `NTFY_TOPIC` に同じトピック名を設定し、Web サーバーを再起動します。

公開 ntfy.sh ではトピック名が実質的なパスワードです。他人に知られない長い名前を使ってください。
通知本文は ntfy.sh 側に一時保存されるため、機密性が高い内容を通知本文に含めない運用を推奨します。
自前の ntfy を使う場合は `NTFY_URL` をその URL に変更します。保護されたトピックでは `NTFY_TOKEN` を設定します。

通知の優先度は要対応が `high`、失敗が `default` です。通知をタップすると `OBSIDIAN_AI_HUB_WEB_URL` を基底にした対象画面が開きます。

## 設定画面での有効化

通知の設定は設定画面（`/settings`）の「Web Push 通知」「ntfy 通知」「LINE 通知」の節で行います。
同じ画面には API トークン、チャット入力の送信方法、カテゴリ、メッセージの読み上げの節もあります。

すべての通知チャネルは初期状態でオフです。

### Web Push 通知

1. 「この端末でWeb Pushを購読」を押します。
2. ブラウザの通知許可ダイアログで「許可」を選びます。
3. 購読が登録され、「Web Push 有効化」と「要対応通知」「失敗系通知」がオンになります。
4. 必要に応じて「Web Push 有効化」の全体チェックボックスと、2 つのカテゴリのチェックボックスを調整します。

登録済みの端末・ブラウザは「登録済み端末・ブラウザ一覧」に表示されます。
行の「削除」で 1 件だけ解除し、「すべての登録を解除」で全件を解除できます。

### ntfy 通知

1. `.env` の `NTFY_TOPIC` を設定して Web サーバーを再起動します。
2. 設定画面の「ntfy 通知」で「ntfy 有効化」をオンにします。
3. 「要対応通知」と「失敗系通知」のチェックボックスで配信カテゴリを選びます。
4. 「テスト通知を送る」で、スマホの ntfy アプリに届くことを確認します。

`NTFY_TOPIC` が未設定の場合は警告が表示され、テスト通知ボタンは無効になります。
ntfy は端末ごとの購読登録が不要です。同じトピックを購読しているすべての端末に届きます。

### LINE 通知

1. 「LINE通知 有効化」のチェックボックスをオンにします。
2. 「要対応通知」と「失敗系通知」のチェックボックスで配信カテゴリを選びます。

## 通知受信箱（`/notifications`）

発生したすべての通知イベントは外部チャネルへの配信可否に関わらず「通知受信箱」として SQLite に保存されます。

- サイドバーの「通知」導線には、要対応と失敗通知の未読合計件数がバッジとして表示されます。
- 状態の絞り込みは「すべて」「未読のみ」、種別の絞り込みは「全種別」「要対応」「失敗」です。ページ送りで過去の履歴を確認できます。
- 一覧から項目をクリックして詳細を開くと、自動的に既読になります。
- 外部チャネル（Web Push / ntfy / LINE）の通知をタップして対象画面を開くと、その通知は自動的に既読になり、未読バッジも更新されます。
- HITL Run に紐づく通知は、通知経由で開いた場合も、その Run に回答・完了または実行全体をキャンセルすると自動的に既読になります。既読済みの通知の既読日時は変わりません。
- 一覧上部の「すべて既読にする」は絞り込みやページに関係なく未読の通知をまとめて既読にします。既読済みの通知の既読日時は変わりません。
- 詳細画面の「前の通知」「次の通知」で、そのときに表示していたページ内の通知を新しい順に前後移動できます。移動先が未読の場合は自動的に既読になります。端では操作できません。
- 詳細画面を閉じると一覧を再取得し、「未読のみ」の絞り込み表示と同期します。
- 該当する対象画面（HITL、タスク、ワークフロー等）へ移動するには、詳細画面内の「対象画面を開く」を使います。
- 未読バッジは初回表示と画面遷移時に再取得します。通知ページで個別に既読化したとき、前後移動で既読化したとき、一括既読化したときは、画面遷移を待たずにバッジを更新します。
- 外部で新しく発生した通知のバッジは画面遷移時に反映されます。同じ画面に留まっている間は自動更新されません。
- 通知の本文・深いリンク・配信結果は発生時点のスナップショットとして保持されます。対象タスクやワークフローの後続の完了・失敗によって、過去通知の既読状態や表示内容が変わることはありません（通知を開いた場合と HITL Run への回答・キャンセルに伴う既読化を除く）。

## チャネル別配信結果と閲覧保証

各通知には、外部チャネル（LINE / Web Push / ntfy）への配信試行結果が記録・表示されます。

- 未試行・処理中: 配信処理がまだ開始前、または外部 API の結果待ちです。処理中のまま停止した場合は、次に記録できた時点で「結果不明」として扱います。
- 意図的スキップ: チャネルまたはカテゴリが無効、必要な設定がない、Web Push の有効な購読端末がない、ntfy の `NTFY_TOPIC` が未設定などの場合です。理由コードも履歴に残ります。
- API受理 / 一部受理: LINE API、Push サービス、または ntfy が受理した結果です。Web Push は対象端末ごとの集計も表示します。
- 失敗 / 結果不明: 安全な理由コードと状態の確定時刻を表示します。「結果不明」は送信中の例外・停止により、外部サービスが受理したかを確認できない状態です。

配信結果の「成功」は、LINE API、Push サービス、または ntfy が通知を受理したことを意味します。
ユーザーが実際に端末で閲覧したことは保証しません。

配信はベストエフォートで 1 度だけ試行されます。外部 API のエラーや配信失敗が起きても、受信箱に未読通知と失敗結果が残りますが、自動再送・手動再送は行いません。

## トラブルシューティング

- 購読ボタンが失敗する場合は、`vapid-public-key` の応答を確認します。`vapid_public_key` が空文字なら、`.env` の VAPID 鍵が未設定か、設定後に Web サーバーを再起動していません。鍵を設定して `make restart-web` を実行し、ボタンを押し直してください。
- 通知の許可が拒否されている場合は、ブラウザのサイト設定から通知を許可します。
- ブラウザが Web Push に対応していない場合は、設定画面にその旨が表示されます。
- VAPID 鍵を後から変更すると既存の購読は無効になります。各端末で購読し直してください。
- 通知が届かない場合は、チャネルの全体チェックボックス、カテゴリのチェックボックス、登録済み端末の一覧を確認します。端末側の通知設定も確認してください。
- ntfy がスキップされる場合は、`NTFY_TOPIC` が設定されているか、`NTFY_URL` が正しいか、設定後に Web サーバーを再起動したかを確認します。トピック名は `[-_A-Za-z0-9]` のみ使えます。
- ntfy のテスト通知が失敗する場合は、スマホの ntfy アプリが同じトピックを購読しているか、通知許可が有効かを確認します。
- LINE がスキップされる場合は、`LINE_MESSAGING_TOKEN`、`LINE_TARGET_ID`、`OBSIDIAN_AI_HUB_WEB_URL` がすべて設定されているか確認します。
