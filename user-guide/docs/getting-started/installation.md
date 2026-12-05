---
sidebar_position: 2
title: インストールと初期設定
---

# インストールと初期設定

## 1. リポジトリを取得する

リポジトリを clone したディレクトリで作業します。

```bash
git clone <repository-url>
cd obsidian-ai-hub
```

## 2. 依存関係をインストールする

Python の依存関係は `uv` で管理されています。

```bash
uv sync
```

Web UI を使う場合は、フロントエンドもビルドします。

```bash
make build-web
```

`make build-web` は `frontend/` で `npm ci && npm run build` を実行し、`frontend/dist` を生成します。
Web UI を表示するにはこのビルドが必要です（未ビルドの場合、`http://127.0.0.1:8765` はセットアップ手順を返します）。

### 埋め込みモデルサービス

Vault 検索と長期記憶の意味検索は、専用のローカルサービス（`obsidian_ai_hub.embedding_server`）が
計算した埋め込みを使います。モデルは Web サーバーとは別プロセスで動くため、Web の常駐メモリが
モデル分だけ増えることはありません。初回はモデルを取得します。

```bash
uv run hf download cl-nagoya/ruri-v3-310m
```

モデル名・エンドポイント・デバイスは `config/config.yml` の `embedding` で変更できます
（[設定](../settings/configuration.md#埋め込みモデル)）。

## 3. 設定ファイルを作る

設定は「秘密情報」と「公開設定」に分かれています。

```bash
cp config/config.example.yml config/config.yml
cp .env.example .env
```

| ファイル | 置くもの |
| --- | --- |
| `.env` | 秘密情報・API キー・トークン・マシン固有の絶対パス |
| `config/config.yml` | 秘密でないアプリ設定・Vault 内の相対パス・バックアップ対象・機能の既定値 |

### `.env` で最低限設定するもの

- `OBSIDIAN_AI_HUB_API_TOKEN`: Web UI / API の Bearer トークン。空だとサーバーは起動しません。
- LLM / 外部サービスを使う場合: `OPENAI_API_KEY`、`GEMINI_API_KEY`、`TAVILY_API_KEY`、`OPENCODE_API_KEY`、`OPEN_WEB_UI_API_KEY` など。
- LINE 連携を使う場合: `LINE_MESSAGING_TOKEN`、`LINE_CHANNEL_SECRET`、`LINE_ALLOWED_USER_IDS`、`LINE_TARGET_ID`。
- Apple カレンダー連携を使う場合: `APPLE_CALENDAR_NAME`。
- `OBSIDIAN_AI_HUB_WEB_URL`: LINE 通知などに載せる公開ベース URL。
- `NTFY_TOPIC`: ntfy 通知のトピック名。`NTFY_URL` で接続先を変更できます。
- `LOCAL_MODEL_DIR`: ローカル LLM モデルファイル（GGUF など）の配置ディレクトリ。ローカル LLM を使う場合に設定します。
- `AI_LOG_PATH`: AI ログの出力先。

Vault のパスは `.env` ではなく `config/config.yml` の `vaults` に絶対パスで記載します。
NEWS / トレンドを使う場合は `POSTGRES_DB_URL` も設定します。全項目は
[設定の構成](../settings/configuration.md) を参照してください。

### `config/config.yml` で設定するもの

- `vaults`: Vault Registry。`main` は必須で、唯一の `role: primary` にします。
- `primary_vault`: `main` 内のフォルダ名（`inbox` / `daily` / `template` など）。
- `files`: ファイル名（日次ノート、週次テンプレート、リサーチ候補テーマリストなど）。
- `backup.sync_folders`: `--backup` の rsync 対象（source / destination / 任意の `excludes`）。
- `llm.<name>`: 用途ごとの LLM プロバイダ・モデル・プロンプト上書き。
- `embedding` / `retrieval` / `vault_index`: 埋め込みモデルと検索インデックスの設定。
- `memory`: 長期記憶の文脈に使うトークン上限など。
- `image_generation`: 生成画像の保存先・モデル・既定サイズと品質。
- `tts` / `stt`: 読み上げと音声入力の設定。
- `coding` / `research` / `youtube`: 各機能の既定値。

トップレベルキーの一覧と既定値は [設定の構成](../settings/configuration.md) にあります。

## 4. 初回のインデックスを構築する

埋め込みモデルサービスを登録して起動します。

```bash
make install-embedding
make enable-embedding
```

Vault 検索用のインデックスを構築します。埋め込みサービスが起動していることを確認してから実行してください。

```bash
uv run -m obsidian_ai_hub --sync-vault
```

登録したすべての Vault が ID 順に処理されます。特定の Vault だけを対象にする場合は `--vault` を使います。

```bash
uv run -m obsidian_ai_hub --sync-vault --vault main
```

インデックスを作り直す場合は `--rebuild-vault` を使います。長期記憶の Retrieval 検索を使う場合は、
初回と埋め込みモデル変更後に `--rebuild-retrieval-index` も実行します。

```bash
uv run -m obsidian_ai_hub --rebuild-vault
uv run -m obsidian_ai_hub --rebuild-retrieval-index
```

## 5. テストで動作確認する

データを書き込むテストは、隔離されたテスト環境で実行します。

```bash
uv run pytest tests/
```

`tests/conftest.py` が本番の `.env` を読み込まず、書き込み先を一時ディレクトリへリダイレクトするため、
本番データベースには影響しません。

`.env` もローカル DB もないクリーンな環境（CI や Jules VM）では、先に環境を構築します。

```bash
make jules-setup
ENV=test uv run pytest tests/
```

`make jules-setup` は `uv sync --frozen --all-extras`、`npm ci`、Playwright の Chromium 導入を行います。

実際の Vault や DB を触らずに Web UI と CLI を試す場合は、隔離サンドボックスを使えます。
別の DB・Vault・ポート（`127.0.0.1:8767`）で起動し、`.opcheck/` 配下にデータを置きます。

```bash
make opcheck-start
make opcheck-stop
```

## 6. LaunchAgent として常駐させる（任意）

日常的に自動実行する場合は LaunchAgent に登録します。サービスは job_runner、hitl-worker、
Web サーバー、埋め込みサービスの 4 つです。

```bash
make install
make enable
make status
```

`make install` は job_runner だけを登録します。4 つまとめて登録する場合は `make install-all` を使います。

```bash
make install-all
make enable
make enable-hitl-worker
make enable-web
make enable-embedding
```

`make install-all` は plist を `~/Library/LaunchAgents` に書き出すだけで、読み込みは行いません。
サービスごとの `make enable-*` で読み込みます。個別に登録する場合は `make install-web`、
`make install-hitl-worker`、`make install-embedding`、`make install-tts` を使います。

読み上げ（TTS）は任意です。使う場合だけ、エンジンのセットアップと登録を行います。

```bash
make setup-tts
make install-tts
make enable-tts
```

| Make ターゲット | 目的 |
| --- | --- |
| `make start` / `make stop` | job_runner の起動・停止 |
| `make restart` | job_runner・hitl-worker・Web・埋め込みサービスの再起動 |
| `make restart-web` / `make restart-hitl-worker` / `make restart-embedding` / `make restart-tts` | サービスごとの再起動 |
| `make status` / `make status-web` / `make status-hitl-worker` / `make status-embedding` / `make status-tts` | サービスの状態確認 |
| `make reload` / `make reload-web` / `make reload-hitl-worker` / `make reload-embedding` / `make reload-tts` | plist の再読み込み（設定変更時） |
| `make logs` / `make errorlogs` | job_runner の標準ログ / エラーログ |
| `make logs-web` / `make logs-hitl-worker` / `make logs-embedding` / `make logs-tts` | 各サービスの標準ログ（`tail -f`）。`errorlogs-*` はエラーログ |

`make restart` は job_runner、hitl-worker、Web、埋め込みサービスを再起動します。TTS は任意の
別プロセスなので含まれません。TTS を使っている場合は `make restart-tts` を実行してください。

## プロンプトをカスタマイズする場合

同梱のプロンプトファイルを直接編集しないでください。標準プロンプトを任意のローカルパスへコピーし、
`config/config.yml` の `llm.<name>.prompt_path` をそのコピー先に向けます。

```bash
cp config/prompts/make_today_target.md ~/Documents/custom-make_today_target.md
```

```yaml
llm:
  make_today_target:
    provider: ollama
    model: glm-4.7:cloud
    prompt_path: /Users/you/Documents/custom-make_today_target.md
```

## 次に読む

- [サーバーと Web UI](web-ui.md)
- [設定](../settings/configuration.md)
