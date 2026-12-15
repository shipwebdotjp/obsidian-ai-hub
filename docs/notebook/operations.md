# Notebook の操作検証と後片付け

Notebook は初期版に完全削除 UI とキャッシュ削除 UI を持たない。実データベースや実 Vault で
操作確認をした場合は、この手順で作成したデータを依存関係ごと削除し、不在を確認する。
可能な限り先に隔離サンドボックス（`make opcheck-start`）を使い、本番データを汚さない。

## 隔離サンドボックスで行う

```bash
make opcheck-start   # 127.0.0.1:8767 / .opcheck/ 配下の別 DB・Vault・content store
make opcheck-stop    # PID を確認して停止
```

`.opcheck/` には専用の `memory.sqlite3`、Vault（`.opcheck/vaults/`）、本文キャッシュ
（`.opcheck/content-store/`）が置かれる。確認後は `.opcheck/` をまるごと削除してもよいが、
実データベースで確認した場合は下記の個別削除を行う。

- 実 Provider を使う確認は、ユーザーの明示操作としてのみ行う。通常の `uv run pytest tests/` から
  実サービスを呼ばない。
- Notebook 名、Vault のノートパス、確認用の表示名には `__opcheck_` 接頭辞を付ける
  （例: `__opcheck_講演準備`、`__opcheck_talk/outline.md`）。
- 作成した ID を控える: `notebook_id`、`notebook_source_id`、`notebook_note_id`、`source_id`、
  `representation_id`、会話を作った場合は `session_id`。

## 削除前の確認

対象の件数と ID を数える。

```sql
SELECT notebook_id, name, status FROM notebooks WHERE name LIKE '__opcheck_%';
SELECT notebook_source_id, notebook_id, source_id FROM notebook_sources
 WHERE notebook_id IN (SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%');
SELECT notebook_note_id, notebook_id, vault_id, relative_path FROM notebook_notes
 WHERE notebook_id IN (SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%');
SELECT session_id, title FROM agent_sessions
 WHERE source = 'notebook'
   AND notebook_id IN (SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%');
SELECT r.representation_id, r.source_id, r.fetch_status, r.content_rel_path
  FROM source_representations AS r
 WHERE r.source_id IN (
   SELECT source_id FROM notebook_sources
    WHERE notebook_id IN (SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%')
 );
SELECT source_id, metadata_json
  FROM sources
 WHERE source_id IN (
   SELECT source_id FROM notebook_sources
    WHERE notebook_id IN (SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%')
 );
```

`content_rel_path` は本文キャッシュの相対パス。アップロードファイル（`uploaded_file`）は元ファイル
と抽出テキストの両方を保存し、元ファイルの相対パスは `sources.metadata_json` の
`original_content_rel_path`（および Representation の `provider_metadata`）に入る。Source を
消す前に両方を控え、他の Notebook と共有している Source は削除しない。

## 削除する

SQLite は接続ごとに `PRAGMA foreign_keys` が変わるため、外部キーに頼らず依存の深い順に
明示的に削除する。まず対象 ID を一時テーブルへ固定する（同じ Source を他の Notebook と共有して
いる場合は `_opcheck_sources` から除外する）。

