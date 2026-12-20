---
sidebar_position: 1
title: 設定の構成
---

# 設定の構成

設定は「秘密情報」と「公開設定」に分かれています。

| ファイル | 置くもの |
| --- | --- |
| `.env` | 秘密情報・API キー・トークン・マシン固有の絶対パス |
| `config/config.yml` | 秘密でないアプリ設定・Vault 内の相対パス・バックアップ対象・機能の既定値 |

`config/config.example.yml` と `.env.example` をコピーして編集します。

```bash
cp config/config.example.yml config/config.yml
cp .env.example .env
```

## `.env` の主な項目

### 必須

- `OBSIDIAN_AI_HUB_API_TOKEN`: Web UI / API の Bearer トークン。空だとサーバーは起動しません。

Vault のパスは `.env` には置きません。`config/config.yml` の `vaults` に絶対パスを直接記載します（下記）。
`.env.example` に残っている `VAULT_PATH` は読み込まれません。
旧単一 Vault 設定の `VAULT_PATH` と `vault:` による Vault 構成は使われません。`vaults` がない設定では Web は起動しません。
`vault.dashboard` によるダッシュボードのフォルダ名上書きだけは残っています。
移行するときは、旧 `VAULT_PATH` の値を `vaults.main.path` に置き、`display_name`、`role: primary`、`ai_access` を設定します。

### 環境・保存先

- `MEMORY_SQLITE_PATH`: メモリ・Task・ワークフロー・実行ログの DB。既定は `~/.config/obsidian-ai-hub/memory.sqlite3`。
- `LOCAL_MODEL_DIR`: ローカル LLM モデルファイル（GGUF など）の配置ディレクトリ。
- `AI_LOG_PATH`: AI ログ出力先。
- `OBSIDIAN_AI_HUB_HOST` / `OBSIDIAN_AI_HUB_PORT`: 待ち受けアドレス / ポート。
- `HEALTHCARE_SQLITE_PATH` / `HEALTHCARE_EXPORT_DIR`: ヘルスケア DB / エクスポート先。
- `VAULT_INDEX_SQLITE_PATH` / `VAULT_INDEX_CHROMA_PATH`: Vault インデックスの保存先の設定値。実体は `sqlite_path` の親ディレクトリを基準に、Vault ごとの `<基準>/<vault_id>/` へ置かれます。
- `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` / `EMBEDDING_DIMENSION` / `EMBEDDING_BATCH_SIZE` / `EMBEDDING_TIMEOUT_SECONDS` / `EMBEDDING_SERVER_DEVICE` / `EMBEDDING_SERVER_BATCH_SIZE` / `EMBEDDING_LOCAL_FILES_ONLY` / `EMBEDDING_IDLE_UNLOAD_SECONDS` / `EMBEDDING_QUERY_PREFIX` / `EMBEDDING_DOCUMENT_PREFIX`: 埋め込みモデル（`config.yml` の `embedding` を上書き）。
- `OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT`: Notebook の資料本文キャッシュの保存先（`config.yml` の `content_store.root` を上書き。既定は `~/.config/obsidian-ai-hub/content-store`）。Vault とは別のアプリ管理領域です。
- `IMAGE_GENERATION_OUTPUT_DIR`: 生成画像の保存先（`config.yml` の `image_generation.output_dir` を上書き。既定は Vault 外）。
- `IMAGE_GENERATION_BASE_URL`: 画像生成の接続先（`config.yml` の `image_generation.base_url` を上書き。未設定は OpenAI API）。

### 画像生成（任意）

