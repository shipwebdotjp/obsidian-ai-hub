# Testing safely

Run the suite with:

```bash
uv run pytest tests/
```

Pytest switches `MEMORY_SQLITE_PATH` to a temporary SQLite file before test
collection and to a test-specific file for each test.

STT のテストは実際の `ffprobe` / `ffmpeg` を呼び出すため、テスト環境に
`ffmpeg`（`ffprobe` を含む）が必要です。CI では `apt-get install ffmpeg`
で導入しています。macOS では `brew install ffmpeg` を実行してください。

An autouse fixture also redirects all writable application paths (Vault,
inbox, daily notes, people, activity, logs, task state, search index,
application-owned content store, etc.) under that test's temporary directory.
It also sets
`OBSIDIAN_AI_HUB_TESTING=1`. While that flag is active,
opening the database path configured when pytest started is rejected before
SQLite can create or modify it.

## Database-writing tests

Every test is automatically given an isolated `MEMORY_SQLITE_PATH`,
`HEALTHCARE_SQLITE_PATH` and a Vault workspace under `tmp_path`. Request
`test_memory_db_path` / `test_healthcare_db_path` only when the test needs the
path for an assertion, explicit setup explanation, or fixture composition — it
is not required for isolation. Healthcare uses a separate DB
(`healthcare.sqlite3` v1, `health_imports`/`health_records`/`health_ecg` etc.)
and the same `OBSIDIAN_AI_HUB_TESTING=1` guard as memory.

Use the application APIs to seed and inspect test records.
- Keep vault, activity, research and healthcare export output under pytest's `tmp_path`.
- Execute the test through pytest. Do not manually invoke a test function or
  copy its setup into `uv run python -`; doing so bypasses pytest isolation.
- Tests never call a real embedding server. `tests/conftest.py` disables the
  embedding client, so vector writes are skipped and search exercises the token
  fallback. A test that needs vectors patches
  `retrieval.service.get_embedder_for_model` with a deterministic fake
  (see `tests/test_retrieval_memory.py`).

## Application-owned content store

Notebook の Source 本文（reference / excerpt / 将来の全文キャッシュ）は Vault ではなく
`CONTENT_STORE_ROOT`（環境変数 `OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT`、config.yml の
`content_store.root`）配下にアプリ管理の不変ファイルとして保存する。pytest では autouse
fixture が `tmp_path/content-store` に、隔離サンドボックスでは `.opcheck/content-store` に
向ける。書込みは `utils.contained_path.write_contained_bytes` を使い、`..`・絶対パス・
NUL・symlink 脱出を書込み前に `ValueError` で拒否する。DB には絶対パスではなく相対パスだけを
保存する。

## One-off verification

If a manual database experiment is unavoidable, create a new temporary
directory and set `config.MEMORY_SQLITE_PATH` (or `HEALTHCARE_SQLITE_PATH` for
healthcare) to a SQLite file inside it before calling any database API. Prefer
adding a focused pytest test instead. Never use the configured production
database for a test, reproduction, or seed data. For healthcare manual checks,
use `ENV=test` with an explicit `--healthcare-export-dir` pointing at a
temporary copy of `export.xml` (see `docs/healthcare-import/plan.md`).

## 実データベースでの動作確認と後片付け

AGENTS.md の運用に従い、実データベース（`~/.config/obsidian-ai-hub/memory.sqlite3`）で
サーバーを使って動作確認する場合は、確認終了後に対象データを必ず削除する。
可能な限り先に隔離サンドボックス（後述）を使い、実データベースへの書き込みを避ける。

### 操作検証の定型

1. 対象データには識別用プレフィックス（例: `__opcheck_`）を付け、作成した ID を控える。
   Workflow / Agent / Vault をまとめて検証する場合は一時 Workflow と一時 Vault ファイルを作る。
2. CLI（`--workflow-import/validate/publish/run --workflow-approve --workflow-wait`）か
   Web API で実行する。Run の確認は `--workflow-run` の JSON、または
   `GET /api/v1/workflows/runs/:id`（`nodes` + `events`）で行う。
3. 失敗系は「どの Node まで実行されたか」で確認する。
   - 停止してほしい Node の `node_started` イベントが無いこと
   - 子 Run を持つ Node は `child_kind` / `child_run_id` が空であること
   - Agent 子 Run の場合、子セッションが作られていないこと
     （`agent_sessions` を Run ID の title で検索）
4. 終端 Run の後片付けは `DELETE /api/v1/workflows/runs/:run_id` を使う
   （非終端は 409。Workflow 本体を残したまま履歴だけ消せる）。テスト用 Workflow は
   `DELETE /api/v1/workflows/:id` で定義ごと削除する。従属レコードは Store が一括で
   削除するため、通常は手動 SQL を書かない。
5. 一時 Vault ファイルを削除したら、必要に応じて `--sync-vault` でインデックスからも外す。
6. 削除前後に対象件数を数え、削除したデータの識別情報（ID・名前・作成時刻）を報告する。
7. 削除後に対象が残っていないことを SQL で確認する。
8. ユーザーデータおよび確認対象外のレコードは変更・削除しない。

### 隔離サンドボックス（`make opcheck-serve`）