```sql
CREATE TEMP TABLE _opcheck_notebooks AS
  SELECT notebook_id FROM notebooks WHERE name LIKE '__opcheck_%';

CREATE TEMP TABLE _opcheck_sources AS
  SELECT DISTINCT source_id FROM notebook_sources
   WHERE notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks);

DELETE FROM _opcheck_sources
 WHERE source_id IN (
   SELECT source_id FROM notebook_sources
    WHERE notebook_id NOT IN (SELECT notebook_id FROM _opcheck_notebooks)
 );

CREATE TEMP TABLE _opcheck_sessions AS
  SELECT session_id FROM agent_sessions
   WHERE source = 'notebook'
     AND notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks);

CREATE TEMP TABLE _opcheck_passages AS
  SELECT passage_id FROM source_passages
   WHERE source_id IN (SELECT source_id FROM _opcheck_sources);

-- 1. Notebook の会話（別途 HITL の run が残っていないか確認する）
DELETE FROM agent_run_events
 WHERE run_id IN (SELECT run_id FROM agent_runs
                   WHERE session_id IN (SELECT session_id FROM _opcheck_sessions));
DELETE FROM agent_runs
 WHERE session_id IN (SELECT session_id FROM _opcheck_sessions);
DELETE FROM agent_messages
 WHERE session_id IN (SELECT session_id FROM _opcheck_sessions);
DELETE FROM agent_sessions
 WHERE session_id IN (SELECT session_id FROM _opcheck_sessions);

-- 2. 固定段落・FTS・検索カタログ・取得ジョブ
DELETE FROM notebook_pinned_passages
 WHERE notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks)
    OR passage_id IN (SELECT passage_id FROM _opcheck_passages);
DELETE FROM notebook_passage_fts
 WHERE passage_id IN (SELECT passage_id FROM _opcheck_passages);
DELETE FROM retrieval_documents
 WHERE source_type = 'notebook_passage'
   AND source_id IN (SELECT passage_id FROM _opcheck_passages);
DELETE FROM notebook_fetch_jobs
 WHERE source_id IN (SELECT source_id FROM _opcheck_sources);

-- 3. Notebook の関連・ノート
DELETE FROM notebook_notes
 WHERE notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks);
DELETE FROM notebook_sources
 WHERE notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks);

-- 4. Passage・Representation・Source（テスト専用の Source だけ）
DELETE FROM source_passages
 WHERE source_id IN (SELECT source_id FROM _opcheck_sources);
DELETE FROM source_representations
 WHERE source_id IN (SELECT source_id FROM _opcheck_sources);
DELETE FROM sources
 WHERE source_id IN (SELECT source_id FROM _opcheck_sources);

-- 5. Notebook 本体
DELETE FROM notebooks
 WHERE notebook_id IN (SELECT notebook_id FROM _opcheck_notebooks);
```

- 会話セッションは `obsidian_ai_hub.agents.store.delete_session` で削除してもよい
  （実行中の run は先に終了させる）。
- Passage のベクトルは派生データなので、余裕があれば上記の削除前に各 `full_text`
  Representation へ `obsidian_ai_hub.notebooks.passages.clear_representation_index(representation_id)`
  を実行しておく（FTS・検索カタログ・Passage 行と Chroma のベクトルをまとめて消す）。
- SQL を実行する前に、`_opcheck_notebooks` / `_opcheck_sources` / `_opcheck_sessions` /
  `_opcheck_passages` の内容を確認する。

## 本文キャッシュと Vault ファイル

1. Source を消す前に、`source_representations.content_rel_path` を控える。同じ相対パスが他の
   `source_representations` に残っていないことを確認してから、`CONTENT_STORE_ROOT`
   （テストでは `tmp_path/content-store`、opcheck では `.opcheck/content-store`）配下の
   対象ファイルだけを削除する。`..` や絶対パスは拒否し、content store 全体を `rm -rf` しない。
   空になったハッシュディレクトリだけを片付ける。
2. 確認で作成した `__opcheck_` の Vault ファイル（例: `__opcheck_talk/outline.md`）を削除し、
   空になったディレクトリだけを `rmdir` する。ユーザーのファイルや空でないディレクトリは触らない。
3. Vault ファイルを Vault 検索インデックスへ登録していた場合は、必要に応じて
   `uv run -m obsidian_ai_hub sync vault` でインデックスからも外す。

## 削除後の確認

削除前後で件数を数え、対象が 0 件であることと、削除した ID・件数・Vault ファイル・
content store のパスを報告する。

- `notebooks`（`name LIKE '__opcheck_%'`）
- `notebook_sources` / `notebook_notes` / `notebook_pinned_passages` / `notebook_fetch_jobs`
- テスト専用の `sources` / `source_representations` / `source_passages`
- `agent_sessions`（対象 Notebook の `source='notebook'` セッション）
- `retrieval_documents`（`source_type='notebook_passage'` の削除対象 passage）
- Vault と content store に対象ファイルが残っていないこと

ユーザーデータおよび確認対象外のレコードを変更・削除していないことも確認する。

## 注意

- 作業中のアプリが同じ DB を開いている場合、SQL を直接実行する前にサンドボックスを止めるか、
  アプリの API 経由で操作する。
- 本番環境でやむを得ず検証する場合は、AGENTS.md の `__opcheck_` 運用に従い、同じ手順で
  対象だけを削除して不在を確認する。本番の Source キャッシュを一括削除しない。
