# Gmail 連携機能

Gmail デスクトップ OAuth 連携により、AIエージェント、Task Agent、ワークフローの
Capability Node から Gmail メッセージの検索・読取およびメール下書きの作成ができます。

## 概要と利用前提

本機能は個人利用・単一 Google アカウントの統合を前提としています。

- 読み取り・下書き作成のみ: メールの検索 (`gmail_search_messages`)、詳細読取 (`gmail_read_message`)、下書き作成 (`gmail_create_draft`) に対応しています。
- 送信機能なし: 本アプリケーションにはメール送信機能（`send`）は実装されていません。下書きを作成した後は、人間のユーザーが Gmail 上で内容を確認し、手動で送信します。
- 制限事項: メール送信、下書き更新・削除、添付ファイルのダウンロードと本文展開、転送、HTML メール作成、エイリアス切替、マルチアカウントには対応していません。

## セットアップと初回認証

### 1. Google Cloud Console での設定

1. [Google Cloud Console](https://console.cloud.google.com/) にアクセスし、プロジェクトを作成（または選択）します。
2. **Gmail API** を有効化します。
3. **OAuth 同意画面**（OAuth consent screen）を設定します。
   - ユーザータイプ: 個人利用（外部テストユーザーに自身の Gmail アドレスを追加）
   - 必要なスコープ: `https://www.googleapis.com/auth/gmail.readonly`, `https://www.googleapis.com/auth/gmail.compose`
4. **認証情報（Credentials）** を作成します。
   - 「認証情報を作成」 → 「OAuth クライアント ID」 を選択
   - アプリケーションの種類: **デスクトップ アプリ** (Desktop App)
   - クライアント JSON をダウンロードします。

### 2. クライアント JSON の配置

ダウンロードした JSON ファイルを以下のデフォルトパスへ配置します。

```bash
mkdir -p ~/.config/obsidian-ai-hub/gmail
cp path/to/downloaded_client_secret.json ~/.config/obsidian-ai-hub/gmail/client_secret.json
```

※ 環境変数 `GMAIL_CLIENT_SECRET_PATH` でカスタムパスを指定することも可能です。

### 3. 初回認可の実行

次のコマンドを単独で実行し、ローカルブラウザで Google アカウントの認可を行います。

```bash
uv run python -m obsidian_ai_hub --gmail-authorize
```

- ブラウザが起動し、Google アカウントのログイン・スコープ承認画面が表示されます。
- `--gmail-authorize` はほかの実行フラグやプロンプトと同時に指定できません。
- 承認が完了すると、認証トークンが `~/.config/obsidian-ai-hub/gmail/token.json` に保存されます。ディレクトリは 0700、ファイルは 0600 の所有者限定権限になります。
- 環境変数 `GMAIL_TOKEN_PATH` でトークンの保存先を変更できます。
- ターミナルには認証されたメールアドレス、トークン保存パス、承認スコープのみが表示され、トークン本文やシークレットは出力されません。

## 提供ツール（Capabilities）

AIエージェント、Task Agent、ワークフローの Capability Node で次の3つのツールが利用できます。
承認ポリシーは Task Agent とワークフローの既定値です。

| ツール ID | 承認ポリシー | 説明 | 主な入力 |
| :--- | :--- | :--- | :--- |
| `gmail_search_messages` | 自動 (auto) | Gmail メッセージの検索・一覧取得 | `query`, `label_ids`, `max_results` (1〜20), `page_token`, `include_spam_trash` |
| `gmail_read_message` | 自動 (auto) | メッセージ詳細・本文テキスト・添付メタデータ読取 | `message_id` |
| `gmail_create_draft` | 計画確認必須 (plan_required) | 新規または返信のメール下書き作成 | `mode` (`new`/`reply`), `body_text`, `to`, `cc`, `bcc`, `subject`, `reply_to_message_id`, `reply_all` |

### 下書き作成の入力

- `mode: new` では `to` が必須です。`subject` は省略すると空件名になります。
- `mode: reply` では `reply_to_message_id` が必須です。宛先は元メッセージの `Reply-To` または `From` から決まり、自分自身のアドレスは除外されます。`to` の指定は使われません。
- `reply_all` を `true` にすると、元メッセージの `From` / `To` / `Cc` のうち自分以外のアドレスを `Cc` に加えます。`cc` は、こうして決まる Cc がない場合だけ使われます。
- 返信の件名は `subject` を省略すると元の件名に `Re:` を付けます。既に `Re:` がある場合は重ねません。
- 返信は元メッセージのスレッドに `In-Reply-To` / `References` を付けて作成されます。元メッセージに `Message-ID` がない場合は作成できません。

### 本文および添付ファイルの取り扱い

- 本文テキスト抽出: MIME 構造を解析し、`text/plain` を優先取得します。`text/plain` がない場合は標準ライブラリによる HTML-to-text 変換を行い、最大 20,000 文字に切り詰めます（超過時は `truncated: true`）。
- 添付ファイル: 添付ファイルの本文やバイナリデータは LLM に展開されません。`attachment_id`、ファイル名、MIME タイプ、バイトサイズなどのメタデータのみが返されます。

## 重複防止と at-most-once 契約（receipt Capability）

メール下書き作成（`gmail_create_draft`）は Workflow および Task Agent の receipt Capability
として管理され、外部副作用を伴うため `gmail_draft_requests` テーブルにより
at-most-once（最大1回）動作が保証されます。

### 1. 入出力契約

- 入力契約
  - `body_text` および `subject` は `narrative`（自由テキスト・テンプレート出力）の流入を許可します。
  - `mode`, `to`, `cc`, `bcc`, `reply_to_message_id`, `reply_all` は `structured` 限定であり、`narrative` 値の流入は Workflow 公開時の静的検証で拒否されます。
- 出力 receipt
  - 出力フィールドは `status`, `request_key`, `gmail_draft_id`, `gmail_message_id`, `gmail_thread_id`, `reused_receipt`, `receipt_persisted` です。
  - 後続 Node・条件 Edge・pipe・テンプレートからは参照できません（`allowed_uses: []`）。

### 2. 決定的なリクエストキー

- Workflow: `gmail_draft:wf:{run_id}:{activation_id}`（retry attempt や bridge Task ID は含めない）
- Task Agent: `gmail_draft:task:{task_id}:{plan_id}:{step_index}`（承認済み plan の plan_id を使用）
- AIエージェントの会話: 実行（Run）と入力内容からキーを作るため、同じ実行で同じ内容を再試行すると、Gmail API を呼び出さず保存済みの受領情報を返します。

### 3. at-most-once と needs_attention 停止規則

1. 事前保存 (`creating`): Gmail API 呼び出し直前にステータス `creating` が永続化されます。
2. 成功時 (`created`): Gmail から受領情報（下書き ID、メッセージ ID、スレッド ID）が返された後、ステータスを `created` に更新します。同一リクエストキーで再実行された場合は、Gmail API を再呼び出しせず保存済みの受領情報を再利用します。
3. 入力ハッシュ不一致時: 同一 Action で入力ハッシュが変更された場合、Gmail API を呼び出さずに `needs_attention`（要対応）で停止します。
4. 不確実な失敗時 (`unknown`): 通信障害や途中クラッシュが発生した場合、ステータスは `unknown` となり、`needs_attention` で停止して自動再試行をブロックします。
5. DB 永続化失敗時: Gmail API 呼び出し成功後にローカル receipt の永続化だけが失敗した場合は、取得済み ID を記録し `receipt_persisted: false` で `needs_attention` 停止します。

送信前の入力検証や認証で失敗した場合は要求レコードを残さないため、再認可のあとに同じ操作をやり直せます。

## 再認可とトラブルシューティング

- トークン期限切れ / 権限取り消し: 実行時ツールは自動でブラウザを開きません。トークンが無効またはスコープ不足の場合は、「`--gmail-authorize` を実行してください」というエラーが返されます。再度 CLI で `--gmail-authorize` を実行してください。
- アクセストークンの期限切れは実行時にリフレッシュトークンで自動更新され、更新後のトークンが同じパスへ保存されます。リフレッシュに失敗した場合だけ再認可が必要です。
- 再認可コマンドは次のとおりです。

  ```bash
  uv run python -m obsidian_ai_hub --gmail-authorize
  ```