```bash
make opcheck-serve
# 127.0.0.1:8767 / .opcheck/ 配下の別 DB・別 Vault
# token は起動時に表示（OAIHUB_OPCHECK_TOKEN で固定可）

# 別シェルで CLI を使う場合は環境を source する（HTTP を経由せず config を直接読むため）
source .opcheck/env.sh
uv run -m obsidian_ai_hub --workflow-import /tmp/wf.json
uv run -m obsidian_ai_hub --workflow-run wrev_xxx --workflow-execute --workflow-wait
```

- 本番 DB・Vault・インデックスには触れない。worker は有効で、実 LLM 呼び出しも `.env` の
  資格情報を使って行われる。
- サンドボックスは DB / Vault / index / ログ / healthcare / Scheduler Job 定義・状態
  （`OBSIDIAN_AI_HUB_JOBS_DIR`）/ モデルキャッシュ / application-owned content store
  （`OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT`）を sandbox 内へ向ける。`config/` と
  `plugins/` は読み取りのみ。
- CLI の `--workflow-run --execute` はこのプロセスで対象 Run だけを claim して実行する。
- `.opcheck/` は gitignore 済み。やり直す場合はディレクトリごと削除してよい。
- Notebook の検証（実 Provider を使う場合を含む）では、Notebook 名・Vault のファイル名に
  `__opcheck_` 接頭辞を付け、DB 行・Vault ファイル・content store のキャッシュを依存関係ごと
  削除して不在を確認する。具体的な手順は [docs/notebook/operations.md](notebook/operations.md) を参照。

## ブラウザ E2E の扱い

個人開発ではブラウザ E2E を追加・更新しない。フロントエンド変更後は影響した画面を手動で
確認する。

> **現状（2026-09-19）**: `tests/e2e/`、`make test-e2e`、`frontend-e2e.yml` は
> リポジトリから削除済み（コミット `dd42e4c`）。本書や過去の計画文書にある E2E コマンドは
> 実行できない。AGENTS.md「Frontend changes」を正とする。

- 状態遷移、API契約、データ整合性には、必要に応じて単体テストまたは結合テストを
  追加する。フロントエンド境界でのモックを許容する。

各テストモジュールは `e2e_seed_scenario` フィクスチャをオーバーライドすることで、テスト実行前に必要なシナリオのみ（`memory`、`hitl`など）をシードできます。

```python
import pytest

@pytest.fixture(scope="module")
def e2e_seed_scenario() -> list[str]:
    return ["hitl"]
```

これにより、既存シナリオの安全な実行を保てる。

---

## When the safety guard fails

`Refusing to open the production memory database while tests are running`
(and `Refusing to open the production healthcare database while tests are running`)
means a test or fixture selected the database path that was configured before
pytest started. Change that code to use `test_memory_db_path` /
`test_healthcare_db_path` or `tmp_path`; do not disable the guard. Production
records found during an investigation are out of scope for test cleanup and
require explicit authorization to change. `HEALTHCARE_SQLITE_PATH` must never
equal `MEMORY_SQLITE_PATH` (separate DB, enforced in `healthcare/store.py`).

## ENV=test による CLI テスト

```bash
ENV=test uv run python -m obsidian_ai_hub --merge-inbox
```

- `config/config.test.yml` を使用し、全書込み先を一時ワークスペースに隔離。
- 親プロセスから継承した API キー・トークン・パスはすべて削除。
- 本番 `.env` は読まず、`BASE_DIR/.env.test` が存在する場合のみ読み込む。
- プロセス終了後、一時データは自動削除。
- 既定では外部連携はすべてブロックされる（LLM、YouTube、LINE、Calendar、
  Open Web UI、Web 検索）。macOS の画面取得（`--screenshot`）やアクセシビリティ
  （`--scan-line-inbox`, `--log-activity`）はローカル操作として対象外.
- 外部連携が必要な場合のみ、`.env.test` に `ALLOW_EXTERNAL_IN_TEST=1` を明示。

## Jules環境（クリーンクローンVM）におけるテストとセットアップ

Jules VMなどのクリーンな一時環境において、動作検証を実行するためのガイドラインです。

### 1. クリーン環境 of セットアップ

Jules VMが立ち上がった直後、および最初の動作確認を行う前に必ず以下のセットアップを実行します。
これにより、フロントエンドビルド依存関係（`npm ci`）、Python依存関係（`uv sync`）、およびPlaywrightのChromiumブラウザが準備されます。

```bash
make jules-setup
```

Jules VMの **Initial Setup** には、以下を設定して環境をスナップショット化します：

```bash
make jules-setup && ENV=test uv run pytest tests/
```

※このセットアップは、本番の `.env` や `.env.test`、ローカル上のVaultディレクトリやダウンロード済みAIモデルなどの存在を前提とせずに完結するよう設計されています。

### 2. 環境変数設定とサーバー起動のルール

- **`ENV=jules` は使用しないでください（非推奨・無効化されました）**。
- Jules VM環境においても、すべてのテストとアドホック検証は標準の `ENV=test` 隔離環境を使用します。
- 探索用サーバーなどの起動は、親プロセスの環境変数を継承せず、内部で強制的に `ENV=test` にセットされて実行されます。これにより誤って本番用データ（Vault等）や `.env` の本番設定に触れるリスクが完全に排除されます。

### 3. 通常検証

- 内部ロジックや一般機能の単体テスト検証：
  ```bash
  ENV=test uv run pytest tests/
  ```
- ブラウザ E2E は通常実行しない。ユーザーが明示的に依頼した場合のみ、
  `ENV=test make test-e2e` を実行する。