`IMAGE_GENERATION_INPUT_DIR`（画像編集の相対パス入力の基準。既定は Vault）、
`IMAGE_GENERATION_BASE_URL`、`IMAGE_GENERATION_MODEL`、`IMAGE_GENERATION_DEFAULT_SIZE`、
`IMAGE_GENERATION_DEFAULT_QUALITY`、`IMAGE_GENERATION_MAX_COUNT`、
`IMAGE_GENERATION_MAX_INPUT_BYTES`、`IMAGE_GENERATION_LOCK_LLM_QUALITY`、
`IMAGE_GENERATION_LLM_QUALITY`。
設定すると YAML より優先されます（[画像生成](../features/image-generation.md)）。
接続先を変更する場合の `IMAGE_GENERATION_API_KEY` だけは YAML に書かず、`.env` に置きます。

### 資格情報

- Gmail: `GMAIL_CLIENT_SECRET_PATH`（既定 `~/.config/obsidian-ai-hub/gmail/client_secret.json`）、`GMAIL_TOKEN_PATH`（既定 `~/.config/obsidian-ai-hub/gmail/token.json`）
- LLM: `OPENAI_API_KEY`、`GEMINI_API_KEY`、`OPENCODE_API_KEY`
- 検索 / 調査: `TAVILY_API_KEY`、`HUGGINGFACE_API_KEY`
- 画像生成: カスタム接続先を使う場合の `IMAGE_GENERATION_API_KEY`
- Open WebUI: `OPEN_WEB_UI_API_KEY`、`OPEN_WEB_UI_BASE_URL`
- NEWS / トレンド: `POSTGRES_DB_URL`（外部ニュース DB の読み取り専用ロール `ai_news_reader` の DSN。[NEWS](../features/news.md)、[トレンド](../features/trends.md)）
- NEWS のスター同期（任意）: `AI_NEWS_BRIEF_DIR`（ai-news-brief-ja のチェックアウト先。スターを元記事のコメント収集キューへ登録する場合だけ設定）
- LINE: `LINE_MESSAGING_TOKEN`、`LINE_CHANNEL_SECRET`、`LINE_ALLOWED_USER_IDS`、`LINE_TARGET_ID`
- 通知: `WEB_PUSH_VAPID_PUBLIC_KEY`、`WEB_PUSH_VAPID_PRIVATE_KEY`、`WEB_PUSH_VAPID_SUBJECT`、`NTFY_URL`、`NTFY_TOPIC`、`NTFY_TOKEN`（[通知基盤](notifications.md)）
- 音声: `TTS_API_KEY`、`STT_API_KEY`（それぞれ[読み上げ](#読み上げ任意)、[音声入力](#音声入力任意)）
- Apple: `APPLE_CALENDAR_NAME`
- `OBSIDIAN_AI_HUB_WEB_URL`: LINE 通知などに載せる公開ベース URL

### コーディング（任意）

`CODING_ORCHESTRATOR_PROVIDER`、`CODING_ORCHESTRATOR_MODEL`、`CODING_OPENCODE_CLI_PATH`、
`CODING_OPENCODE_MODEL`、`CODING_OPENCODE_MODELS`。設定すると YAML より優先されます。

### 読み上げ（任意）

`TTS_ENABLED`、`TTS_PROVIDER`、`TTS_BASE_URL`、`TTS_MODEL`、`TTS_VOICE`、`TTS_ENGINE`、
`TTS_KOKORO_MODEL`、`TTS_KOKORO_VOICE`、`TTS_KOKORO_LANG_CODE`、`TTS_IRODORI_MODEL`、
`TTS_IRODORI_REF_AUDIO`、`TTS_IRODORI_REF_TEXT`、`TTS_CACHE_DIR`、`TTS_CACHE_MAX_BYTES`、
`TTS_FIRST_CHUNK_TIMEOUT_SECONDS`、`TTS_REQUEST_TIMEOUT_SECONDS`、`TTS_MAX_CHARS`。
設定すると YAML より優先されます
（[AIエージェント](../features/agents.md#応答を読み上げる)）。

接続先は YAML の `tts.provider` で選びます。`provider` がない既存の設定は
`mlx_audio`（ローカルの MLX）として扱われます。`TTS_API_KEY` だけは YAML に
書かず、`.env` に置きます。

リモートの OpenAI 互換プロバイダ（HTTPS 必須。正規化した本文が接続先へ送られます）:

```yaml
tts:
  enabled: true
  provider: openai_compatible
  base_url: https://tts.example.com/v1   # /v1 まで。アプリが /audio/speech を付ける
  model: gpt-4o-mini-tts
  voice: alloy
```

```bash
# .env
TTS_API_KEY=...
```

ローカルの認証なし OpenAI 互換サーバー（loopback の HTTP は許可。キー不要）:

```yaml
tts:
  enabled: true
  provider: openai_compatible
  base_url: http://127.0.0.1:8080/v1
  model: kokoro
  voice: jf_alpha
```

非 loopback の HTTP や、`https://user:pass@host/...` のような資格情報入りの URL は
読み上げ時に拒否されます（設定不正として 503）。

- 長い応答は `tts.max_chars`（既定 12000 文字）で打ち切り、打ち切ったことを読み上げます。
- コードブロックと表だけのメッセージは読み上げ対象になりません（409）。
- 生成した音声は `tts.cache_dir`（既定 `~/.config/obsidian-ai-hub/tts-cache`）に保存され、
  `tts.cache_max_bytes`（既定 1 GiB）を超えると古い順に削除されます。

### 音声入力（任意）

エージェント会話の入力欄マイクはこの設定で動きます
（[AIエージェント](../features/agents.md#音声で入力して送信する)）。
環境変数 `STT_ENABLED`、`STT_PROVIDER`、`STT_MODEL`、`STT_LANGUAGE`、
`STT_LOCAL_DEVICE`、`STT_IDLE_UNLOAD_SECONDS`、`STT_MAX_UPLOAD_BYTES`、
`STT_MAX_DURATION_SECONDS`、`STT_REQUEST_TIMEOUT_SECONDS`、`STT_BASE_URL` は
YAML より優先されます。`STT_API_KEY` だけは YAML に書かず、`.env` に置きます。

既定（`provider` がない場合も同じ）は Web サーバープロセス内のローカル Whisper です。
録音は文字起こし後に削除され、保存されません。

```yaml
stt:
  enabled: true
  provider: local_whisper    # local_whisper | openai_compatible
  model: medium
  language: ja
  local_device: mps          # mps | cpu
  idle_unload_seconds: 900   # 未使用で解放するまで
  max_upload_bytes: 26214400 # 25 MiB
  max_duration_seconds: 300  # 5分
  request_timeout_seconds: 300
```

- 初回の録音時にモデルを読み込みます。しばらく使わないとメモリから解放されます。
- `local_device: mps` で失敗した場合、CPU へ自動で切り替えずエラーになります。
  必要なら `local_device: cpu` を明示してください。
- 検証には `ffprobe`（ffmpeg）が必要です。無い場合は 503 になります。

リモートの OpenAI 互換プロバイダ（HTTPS 必須。録音が接続先へ送られます）:

```yaml
stt:
  enabled: true
  provider: openai_compatible
  base_url: https://stt.example.com/v1   # /v1 まで。アプリが /audio/transcriptions を付ける
  model: whisper-1
  language: ja
```

```bash
# .env
STT_API_KEY=...
```

非 loopback の HTTP、リダイレクト、資格情報入りの URL は拒否されます。リモートを
選んだ場合だけ音声が外部へ送られ、ローカルの Whisper へは自動で切り替わりません。
接続先が `GET /models` でモデルの対応オプションを公開している場合、録音中の逐次
文字起こしで文脈（`prompt`）に対応していないモデルでは `prompt` を送りません。

## `config/config.yml` の構成

`config/config.yml` の主なトップレベルキー:

| キー | 内容 |
| --- | --- |
| `ai_log_path` | AI ログのパス |
| `vaults` | Vault Registry（Vault ID → パス・表示名・`role`・`ai_access`）。`main` は必須かつ唯一の `role: primary`。各ルートは既存ディレクトリで重複・入れ子不可 |
| `primary_vault` | main 専用の既存業務フォルダ名（`inbox` / `daily` / `template` / `knowledge` / `research` / `activity` / `webclip` / `people` / `dashboard`）。blog / ai に同じ構造は要求しない。`dashboard` のみ旧来の `vault.dashboard` で上書きできる |
| `files` | ファイル名（日次ノート、週次テンプレート、リサーチ候補テーマリストなど） |
| `backup.sync_folders` | `backup run` の rsync 対象（source / destination / 任意の excludes） |
| `backup.rsync_executable` | `backup run` で使う rsync の実行ファイル絶対パス（未設定時は `rsync`） |
| `location_map` | 場所文字列 → 表示名の変換 |
| `regularly_date_events` / `regularly_weekday_events` | 定期的な予定の定義（時刻付きも可） |
| `llm` | 用途ごとの LLM プロバイダ・モデル・プロンプト上書き（[LLM プロバイダ](llm.md)） |
| `agent_skills.root` | Agent Skills の追加ルート（既定 `~/.config/obsidian-ai-hub/skills`）。`~/.agents/skills` も常に読み込まれ、同名の Skill は `agent_skills.root` 側が優先されます |
| `plugins.tools_dir` | プラグインツールのディレクトリ（既定 `~/.config/obsidian-ai-hub/plugins/tools`） |
| `research` | リサーチの既定出力スタイル・文脈・ディープリサーチ設定。MCP サーバーの個別無効化は `research.deep.gpt_researcher.mcp`（[リサーチ](../features/research.md#設定)） |
| `vault_index` | Vault 検索インデックスの collection / 保存先。`sqlite_path` の親ディレクトリを基準に、実体は `<基準>/<vault_id>/` 配下に分離される |
| `embedding` | Vault 検索と Retrieval 検索（長期記憶）が共有する埋め込みモデル。専用のローカルサービスで動かす（[埋め込みモデル](#埋め込みモデル)） |
| `retrieval` | 汎用 Retrieval 検索（長期記憶）の Chroma 保存先 / collection（埋め込みモデルは `embedding.model` を流用） |
| `review_draft` | 週次レビュー下書きでの Coach Goal / Focus 上限数（`max_goals`: 既定 5、`max_focuses_per_goal`: 既定 3、最新順） |
| `coding` | コーディングのオーケストレーターと OpenCode ACP 設定（[コーディング設定](coding.md)） |
| `image_generation` | 画像生成の接続先・保存先・モデル・既定サイズ/品質（[画像生成](../features/image-generation.md)） |
| `content_store` | Notebook の外部資料本文キャッシュの保存先（`root`。未設定時は `~/.config/obsidian-ai-hub/content-store`） |
| `tts` | メッセージの読み上げ（[読み上げ](#読み上げ任意)） |
| `stt` | 音声入力（[音声入力](#音声入力任意)） |
| `activity_camera` | デスクカメラ観測（既定OFF）。明示設定時のみ取得・ローカル推論し、画像はスクリーンショットと同じ保存先に置く（[活動カメラ観測](#活動カメラ観測任意)） |
| `system_maintenance` | システムメンテナンス診断のモデル・収集期間・stale 実行の猶予（[システムメンテナンス診断](../features/system-maintenance.md)） |
| `youtube` | 文字起こし言語・Whisper モデル・要約チャンク文字数 |

`memory` と `healthcare` は任意の追加セクションです。

```yaml
vaults:
  main:
    path: /Users/you/Documents/Obsidian
    display_name: Personal
    role: primary
    ai_access: write     # 書込み可。main は ToDo ノートの追加・切替だけ直接書込み可
  blog:
    path: /Users/you/Documents/Blog
    display_name: Blog
    ai_access: write     # 通常 Agent が無承認で書込み可
  ai:
    path: /Users/you/Documents/AI-Workspace
    display_name: AI Workspace
    ai_access: write
```

`ai_access` は `none`（AI の検索・読取りも不可）/ `read` / `write` のいずれかです。
`main` への汎用 AI 書込みは常に拒否されます（対象を primary に固定した日次・Inbox 等の内部フローは除く）。
`main` を `write` にした場合も、設定中の ToDo ノート（`todo.path`）への追加・チェック切替だけが直接書き込めます。
設定が不正だと Web は起動せず、`make status-web` に理由が表示されます（[トラブルシューティング](../troubleshooting.md#サーバーが起動しない)）。

`sync vault` / `vault rebuild` / `vault search` は `--vault <id>` で対象を絞り込めます。
`--vault` は繰り返し指定でき、省略すると全 Vault を ID 順に処理します。
`vault write` は `--vault` を 1 件だけ受け付けます。

```yaml
memory:
  context_max_tokens: 800
  agent_context_max_tokens: 400
  agent_retrieval_threshold: 0.45
  agent_retrieval_top_k: 5
  extractor:
    provider: ollama
    model: glm-4.7:cloud
  agent_conversation:
    enabled: true          # Webチャット会話を週次メモリ抽出のソースに含める
    max_messages: 300      # 1週あたりに渡すメッセージ数
    max_total_chars: 60000 # 1週あたりの合計文字数
    max_user_chars: 4000   # ユーザー発話1件の上限（0で無制限）
    max_assistant_chars: 2000  # エージェント返答1件の上限（文脈用・0で無制限）
  purposes:
    review-draft:
      kinds: [preference, decision_policy]
      budget: 400            # ユーザースコープの文脈上限
      format: fenced         # または "evidence"
      include_person: false

healthcare:
  sqlite_path: /Users/you/.config/obsidian-ai-hub/healthcare.sqlite3
  export_dir: /Users/you/.config/obsidian-ai-hub/healthcare/apple_health_export

tts:
  enabled: true
  provider: mlx_audio                     # mlx_audio | openai_compatible
  base_url: http://127.0.0.1:8768
  engine: kokoro                          # kokoro | irodori
  kokoro_model: mlx-community/Kokoro-82M-bf16
  kokoro_voice: jf_alpha                  # 日本語 voice pack
  cache_dir: /Users/you/.config/obsidian-ai-hub/tts-cache
  cache_max_bytes: 1073741824             # 1 GiB、古い順に削除

stt:
  enabled: true
  provider: local_whisper                 # local_whisper | openai_compatible
  model: medium
  language: ja
  local_device: mps                       # mps | cpu
  idle_unload_seconds: 900
  max_upload_bytes: 26214400              # 25 MiB
  max_duration_seconds: 300               # 5分
  request_timeout_seconds: 300
```

OpenAI 互換プロバイダの設定例は
[読み上げ（任意）](#読み上げ任意) と [音声入力（任意）](#音声入力任意) を参照してください。

日次・週次・月次の構造化要約には長期記憶を注入しません。既存の `memory.purposes.summarize-day` / `summarize-week` / `summarize-month` の設定は要約生成では参照されないため、削除できます。

## 活動カメラ観測（任意）

デスクカメラから限定された事実（在席・手元の端末や食事の使用状態）を取得し、
プランナーの活動候補の根拠・並行活動表示に使う任意機能です。既定は無効で、無効時は
カメラを開かず画像・事実を作りません。プランナー候補生成はカメラなしでも動きます。

```yaml
activity_camera:
  enabled: true                  # 既定 false
  interval_seconds: 300
  warmup_frames: 2
  device:
    name: "HD Pro Webcam C920"   # 正規化部分一致
    index: null                  # 指定時は index を優先
  inference:
    enabled: true
    provider: ollama             # ollama | opencode_go | none
    model: d3:4b
    base_url: http://127.0.0.1:11434
    allow_external: false        # 外部送信は明示許可時のみ
    prompt_version: facts-v2
    timeout_seconds: 180
    max_attempts: 2
  presence:                    # ローカルVision在席検出（画像は保存しない）
    enabled: true
    interval_seconds: 30
    min_confidence: 0.5
    present_hold_seconds: 60
    absent_confirm_seconds: 60
  storage:
    facts_dir: logs/activity_camera
```

- 画像は既存のスクリーンショットと同じ `SCREENSHOT_PATH/YYYY/MM/DD/` に
  `camera_YYYY-MM-DD_HH-MM-SS.jpg` として保存します。カメラ画像の自動保持期限・清掃は
  ありません。
- 画像取得は `make install-activity-camera` で任意の LaunchAgent を登録して使います
  （plist の書き込みと登録をまとめて行います）。`make restart-activity-camera` で設定を反映し、
  plist を変更したときは `make reload-activity-camera`、状態とログは
  `make status-activity-camera` / `make logs-activity-camera` で確認できます。
- 画面ロック中は撮影せずスキップします。カメラが見つからない・複数一致する場合は別の
  カメラへ切り替えず、その回をスキップします。
- 推論は既定でローカルの Ollama のみを使います。`provider: opencode_go` を使う場合だけ
  `allow_external: true` を明示し、`OPENCODE_API_KEY` を `.env` に設定してください。
  事実の生レスポンスは保存せず、`logs/activity_camera/YYYY-MM-DD.jsonl` に採用属性と
  来歴だけを記録します。事実JSONLの自動削除もありません。
- 在席検出はローカルVisionで常駐ストリームの最新フレームから行い、生の検出結果だけを
  `logs/activity_camera/presence/YYYY-MM-DD.jsonl` に残します（画像は保存しません）。
  ロック中・取得失敗は不在とみなさず、欠落として区間判断に使います。
- 区間のLLM解釈は `activity_interpretation.batch_size`（既定8、1〜20）で複数区間を
  1リクエストにまとめます。出力上限は `activity_interpretation.max_tokens`（既定16384）、
  当日区間を確定するまでの待ち時間は `activity_interpretation.seal_lag_seconds`（既定300秒）です。
  画面証拠は代表的なものだけを渡し、ローカル画像パスは送りません。

## 埋め込みモデル

Vault 検索と Retrieval 検索（長期記憶）は同じ埋め込みモデルを共有します。モデルは Web プロセスでは
なく、専用のローカルサービス（`obsidian_ai_hub.embedding_server`）が読み込みます。Web サーバーの
常駐メモリがモデル分だけ増えることはありません。サービスは LaunchAgent として常駐させるか、
手動で起動します。

```bash
uv run hf download cl-nagoya/ruri-v3-310m   # 初回のみ（モデル取得）
make install-embedding      # LaunchAgent 登録（初回のみ）
make restart-embedding      # 起動・再起動
uv run -m obsidian_ai_hub.embedding_server   # LaunchAgent を使わず手動で起動する場合
curl -s http://127.0.0.1:8770/health
```

`/health` は `status`、`model`、モデルを読み込み済みか（`loaded`）を返します。

```yaml
embedding:
  base_url: http://127.0.0.1:8770   # サービスはこのホスト/ポートで待ち受ける
  model: cl-nagoya/ruri-v3-310m
  dimension: 768
  batch_size: 16
  timeout_seconds: 120
  server_device: mps                # mps | cuda | cpu
  server_batch_size: 16
  local_files_only: true
  idle_unload_seconds: 900          # 未使用で解放し、次回利用時に再ロードする
  query_prefix: "クエリ: "
  document_prefix: "文章: "
```

- `base_url`: 埋め込みサービスのエンドポイント。サービスはこの URL のホスト/ポートで待ち受け、
  ループバック以外のバインドは拒否します。ループバック以外へ平文 HTTP で送る設定も拒否します。
- `model`: 使用するモデル名。この名前が索引の指紋として保存されるため、変更したら
  `vault rebuild` と `sync retrieval-index` が必要です。旧モデルの索引は検索に使われません。
- `dimension`: モデルの出力次元。サービス起動時に実際の次元と照合し、不一致なら起動に失敗します。
- `query_prefix` / `document_prefix`: モデルが期待するタスク接頭辞。ruri 系はこの 2 つを設定します。
  接頭辞のないモデルでは両方 `""` にします。
- `server_device`: サービスの推論デバイス。利用できないデバイスを指定した場合は起動に失敗します
  （CPU への自動切替はしません）。
- `server_batch_size`: サービス内部のバッチサイズ。
- `local_files_only`: `true` なら Hugging Face から自動ダウンロードしません。モデルは事前に取得して
  ください。
- `idle_unload_seconds`: サービスがモデルを解放するまでの未使用時間。解放後は次回の検索・同期で
  再ロードします（既定 900 秒）。モデルは常駐しないため、使っていない間はメモリを占有しません。
- 埋め込みサービスに接続できない場合、Vault 検索はその Vault の結果を返しません。
  Retrieval 検索（長期記憶）は語句照合へ切り替わります。長期記憶の書込みは失敗として扱い、
  保存済みの記憶は変更しません（黙って別モデルで埋め込むことはありません）。

### OpenAI 互換 API（同じ Mac 上の他ツール向け）

同じ Mac 上で動く別のツールからも、OpenAI 互換の API でこのサービスを使えます。サービスは
ループバックでのみ待ち受け、認証はありません。

```bash
curl -s http://127.0.0.1:8770/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"model": "cl-nagoya/ruri-v3-310m", "input": ["テキスト1", "テキスト2"]}'
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8770/v1", api_key="not-used")
vectors = [item.embedding for item in client.embeddings.create(
    model="cl-nagoya/ruri-v3-310m", input=["テキスト1"],
).data]
```

- エンドポイントは `POST /v1/embeddings` と `GET /v1/models` です。返すベクトルは L2 正規化済み
  （長さ 1）です。
- タスク接頭辞（`query_prefix` / `document_prefix`）は適用しません。呼び出し側が自分の
  ベクトルストアに合わせて付けてください。自分のストア内で一貫していれば、こちらの設定値と
  一致している必要はありません。
- `model` に何を指定しても、実際に使ったモデル名（`embedding.model`）で埋め込み、レスポンスの
  `model` にはその実名を返します。ストアに書き込むときにこの値を記録しておけば、後で
  `embedding.model` を変更したときにベクトル空間のずれを検出できます。モデルを変えた場合、
  外部ストア側の再構築は呼び出し側の責務です。
- 次元の切り詰め（`dimensions`）とトークン ID 配列の入力には対応しません。指定すると 400 を
  返します（黙って別のものを返さないため）。`encoding_format` は `float`（既定）と `base64` に
  対応します。
- `usage` は文字数からの概算です。課金や厳密な計測には使えません。
- モデルは初回リクエスト時に読み込まれます。`idle_unload_seconds` を超えて未使用だった場合、
  最初の 1 回は読み込みの待ち時間が増えます。

## プロンプトの上書き

同梱のプロンプトは直接編集せず、コピー先を `llm.<name>.prompt_path` に向けます。
詳細は [LLM プロバイダ](llm.md) を参照してください。

## テスト環境の設定

`ENV=test` のときは `config/config.test.yml` が使われ、本番の `.env` は読み込まれません。
テスト専用の `.env.test` がある場合は、そちらだけが読み込まれます。
書き込み先は一時ディレクトリへリダイレクトされます（[CLI の基本](../daily/cli-basics.md#テストモードで安全に試す) を参照）。

テストモードでは外部サービスへの接続が既定で拒否されます。必要な場合だけ `.env.test` に
`ALLOW_EXTERNAL_IN_TEST=1` を設定してください。

## 次に読む

- [LLM プロバイダ](llm.md)
- [コーディング設定](coding.md)
