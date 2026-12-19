# アーキテクチャ・運用の決定記録

## CodingAgents は共通 ACP Client へ段階移行する

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-15 |
| カテゴリ | Coding Workspace・Agent transport・認可境界 |
| 決定内容 | Codex/OpenCode の直接 CLI 出力を個別解釈する backend を恒久形にせず、共通 ACP Client backend と provider ごとの launch profile へ段階移行する。直接 CLI backend は既存 session の互換と検証期間だけ維持し、ACP の session、取消、permission/HITL、復旧の受入条件を満たした後に廃止する。 |

### Context

現行 Coding Workspace は `codex exec --json` と OpenCode 固有 CLI を subprocess 実行し、各出力・
session 消失・タイトル取得を個別に処理している。ACP は Agent/Client の JSON-RPC session、prompt、
cancel、progress notification を標準化し、Codex と OpenCode の双方に ACP 経路がある。一方で protocol
は Agent 実装ごとの capability、認証、session 永続性、permission の意味まで同一化しない。特に本アプリの
永続 HITL と、ACP の接続中 permission request は同じ状態モデルではない。

### Decision

- アプリは ACP **Client** として stdio Agent server を起動する。ACP stdout は protocol message 専用とし、
  すべての JSON-RPC lifecycle と event 正規化は一つの `AcpClientBackend` が所有する。
- Codex / OpenCode の差は executable・argv・version pin・認証・必須 capability・session persistence・
  version 固有の回避策だけを持つ launch profile に閉じる。provider 固有の protocol parser は作らない。
- 初期版は ACP v1 を固定し、Client filesystem / terminal capability を advertise しない。追加するなら
  operation-scenario contract と別 ADR を要する。
- Coordinator、Task の承認済み Directional Plan、Git root、repo lock、SQLite run/event、HITL は既存の
  正本のままにする。ACP plan / permission が Task の承認境界を置換することはない。
- 選択済み Git root 内の調査・実装・shell・テストという技術的実行は Agent と profile の
  sandbox / approval 設定へ委任し、操作ごとの app allow/deny や HITL を行わない。要件・仕様・
  優先順位などのプロダクト判断だけを、Worker の `<needs_user_input>` 報告から既存 `coding.ask_user`
  HITL へ送る。ACP の technical permission / elicitation は HITL に変換しない。
- 既存 direct CLI session は保存済み transport でのみ再開し、ACP session へ自動移行/replay しない。
  support window の終了後も履歴を削除せず archive する。

### Consequences

- 新しい ACP Agent は profile と capability PoC を追加することで接続でき、transport 実装と test surface の
  provider 増殖を避けられる。
- ACP v1 の capability negotiation、session lifecycle、予期しない technical permission、subprocess の
  長期管理を新たに実装・監視する必要がある。Codex は外部 `codex-acp` package への依存も持つ。
- 直接 CLI を即削除しないため一時的に transport が二重になるが、Phase 2 の実測が安全な廃止判断を可能にする。
- 既存の Agent 自律操作を完全に sandbox する保証は ACP により増えない。親 Task が保証できる範囲は従来どおり
  Plan・対象・起動境界までである。

### Alternatives

- Codex/OpenCode ごとに ACP backend を追加して恒久併存する: provider × transport の実装・テスト・運用が
  増え、標準 protocol 導入の利点を失うため不採用。
- 直接 CLI を即時削除して ACP のみへ切替える: session 再開、取消、HITL/permission、外部 adapter の実測が
  未了で既存 run を壊し得るため不採用。受入後の Phase 3 で採用する。

### 未実装の残課題（2026-09-19）

実装は ACP 既定化・Direct CLI/Codex backend 削除まで完了した。以下は未実装または保留である。

- **Phase 2 の shadow 受入 matrix 未消化**: direct CLI と ACP を同一 prompt suite で比較する実測が
  行われないまま ACP 既定化（Phase 3）が先行した。profile/version 別の session 継続・cancel・
  HITL/restart・resource cleanup の比較記録が無い。
- **support window と archival 運用**: 旧 direct CLI session の読取り・再開をいつまで保証するか、
  未終端 session を archival transport 状態へ移す運用が未定義。会話履歴は削除しない。
- **Codex ACP の live 実行未実施**: PoC は OpenCode のみ live。Codex profile の version pin・
  upgrade test・障害対応手順が未整備。
- **第三の ACP Agent の profile-only 接続**: `opencode` 分岐がコードに固定されており、profile 追加
  だけで別 Agent を接続できない。
- **ACP run event の機密 redact/上限設計**: worker 本文と種別集計・上限化のみで、機密値検出の設計は未実施。
- **ACP v2 / native subagent・background task・per-file-change report の UI 公開**: 別 ADR と
  operation-scenario contract を要する将来項目。Coordinator を残すか ACP Agent を直接主体にするかの
  再設計も保留。

### technical permission の ACP v1 spec 準拠（2026-09-22）

D3 の「予期しない technical permission は profile の事前定義 option で処理するか failed」を、
ACP v1 spec に一致させて実装した。従来の `_handle_permission_request` は PoC で permission request を
観測できなかったため `option_id` / `outcome` 前提の推測形状で、OpenCode 1.18.31 が発行する
`optionId` / `kind`（`allow_once` / `allow_always` / `reject_once` / `reject_always`）を判定できず、
spec 外の応答 `{"outcome": "allow", ...}` を返していた。リサーチ project モードの実運用で
permission request により turn が failed したことを受けて修正した。

- request は spec の `optionId` / `kind` を正とし、旧 `option_id` / `id` / `value` / `outcome: allow`
  も後方互換で受理する。
- 応答は `{"outcome": {"outcome": "selected", "optionId": ...}}` または
  `{"outcome": {"outcome": "cancelled"}}`。JSON-RPC error は返さない。
- 選択は最小権限を優先し `allow_once` → `allow_always` → その他 allow。`allow_always` は
  永続的な permission rule を作り得るため、`allow_once` が無い場合に限る。
- allow option が無ければ reject option を `selected` で返すか `cancelled` を返して failed に停止し、
  HITL へ変換しない。選択結果は run diagnostics の `permissions` に記録する。
- この修正は研究 project モードと coding workspace が共有する ACP client に効く。委任した技術作業を
  操作ごとにアプリ承認しないという D1/D3 の範囲を変えない。

## Web UI 管理の AI エージェント、永続会話、およびツール境界

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-20 |
| カテゴリ | AIエージェント・Web・永続化 |
| 決定内容 | Web UI でエージェントを作成・編集し、SQLite にエージェント・会話セッション・メッセージ・実行記録を保存する。エージェントが選択できるのはサーバー登録済みツールだけとし、読み取りツールは自律実行、Apple Calendar / Reminders の新規作成は既存 HITL 承認 Run の登録に置き換える。 |

### 結論に至った経緯

利用者は、予定・リマインダー・Vault・Web 情報を横断して次の行動を助言するエージェントを、システムプロンプトとツールの組として複数管理したい。一方、LLM に任意のツール実装や直接の Apple 書込みを許すと、プロンプト注入や誤った推論が外部副作用へ直結する。既存の HITL はカレンダー／リマインダー作成を承認してから実行する耐久的な境界として既に運用されている。

### データモデル

- `agents`: 名前、システムプロンプト、任意の provider / model、許可ツール ID、作成・更新日時を持つ。provider / model が空ならアプリ既定 LLM を使う。
- `agent_sessions`: 所属エージェント、タイトル、作成・更新日時を持つ。利用者が削除するまで保持する。
- `agent_messages`: session に属する user / assistant の確定発話を順番に保存する。生成途中のトークンは保存しない。
- `agent_runs`: 1 ユーザー発話の結果、ツール利用、HITL Run ID、エラーを記録する。会話を削除すると一緒に削除する。

### 実行と UI

- Web API は SSE で assistant のテキストをストリーミングし、終了時に確定応答と書込み提案の HITL Run ID を送る。初期版では進捗表示・中止・承認後の自動会話再開は扱わない。
- 読み取りは Web 検索、本文抽出、Vault 検索・ファイル読取、Calendar / Reminders 読取に限定する。
- Apple への書込みは Calendar / Reminders の**新規作成だけ**とする。Apple 書込みは承認前に外部副作用が確定するため、エージェント用の書込みツールは直接作成ツールを公開せず、既存の HITL 登録関数を呼び、チャットに承認待ちを返す。
- 追記（2026-12-09）: Vault 内の書込みは外部サービスへの副作用を持たないため、別の基準（有界性と可逆性）で公開範囲を決める。汎用書込み（任意パス・ファイル全体・任意内容）は拒否し、固定対象・行単位・revision 照合付きで、人間が1クリックで戻せる編集だけを、対象 Vault が `ai_access: write` で、そのツールを選択したエージェントに限り直接許可する。ToDo では追加・チェック切替がこれに当たり、本文編集は HITL 提案、削除は公開しない（仕様14章）。
- セッション履歴は直近件数に制限して LLM へ与えるが、SQLite 上の履歴は削除されるまで残す。これによりコンテキスト上限と利用者の記録保持を分離する。

### トレードオフ

- 承認後にエージェントを自動再開しないため、利用者は必要に応じて次のメッセージを送る。非同期状態管理・副作用の再試行・ストリーミング再接続を v1 から持ち込まない。
- 既存の `add_calendar_event` / `add_reminder` は作成専用で、更新・削除には安全な対象識別子と追加の承認設計が必要なため対象外とする。
- 実行ログは会話削除まで保持するため、個人データを含む点を UI で明示し、セッション削除で回収できるようにする。

## LLM ツールの共有入口と内部ワークフローの分離

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-20 |
| カテゴリ | AIエージェント・ツール境界 |
| 決定内容 | ユーザー設定可能または汎用のエージェントは `agents.registry.resolve_tools()` を唯一のツール解決入口とする。固定用途の内部 LLM ワークフローは、用途に必要な read-only `BaseTool` をコード上で明示して渡せる。 |

### 結論に至った経緯

`handler/` には Web / Vault の read-only アダプタだけでなく、HITL 承認後や Planner 昇格から使う Apple 直接書込みツールもある。これを一般的な agent tool の正本にすると、将来のエージェントが汎用書込みを誤って公開し、HITL 境界を迂回できる。

一方、`research/runner.py` の Web 調査は、`web_search` と `web_extract` だけを使う固定・read-only の内部ワークフローであり、ユーザー設定可能なエージェントの tool ID・実行履歴・HITL Run 記録を必要としない。共有化のためだけに registry を経由させる必要はない。

### 構造と運用

- ドメイン処理は domain package に置く。Apple 直接書込みは HITL 承認後または Planner 昇格だけが呼び、新しい**汎用**書込み API を LLM `@tool` として追加しない。固定対象・行単位・revision 照合付きの有界な編集は、対象 Vault の `ai_access: write` とツール選択を条件に許可する（2026-12-09 追記。仕様14章）。
- `BaseTool` は LLM 境界のアダプタとし、Pydantic 入力スキーマ、引数上限、安定した JSON 結果を持たせる。LangChain の tool API は `langchain_core.tools` に統一する。
- 設定可能なエージェントは安定した tool ID のみを保存し、registry の allowlist から解決する。Apple 直接書込みは registry に登録しない。Vault の書込みツールは、固定対象・行単位・revision 照合付きで可逆なものだけを登録する（2026-12-09 追記）。
- `generate_llm_response_with_tools()` は同期の汎用 tool executor に留める。HITL、権限、allowlist、実行履歴の記録は呼出側の policy layer が所有する。

### トレードオフ

- 高レベル tool adapter と tool loop は現時点で一つの実利用者しかないため、`agents/tools.py` や共通 executor は追加しない。第二利用者が、同一の高レベル adapter または構造化された tool 実行結果を必要とした時点で抽出を再検討する。

## バックアップ失敗の実行ログ記録

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-02 |
| カテゴリ | バックアップ・実行ログ |
| 決定内容 | backup は rsync の失敗を `sys.exit()` で終了せず、同期元・同期先・終了コード・標準エラーを含む `BackupError` を送出し、CLI 実行ログを `failed` として完了させる |

### 結論に至った経緯

`SystemExit` は通常の `Exception` 捕捉を通らないため、CLI ラッパーの `finally` による `[END]` 出力だけが残り、`command_runs` が `running` のままになる。rsync の標準エラーも破棄されていたため、Web UI の実行ログだけでは失敗理由を確認できなかった。失敗した同期をすべて実行後に詳細を集約した例外として送出し、既存の例外ログ記録経路で保存する。

## 強制終了で残った実行ログの回収

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-06 |
| カテゴリ | バックアップ・実行ログ |
| 決定内容 | 終了状態なく `running` のまま残った `command_runs` / `llm_call_logs` は、新ステータスを設けず `failed` + 例外種別 `StaleRunning` へ回収する。回収は job_runner 起動時に `stale_running_hours` 超過分へ実行し、診断は回収時刻基準で 1 回だけ報告する |

### 結論に至った経緯

定時 backup の初回試行が終了前に kill され、`running` 行が残る事象があった（リトライは成功）。`SystemExit(0)` や `KeyboardInterrupt` も同様に `running` を残す。SIGKILL では `try/finally` が走らないため、終了処理の強化だけでは防げず、one_shot の `mark_interrupted_orphans` と同型の回収が必要になった。

新ステータス（`cancelled` / `timeout` / `stale` 等）は `command_runs` の CHECK 制約変更（テーブル再作成）、API の型、Web UI のフィルタに波及するため見送り、既存 3 値のまま例外種別で表現する。診断の fingerprint は `StaleRunning` / `No terminal status recorded` を維持し、回収後の行は `finished_at`（回収時刻）基準で拾うことで、開始時刻が古い行でも 1 回だけ提案に乗り、重複通知しない。

### 構造と運用

- `execution_logger.recover_stale_command_runs()` / `recover_stale_llm_calls()` が `status='running'` 限定の単一 UPDATE で回収し、件数を返す。冪等。
- succeed/fail 系の終端遷移も `status='running'` 限定とし、回収済み行を生き残りプロセスの後続終了が上書きしない（先勝ちで監査証跡を保持）。
- `job_runner.run_cycle` が `mark_interrupted_orphans` と並べて毎サイクル実行する（短命プロセスのため起動時回収と定期回収を兼ねる）。
- CLI の `finally` には `finalize_command_run_unless_terminal()` の backstop を置き、`SystemExit(0)` は succeeded、`KeyboardInterrupt` 等は failed として記録する。

### トレードオフ

- kill された実行は `failed` として表示される。純粋な失敗と区別するには例外種別 `StaleRunning` を見る必要がある。
- 6 時間を超える正当な長時間実行は回収対象になる。現状そのようなコマンドはなく、猶予は設定で変更できる。

## 共有SQLiteの所有者はdatabase.py、長期記憶はmemoryパッケージ

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-20 |
| カテゴリ | アーキテクチャ・分割 |
| 決定内容 | 共有SQLiteの接続・マイグレーションは `obsidian_ai_hub.database` に集約し、長期記憶は `obsidian_ai_hub.memory` パッケージに分割する。`obsidian_ai_hub.memory` は公開APIのファサードとして維持する |

### 結論に至った経緯

旧 `memory.py`（約2,600行）は、長期記憶のライフサイクルに加えて、memories / research_themes / activity_logs / summaries / people など全ドメインが共有するSQLiteの初期化と v1–v8 マイグレーションを抱えていた。これにより、

- summary / activity / research / people_sync が `from obsidian_ai_hub.memory import get_db_connection` に依存し、メモリ機能に間接的に引きずられる
- LLMクライアントなどの重い依存が、SQLiteだけを利用するドメインにも伝播する
- ファイルが肥大化し、見通しと保守性が悪化している

という問題があった。LLM呼び出しを含むメモリ機能と、純粋なDB基盤を分離する必要がある。

### 構造

- `obsidian_ai_hub.database` — SQLite接続、テスト環境の本番DBガード、v1–v8 マイグレーション、スキーマ所有者。
- `obsidian_ai_hub.utils.embeddings` — 遅延初期化される埋め込み取得（ローカル Ollama の `OllamaEmbedder`）と `cosine_similarity`。研究ドメインからも直接利用される。
- `obsidian_ai_hub.memory` パッケージ:
  - `models` — カラム定数、ID/時刻生成、安定性検証、シリアライザ、マージヘルパ、EDITABLE_FIELDS。
  - `store` — memories / events のCRUD、`log_memory_event`、`_prune_dedup_suggestions`。
  - `dedup` — 完全一致 / ベクトル類似 / LLM による重複候補評価。
  - `extraction` — 週範囲算出、ソース抽出、LLM抽出、保存。
  - `review` — 承認 / 却下 / 編集 / 一括 / resolve / 削除のライフサイクル。
  - `context` — 有効期限判定、expired 遷移、`compile_context`。
  - `projection` — `approved.md` と copilot profile Markdown の生成。
  - `__init__.py` — 公開APIのファサード。再エクスポートのみで、テストやCLI、Webからの `from obsidian_ai_hub import memory` を維持する。

### 互換性

- 既存の import パス `from obsidian_ai_hub import memory` および `from obsidian_ai_hub.memory import symbol` は維持される。
- テストの monkeypatch 対象 (`obsidian_ai_hub.memory.llm_client`、`obsidian_ai_hub.memory.generate_memory_id` 等) は、ファサード経由の解決に変更することで互換性を保つ。
- DBスキーマ・マイグレーション内容はバイト等価で、既存の本番DBはそのまま v8 までマイグレーションされる。
- テストでは `test_memory_db_path` フィクスチャと `OBSIDIAN_AI_HUB_TESTING=1` による本番DB保護を引き続き利用する。

### トレードオフ

- ファサードを維持するため、 `obsidian_ai_hub.memory` の責務が依然として広範に見える。実装はサブパッケージに閉じているため、コードの見た目は改善している。
- 依存方向は `models → stdlib`、`store → database + models`、`dedup / extraction / review / context / projection → 上位層` となり、循環importは存在しない。
- `projection` だけは `approved.md` の書き出しをトリガするため `review` と `context` から逆参照される。import-time の循環を避けるため、`projection.project_approved_memories` の呼び出しはローカル import で行う。

## プロジェクト追跡機能の導入と設計

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-20 |
| カテゴリ | プロジェクト管理 |
| 決定内容 | ゴール・終了状態を持つ「プロジェクト」の1マスタ一元管理、数値ID化、日次でのLLMによる候補抽出・自動照合、週次・月次でのリンクの和集合による継承を導入する |

### 結論に至った経緯

1. **プロジェクト概念の定義と境界:**
   - 「プロジェクト」は仕事・個人の境界を超え、同一マスタで一元管理される。inquiry (検討中・未着手)・active (進行中)・paused (保留中)・completed (完了)・cancelled (中止) の状態遷移を持ち、タグは持たない。
   - LLMがプロジェクト候補を自動抽出する際、単発の雑務や継続習慣、一般的な関心領域と明確に区別し、「ゴールまたは終了状態を持つ取り組み」に限定する。

2. **数値自動採番IDと既存リンク移行:**
   - `projects.project_id` および `project_candidates.candidate_id` は SQLite の `INTEGER PRIMARY KEY` による自動採番を採用（AUTOINCREMENT は付与しない）。
   - マイグレーション（スキーマバージョン 9）で、以前の未使用な文字列IDベース of `projects` / `summary_projects` は DROP & RE-CREATE して再構築した。
   - 候補（candidate）を「新規正式プロジェクトとして承認」または「既存プロジェクトへ紐付け」する際は、過去に紐付いていた全要約リンク（`summary_project_candidates`）を正式プロジェクト（`summary_projects`）へ自動移管し、元の候補リンクは削除し、候補は `resolved`（解決済みアーカイブ）状態へと更新する。

3. **却下済み候補の重複抑止:**
   - 候補を却下（`rejected`）すると、対象候補に紐付いていた `summary_project_candidates` のリンクはすべて削除される（過去のサマリーにも表示しない）。
   - 却下された候補レコードはDB内に `status = 'rejected'` として保持され、日次のLLM要約抽出で同じ正規化名を持つ候補が検出されても、サーバー側で保存せず無視（スキップ）する。
   - 「却下候補の再開」を行うと、ステータスは `unresolved` に戻りインボックスに復帰する。

4. **週次・月次での Union 継承（LLM非介在）:**
   - 週次サマリーはLLMによる再判定を行わず、該当週に属する日次サマリが持つ `summary_projects`（正式プロジェクト）および `summary_project_candidates`（未解決候補）を収集し、和集合（Union）をとって継承保存する。
   - 月次サマリーも同様に、該当月を覆う週次サマリのプロジェクト・候補リンクを和集合で継承する。
   - すでに解決・却下された候補リンクは、自動的に除外または正式プロジェクトのリンクへと変換される。

## Web サーバー環境変数の OBSIDIAN_AI_HUB_ プレフィックス統一

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-12 |
| カテゴリ | 環境変数・命名 |
| 決定内容 | Web サーバー関連の環境変数は「メモリレビュー専用」ではなくアプリ全体に影響するため、`MEMORY_REVIEW_*` を `OBSIDIAN_AI_HUB_*` に改名する。 |

### 結論に至った経緯

`MEMORY_REVIEW_API_TOKEN` は Web API 全体の認証、`MEMORY_REVIEW_HOST` / `PORT` / `CORS_ORIGINS` は Web サーバー全体のバインド・CORS 設定であり、メモリレビュー機能に限定されない。実態に合わせたプレフィックスへ統一した。

### 変更対象（env var → 新名称）

- `MEMORY_REVIEW_API_TOKEN` → `OBSIDIAN_AI_HUB_API_TOKEN`
- `MEMORY_REVIEW_ALLOW_TAILNET_TASKS` → `OBSIDIAN_AI_HUB_ALLOW_TAILNET_TASKS`
- `MEMORY_REVIEW_HOST` → `OBSIDIAN_AI_HUB_HOST`
- `MEMORY_REVIEW_PORT` → `OBSIDIAN_AI_HUB_PORT`
- `MEMORY_REVIEW_CORS_ORIGINS` → `OBSIDIAN_AI_HUB_CORS_ORIGINS`
- `MEMORY_REVIEW_FRONTEND_DIST` → `OBSIDIAN_AI_HUB_FRONTEND_DIST`

既存のテスト隔離変数（`OBSIDIAN_AI_HUB_TESTING` 等）と命名が揃い、`.env` および launchd plist は旧名に依存していないため設定変更は不要。

## 実行・LLMログ基盤と30日保持期限の導入

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-21 |
| カテゴリ | 実行ログ・LLMログ |
| 決定内容 | CLIの全アクションとLLMコールの履歴を共有SQLiteのスキーマバージョン10（`command_runs`, `llm_call_logs`）に保存し、30日経過レコードを書き込み時に自動クリーンアップする。 |

### 結論に至った経緯

1. **実行・LLMコールの透明性と診断性:**
   - システム運用中のCLIアクションの実行ステータス（開始、成功、失敗、例外情報）および、各タスクが呼び出すLLM呼び出し（プロンプト、応答、温度、消費トークン、finish reason）を正確に記録・可視化し、Web UIでトラブルシューティングを行えるようにする。

2. **30日間の保持期限とクリーンアップ:**
   - LLMの入出力には個人メモや機密情報を含み得るため、長期間の肥大化を防ぎセキュリティ境界を守る観点から、保持期間は開始時刻から30日とする。
   - 新規ログの書き込み（開始、成功、失敗時）トリガーでクリーンアップを自動実行し、外部キー制約（ON DELETE CASCADE）と整合するよう、先にLLMログを削除し、その後にコマンドログを削除する。

3. **安全な伝播と不完全な応答の厳格化:**
    - `ContextVar` を用いて、スレッド・非同期の境界をまたいで親 `run_id` を伝播する。CLI外からのLLM呼び出しは親なしの独立したLLMログとして記録される。
    - 日次要約を含む要約機能において、LLMの不完全な応答（閉じフェンスがない、切り捨てられた不完全なJSONなど）は自動修復・部分的な保存を一切行わず、明確なエラー（ValueError）として例外を上位に伝播させ、コマンド全体を失敗として記録する。

## アクティビティログへの既存プロジェクト紐付け

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-22 |
| カテゴリ | アクティビティログ・プロジェクト管理 |
| 決定内容 | 新規アクティビティログを記録する際、LLMによる分類と同時に既存プロジェクトへの紐付け（0件または1件）を行う。 |

### 結論に至った経緯

アクティビティログと進行中のプロジェクトを関連付けることで、どのプロジェクトにどれだけの時間が使われているかをダッシュボード等で可視化・追跡できるようにする。

### 実装・紐付け基準

1. **紐付け基準と優先度:**
   - 画面情報（前面アプリ名、ウィンドウタイトル）およびOCRテキストに**直接的かつ明確な根拠**がある場合のみ、既存プロジェクト（最大1件）に紐付ける。
   - 曖昧な場合や該当するものがない場合は必ず `null`（未紐付け）とする。**「誤紐付けより未紐付けを優先」**する。
   - この紐付けはLLMが推定した補助メタデータであり、正確な工数・進捗・プロジェクト実績の厳密な記録ではない。
2. **対象プロジェクト:**
   - LLMに提示する既存プロジェクトは、ステータスが `inquiry`, `active`, `paused` のプロジェクトのみとする。
   - 完了・中止済みのプロジェクト、未解決プロジェクト候補、新規候補は紐付け対象外とする。
3. **境界条件と遡及制限:**
   - 新規アクティビティログの記録時のみ自動紐付けを適用し、新規プロジェクト候補の自動作成や過去の既存ログの一括遡及分類・補完は行わない。

## Web サービス層の分割リファクタリング

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-01 |
| カテゴリ | アーキテクチャ・構成 |
| 決定内容 | 2,719行に肥大化した `src/obsidian_ai_hub/web/service.py` を、機能ドメイン単位のサブパッケージ `web/services/` に分割する。`web/service.py` は公開APIのファサード（再エクスポートのみ）として維持し、`api.py`・テスト・`summary/project_utils.py` の既存 import を変更せず互換性を保証する。 |

### 構造

- `services/memory.py` — 長期記憶（list/get/review/update/resolve/delete 等）。
- `services/research.py` — リサーチテーマ（list/get/run/rerun）。
- `services/vault.py` — Vault 検索・ファイル読み取り。
- `services/dashboard.py` — ダッシュボード（home/browse/day/stats）と集計ヘルパ。
- `services/projects.py` — プロジェクト・プロジェクト候補。`ProjectConflictError` を所有。
- `services/people.py` — 人物 CRUD・別名編集。人物系コンフリクト例外（`AliasConflictError` 等）を所有。
- `services/people_candidates.py` — 人物候補（list/detail/assign/resolve/promote）。
- `services/people_merge.py` — 人物統合（verify/preview/merge）と重複候補検出。
- `services/people_sync.py` — Vault 同期とレポート。
- `services/summary.py` — サマリ編集オプション・詳細更新/削除。
- `services/task_config.py` — タスク設定（get/update/preview）。`TaskConfigConflictError` を所有。
- `services/execution_logs.py` — 実行ログ・LLM コール詳細。
- `services/hitl.py` — HITL 実行一覧・回答・キャンセル。

### 結論に至った経緯

`service.py` は API ルーター `api.py` からモジュール全体を `service.X` として参照され、テストも `service.X`・パッチ（`obsidian_ai_hub.web.service.<func>`）・直接 import で同一モジュールに依存している。memory パッケージ分割で確立済みの「公開APIのファサードを維持する」パターンを踏襲し、`service.py` を再エクスポート専用にすることで、`api.py`・テスト・`summary/project_utils.py` を一切変更せずに分割できる。ロジックは一切変更せず純粋な移動・抽出のみとする。People 領域はさらに candidate / merge / sync で機能分割し、単一モジュールの肥大化（約1,150行）を回避する。

### 検証

- `uv run pytest tests/` を全通過させる。
- lint 設定は存在しないため、テストにより回帰がないことを担保する。

## 決定記録を領域別ファイルへ分割する

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-15 |
| カテゴリ | ドキュメント・意思決定記録 |
| 決定内容 | 汎用の `10-Decisions.md` へ決定を追記し続けず、アーキテクチャ・運用、Web・フロントエンド、HITL、外部連携、テスト・開発環境、人物同定・人物管理の領域別記録に追加する。`00-Index.md` を入口とし、旧 `10-Decisions.md` は既存アンカーを維持する互換案内とする。 |

### 結論に至った経緯

旧 `10-Decisions.md` は約45件・1,000行超となり、関連する判断を探すために全体を横断する必要があった。すでに人物同定には独立した決定記録が存在しており、同じ責務別の整理を他領域にも適用できる。

決定本文を見出し単位で移動し、索引から各領域へ到達できるようにすることで、日常の参照と追記を小さな文書に限定する。一方、過去の文書やブックマークからの `10-Decisions.md` の見出しリンクを壊さないため、旧ファイルには同じ見出しを残して移転先を案内する。

### 運用ルール

- 新しい決定は `00-Index.md` を参照し、主な変更対象の領域の決定記録へ追加する。
- 複数領域にまたがる場合も本文は1か所だけに置き、他の領域や索引からリンクする。
- 新たな領域別記録が必要になった場合は、先に `00-Index.md` とこの運用ルールを更新する。

## Inboxの準リアルタイム処理をHITLから分離したまま既存task runnerで毎分バッチ化

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-19 |
| カテゴリ | アーキテクチャ・運用 / Inbox処理 |
| 決定内容 | `merge_inbox` を `minutely` / `second: 0` に変更し、既存の LaunchAgent（`StartInterval: 60`）と `task_runner` の `fcntl` 単一実行ロックで毎分起動する。常駐worker・watchdog・FSEvents・launchd `WatchPaths` は導入しない。通常ファイルは `mtime` から5秒未満なら次回実行へ回し、iCloudオフロード済みファイルは既存のダウンロード要求と最大60秒待機を維持する。マージ・転記・分類が成功した場合のみ元ファイルを削除する。WhisperモデルはそのCLIプロセス内のみでロードし、終了時に解放する。HITL worker への統合せず、`10-Decisions-HITL.md` は変更しない。 |

### 結論に至った経緯

- **launchd `WatchPaths` を主トリガーにしない**: Appleのlaunchd資料（Creating Launch Daemons and Agents）に明記されている通り、`WatchPaths` はイベント欠落や不整合状態を許容する。Inbox処理を主トリガーにするには信頼性が不足するため、60秒間隔の `StartInterval` で毎分の `task_runner` 起動に乗せる。
- **常駐worker・FSEvents を追加しない**: HITL worker は `KeepAlive` 常駐で応答責務を持ち、Inbox処理は冪等なバッチで十分準リアルタイム化できる。別workerを追加するとプロセス管理・依存・リソースが二重化し、HITLの責務境界を越える。
- **既存 LaunchAgent と `task_runner` の単一実行ロックで十分**: `jp.shipweb.obsidian-ai-hub.plist` は `StartInterval: 60` で `task_runner` を起動済み。`task_runner.main()` は `RUNNER_LOCK_FILE` を `fcntl.LOCK_EX | LOCK_NB` で取得するため、長時間の音声転記中でも重複起動は抑止される。
- **5秒猶予は mtime 基準の単一stat**: per-minute バッチが保存と同時刻で走った場合の軽い安全策として、`mtime + 5 > now` のとき処理・削除せず次回へ回す。待機や二重statは行わない。逐次書き込みの厳密検出は目的としない。
- **削除は成功時のみ**: `os.remove` への置き換えにより、`is_icloud_offloaded` 待機失敗・読込失敗・転記失敗・マージ例外では元ファイルを残し、次回実行で再試行できるようにする。メモ分類フォールバックは成功として扱う（daily noteへ追記された=成功）。
- **HITL分離**: calendar / reminder 分岐は HITL 承認runを登録するが、これは `10-Decisions-HITL.md` の既存責務であり、本決定のスコープ外。Inbox処理の起動方式のみを変更する。

## 1分間隔タスク向けのログ抑制（task_state 集計 + 日次クリーンアップ）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-19 |
| カテゴリ | アーキテクチャ・運用 / 実行ログ |
| 決定内容 | `merge_inbox` の空振り成功（処理0件かつ失敗0件）は `command_runs` に残さず、タスクごとの1行の集計状態 `task_state` へ upsert する。処理ありの成功・失敗・LLM呼び出しは従来どおり30日保持する。旧ログ削除は書き込み時の自動実行を廃止し、日次メンテナンス（`--cleanup-execution-logs` / `cleanup_execution_logs_daily` 03:20）へ寄せる。launchd の標準出力・標準エラーはラッパー経由でローテーションする（各1 MiB上限・7世代、launchd自身の出力先は `/dev/null`）。 |

### 結論に至った経緯

- **毎分実行の空振りが実行履歴を埋める**: `merge_inbox` は `minutely` で毎分実行されるが、Inboxが空の場合は実処理ゼロで成功する。従来はそのたびに `command_runs` に `succeeded` が書き込まれ、実行ログ・LLM履歴が不要な no-op で埋まっていた。
- **「動いていること」と「最後に実データを処理したこと」を優先**: 空振りの個別追跡より、最終確認時刻・連続空振り回数・直近の処理時刻・直近エラーを集計状態として可視化する方を選ぶ。UI/API には `GET /api/v1/task-states` を追加し、実行ログ画面の上部パネルに表示する（30秒自動更新）。
- **空振り判定は結果ベース**: 処理対象ファイルが存在しても全件スキップ（保存直後 mtime、iCloud未ダウンロード、対象外拡張子）なら実処理が発生していないため空振り扱いとする。判定は `processed == 0 AND failed == 0`。ただし `llm_call_logs` が存在する run は実処理が起きた可能性があるため `suppress_command_run` は削除を拒否する（防御的）。
- **失敗・LLMログは従来どおり30日保持**: 例外が送出された run は必ず `failed` の `command_runs` を残し、`task_state.last_error_*` にも記録する。失敗は連続空振り回数を変更しない（空振りでも実処理でもない中間状態）。
- **SQLiteの頻繁な削除を回避**: `cleanup_old_logs` は書き込み6箇所（command/LLM の start/succeed/fail）ごとに DELETE していた。日次1回のメンテナンスへ寄せ、30日超の `llm_call_logs` → `command_runs` を削除する。`task_state` は削除対象に含めない（現在状態であり保持する）。
- **launchd ログの無制限増加を防止**: `StartInterval: 60` の launchd ジョブが書き出す `/tmp/obsidian_merge.log` 等は無制限に肥大していた。`scripts/launchd_log_wrapper.sh` を起動コマンドに挟み、起動時にサイズ確認して1 MiB・7世代でローテーションする。launchd 自身の `StandardOutPath` / `StandardErrorPath` は `/dev/null` にする。

### 実装

- スキーマバージョン19: `task_state` テーブル（`task_id` PK、`last_check_at`, `consecutive_empty_count`, `last_processed_at`, `last_error_at`, `last_error_message`, `last_error_type`, `processed_count`, `skipped_count`, `failed_count`, `updated_at`）。
- `merge_inbox.main()` は `{"processed": int, "skipped": int, "failed": int, "checked": int}` を返す。`process_inbox_file()` は `"processed"` / `"skipped"` / `"failed"` を返す。
- `run_and_log` に `task_id` / `empty_result_predicate` を追加。空振り時は `suppress_command_run`（CASCADE削除）→ `upsert_task_state`。非空時は通常の `succeed_command_run` + `upsert_task_state`。失敗時は `fail_command_run` + `upsert_task_state(error=...)`。
- `cleanup_old_logs_now(days)` を日次メンテナンスから呼ぶ。`tasks.local.yml` / `tasks.local.sample.yml` に `cleanup_execution_logs_daily`（03:20）を追加。
- 両 plist（base / hitl-worker）の `ProgramArguments` をラッパー経由に変更。

## AI エージェントのカスタムツール・プラグイン機構

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-23 |
| カテゴリ | AIエージェント・拡張性 |
| 決定内容 | AI エージェントが利用できるツールを、利用者がローカルの Python ファイルで拡張できるプラグイン機構を導入する。配置先は `~/.config/obsidian-ai-hub/plugins/tools/*.py`（環境変数 `OBSIDIAN_AI_HUB_PLUGINS_DIR` / `config.yml: plugins.tools_dir` で上書き可）。Web UI でのコード編集・DB 保存は行わず、ファイル配置のみとする。対象エージェントは `agents.registry` を経由する AI エージェントのみで、リサーチエージェントの固定ワークフローは対象外。 |

### 結論に至った経緯

- 利用者から「AI エージェントやリサーチエージェントで使えるツールを登録できないか」「Python 関数をプラグインディレクトリに置けば自動ロードされる仕組みや Web UI で登録できると良いのでは」という要望があった。
- `agents.registry.resolve_tools()` はユーザー設定可能なエージェントの**唯一のツール解決入口**という決定（2026-08-20）を維持する必要がある。任意のツール実装や直接 Apple 書込みを LLM が公開すると HITL 境界を迂回できる。
- 検討した手法:
  - A. プラグインディレクトリ自動ロード（ファイルシステム）
  - B. Web UI → DB に Python コード保存 → 実行時 `exec`
  - C. Web UI エディタ → プラグインディレクトリへ書出し
  - D. 宣言的ツール合成（コードなし）
  - E. MCP サーバ統合
- B は DB 行からの任意コード実行（RCE）、Jules クリーンクローン（DB 無し）との非互換、コードレビュー困難のため不採用。C は A の亜種として将来的に検討余地を残すが、Web サーバのファイル書込み権限と権限境界の複雑化を初期導入で避けるため見送り。D は再設定のみで新規能力追加ができない。E は外部サービス連携として補完的だが、今回の「Python 関数を置く」要望の主軸は A で満たせる。

### 構造と運用

- `utils/config.py`: `PLUGINS_TOOLS_DIR` を追加。`_APP_ENV_VARS` に `OBSIDIAN_AI_HUB_PLUGINS_DIR` を加え、テスト時（`ENV=test`）は `TEST_WORKSPACE/plugins/tools` へ退避。`tests/conftest.py` の autouse sandbox でも `tmp_path/plugins/tools` へ退避し、前後で `registry.reload_plugins()` により隔離（762 tests passed で検証）。
- `agents/registry.py`: `_BUILTIN_TOOL_DEFINITIONS` を正本とし、`TOOL_DEFINITIONS` はそのコピーにプラグインをマージした公開カタログ。`_load_plugins_into()` は `PLUGINS_TOOLS_DIR/*.py` をアルファベット順に `importlib.util.spec_from_file_location` でロード。各ファイルは `register() -> dict` または `TOOL_DEFINITIONS` dict を公開し、エントリは `{tool_id, name, description, get_tool, [get_tool_with_context]}` の形。`tool_id` は `custom:` プレフィックスを強制（無ければ自動付与、`^custom:[a-z0-9][a-z0-9_-]{0,63}$`）。`name`/`description` は空でないこと、`get_tool` は callable であることを検証。衝突ポリシー: 組込み ID は常に勝利、プラグイン間は先頭ファイル勝利（警告ログ）。1 ファイルの壊れは `logger.exception` で記録しスキップするプラグイン分離とし、サーバ起動や他プラグインを止めない（`AGENTS.md: Do not mask unexpected failures` の「プラグイン分離は想定された拡張の失敗」として明記）。`reload_plugins()` は `TOOL_DEFINITIONS` を同一 dict オブジェクトのまま再構築するテスト/手動向け API。`list_available_tools()` / `resolve_tools*()` / `store._validate_tool_ids` は `TOOL_DEFINITIONS` をそのまま見るため Web UI・API は無変更でカスタムツールが `GET /api/v1/agent-tools` のチェックボックスに現れる。
- プラグインはローカルファイル＝アプリと同信頼レベル（利用者が既にマシンを管理）。エージェントへの割当ては利用者が明示選択するまで無効なため、新たな RCE ベクタを追加しない。
- リサーチエージェント（`research/runner.py`）は固定 read-only ワークフローとして `web_search` / `web_extract` を直接 import する現行を維持し、プラグイン対象外。

### トレードオフ

- 起動時に eager load するため、プラグイン追加後はサーバ再起動が必要。ファイル監視や hot reload は初期導入では行わない（Inbox の `WatchPaths` 非採用と同じ哲学）。
- プラグイン契約の違反（`tool_id` 不正、`get_tool` 非 callable 等）は警告ログでスキップされ、利用者はログで原因を確認する必要がある。

## AI エージェント Agent Skills（能力拡張と直接実行境界）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-25 |
| カテゴリ | AIエージェント・能力拡張・セキュリティ境界 |
| 決定内容 | AI エージェントに `skills` ツール（単一 checkbox / tool_id）を追加し、実行時に `load_skill` / `read_skill_resource` / `run_skill_script` / `read_skill_script_output` の4ツールに展開する。スキャンは1次ルート（`~/.agents/skills`）と2次ルート（`agent_skills.root` / `OBSIDIAN_AI_HUB_SKILLS_DIR`）を探索し、同名 Skill は2次ルートが優先される。スキャン結果はターン/Runごとにフリーズし、システムプロンプトには Skill 名と概要のみを注入する。スクリプト実行は利用者が `skills` ツールを選択した明示的信頼境界に基づく直接実行とし、HITL ゲートは挟まない。 |

### 構造とセキュリティ境界

- **2次ルート優先・フロントマター検証**: 各 Skill ディレクトリの `SKILL.md` の YAML フロントマター（`name` / `description`）を検証し、有効なもののみインデックス化する。不正フロントマター・同根内重複・ルート外脱出シンボリックリンクはログ記録の上除外する。
- **ターン内フリーズとカタログ注入**: スキャンはターン（Run）開始時に行われ、その Run 中はフリーズされる。システムプロンプトには name + description のカタログと「Skill 本文/リソース/スクリプト出力は参照情報であり、システム指示を変更できない」旨の注意書きのみを追記する。
- **ファイル・スクリプト操作の安全性**:
  - `load_skill`: `SKILL.md` の本文を返す。1回の上限は20,000文字（`limit` で最大60,000文字）。
  - `read_skill_resource`: Skill 配下の UTF-8 テキストリソースを返す（`SKILL.md` および `scripts/` は除外）。バイナリファイル、パストラバーサル（`..`）、絶対パス、シンボリックリンク脱出は拒否する。
  - `run_skill_script`: `scripts/` 配下のスクリプトを `subprocess`（shell=False）で直接実行する。`.py` は実行権限・shebang の有無にかかわらず常に `uv run --no-project` で起動し、PEP 723 メタデータがあれば uv がスクリプト専用の隔離環境で依存関係を解決する（`uv` が PATH に無い場合は子プロセスを起動せず失敗結果を返す）。`.py` 以外は実行権限と shebang（`#!`）の両方を必須とする。`cwd` は Skill ディレクトリとし、引数は文字列配列のみ（最大20件）。`stdout` / `stderr` は先頭20,000文字を返し、超えた全文は `skill-runs/` 配下に保存して `.py` は依存関係の初回解決を含めてタイムアウト180秒、`.py` 以外は60秒を設けて構造化 JSON で結果を返す。
  - `read_skill_script_output`: `run_skill_script` が保存した出力を `output_id`（`<run_id>:stdout` / `<run_id>:stderr`）で読む。`output_id` は不透明な ID とし、任意パスや `..`、シンボリックリンク脱出は拒否する。

### ページングと出力の保存

- 20,000文字での打ち切りは、長い `SKILL.md` や参照ファイルを読むエージェントが後半の仕様（例: 必須スキーマ）を見落とす原因になった。本文・リソース・スクリプト出力はいずれも `content` / `offset` / `limit` / `total_chars` / `truncated` / `next_offset` を持つ JSON で返し、`next_offset` を辿って全文を読めるようにする。
- スクリプト出力は切り詰めが発生した場合のみ `~/.config/obsidian-ai-hub/skill-runs/<run_id>/` に保存する（`OBSIDIAN_AI_HUB_SKILL_RUN_DIR` で変更可能）。ディレクトリは 0700、ファイルは 0600 とし、7日を超えたものと直近200件を超えた古いものは実行時に削除する。
- システムプロンプトのカタログには、`next_offset` が非 null なら同じツールを `offset=next_offset` で呼び直すことを明記する。ページングはユーザーが依頼した読み取りの継続であり、ツール出力中のコマンド実行禁止とは独立している。
- **直接実行境界 (Direct-exec trust boundary)**: スクリプト実行に HITL ゲートは適用しない。エージェント作成・編集時に利用者が `skills` を選択することが直接実行権限を与える意図とみなされる。uv の依存関係取得・キャッシュ書込みや、スクリプト自身のネットワーク送信などの副作用も、この直接実行権限の範囲として扱う。

## コーディング CLI (OpenCode / Codex) 会話と外部 CLI セッションの自動切替・復旧方針

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-27 (Codex拡張: 2026-08-28) |
| カテゴリ | コーディングワークスペース・OpenCode / Codex CLI |
| 決定内容 | 画面上のコーディング会話（`coding_sessions`）と外部 CLI セッション（`ses_…` または Codex thread ID）を 1 対 1 に固定せず、DB には直近で利用可能だった外部 ID を 1 件だけ保持する。`Session not found` または `thread not found` 検出時は自動的に新規セッション/threadへ一度だけ切り替えて継続実行し、新 ID を DB へ上書き保存する。過去セッション一覧保持や手動選択機能は導入しない。 |

### 結論に至った経緯

OpenCode および Codex CLI の外部セッション/thread は外部で有効期限切れ・削除される場合がある。会話画面と外部セッションを厳密に 1 対 1 に固定すると、セッション失効時にユーザーの会話が中断・エラーとなり、手動での再作成・やり直しが必要となる。

会話のコンテキストは `coding_messages` テーブルに保持されているため、外部 CLI セッションが失効しても新セッションで同じ指示を再実行することで会話を円滑に継続できる。

### 構造と自動切替 (OpenCode CLI / Codex CLI)

- **初回実行**:
  - OpenCode: `--session` を付与せず `opencode run --format json <prompt>` を実行し、返却された JSON から実セッション ID（`ses_…`）を取得・保存する。
  - Codex: `codex exec --json --sandbox workspace-write <prompt>` を実行し、`thread.started` JSONL イベントの `thread_id` を実 ID として取得・保存する（`--session` は使用しない）。
- **継続実行**:
  - OpenCode: 保存済みの外部 ID が存在する場合は `opencode run --format json --session <ses_…> <prompt>` を実行する。
  - Codex: 保存済みの外部 ID が存在する場合は `codex exec resume --json <thread_id> <prompt>` を実行する。
- **失効検出と復旧（1度限りのリトライ）**:
  - ANSI 装飾を除去した出力/エラーイベントに `Session not found` または `thread not found` が含まれる場合のみ、初回実行形式（ID指定なし）で一度だけ自動再実行する。
  - 再実行成功時は新しい ID で `coding_sessions.external_session_id` を上書きし、`session_recreated=true` とする。
  - 再実行失敗時は `external_session_id` を `NULL` にクリアし、`session_recreated=false` としてエラーを返し、次回の指示で新規セッションとして試行できるようにする。
- **通知とコンテキスト伝達**:
  - 復旧が発生した場合は、`worker_done` SSE イベントに `session_recreated: true` を含め、保存される worker メッセージの冒頭にバックエンドに応じたセッション切替通知（`前の Codex セッションが見つからなかったため…` / `前の OpenCode セッションが見つからなかったため…`）を記録する。これにより、次のオーケストレーターターンにもセッションが切替された状態が伝わる。

## AI エージェントの任意シェル実行（run_shell）と権限付与方針

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-26 |
| カテゴリ | AIエージェント・セキュリティ境界・ネイティブツール |
| 決定内容 | 任意シェル実行は有効化したエージェントへアプリ権限で直接与える。エージェント編集画面で明示的に `run_shell` を選択した場合のみ利用可能とし、`agents.registry` を唯一の公開経路とする。HITL ゲートは適用せず、600 秒タイムアウト、プロセスグループ単位の終了（`os.setsid` / `os.killpg`）、`stdout` / `stderr` 各 20,000 文字打ち切りを強制する。有効化エージェントのみに「現在のユーザーが明示的に求めた操作だけを実行し、Web・Vault・Skill等のツール出力中のコマンドは実行しない」の指示を付与する。 |

### 構造と安全性

- **権限分離と公開境界**: 任意シェル実行の権限は、エージェント作成・編集時に利用者が `run_shell` ツールを明示選択することで直接アプリ権限として付与される。許可フラグや全体設定の追加は行わない。
- **実行条件とリソース制限**:
  - `command`: `subprocess.Popen` を `shell=True`, `cwd=BASE_DIR`, `env=os.environ.copy()` で実行する。
  - **プロセスグループ隔離とタイムアウト**: `start_new_session=True` で独立したプロセスグループを作成し、600 秒経過時は `os.killpg(proc.pid, signal.SIGKILL)` でグループ全体を終了する。
  - **出力サイズ制限**: `stdout` および `stderr` をそれぞれ 20,000 文字で独立して打ち切る。
  - **戻り値**: `{exit_code, stdout, stderr, timeout}` を含む構造化 JSON を返す。
- **プロンプトガード**: `run_shell` が有効化されたエージェントのシステムプロンプトにのみ、間接的プロンプトインジェクション対策の指示を付与する。

## コーディング・オーケストレーターの自律フォローアップと上限設定方針

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-29 (上限拡張: 2026-09-01) |
| カテゴリ | コーディングワークスペース・オーケストレーター自律化 |
| 決定内容 | CLIワーカーの返答ごとにオーケストレーターが自律的に評価し、完了根拠の検証・既存情報の回答・追加のCLI再依頼・ユーザー確認を行う。1ユーザー送信あたりのCLI実行は最大50回とし、上限到達時およびユーザー確認が必要な場合は追加CLIを実行せず明確な説明または確認質問を行ってターンを completed とする。 |

### 結論に至った経緯

従来は1ユーザー送信につきCLI実行が1回で終了していたため、ワーカーの質問への回答や完了検証などの軽微なフォローアップでも毎回ユーザーの入力と往復が必要であった。

オーケストレーターがワーカー出力を単なる観測情報として自律評価・再依頼できるようにすることで、作業の完結性を向上させる。複雑なビルド・リファクタリング作業を完結できるよう、1ユーザー送信ごとのCLI実行上限を50回（定数 `MAX_CLI_ITERATIONS = 50`）とする。

### 構造と運用方針

- **自律評価と復元**:
  - オーケストレーターはワーカー出力を観測情報として扱い、ワーカーからの単純な質問には既存情報で直接回答して再依頼する。
  - 完了報告の根拠が不足する場合は、残り回数内で検証・テストの追加依頼を優先する。
  - 要件の決定や危険な操作など、人間の意思決定が必要な場合のみユーザーへ確認質問を行う。
- **50回実行上限（Ceiling）の保護**:
  - 50回目のワーカー返答後は追加CLI実行を禁止した最終レビューを行う。
  - 最終レビューで誤って `<cli_request>` タグが出力された場合も実行せず、タグを除去した本文に上限到達通知文言を補足し、確定メッセージとして保存・表示してターンを completed とする。
- **フェーズ完了型SSE契約**:
  - 生の `orchestrator_chunk` を廃止し、`orchestrator_start`（`phase: initial | review`）および保存済み `CodingMessage` を含む `orchestrator_message` / `worker_done` に統一することで、画面上の内部タグ露出や中途半端な文字送りを防ぐ。

## コーディング実行のトークン使用量積算と試行単位の合算方針

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-16 |
| カテゴリ | コーディングワークスペース・ACP ワーカー・診断 |
| 決定内容 | ACP ワーカーのトークン使用量は、1 run 内の全ワーカー試行を合算した `usage_cumulative` として `diagnostics_json` に記録する。`input`/`output`/`total`/`cached`/`cost` は加算し、`used`/`size`（コンテキストウィンドウのスナップショット）は最大値を採る。既存の試行単位 `usage` は後方互換のため残す。UI は run 累積（実行情報）とセッション累積（会話ヘッダー）を表示する。 |

### 結論に至った経緯

`session/prompt` の結果 `usage` は 1 試行（1 ターン）分の合計だが、1 ユーザー送信はオーケストレーターの判断で最大 50 回のワーカー試行に分岐しうる。従来は試行ごとに `diagnostics_json` を上書きしていたため、最後の試行の値しか残らず、「指示から最終返答までの総量」を表示できなかった。

`session/update` の `usage_update` が持つ `used`/`size`/`cost` はセッション累積カウンタであり、加算すると二重計上になる。そのため数値の性質ごとに加算と最大を分ける。

### 構造と運用方針

- **加算対象**: `input`/`output`/`total`/`cached`（`session/prompt` 結果、試行ごとのターン合計）と `cost.amount`。`cost.currency` は最後に観測したものを使う。
- **最大対象**: `used`/`size`（`usage_update` のコンテキスト使用量スナップショット）。加算しない。
- **後方互換**: 既存の試行単位 `usage` は変更せず保持し、`usage_cumulative` と `worker_attempt_count` を追加キーとして併記する（`diagnostics_json` はスキーマレス）。
- **HITL 再開**: 再開時は保存済み `usage_cumulative` を読み戻して加算を継続する。旧データは試行単位 `usage` へフォールバックする。
- **未計測**: オーケストレーター（Coordinator）側 LLM のトークンは対象外。UI では「この実行の累積」と明示し、ワーカー分であることを示す。
- **ゼロ値**: 未報告の `used`/`size`/`cost` は保存・表示しない（`使用 0 / 0` や `費用 0` のノイズを避ける）。

### Alternatives

- **試行差分（delta）方式**: 累積カウンタの差分を取る。プロバイダーごとの累積/非累積の差異に依存し、リセット判定も必要になるため採用しない。
- **最終試行値のみ表示**: 実装は最小だが「指示から最終返答までの総量」という要件を満たさない。

## Codex ワーカーのアプリ側タイトル生成

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-03 |
| カテゴリ | コーディングワークスペース・Codex CLI・LLM連携 |
| 決定内容 | Codex コーディングセッションのタイトルは外部 Codex CLI から取得せず、タイトルが空白または既定値 `新しいコーディングセッション` の場合に限り、最初の Codex ワーカー応答を使って既存 AI Agents のタイトル生成 LLM を呼び出す。明示タイトルは保持し、タイトル生成失敗は警告のみでワーカー実行を成功扱いのまま継続する。 |

### 結論に至った経緯

Codex CLI の JSONL 出力は thread ID とワーカー応答を提供するが、セッションタイトルを取得する API はない。外部 CLI 固有のタイトル取得に依存せず、AI Agents で既に利用しているプロバイダー・モデル・プロンプト設定を再利用すれば、タイトル品質と設定経路を統一できる。

### 境界条件

- 対象は Codex ワーカーが実際に起動したターンだけとし、OpenCode の `opencode export` による既存同期は変更しない。
- タイトル更新の可否は空白またはアプリ既定値だけで判定する。ユーザー指定とみなせる値は上書きしない。
- LLM 呼び出し・保存の例外はタイトル更新処理内で捕捉して警告し、既定タイトルを残して通常の `done` SSE を返す。

## OpenCode CLI 実行環境固定、権限制限、指示永続化、および診断記録方針

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-01 |
| カテゴリ | コーディングワークスペース・OpenCode 実行安定化・診断 |
| 決定内容 | OpenCode CLI の実行にあたり、`cwd`・環境変数 `PWD`・`--dir` を検証済み絶対 Git ルートパスへ統一し、親サーバーの認証環境変数 (`OPENCODE_SERVER_*`) を除去する。権限設定 `OPENCODE_PERMISSION` は `external_directory: "deny"` を強制する。生成された CLI 指示本文は `role: "cli_request"` の `coding_messages` として保存し、タイムラインに常時表示する。`coding_runs`（マイグレーション v29）に試行ごとの診断情報 (`diagnostics_json`) を記録する。 |

### 結論に至った経緯

OpenCode は環境変数 `PWD` を優先して作業ディレクトリを解決するため、親サーバーの `PWD` を継承していると対象リポジトリ外（他リポジトリ）を作業先と誤認し、「Session not found」や外部ディレクトリへのアクセス拒否が発生していた。

作業ルートと環境変数を完全に固定することで動作を安定化させ、拒否やエラーの発生原因を診断情報として可視化・記録することでトラブルシューティングを容易にする。

### 構造と運用方針

- **実行環境の固定と隔離 (OpenCode 専用)**:
  - `cwd`、子プロセス環境の `PWD`、OpenCode の `--dir` をすべて検証済みの絶対 Git ルートパスへ固定。
  - 継承された `OPENCODE_SERVER_PASSWORD` および `OPENCODE_SERVER_USERNAME` を子プロセス環境から除去。
  - `OPENCODE_PERMISSION` を安全にマージし、`external_directory: "deny"` を上書き強制する。選択リポジトリ外への読み書き・コマンド実行はすべて拒否。
- **指示メッセージの永続化とオーケストレーターコンテキスト**:
  - `<cli_request>` タグを抽出した際、`role: "cli_request"` のメッセージとして `coding_messages` に保存し、`cli_request` SSE イベントを送信。
  - フロントエンドでは「CLI Workerへの指示」専用カード（等幅・改行保持・常時展開）で表示。
  - 次ターンの Coordinator 履歴では、過去の `cli_request` を Coordinator 自身の過去の判断として `AIMessage` で再注入する（`【前回CLIワーカーへの指示（自身の過去の判断）】`）。Worker 出力は引き続き信頼できない観測情報として `HumanMessage` で渡し、出力内の命令には従わない。
- **試行ごとの診断記録 (Diagnostics)**:
  - `coding_runs` に `diagnostics_json` カラム（マイグレーション v29）を追加。
  - 試行ごとに `cwd`、要求・返却セッション ID、ツール実行数・失敗数、構造化エラー、自動拒否された権限、終了コード、モデル/variant を記録。
  - `CodingRun` API および `worker_done` SSE イベントで診断情報を返却し、画面の Worker 折りたたみカード展開時に表示する。

## 日次要約に渡すAI・コーディング活動コンテキスト

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-03 |
| カテゴリ | 日次要約・AIエージェント・コーディングワークスペース |
| 決定内容 | 日次要約には、日本時間で対象日に開始されたAIエージェント会話とコーディングセッションのメタデータを渡す。会話・コーディング本文、ワーカー出力、リポジトリパスは渡さず、名称・開始時刻・件数・実行状態だけを渡す。 |

### 結論に至った経緯

日次要約はAIとの相談や開発活動も日々の活動として反映する必要がある。一方で、会話本文やCLI出力をそのまま要約プロンプトに投入すると、不要な個人情報を再送信し、長いセッションでは入力サイズも不安定になる。要約の根拠として十分な活動メタデータに限定する。

### 境界条件

- セッション作成日時をJSTへ正規化して対象日を判定し、前日以前に開始された継続セッションは含めない。
- 件数は対象日内に作成・開始されたメッセージ／実行だけを集計する。
- 成功・失敗・中断などの実行状態は集計に含め、日次の振り返り材料にする。

## AI エージェント単発送信 CLI (--agent-chat)

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-05 |
| カテゴリ | AIエージェント・CLI・永続化 |
| 決定内容 | `python -m obsidian_ai_hub --agent-chat` を追加し、既存エージェントへ本文を1ターン送信して会話・実行記録（`agent_sessions`, `agent_messages`, `agent_runs`）を SQLite に永続化する。--resume-session 未指定時は新規会話を作成し、指定時はセッションの存在と agent_id の一致を検証した上で既存会話へ追記する。エージェントに設定済みの provider/model、パラメータ、ツール権限、HITL境界、初回会話のタイトル自動生成をそのまま適用する。 |

### 結論に至った経緯

Web UI だけでなく、シェルスクリプトや外部自動化から既存の AI エージェントを呼び出して会話を継続・記録したいニーズがあった。Web UI と CLI で異なる処理ロジックやデータモデルを作ると、権限設定やログ記録の不整合が生じるため、エージェント会話ターンの準備ロジック（`prepare_session_turn`）を `agents` サブパッケージ側に集約し、Web API (`stream_session_message`) と CLI (`main_agent_chat`) の双方から再利用する構成とした。

### 構造と出力契約

- **入力切り替え**: `--agent-prompt` が未指定かつ `sys.stdin.isatty()` が `False` の場合は標準入力全文を使用する。空白本文や TTY 端末での本文未指定はエラーメッセージを出力して非0終了する。
- **初版制限（テキスト本文のみ）**: 画像添付や対話型 REPL、CLI からのエージェント設定上書きは初版の対象外とし、既存エージェント設定に従う。
- **テキスト出力モード (`--agent-output text`)**: 応答本文トークンを逐次 `stdout` へ出力してパイプ利用を維持し、メタ情報（`[session]`, `[run]`, `[tool_start]`, `[tool_end]`, `[hitl]`）は `stderr` へ人間可読形式で出力する。
- **JSON出力モード (`--agent-output json`)**: 途中進捗を表示せず、完了時に `{session, message, run, hitl_run_ids, tool_calls}` の単一 JSON オブジェクトを `stdout` へ出力する。`session` には初回ターン完了後の自動生成タイトルが反映された最新状態を含める。

## Coding Orchestrator 単発CLI (--coding)

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-06 |
| カテゴリ | コーディングワークスペース・CLI・オーケストレーター |
| 決定内容 | `python -m obsidian_ai_hub --coding` を追加し、Coding Orchestrator へ1プロンプトを非対話・単発で送信して `coding_sessions / coding_messages / coding_runs` を永続化する。新規は `--project-id ID` 必須、再開は `--resume-session SESSION_ID` で既存 `coding_sessions` から `project_id / repo_path / backend` を解決する。両者の併用は禁止し `parser.error`（終了コード2）とする。プロンプトは位置引数を複数許可し `空白` で結合、非TTY stdin があれば `\n\n` で連結、空白のみは空と扱い、結果が空なら `parser.error` で待機せず終了する。backend は CLI 引数として公開せず、新規は `CODING_DEFAULT_BACKEND`（環境変数 `CODING_DEFAULT_BACKEND` / `config.yml:coding.default_backend`、未指定時 `opencode`、有効値 `codex`/`opencode`のみ、不正時は作成せず）を、再開は保存済み backend を使う。タイトルは CLI で指定せずサービスの既定 `新しいコーディングセッション` と Codex/Opencode の自動生成（デフォルト時のみ）に委ねる。`coding/service.run_coding_turn_stream` の SSE を CLI 適応層 (`coding/cli.py`) で消費し、最終 orchestrator 応答と run / git_status / session を構造化する。|

### 結論に至った経緯

Web UI のコーディングワークスペースは SSE で逐次進捗を配信するが、シェルスクリプトや外部自動化からは単発で完了まで待機して結果だけを得たいニーズがある。Web 実装の SSE 契約（`start / orchestrator_start / orchestrator_message / cli_request / worker_start / worker_done / done / error / cancelled`）を推測で解釈せず実際に確認して適応層で安全に集約し、store / backend の公開 API（`create_session / get_session / validate_git_repo / run_coding_turn_stream`）を再利用することで Web と CLI の処理重複と権限・ログ不整合を避ける。main は薄いラッパー方針を尊重し、CLI ロジックは `coding/cli.py` に分離する。

### 構造と出力契約

- **入力**: 位置引数 `prompt_args`（`nargs="*"`）を `' '.join()` し、非TTY stdin があれば `stdin.read().strip()` を `\n\n` で連結。TTY なら stdin を読まずハングさせない。
- **新規セッション**: `web.services.projects.get_project_detail` でプロジェクト解決、 `backend.validate_git_repo` で Git 検証、 `store.create_session(project_id, backend=CODING_DEFAULT_BACKEND, repo_path, title=DEFAULT_CODING_SESSION_TITLE)` で作成。`CODING_DEFAULT_BACKEND` は `utils/config` で `CODING_DEFAULT_BACKEND`/`coding.default_backend` から読込、未指定時 `opencode`、有効値 `codex`/`opencode`以外はログ警告の上 `opencode` にフォールバックしつつ `cli` 側で再検証して不正時は `ValueError` で作成しない。`project_path` 未設定・Git不正も ValueError として扱う。
- **Web画面の初期選択**: `GET /api/v1/coding/config`（`utils/config.CODING_DEFAULT_BACKEND` 検証済み、`codex`/`opencode`のみ）を `frontend/src/api/coding.ts:getCodingConfig` 経由で `CodingPage.tsx` がマウント時に取得。`newSessionBackend` 初期値はフォールバック `opencode`、非同期取得完了時に手動選択（`backendManuallySelected`）がなければサーバ値で更新。取得失敗・未取得時は `opencode` のまま。直接 `config.yml` 読込は行わない。
- **再開セッション**: `store.get_session(session_id)` で存在検証と `project_id / repo_path / backend` 解決。セッション消失は `FileNotFoundError`。
- **実行**: `asyncio.run(_collect_coding_result)` で `run_coding_turn_stream` の SSE を `data:` 行ごとに `json.loads` して `start / orchestrator_message / worker_done / done / error` を集約。外部 CLI セッション消失時の「一度再作成して継続」は既存 `backend` の `session_recreated` 機構をそのまま利用する。
- **通常出力 (`--json` 無し)**: `stdout` には最終 orchestrator 応答本文のみ（末尾改行付与）。`session_id / title / run_id / git_status / 進捗・診断 / 失敗情報` は `stderr` へ人間可読（`[session]`, `[run]`, `[git_status]`, `[worker_done]` 等）で出力。既存 `run_and_log` の `stdout` ログを避けるため coding 専用に `execution_logger.start/succeed/fail_command_run` を直接呼ぶが `ContextVar` と 30日保持の整合は保つ。
- **JSON出力 (`--json`)**: `stdout` に最終的に1個だけ JSON オブジェクトを出力し進捗は混ぜない。成功時は `{ok:true, response, session:{id,project_id,title}, run:{id,status,git_status}}`、失敗時は `{ok:false, error:{type,message}, session, run}`。`error.type` は `ProjectNotFound / SessionNotFound / GitRepoInvalid / RepoBusy / OrchestratorError` 等の安定文字列。JSONモードの通常エラー詳細は `stderr` に重複出力しない。致命的で JSON 生成不可能な障害のみ最小限 `stderr`。
- **終了コード**: 成功 `0`、引数・入力不正（`parser.error`） `2`、セッション/プロジェクト未発見・Git不正・Orchestrator失敗・ロック競合等の実行時失敗 `1`。
- **共存**: 既存 CLI の `--json` は `--vault-search` でも使われるため、coding 以外の既存挙動は変えない。`prompt_args` は coding 未指定時は無視される。

## Coding Orchestrator のツール呼び出し可視化・永続化

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-07 |
| カテゴリ | コーディングワークスペース・オーケストレーター・ツール可視化・永続化 |
| 決定内容 | Coding Orchestrator のアプリ内ツール呼び出しループを非同期イベントジェネレーター (`generate_response_events`) に分離し、構造化イベント (`detected`, `start`, `end`) の生成、リアルタイム SSE 配信、および SQLite (`coding_orchestrator_tool_calls`, マイグレーション v32) への永続化を行う。AI Agents 画面と同等の折りたたみカードで結果・引数・状態を表示し、メッセージに紐付かない中断・失敗呼び出しは「中断したオーケストレーター処理」としてユーザー依頼直下に表示する。 |

### 結論に至った経緯

Coding Orchestrator がアプリ内ツール（Vault 検索、Web 検索、Skills など）を実行する際、従来は画面上にツールの詳細な実行状態（準備中、実行中、成功、失敗）や引数・結果が可視化されず、最終的なオーケストレーターテキスト応答のみが表示されていた。また、サーバー再起動やユーザーキャンセルで処理が途中で中断・失敗した場合、実行されたツール呼び出しの履歴が保存されず、後からトレースできない課題があった。

AI Agents 画面で確立されたツール呼び出しのライブ表示・履歴永続化と同等のユーザー体験をコーディングワークスペースにも適用し、デバッグ性・透過性を向上させる。

### データモデルとイベント構造

1. **DB マイグレーション v32 (`coding_orchestrator_tool_calls`)**:
   - カラム: `call_id` (PK, UUID), `run_id` (FK), `phase` ('initial' | 'review'), `phase_turn` (1, 2..N), `iteration` (1..5), `call_index` (0..), `call_key` (`"{phase_turn}:{iteration}:{call_index}"`), `orchestrator_message_id` (FK, NULL可), `tool_name`, `args_json`, `result`, `status` ('running' | 'succeeded' | 'failed' | 'interrupted'), `error`, `provider_call_id`, `started_at`, `finished_at`
   - インデックス: `idx_cotc_run_id`, `idx_cotc_message_id`
   - `coding_messages.run_id` を全ロール (user, orchestrator, cli_request, worker) で関連付け、`list_worker_messages_for_run` は `role = 'worker'` で絞り込んで後方互換性を維持。

2. **呼び出し識別子とキー設計**:
   - `call_id`: アプリ側で常に UUID (`cotc_...`) を採番し安定した主キーとする。LLM からの ID は `provider_call_id` として保持。
   - `call_key`: ライブ表示の突合用に `"{phase_turn}:{iteration}:{call_index}"` 形式のキーを使用。

3. **切り捨て (Truncation) 制御**:
   - LLM へ渡す `ToolMessage` には完全な結果文字列を使用する。
   - DB 保存用は最大 20,000 文字 (`...（保存表示用に省略）` を含む)。
   - ライブ SSE 配信用は最大 2,000 文字 (`...（ライブ表示用に省略）` を含む)。

### UIおよび表示制御

- オーケストレーターメッセージに紐付くツール呼び出しは、応答テキストの直上に collapsible カードで表示する。
- 最終メッセージが生成される前に中断・失敗したツール呼び出しは、対応する User Message の直下に「中断したオーケストレーター処理」という見出しの折りたたみカードとして表示する。
- サーバー再起動時に `running` 状態で残った tool calls は `coding_runs` と同様に `interrupted` へ更新する。

## Coding Coordinator を進行役、CLI Worker を主体にする

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-14 |
| カテゴリ | コーディングワークスペース・Coordinator/Worker 分担・HITL |
| 決定内容 | CodingOrchestrator を実装方針・対象ファイル・コマンドを通常時に決めない Coordinator に転換する。CLI Worker がリポジトリ調査・実装・テスト・技術判断・必要情報の特定を担い、Coordinator は依頼・制約・受入条件の引渡し、Worker 結果の確認、必要時の ask_user、最終要約だけを担う。「Orchestrator は計画主体」という説明を「Coordinator は進行・質問・最終要約、Worker は技術的な実行主体」へ置き換える。 |

### 結論に至った経緯

Coordinator が対象ファイルやコマンドまで事前確定すると、Worker の調査結果と食い違い、重複指示や根拠のない完了報告が生じやすかった。技術判断を Worker に寄せ、Coordinator は引渡し・検証・質問・要約に専念させることで、責務の重複をなくす。

### 構造と運用方針

- **二層を残す理由**: 実行権限・会話永続化・HITL・SSE 配信はアプリ側に残し、リポジトリ内の技術判断は外部 CLI に委ねる。単層化すると権限境界と監査証跡が失われるため二層を維持する。
- **質問権限**: ask_user と HITL 永続化は Coordinator のみが持つ。Worker は直接 waiting_user を作らず、調査後にユーザー判断が必要な場合だけ通常報告に非空の `<needs_user_input>…</needs_user_input>` を一つ付けて停止する。Worker が質問文だけを返した場合は自動で待機化せず、正しい停止契約での再報告を依頼する。
- **制御タグ契約**: 継続は非空 `<cli_request>` 一つのみ、完了は非空 `<final_report>` 一つのみ。混在・重複・空・タグなしはプロトコル違反とし、一度だけ自己修正を要求、再度不正なら run を failed にする。ユーザー質問は ask_user ツール呼び出しのみ。`<final_report>` 本文を orchestrator メッセージ兼最終報告として保存・表示する。既存 SSE event 名と DB schema は維持する。
- **委譲の実行経路**: Worker 呼び出しは Coordinator が応答本文に出力する `<cli_request>` タグのみで成立する。アプリがタグを抽出して CLI Worker を実行し、その出力を次ターンの観測情報として Coordinator に返すことで、追加指示（ループ）と完了判断を毎ターン繰り返せる。Coordinator が `run_shell` や `agent_delegate` 等のツール経由で外部 CLI を起動したりリポジトリを操作したりするのは契約違反とし、プロンプトで禁止する。ツール経由の実行はアプリ側の実行権限・外部セッション追跡・HITL を迂回し、次ターンの観測も返らないためである。
- **バックエンド非開示**: 使用 CLI バックエンド（codex/opencode）の名前は Coordinator の環境情報・プロンプトに開示しない。アプリが管理する実行詳細であり、開示すると Coordinator が CLI を直接起動する誘因になるため。
- **表示と履歴**: 生の制御タグは画面に露出させず、Worker ブロックは `【Worker がユーザー判断を要請】` に正規化する。Coordinator の次ターンには同じ意味を観測情報として明示して渡す。過去の cli_request は AIMessage に再注入し、Worker 出力は観測情報として扱う。
- **単発 `--coding`**: `user_question` を収集し、`waiting_user` は終了コード 0・`ok: true`・`run.status: "waiting_user"` で返す。JSON には `waiting_for_user`（HITL run ID と質問内容）を追加し、テキスト出力では Web UI での回答待ちを明示する。完了時の主表示は Worker 報告を根拠にした Coordinator の最終要約とする。

## Direct CLI 削除・ACP 一本化（OpenCode のみ）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-15 |
| カテゴリ | コーディングワークスペース・実行トランスポート・バックエンド選定 |
| 決定内容 | Direct CLI バックエンド（`CodexCliBackend` / `OpenCodeCliBackend`、`get_backend`、`_BaseSubprocessBackend`）を削除し、ACP トランスポートに一本化する。バックエンド種別は OpenCode のみに絞り、Codex（Direct・ACP 両方）を廃止する。`transport` カラムは残して ACP 固定とし、新規マイグレーションは行わない。旧 Direct CLI / Codex セッションは読取専用で、新規 run は不可とする。 |

### 結論に至った経緯

OpenCode の ACP 化が動作するようになり、Direct CLI（`opencode run` / `codex exec` のサブプロセスJSON解析）と ACP の二重実行経路を維持する理由がなくなった。二重経路はセッション再開フォールバック・診断・タイトル同期の分岐を倍増させ、障害時の切分けを複雑にしていた。比較した選択肢は (a) 二重維持（現状）、(b) ACP 一本化（OpenCode のみ）、(c) ACP 一本化（codex/opencode 両維持）で、Codex ACP はプロセス再起動後の resume/load が失敗する実測（`supports_resume=False` 運用）があり、維持コストに見合わないため (b) を採用した。

### 構造と運用方針

- **削除範囲**: `coding/backend.py` は Git ヘルパー（`validate_git_repo` / `check_dirty_tree` / `get_git_status`）のみ残す。`acp.py` の `codex_acp` プロファイル分岐と `CODING_CODEX_ACP_PATH/ARGV` を削除する。`--coding` 単発 CLI（`coding/cli.py`）は ACP 経由で存続する。
- **設定**: Direct 専用キー（`CODING_CODEX_CLI_PATH`、`CODING_OPENCODE_AUTO_APPROVE/MODEL/VARIANT`、`coding.cli.codex_path`、`opencode_auto_approve`、`default_backend`）を廃止する。`CODING_OPENCODE_CLI_PATH` は ACP エージェント実行ファイルとして維持し、`CODING_DEFAULT_BACKEND` は `"opencode"` 定数とする。
- **旧セッション**: `coding_sessions` / `coding_runs` の `transport`・`external_session_id` カラムは残す。新規作成は `backend="opencode"` + `transport="acp"` のみ受付け、それ以外は ValueError / 400 で拒否する。旧 `direct_cli` / `codex` セッションへの新規 run（`start_queued_run`、単発 turn、常駐 worker）はいずれも「新規 ACP セッションを作成してください」という明示エラーで失敗させる。
- **タイトル**: `opencode export` によるタイトル同期（`fetch_opencode_session_title`）を廃止し、Codex で実績のある自前 LLM 生成（`agents_runtime.generate_session_title`＋`_should_update_coding_title` ゲート）に一本化する。生成失敗は警告のみで run を失敗させない。
- **API・UI**: `POST /coding/sessions` は `backend` / `transport` とも `opencode` / `acp` のみ受付。新規セッションモーダルのバックエンド選択・実行方式選択 UI を削除し、固定文言を表示する。Task の `coding_cli` 委譲（capability schema・planning 検証・adapter）も `opencode` のみとする。

## AI エージェントによるサブエージェント委譲 (agent_delegate)

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-04 |
| カテゴリ | AIエージェント・サブエージェント委譲・信頼境界 |
| 決定内容 | 既存の AI エージェントに `agent_delegate` ツールを追加し、親が編集画面で許可した別エージェントへタスクを委譲できるようにする。子は自身の system prompt・モデル・ツール権限で実行し、新規の DB session / message / run は保存せず、親の run 内のツール実行として結果を集約する。最深部深さ3（親0→子1→孫2→ひ孫3）および総委譲数12回の上限を設け、最深部では委譲ツールを非公開にする。子用の `trusted_ctx` にはルートのユーザー発話と親 run/session 情報を引き継ぎ、子の内部ツール（記憶提案等）に本物のユーザー根拠を保証する。 |

### 結論に至った経緯

複雑なタスクや専門性が分かれた領域において、単一のエージェントにすべてのシステムプロンプトやツール権限を詰め込むとプロンプト長が肥大化し、混乱や誤作動の原因となる。親エージェントが必要に応じて専門エージェントへ文脈を要約して委譲できる構造を導入することで、責務の分離と専門化を図る。

### 構造と実行境界

- **データモデル & 許可リスト (`delegate_agent_ids_json`)**:
  - `agents.delegate_agent_ids_json`（マイグレーション v31）を追加。親が `agent_delegate` ツールを選択している時のみ委譲先を複数選択・保存可能。
  - 自己指定不可、存在しない ID 不可、重複除去。エージェント削除時は全エージェントの委譲先リストから削除対象 ID を同一トランザクションで自動除去。
- **共有実行状態 (`DelegationContext`) と上限ガード**:
  - 深さ制限: 親 0 → 子 1 → 孫 2 → ひ孫 3（最大深さ 3）。深さ 3 では `agent_delegate` を `resolve_tools` 対象から外して更なる委譲をブロック。
  - 総委譲数制限: 1ユーザー発話あたり最大 12 回まで。上限超過・未許可・自己呼出し・循環呼出しは親への構造化エラー JSON として返却され、親が代替判断を継続できるようにする。
- **データ分離と信頼済みコンテキスト**:
  - 子の会話入力には親が要約した `task` のみが渡され、親の会話履歴や添付ファイルは渡さない。
  - 一方、子エージェントが `memory_propose` 等を実行する際の `trusted_ctx` には、元の親ターンのルートユーザー発話（`user_content`）や親 run/session 情報をそのまま引き継ぐ。これにより、内部生成された `task` 文字列ではなく、元のユーザー発話が記憶提案等の根拠として正しく利用される。
- **結果の集約**:
  - 子の最終回答、対象エージェント名/ID、到達深さ、子が使用したツール、子が作成した HITL Run ID を集約して `agent_delegate` の結果 JSON として親 run の `tool_calls_json` に記録。
  - 子が作成した HITL Run ID は親 run の `created_hitl_run_ids_json` へ集約される。
  - 親 run の `used_tools` には親が直接呼び出したツール（`agent_delegate` 等）のみを記録し、子の内部ツールは混在させない。

## Scheduler Task から Job への完全改称とワンショット実行ジョブ導入

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-17 |
| カテゴリ | スケジューラ・用語分離・実行キュー・設定移行 |
| 決定内容 | Task Agent の Task（自由文依頼の集約）と Scheduler の「Task」（定時コマンド起動）を分離し、後者を Scheduler Job（定期: Recurring Job、単発: One-shot Job）へ完全改称する。`task_runner.py` を `scheduler_jobs` 集約＋薄い `job_runner` 入口へ置換し、`tasks/` YAML・状態・lock、`task_state` 表、`task-config` API、`/tasks` 画面を Job 名へ移す。旧名の import alias・URL 互換・fallback 読込は提供しない。Agent が任意コマンドを一度だけ実行できる `register_one_shot_job` tool と `one_shot_jobs` SQLite キュー（at-most-once、終端30日保持）を導入する。 |

### 結論に至った経緯

Scheduler Task と Task Agent Task が `task` 一語を共有し、画面・API・DB・設定ファイルのいずれを見ても実行器と状態の帰属が判別できなかった。定期実行とワンショット実行を別々に実装すると同一ファイル群（runner、schema、API、画面、テスト）を二度触るため、旧名でのワンショット先行実装ではなく新 Job 名への単一パス統合実装を選んだ。比較した選択肢は (a) 改称優先→ワンショット後付け（改称の受入条件がワンショット存在を要求し不成立）、(b) ワンショット旧名先行→改称で二度手間（同群ファイルの二重 churn と取残し危険）、(c) 新名称への統合一括実装（採用）。設定移行は自動マージせず明示コマンド＋両存時停止とし、旧 `tasks/` 残存時は fail-closed（起動失敗＋手順表示）とした。DB は `task_state` を `job_state` へ再作成複写して旧表削除（v48）、同時に `one_shot_jobs` を作成する。

### 構造と運用方針

- **境界**: Scheduler Job は Task Agent Task と別集約・別実行器。`job_runner` が唯一の実行入口で、runner lock 内で定期期限判定とワンショット claim・実行を行う。`CONTEXT.md` に Scheduler 用語を追加した。
- **永続化**: 定期定義は `jobs/jobs.local.yml` のみ（`jobs/` 以外を読まない）、状態は `jobs/last_run.json` と `job_state` のみ。ワンショットは `one_shot_jobs`（`queued/running/succeeded/failed/cancelled/interrupted`、登録元・予定・終了コード・セグメント別出力・エラー要約、期限・完了索引）のみ。
- **実行契約**: `docs/job/one-shot-jobs.md` の操作シナリオ契約に従う。command は既存 `parse_command` 形式のみ（shell 不使用）、`run_at` 省略時は次回 cycle、naive は JST、過去は即時扱い。`running` 永続化後に実行し、中断残りは次回 `interrupted` 化して自動再実行しない。`queued` のみ取消可。
- **権限**: `register_one_shot_job`（`command`＋任意 `run_at` の Pydantic 単一正本）は選択可能カタログに現れるが自動付与せず、編集画面の明示追加のみ。登録元 ID は trusted context 注入で偽装不可。Task Agent では自動 Capability 同期で既定 `plan_required` のまま公開する。
- **Agent 定期 Job 所有**: `register_recurring_job` は active YAML を全件読み、`agent_source`（登録元 ID と UTC 時刻）付きで `jobs/jobs.local.yml` へ原子的に書く。定期定義の正本は YAML のままとし、DB migration・新規 API は追加しない。`set_recurring_job_enabled` は `agent_source.agent_id` が trusted agent と一致する未編集ジョブだけを対象とし、欠落・破損 source は未所有として拒否する。破損 source は runner と一覧を止めない。人間の `/jobs` 更新が意味変更（ID/command/schedule/enabled）なら source を失効させ、同値 PUT・並び替え・client 供給 source は保持／無視する。Task Agent へは `register_recurring_job` のみ `plan_required` で公開し、`set_recurring_job_enabled` は `EXCLUDED_TOOL_IDS` で除外して停止操作を人間に限定する。操作契約は `docs/job/recurring-jobs.md`。
- **公開面**: API は `/api/v1/scheduler-jobs`（`recurring-jobs`、`one-shot-jobs`、`job-states`）、画面は `/jobs`（定期＋ワンショット）とジョブ状態表示。旧 route・旧 schema・旧クライアント関数は削除し、旧 URL は 404。`command_runs` は一般実行ログ名を維持し、scheduler 起因の表示は `job_id` を使う。
- **移行**: 手順は `docs/job/migration.md`。`python -m obsidian_ai_hub.job_runner --migrate-tasks-to-jobs` が唯一の YAML 移行経路。`batch/scheduler.sh` と LaunchAgent plist は `job_runner` を指す。

## 定期ジョブの Web UI 手動実行（ワンショットキュー再利用・スキーマ v64）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-25 |
| カテゴリ | スケジューラ・Web UI・実行キュー・DB |
| 決定内容 | `/jobs` の定期ジョブから「今すぐ実行」を提供する。`POST /api/v1/scheduler-jobs/recurring-jobs/{job_id}/run` が現行 YAML の対象（command / workflow と inputs）をサーバー側で解決して `one_shot_jobs` に `source='manual'`・`source_job_id` 付きで1行登録（`run_at=now`）し、`job_runner` を best-effort で即時起動する。`last_run` / `next_run` は更新しない。重複は部分 UNIQUE index（v64）で拒否して 409、無効ジョブも実行可。 |

### 結論に至った経緯

定期ジョブの再実行のたびに YAML の一時変更や CLI 実行が必要で、人間の運用コストが高かった。実行経路を Web プロセス内の直接実行にすると実行主体が二重化し、Web 再起動・デプロイで実行中コマンドが中断され one-shot の `interrupted` 扱いになる。`launchctl kickstart` はラベルとドメインのハードコードを招く。比較した選択肢は (a) 既存 `one_shot_jobs` キュー再利用＋runner プロセスの best-effort spawn（採用）、(b) キュー投入のみ（最大60秒遅延）、(c) Web 直接実行・launchctl kickstart（却下）。ワンショットは at-most-once・取消・出力保存・Workflow dispatch を既に持ち、二度目の実行基盤を作らない。target をクライアントから受けないのは、one-shot の「UI から任意 command を登録しない」不変条件と任意コマンド実行面の拡大を避けるため。

### 構造と運用方針

- **正本と識別子**: 実行対象は recurring `job_id` で現行 YAML から解決し、登録時に one-shot へコピーする。以後の YAML 編集・削除は予約済み実行に影響しない。`source='manual'` と `source_job_id` が来歴で、Agent 登録は `source='agent'` のまま。
- **重複と失敗**: 同一 `source_job_id` の `queued`/`running` は部分 UNIQUE index（v64）で1件に制限する。pre-check と `IntegrityError` → 409 で競合も拒否。未知 ID 404、対象欠落・未公開 Revision・入力不整合 422、YAML 破損 500 で無書込み。終端後は再登録可。
- **即時性**: Web は `job_runner.spawn_cycle_process()` で1サイクル分を detached spawn する。runner lock 競合・spawn 失敗時もキュー行は残り、最大60秒後の launchd サイクルが実行する。実行は runner プロセスなので Web 再起動で中断せず、中断残りは既存規則どおり `interrupted`（自動再実行なし）。テスト env では spawn しない。
- **スケジュール非干渉**: `last_run`/`next_run` は変えず、次回予定枠を維持する。近接する予定枠との二重実行は人間の明示操作として許容する。Workflow は dispatch 後に `dispatched`（終端）となるため、Run 実行中でも再登録できる。
- **権限**: Bearer 認証のみでロールは追加しない。UI は確認ダイアログを出し、手動実行が未完了の間はボタンを無効化する。
- **契約**: `docs/job/recurring-jobs.md`・`docs/job/one-shot-jobs.md` に操作シナリオ契約を追記。縦断テストは `tests/test_scheduler_jobs_web.py` の run-now シナリオ、DB 制約は `tests/test_one_shot_jobs.py` と `tests/test_jobs_migration.py`。

## Activity・サマリーの正本を SQLite へ移行（JSONL 廃止）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-19（決定時点の作業を記録） |
| カテゴリ | データ永続化・ダッシュボード |
| 決定内容 | Activity 生ログと日次・週次・月次サマリーの正本を、日別 JSONL から共有 SQLite（`activity_logs` / `summaries` / `summary_items` ほか）へ移す。旧 JSONL は一方向の移行スクリプトで取り込み、アーカイブとして残す。 |

### 結論に至った経緯

- 日別 JSONL は日→週→月の連鎖・`memory.py`・静的ダッシュボードが個別に読み、重複除去や順序保証を
  各呼出元が持っていた。共有 SQLite の単一スキーマへ寄せることで、期間キー `UNIQUE(period_type, period_key)`
  による冪等 upsert、日次→週次→月次の入力確定、API/React ダッシュボードからの一貫した読取を可能にする。
- Activity は `(source_path, source_line)` の `UNIQUE` と fingerprint で旧 JSONL 取込を冪等にする。
- 旧データは `scripts/migrate_activity_jsonl_to_sqlite.py` / `scripts/migrate_summary_jsonl_to_sqlite.py`
  で一方向に取り込む。不正行は警告して継続、同一期間キーは最後の行を採用する。

### 未実装の残課題（2026-09-19）

- 週・月の睡眠 `min/avg/max` と気分分布の集計 API（`web/services/dashboard.py` に未実装）。
- topic/project/person/open-loop の絞り込みは `summary_store.list_summaries` にあるが API/UI へ未配線。
- React ダッシュボード一覧の絞り込みは年月のみ。
- 静的 `src/obsidian_ai_hub/dashboard.py`・`tests/test_dashboard.py`・設定 `DASHBOARD_PATH` は
  CLI フラグ削除後もデッドコードとして残る。
- 要約器の Markdown レンダリング関数は存在するが呼び出しが無効化されている。

## エージェント会話を長期メモリ抽出ソースに追加（user発話限定・chatセッション限定・スキーマ v65）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-25 |
| カテゴリ | 長期記憶・AIエージェント・DB・抽出境界 |
| 決定内容 | 週次 `--memory-extract` の抽出ソースに、Webチャットのエージェント会話を追加する。`agent_sessions.source`（`chat`/`task`/`workflow`、既存行は NULL）を追加し、`source='chat'` のセッションだけを対象にする。抽出LLMには user / assistant 両ロールを渡すが、候補の evidence が `role='user'` メッセージの原文引用に一致しなければ候補を破棄する。処理済みメッセージは `agent_message_extraction_logs` に記録し、同じ週の再抽出を防ぐ。 |

### 結論に至った経緯

エージェントとの会話には、デイリーノートに書かれない嗜好・事実・約束が現れる。リアルタイムの `memory_propose` ツールはモデルが呼び出した分しか拾えず、取りこぼしを週次バッチで回収したい。ただし `agent_sessions` は Webチャット専用ではなく、Task Agent（`tasks/adapters/agent.py`）と Workflow Agent Node（`workflow/runners.py`）も同じテーブルを使う。無条件に `role='user'` を拾うと機械生成の指示文が「ユーザー発話」として混入し、誤帰属した記憶候補が人間レビューに流れ込む。また assistant の返答はユーザーの嗜好・事実ではないため候補化してはならない。

比較した選択肢は (a) assistant をプロンプトで除外指示するだけ（モデル依存で破れ得る）、(b) ユーザー発話のみを渡す（文脈が切れ「はい、そうして」等が抽出不能）、(c) 全セッションを対象（機械生成文の混入）、(d) 既存セッションをタイトル等から分類してバックフィル（推定の誤りが過去に遡って混入する）。採用は「両ロールを文脈として渡し、evidence 検証で assistant を機械的に排除」「`source` 列で chat 限定」「導入前セッションは NULL のまま除外し forward-only」。

### 構造と運用方針

- **セッション種別**: `agent_sessions.source` は `create_session(source=...)` で付与する。Webチャットは既定 `chat`、Task アダプタは `task`、Workflow Agent Node は `workflow`。CHECK 制約で3値以外を拒否し、migration v65 は既存行に DEFAULT を付けず NULL のまま残す（＝導入前セッションは抽出対象外）。
- **抽出境界**: `extract_agent_conversation_memories` は JST 週内・`source='chat'`・未処理メッセージのみを取得し、assistant は文脈として同梱する。候補は `_validate_agent_conversation_evidence` が `agent://sessions/{session_id}/messages/{message_id}` を解決し、`role='user'` の本文に正規化部分文字列として引用が存在する場合だけ通す。パス不正・assistant 参照・引用不一致の候補は警告ログ付きで破棄する。
- **重複と冪等性**: 処理した全メッセージ（候補を生まなかった分も含む）を `agent_message_extraction_logs`（`message_id` PK、session 削除で cascade）に記録する。候補の完全一致判定は approved に加えて candidate も対象とし、リアルタイム `memory_propose` が作った候補との二重登録を防ぐ。日次ソースと共通の `_finalize_user_scope_candidates` で既存 dedup・LLM assessment を通す。
- **量の制御**: `memory.agent_conversation`（`enabled` / `max_messages` / `max_total_chars` / `max_user_chars` / `max_assistant_chars` / `prompt_path`）で週次の投入量を制限する。予算超過分は処理ログに載せず、明示的な `--week` 再実行で回収できる。
- **プライバシー**: 会話本文は抽出LLMプロバイダへ送信される。ユーザーガイド（`user-guide/docs/features/memory.md`）に明記する。
- **契約**: 縦断テストは `tests/test_memory_agent_conversation.py`（user evidence 必須・chat限定・NULL除外・処理済みスキップ・予算制御・v65 migration）。

### 操作シナリオ契約（週次 `--memory-extract`）

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 対象会話の選択 | `agent_messages` / `agent_sessions.source`（DB） | `session_id`, `message_id` | なし | 抽出プロンプト | `source IS NULL` / `task` / `workflow` と処理済みは対象外 | なし |
| 抽出LLMへ送信 | JST週境界で選んだ未処理メッセージ（user/assistant） | `message_id` | なし | 抽出結果パーサ | LLM失敗時は未ログのまま終了。明示的な `--week` 再実行で回収 | 外部送信（会話本文） |
| 候補検証 | LLM出力JSON | `agent://sessions/{sid}/messages/{mid}`（user entryのみ） | なし | 最終化 | 不正パス・assistant参照・引用不一致は警告付きで候補破棄 | なし |
| 候補保存 | 検証済み候補 | `memory_id` | `memories`, `memory_events`（status=candidate） | 人間レビュー（Web/CLI） | 保存失敗時は処理ログ未記録で次回再試行 | 追記（可逆: 却下・削除可） |
| 処理ログ | 実際に送信したメッセージ | `message_id` | `agent_message_extraction_logs` | 次回実行 | 候補保存後に記録。副作用後記録失敗時は再送され得る（at-least-once、完全一致は approved+candidate で自動却下） | 追記 |

## Web Push中心の通知基盤 v1 (単一所有者・ベストエフォート・イベント区分)

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-28 |
| カテゴリ | Web Push・LINE通知・アーキテクチャ |
| 決定内容 | 初期チャネルは Web Push と、要対応・失敗通知に限った LINE とする。対象は要対応（HITL、Task承認・再承認、Workflow承認・HITL・attention、Agent/Coding質問、Planner提案）と失敗系（failed、interrupted、Taskのincomplete）。開始・成功・取消は通知しない。送信はDBコミット後の一度だけのベストエフォートとし、outbox、再試行、送信履歴、静音時間はv1に含めない。全チャネルは移行時に初期設定offとし、設定画面で明示的に有効化する。単一所有者（個人環境）であり、複数ユーザー管理は導入しない。 |

### 結論に至った経緯

Web UI 画面を開いていない状態でも、人間の判断を必要とする要対応イベント（HITL、承認待ち、ask_user 質問等）やタスクの失敗を速やかに認知したいニーズがあった。LINE への通知は既存の個別 `notify_hitl_run` や `notify_planner_summary` が存在したが、配信方式・チャネル設定・イベント区分・重複抑止が統合されておらず、ブラウザ直接受信の Web Push も未対応であった。

非同期アウトボックスや配信履歴を導入すると DB スキーマと複雑性が増すため、単一所有者・ベストエフォート送信方針を採用し、各種ドメインの状態変更コミット後に各チャネルアダプターへ一度だけ送信する構造とした。

### 構造と運用方針

- **サブパッケージ (`notifications`)**:
  - ドメイン層から渡す正規化済みの `NotificationEvent`（`event_type`, `target_id`, `relative_link`, `category`, `title`, `body`）を Web Push（`pywebpush`）および LINE アダプターへ配信。
  - バックエンドの Store 層は直接外部送信を行わず、トランザクションコミット後にパブリッシャー（`publish_notification`）を呼び出す。
- **データモデル & マイグレーション v72**:
  - `notification_settings` (id=1 の単一所有者行): `web_push_enabled`, `line_enabled`, `web_push_action_required`, `web_push_failure`, `line_action_required`, `line_failure`。すべて初期値 0 (off)。
  - `web_push_subscriptions`: `subscription_id`, `endpoint`, `p256dh`, `auth`, `user_agent`, `status` (`active` | `inactive`), `created_at`, `updated_at`。
  - `endpoint`, `p256dh`, `auth` は機微情報としてログや通常 API レスポンス（一覧メタデータ）に出さない。
- **深いリンクと重複抑止**:
  - ディープリンク: `/hitl?run_id=...`, `/task-agent/:id`, `/workflows/runs/:id`, `/agents?session_id=...`, `/coding?session_id=...`, `/planner`。
  - URL に Bearer トークンや秘密情報は含めない。
  - Task/Workflow 配下の子 Run / Bridge Task は通知せず、親だけが通知する。
  - Agent/Coding の `ask_user` 質問は会話画面リンクを 1 通送信し、関連 HITL からの重複通知は抑止する。

### Amendment: ntfy チャネル追加（2026-12-05）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-05 |
| カテゴリ | 通知基盤・外部連携（ntfy） |
| 決定内容 | Web Push / LINE に加えて、ntfy（公開 ntfy.sh トピック）を第3の外部チャネルとして追加する。既存の Web Push / LINE の設定・購読・履歴は維持する。ntfy は `NTFY_TOPIC` を設定した場合だけ有効化でき、通知は JSON publish で1回だけ送る。 |

#### 背景

Web Push はブラウザや OS の通知許可・集中モードの影響で気づきにくいことがある。ntfy はスマホ・デスクトップの専用アプリで受信でき、Web UI を開いていなくても通知に気づきやすい。公開 ntfy.sh のトピックは実質的なパスワードであり、推測不能な長い名前を `.env` に設定する。トピックは API レスポンスやログに出さない。

#### 構造

- `notification_settings` に `ntfy_enabled`, `ntfy_action_required`, `ntfy_failure` を追加（v94）。
- `notification_inbox` に `ntfy_status`, `ntfy_status_at`, `ntfy_failure_reason` を追加（v94）。既存通知は `channel_not_available_at_creation` としてスキップ扱いにする。
- パブリッシャーは LINE → Web Push → ntfy の順に独立して試行し、1つでも受理されれば `delivered=true`。Web Push の早期 return を廃止し、Web Push が無効でも ntfy を試行する。
- ntfy は `NTFY_URL`（既定 `https://ntfy.sh`）の JSON publish を使い、要対応は priority 4 / `warning`、失敗は priority 3 / `rotating_light`。`OBSIDIAN_AI_HUB_WEB_URL` があれば `click` に深いリンクを付ける。
- `NTFY_TOKEN` は任意（自前 ntfy / 保護トピック用）。公開トピック運用では設定しない。

#### 代替案

- Web Push を ntfy に置換する: Web Push の購読・履歴・既存端末を失うため、追加方式を採用。
- 通知基盤を ntfy のみにする: LINE の既存運用を維持するため不採用。

#### 結果

- 3チャネルを同時に有効にすると同じ通知が重複して届く。ntfy の動作確認後に Web Push をオフにできる。
- ntfy.sh の公開トピックはメッセージが一定時間キャッシュされる。通知本文は短い要約に留め、詳細はアプリ内リンク先で確認する。
- 配信は従来どおりベストエフォート1回で、自動再送は行わない。

## クエリ関連の長期記憶注入と汎用 Retrieval 基盤

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-04 |
| カテゴリ | AIエージェント・長期記憶・検索基盤 |
| 決定内容 | エージェント向けの固定順（信頼度・安定性・新しさ）注入を廃止し、現在ターンのクエリに意味的に近い承認済みメモリだけを自動注入する。汎用 `retrieval` サブパッケージを新設し、初回コーパスは長期記憶のみとする。アプリDB内の `retrieval_documents` 検索カタログを正本、Chroma を派生索引とする。 |

### Context

エージェント会話のたびに信頼度順で無関係な記憶まで注入され、400 token 枠を消費していた。一方 Vault 検索用の `md-hybrid-search` は Markdown チャンク専用のハイブリッド索引であり、行単位のメモリの削除追従や承認・有効性の再検証とは責務が異なるため流用しない。

### Decision

- **正本と派生の分離**: `retrieval_documents(source_type, source_id, content_hash, model, indexed_at)` を SQLite に持ち、Chroma（専用パス・`retrieval_documents` collection・cosine）の候補はカタログのハッシュ・モデル指紋と正本の承認・有効性が一致した場合だけ返す。不一致・削除済みは一切注入／返却しない。
- **削除追随**: 承認・編集・重複解決・期限切れ・全件保存・単件／一括削除のすべてで、ベクトル操作を正本変更より先に行う。ベクトル失敗時は正本を変更せず失敗にし、DB失敗時は補償復元を試みる。埋め込み器が無い環境ではベクトル書込みを省略し語句検索へ縮退する（DB変更は継続）。
- **将来の Source Adapter 境界**: `SourceAdapter` 契約（`source_type`・索引文構築・索引可否・正本読込・妥当性再検証） behind に AI 会話・コーディング履歴を追加できる。各正本の削除・閲覧境界は追加する Adapter が守り、retrieval 層は正本行を削除しない。
- **注入方針**: `compile_agent_context(query)` は `injection_mode=always` を400 token枠へ先詰めし、残り枠に cosine `>= 0.45` の上位最大5件を類似度→信頼度→安定性→作成日時順で詰める。該当なしは注入しない。索引未構築・モデル変更・検索障害時は語句検索へフォールバックする。`always` は承認済みユーザースコープのみ設定可能。
- **再構築は手動のみ**: `--rebuild-retrieval-index` で初回／モデル変更後に再構築する。起動時・通常検索時の全件状態確認やバックフィルはしない。

### Alternatives

- Vault の `md-hybrid-search` へメモリ行を追加する: チャンク単位の FTS＋ベクトル混合と承認・期限の行管理が衝突し、削除追従の契約を別途作る必要があるため不採用。
- 固定順注入の維持＋クエリ関連の追加枠: 枠の二重消費と無関係注入が残るため不採用。

### Consequences

- エージェントはクエリ無関連の記憶を見なくなる（`always` 明示分を除く）。既存の `memory_search` 応答形式は維持するが、関連性判定はベクトル＋しきい値へ変わる（索引不可時は従来の語句一致）。
- 埋め込みモデルは Vault 検索と共通の設定（`config.yml` の `embedding.model`）を使い、モデル名を指紋として記録する。モデル変更後は `--rebuild-retrieval-index` が必要で、それまでの旧ベクトルは検索から除外される。
- `chromadb` を直接依存に追加した（従来は `md-hybrid-search` 経由の推移依存のみ）。

### 操作シナリオ契約（メモリ削除）

| 段階 | 正本／識別子 | 停止・失敗時 |
|---|---|---|
| メモリ削除 | `memories.memory_id` と `retrieval_documents(memory, id)` | Chroma削除に失敗したらメモリ削除を開始しない |
| DB反映 | 正本・カタログを同一SQLiteトランザクションで削除 | DB失敗時はChromaを復元試行し、残片はハッシュ照合で非公開 |
| 検索 | Chroma候補を正本の承認・有効性・ハッシュで再検証 | 不一致・削除済みは一切注入／返却しない |

- **契約**: 縦断テストは `tests/test_retrieval_memory.py`（承認→索引→会話用取得→削除→再検索で不在、upsert・更新・期限切れ・単件／一括削除・モデル指紋不一致、クエリ別選択・低類似度空・`always` 優先・語句フォールバック、API制約）。

## Multi-Vault v1 の導入と認可・設定・起動境界

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-06 |
| カテゴリ | Multi-Vault・設定・起動検証・AI認可境界 |
| 決定内容 | 単一 `VAULT_PATH` 設定を廃止し、`config.yml` 内の静的 Vault Registry (`vaults` および `primary_vault`) を唯一の Vault 構成とする。互換レイヤーは設けず旧設定は起動時検証で `failed` として拒否する。起動状態および失敗理由は `~/.config/obsidian-ai-hub/web_status.json` に保存し、`make status-web` を診断入口とする。Vault ごとの `ai_access` (`none` / `read` / `write`) を AI 操作の不可侵なサーバー側認可上限とし、`main` Vault への汎用 AI 書込みは拒否する。 |

### Context

個人運用の main Vault（一次情報・確定知識）に加えて、Hugo ブログ用 Vault や AI 作業用 Workspace Vault などの複数 Vault を検索・読取り・書込みの対象とする Multi-Vault 構成が求められていた。
一方で、旧単一 `VAULT_PATH` や動的 Vault 設定を許すと、AI による main Vault の意図しない改ざんや認可の曖昧化、起動時の不整合が発生するリスクがあった。

### Decision

- **静的 Vault Registry**: Vault 構成は `config.yml` 内の `vaults` (小文字 ID、絶対パス、表示名、`role`、`ai_access`) および `primary_vault` (インボックスや日次ノート等のフォルダ名定義) で直接定義し、`.env` に Vault パスは置かない。
- **破壊的な切り替えと非互換**: 旧 `VAULT_PATH` や旧 `vault:` 単数設定は互換レイヤーを設けず完全に廃止する。`main` Vault は必須かつ唯一の `role: primary` とする。重複パス・入れ子パス・存在しないディレクトリ・不正な `ai_access` 値は Web 起動時の検証で即座にエラーとする。
- **起動状態の可視化**: 起動状態 (`starting` / `ready` / `failed`) と具体的なエラー要約を `~/.config/obsidian-ai-hub/web_status.json` に保存し、`make status-web` で表示可能にする。
- **`ai_access` 認可上限**: `ai_access` は `none` / `read` / `write` の 3 値とし、LLM ツールを通じた操作に対してサーバー側で強制する。拒否の対象は**汎用**書込み（任意パス・ファイル全体・任意内容）であり、宛先が `main` かどうかは本質ではない。理由は、LLM が見た内容に引きずられて任意の場所を書き換える経路を残さないため。`blog` や `ai` Vault への直接書込みは無承認で許可する。`main` Vault でも、コード上で対象を固定したドメインフロー（日次処理や人物同期等）は維持する。加えて 2026-12-09、設定で固定した ToDo ノートの行編集に限り、`todo_add` / `todo_toggle` が追加・チェック切替だけを表現できることを条件に、有界な AI 書込みを許可する。許可は対象 Vault の `ai_access: write` とエージェント単位のツール選択（既定は空）で与え、ToDo 専用の config フラグは置かない。main の `write` は汎用書込みを解禁せず、この bounded 経路だけを解禁する。本文編集は HITL、削除は公開しない（`expected_text` と revision で取りこぼしを検出し、1クリックで戻せることを条件とする。詳細は仕様14章）。

### Consequences

- 設定エラー時は Web サーバーが起動せず、`make status-web` だけで障害原因を迅速に特定できる。
- AI 操作における Vault 境界がサーバー側で強制され、main Vault の意図しない上書きを防げる。
- 2026-12-09 追記: コードの `check_ai_write_access` は main を actor 基準で一律拒否しており、決定より厳しい。ToDo の例外を実装する際に、固定対象・操作種別（追加・切替のみ）・`ai_access: write` で判定する形へ変更し、コードと決定を一致させる。
- 旧設定形式を使用している環境は `config.yml` の手動移行が必要となる（非互換）。

### Alternatives

- 旧 `VAULT_PATH` を `main` Vault として自動フォールバックする互換レイヤーを設ける: 構成の不透明化や重複定義の温床となるため不採用。
- UI から動的に Vault の追加・削除・権限編集を行う: セキュリティ境界と設定の永続性を複雑化させるため v1 では非採用とし、`config.yml` の静的定義に絞る。

## 埋め込み生成をローカル専用サービスへ外部化（Web 常駐メモリ削減）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-11 |
| カテゴリ | アーキテクチャ・依存関係・検索基盤 |
| 決定内容 | Vault 検索と Retrieval 検索（長期記憶）の埋め込み計算を、Web プロセス内の sentence-transformers から、専用プロセスのローカル埋め込みサービス（`obsidian_ai_hub.embedding_server`、`POST /embed`）へ移す。モデルは `config.yml` の `embedding`（既定 `cl-nagoya/ruri-v3-310m`、768 次元、mean pooling）を両インデックスで共有し、モデル名を指紋として記録する。埋め込み失敗時は語句検索へ縮退し、長期記憶の書込みは失敗として正本を変更しない。 |

### 背景

Web プロセスの常駐メモリ（Activity Monitor の footprint）が約 1.78 GB に達し、そのうち約 1.04 GB が `IOAccelerator (graphics)`、すなわち MPS 上に読み込まれた SBERT 埋め込みモデルだった。RSS は 187 MB しかなく、実体はモデルの GPU 常駐分である。CLI バッチ（`--sync-vault` 等）も同じモデルをプロセスごとに読み込んでおり、常駐メモリと起動時間の両方を圧迫していた。

### 決定

- **外部化**: 埋め込みはループバックの専用サービスを HTTP で呼ぶ。Web プロセスと CLI は torch / transformers を import せず、モデルも保持しない。サービスは LaunchAgent（`make install-embedding` / `make restart-embedding`）として Web と独立に常駐する。
- **クライアント**: `obsidian_ai_hub.utils.http_embedding.HttpEmbedder` に HTTP・バッチ・接頭辞・正規化・エラー型を集約する。接続先はループバック以外への平文 HTTP を拒否する。
- **サービス**: モデル・次元・デバイスは `config.yml` の `embedding` を単一の情報源とし、`base_url` のホスト/ポートでのみ待ち受ける（ループバック以外は拒否）。次元不一致・利用不可デバイス・モデル未取得は起動失敗とし、自動ダウンロードや CPU への自動切替はしない。
- **共有モデルと指紋**: Vault 索引と Retrieval 索引は同じ `embedding.model` を使い、モデル名を索引の指紋として保存する。変更後は `--rebuild-vault` と `--rebuild-retrieval-index` が必要で、旧モデルのベクトルは検索に使わない（`ConfigMismatchError` / カタログ照合で除外）。
- **正規化**: クライアント側で L2 正規化する。Vault 索引は L2 距離で順位付けするため、正規化ベクトルは cosine 順位と一致する。Retrieval 索引は cosine 空間で `1 - distance` を類似度しきい値と比較するため、正規化によって両索引が同じ尺度になる。
- **失敗時の扱い**: 黙って別モデルへフォールバックしない。検索は語句検索へ縮退するが、長期記憶の書込みは `RetrievalSyncError` で中止し、正本を変更しない。
- **接頭辞**: ruri 系が期待する `クエリ: ` / `文章: ` を設定値として持つ。接頭辞を変えると検索結果が変わるため、変更はモデル変更と同じ再構築を伴う。
- **依存**: `sentence-transformers` を依存から外し、`transformers` をサービスの推論用に残す。Whisper（音声入力）は別系統のため現状維持とし、`main.py` は `obsidian_inbox_merge` を必要時のみ import する。

### 結果

- Web プロセスの実測 footprint は 1,777 MB から 150 MB に減り、起動も約 5 秒で ready になった（torch / whisper / transformers を import しないことをブロッカー付きで検証）。
- サービスは初回リクエストでモデルを読み込み、`idle_unload_seconds`（既定 900 秒）使われなければ解放する。使っていない間の常駐メモリはゼロに近く、次の検索・同期で 1〜2 秒かけて再ロードする。
- モデル変更や接頭辞変更のたびに全インデックスの再構築（Vault 全件 + 長期記憶）が必要になる。

### 代替案

- **Web プロセス内で sentence-transformers を維持**: 変更は最小だが、常駐メモリ 1 GB 超と CLI ごとの重複読み込みが残るため不採用。
- **Ollama の `kun432/cl-nagoya-ruri-large:337m` を使う**: 実装は最も簡単でメモリ削減も達成したが、Ollama のベクトルが HF の mean/CLS pooling のどちらとも一致せず（cos 約 0.8）、実ノート 40 件の簡易評価で top-1 が 23/40（旧モデル 38/40、HF mean pooling 31/40）まで低下した。Ollama レジストリに ruri-v3 系（ModernBERT）の GGUF がなく品質を戻せないため、専用サービス方式に切り替えた。
- **リモートの埋め込み API**: Vault 本文を外部へ送る恒常的な経路になるため不採用（設定してもループバック以外の平文 HTTP は拒否する）。

## 埋め込みサービスに OpenAI 互換の窓口を併設

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-11 |
| カテゴリ | アーキテクチャ・外部連携・検索基盤 |
| 決定内容 | ローカル埋め込みサービスに `POST /v1/embeddings` と `GET /v1/models` を追加する。内部契約 `POST /embed` は変更しない。`/v1/embeddings` は L2 正規化済みのベクトルを OpenAI のレスポンス形（`object` / `data[{object,index,embedding}]` / `model` / `usage`）で返し、タスク接頭辞は適用しない。要求されたモデル名は無視し、実際に使った `EMBEDDING_MODEL` を `model` として返す。認証なし・ループバック限定を維持する。 |

### 背景

同じ Mac 上で動く別のツールからも、この埋め込みモデルを使いたいという要求があった。既存の `POST /embed` は `{"model","input"}` → `{"embeddings":[[...]]}` という内部専用の形で、OpenAI SDK や互換クライアントからはそのまま呼べない。一方で、通信はすでに HTTP であり、独自なのはペイロードの形だけだった。

### 決定

- **契約の併設**: `/embed` は内部用として据え置き、OpenAI 互換の窓口を別ルートとして足す。同じ `EmbeddingModelHolder` を使い、差分を「正規化とレスポンス形」に閉じ込める。既存の索引・クライアント・再構築手順には影響しない。
- **接頭辞は呼び出し側の責務**: 外部ツールのベクトルは外部ツール自身のストアに置かれ、そのストア内で一貫していれば足りる。サーバーがモデル固有の接頭辞を焼き込むと、OpenAI 互換という看板の裏でモデル固有の意味論が漏れ出すため、`/v1/embeddings` はテキスト→ベクトルの純粋な関数に保つ。
- **正規化はサーバー側**: OpenAI 系の埋め込みは長さ 1 で返るのが通例で、cosine 類似度はノルム不変でもある。`/embed` は未正規化のまま（`HttpEmbedder` が正規化する）とし、両ルートの差分をテストで固定する。
- **モデル名は実名を返す**: 外部ツールは任意のモデル名を送り得るため完全一致検証は行わない。ただし `model` には設定値を返し、呼び出し側が指紋として記録できるようにする。これがないと `EMBEDDING_MODEL` 変更時に、外部ストアのベクトルと新規クエリのベクトルが黙って非互換になる。
- **未対応の指定は明示的に拒否**: `dimensions`（次元切り詰め）とトークン ID 配列の入力は 400 を返す。黙って無視すると、呼び出し側が誤った前提でベクトルを保存する。
- **境界は変えない**: ループバック限定・認証なしを維持する。このサービスは Vault を読まず、受け取ったテキストのベクトルを返すだけなので、待ち受けを広げても Vault の内容が外へ出るわけではない。変わるのは「認証なしの推論資源を誰が使えるか」という受信側の境界であり、他端末からの利用は認証・TLS・レート制御を伴う別の決定になる。Vault 本文が外へ出る経路は逆方向で、クライアントの `EMBEDDING_BASE_URL` をリモートに向けたとき（`validated_base_url` が守る範囲）に限られる。

### 結果

- 同じ Mac 上のツールは `base_url="http://127.0.0.1:8770/v1"` で OpenAI SDK からそのまま使える。既存の Vault 索引・retrieval 索引は再構築不要。
- 外部ストアの意味論（接頭辞・モデル追従）は呼び出し側の責務として明示される。こちらが面倒を見るのは「実際に使ったモデルを正直に返す」ことまで。

### 代替案

- **`/v1/embeddings` に一本化**: 契約が 1 つになり二重管理は消えるが、内部クライアントの変更とテストの広範な書き換えを伴い、得るものが少ないため不採用。
- **接頭辞をサーバー側で適用（既定は文書、`input_type` 拡張でクエリ）**: 呼び出し側の負担は減るが、モデル固有の意味論が互換 API に漏れ、外部ストアとの整合性の責任所在も曖昧になるため不採用。
- **完全互換（`dimensions`・トークン ID 入力・base64 まで）**: base64 は対応した。次元切り詰めとトークン ID 入力はモデル側の制約から提供できず、必要とする利用者が現れていないため実装しない。
- **ループバック外へ公開（LAN / tailnet）**: このサービス自体は Vault を読まないため、公開しても Vault 本文の漏えい経路にはならない。ただし認証なしの計算資源が他ホストから使える状態になり、モデルの常駐、平文通信、レート制御の設計が必要になるため、他端末からの需要が具体化するまで不採用。

## Vault 索引更新のプロセス間排他

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-11 |
| カテゴリ | アーキテクチャ・運用・検索基盤 |
| 決定内容 | Vault ごとの index.lock に対する非ブロッキング flock で、同一 Vault の sync と rebuild の並行更新を防ぐ。競合した sync はその Vault をスキップして成功扱いにし、競合した rebuild は索引に触れず失敗して最終的に非ゼロ終了する。別 Vault は従来どおり並行できる。検索の待機・排他は対象外とする。 |

### 背景

`--rebuild-vault` は全 Vault で 70 分程度かかる。その間も `make_embeddings` ジョブが毎時 `--sync-vault` を起動するため、同じ Vault の SQLite / Chroma / identity sidecar を 2 プロセスが同時に書き、索引を壊す・片方の結果を失う危険があった。更新は「読み取り専用の検索」と違い、プロセスをまたいだ排他が必須になる。

### 決定

- **単位**: Vault ID ごとの lock ファイル（`<base>/<vault_id>/index.lock`）。索引と同じディレクトリに置き、Vault 間は共有しない。
- **方式**: `flock(LOCK_EX | LOCK_NB)`。待たせず、競合は呼び出し側が「スキップ」か「失敗」に翻訳する。FD は `finally` で閉じ、異常終了時も OS が解放するため stale lock が残らない。
- **範囲**: 索引の構築から `sync()` / `rebuild()`、SQLite / Chroma 更新、identity sidecar 更新までを lock 内に含める。検索はロックしない（読み取りは現行どおり）。
- **挙動**: sync の競合は info ログを残して `skipped` に記録し、`sync_vaults()` の戻り値へ追加する。rebuild の競合はその Vault の失敗として記録し、既存契約どおり最後に非ゼロ終了する。sync-sync / rebuild-rebuild の重複にも同じ規則を適用する。
- **設定**: CLI フラグや設定キーは増やさない。ロックは常に有効。

### 結果

- 定期同期が再構築中の索引を壊さない。再構築中の同期は次回（1 時間後）に吸収される。
- 競合した rebuild は「何もせず失敗」するため、運用者は実行中ジョブを確認して再実行する。
- flock はローカルファイルシステム前提。索引をネットワークファイルシステムへ置く構成は対象外。

## ToDo の正本を Obsidian Markdown にする

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-09 |
| カテゴリ | アーキテクチャ・運用 / 期限なしタスク |
| 決定内容 | 期限のないタスクの正本を DB ではなく Obsidian Markdown とする。対象ファイルは `config.yml` の `todo.vault_id` / `todo.path` で指定し（既定は primary Vault の `moc/ToDo.md`）、AI Hub の `/todo` 画面は Markdown を毎回読み、ファイル全体の SHA-256（revision）と序数ペアで対象行を特定して外科的に書き込み、既存の `write_vault_file(actor="human")` で原子置換する。DB へは保存しない（将来の検索キャッシュは派生情報に限る）。AI ツール公開は段階分けし、読取、追加・チェック切替の直接書込み（対象 Vault が `ai_access: write` かつツール選択時のみ）、本文編集の HITL 提案とし、削除は公開しない計画とする。 |

### 背景

役割分担は、予定＝Apple Calendar、期限付きタスク＝Apple Reminders、期限なしタスク＝Obsidian の ToDo ページと既に決まっている。ToDo ページは「考える場所」として、セクション分類、`[[リンク]]`、`メモ` 節、サブ箇条書きを含む自由な Markdown で運用されている。

### 決定

- **Markdown が正本、DB は作らない**: DB を正本にして Markdown へ投影する方式は、Obsidian（モバイル含む）での自由編集と DB のどちらを正とするかという双方向同期・競合解決を持ち込み、数十件のタスクに対して過剰である。ファイル全体 SHA-256 の楽観的競合検出（不一致は 409・無書込み）で十分である。
- **識別子は序数ペア**: `section_ordinal:item_ordinal` を識別子とし、見出し名と本文は表示・照合用に限る。セクション判定は見出し内の部分一致（「完了」＝完了、「メモ」＝対象外、それ以外＝未完了）とし、戻し先は名前に依存せずファイル順の先頭未完了セクションとする。
- **書込み境界**: 対象は config（`todo.vault_id` / `todo.path`）で解決する1ファイルのみとし、既存の人間操作向け `write_vault_file` を再利用する。パス・Vault はクライアントから受け取らず、起動時に検証する。汎用 AI 書込みの拒否規則は維持し、例外は、`ai_access: write` の Vault にある固定対象を、追加/切替だけを表現するツールで書く場合に限る（ToDo 専用の config フラグは置かない。呼出側の actor 文字列やツール選択だけでも与えない）。AI ツールは読取、追加・チェック切替の直接書込み、本文編集の HITL 提案を公開し、削除は公開しない計画とする（詳細は仕様14章）。
- **AI 書込みの段階分け**: 公開可否は宛先が Vault かではなく、有界性と可逆性で決める。追加・チェック切替は1行の移動で1クリックで戻せ、revision と `expected_text` で二重適用を検出できるため直接可。本文編集は既存行の意味が静かに変わり、書いたのが LLM 自身のため revision 照合では検出できないため HITL。削除は不可逆のため人間操作のみ。
- **代替案**: DB 正本＋Markdown 投影（安定 ID・完了日・統計が付くが同期コストが高いため不採用。必要になった時点で、Markdown のみの正本を変更するかを別途判断する）、DB キャッシュのみの同期（正本が二重化するため不採用）。

詳細な操作シナリオ契約・API・画面仕様は [`docs/todo/specification.md`](../docs/todo/specification.md) を正とする。

## Notebook: 資料カタログと Vault 成果物を分離する

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-14 |
| カテゴリ | アーキテクチャ・AI エージェント・Vault・外部資料 |
| 決定内容 | テーマ／案件単位の Notebook を、Agent・会話・既存 Project とは別の第一級ドメインとして導入する。外部資料はアプリ側の再利用可能な Source カタログと application-owned cache／索引に置き、利用者作成の筋書き・メモ・成果物だけを Vault Markdown の正本にする。Agent は active Notebook の明示参照または限定検索でのみ資料を使い、資料群全体を会話へ自動注入しない。 |

### 背景

講演準備、個人研究、牧羊訪問では、複数の出版物、利用者の筋書き、何度かに分かれる短い会話を同じテーマで
扱いたい。Agent 単位または一つの長い chat session に資料を抱え込むと、会話履歴と資料の責務が混ざり、
コンテキスト上限、資料の再利用、出典、プライバシー境界を扱えない。

一方、外部出版物の本文を Vault へ複製すると、利用者が書いた知識と取得キャッシュが混在し、二重管理に
なる。既存の Vault 検索は Vault ID 単位であり、同じ Vault 内の別テーマを Notebook の資料境界として
隔離できない。Vault Explorer は閲覧できるが、Web 上で人間が安全に編集する一般的な Markdown editor も
まだない。

### 決定

- **Notebook を文脈の境界にする**: Notebook は資料 membership、Vault note link、Notebook chat を束ねる。
  既存 Project は生活・活動記録用の概念であり、Notebook の代わりに流用しない。Agent は振る舞いの設定、
  chat は短い作業単位のままとする。
- **Source と Vault の正本を分ける**: Source は provider 固有の安定 ID／正規 URL で同一性を持ち、複数
  Notebook から関連付けられる。取得済み本文は Vault ではない application-owned content store と索引に
  version／hash 付きで置く。Notebook から外しても Source、他の membership、Vault ノートを自動削除しない。
- **明示参照と限定 retrieval を併用する**: Vault ノートや特定の資料 Passage は利用者がそのターンに選んで
  参照できる。Agent の資料検索は trusted session の active Notebook、active membership、文脈ポリシーで
  サーバー側を固定し、LLM は Notebook ID や任意の Source ID を検索範囲として指定できない。資料本文は
  参照情報として扱い、tool result と UI に出典を残す。
- **Source Provider を型付き境界にする**: Agent 用の `custom:*` ツール出力を UI が直接解析しない。
  検索、正規化、全文取得を Source Provider adapter の型付き契約に分離し、JW 検索はその最初の adapter とする。
  本文取得は利用者の明示操作でだけ行い、Provider が許可した canonical key／URL からのみ取得する。
- **Vault 編集は人間の revision 照合保存にする**: Explorer と Notebook は共通 Markdown editor を使う。
  保存は `{vault_id, relative_path, expected_revision}` を検証して原子的に行い、外部編集との競合は 409・無書込みにする。
  これは人間操作の経路であり、既存の「AI の Vault 書込みは有界性と可逆性で許可する」方針を緩めない。

### 代替案

- **Vault フォルダと既存 `@` 参照だけで運用する**: 最小の変更で試せるが、資料の同一性、再利用、本文取得状態、
  Notebook 限定の検索、出典を構造化して扱えず、手動で会話へ全文を詰める問題が残るため不採用。
- **chat session を Notebook の正本にする**: 資料・成果物が会話履歴に埋没し、新しい会話を始めるたびに
  文脈を失うか履歴を肥大化させるため不採用。
- **外部資料本文も Vault に保存する**: Obsidian から読める利点はあるが、利用者作成物と取得キャッシュの
  二重管理、同期、削除、索引範囲の混在を招くため不採用。必要な引用は利用者が Vault ノートへ明示保存する。
- **既存の Vault 検索をそのまま Agent に渡す**: Vault 単位以上に絞れず、個人メモや別テーマの資料が
  混ざり得るため不採用。

### 結果

- 実装には Notebook／Source／representation／membership の SQLite migration、application-owned content store、
  Source Provider adapter、Agent runtime の trusted context、Vault editor の revision API が必要になる。
- external source fetch、選択 Passage の LLM 送信、Vault 書込みは不可逆操作として、それぞれ操作シナリオ契約と
  focused end-to-end backend test を持つ。資料の除外と Notebook archive は可逆な状態に留める。
- 詳細な段階、API、テスト、運用は [`docs/notebook/plan.md`](../docs/notebook/plan.md) を正とする。

### 追記（2026-12-19）: 資料の本文ビューアーと共通 Markdown エディター（CodeMirror 6・autosave）

- **資料の閲覧**: 登録済み資料の本文を左ペイン内でインライン展開して読めるようにする。対象は
  その Source の最新の ready な Representation で、ready な `full_text` は索引済み段落を
  位置ラベル付きで 20 件ずつ表示し、`excerpt` は保存済み抜粋、`reference` など本文なしは
  メタ情報と原典リンクのみを表示する。過去の旧版は切り替えない。段落カードから既存の `pins`
  API で固定・解除でき、固定は文脈ポリシーを自動変更しない。アーカイブ済み Notebook でも
  閲覧と既存固定の解除は許可し、新規固定は拒否する。本文取得は新しい読み取り専用 API
  （`GET /api/v1/notebooks/{notebook_id}/sources/{notebook_source_id}/content`）経由に限り、
  content store のパスを UI へ出さない。
- **共通エディター**: Vault ノートの共通 `VaultMarkdownEditor` を素の textarea から
  CodeMirror 6 の Markdown ソースエディターへ置き換える。Markdown のテキストを正本のまま扱い、
  構文ハイライト・行折り返し・Undo/Redo/検索・リテラルタブ入力（`Shift+Tab` でアウトデント、
  `Esc` 後 `Tab` でフォーカス離脱）・Markdown リスト継続（空項目の Enter で終了）を提供する。
  WYSIWYG エディター（Milkdown / TipTap 等）は、既存の front matter・revision 照合・
  下書き・競合処理との整合と依存規模の面で採用しない。
- **autosave**: 編集モード中は最後の入力から約 1.5 秒後、フォーカス離脱時、連続入力中は
  最大 10 秒間隔で、取得済み `revision` を `expected_revision` として保存する。保存成功後も
  編集モードを維持し、保存ボタンのラベルと有効/無効で状態（保存済み・保存中・未保存・
  上書き待ち）を示す。409/404/通信失敗では自動保存を停止して既存の競合・削除・再試行 UI を
  維持し、自動リトライしない。競合後に外部変更前の下書きを復元した状態
  （`overwriteNotice`）では、明示的な「上書きして保存」を押すまで自動保存しない。

### 追記（2026-12-15）: Source Provider を capability で拡張し、貼り付けテキストは専用 Provider にする

- **決定**: Source Provider の操作可否を `notebooks/providers/registry.py` の capability
  （search / fetch / registration / ingest）で宣言し、Web service・取得 job・UI は Provider 名を
  直接分岐させない。ユーザーが貼り付けたテキストは `manual` の空 URL として扱わず、専用の
  `pasted_text` Provider と ingest endpoint に分ける。identity は正規化しない UTF-8 本文の
  SHA-256、Representation は `ready` の `full_text` とし、既存の Passage・索引・明示参照を再利用する。
- **理由**: `manual` は URL を identity とし、題名・抜粋は表示情報にすぎない。空 URL を許すと
  題名や抜粋が同一性になり、題名変更・同名衝突・取得可否・UI 操作の意味が壊れる。貼り付けテキストは
  検索結果でも外部取得でもないユーザー入力資料なので、ingest を独立した capability にすると、
  ファイルアップロードや Web-Extract も同じ ingest / full_text 基盤へ段階的に追加できる。
- **代替案**: 既存の「URLを手入力して追加」で URL 空を許す案は、保存形式・検索対象・UI の分岐が
  Provider 内に漏れるため不採用。Vault ノートとして保存する案は、利用者作成物と外部資料キャッシュの
  正本分離（上記決定）に反するため不採用。
- **結果**: 既存 `sources` テーブルの `provider_kind` は CHECK 制約がないため migration 不要。
  `store.add_representation` は同期作成の `full_text`（ready）を許可する。ファイルアップロード
  （Phase C）は `uploaded_file` Provider として実装し、Web-Extract（Phase D）はロードマップとして
  [`docs/notebook/plan.md`](../docs/notebook/plan.md) と `docs/ai-agent/roadmap.md` に置く。
- **追記（2026-12-15）ファイル抽出の共通化**: ファイルからのテキスト抽出は Notebook に依存
  しない `obsidian_ai_hub.documents.extraction.extract_document(data, filename=..., media_type=...)`
  に置き、対応形式（TXT/MD/PDF/DOCX）・依存（`pypdfium2` / `python-docx`）・検証・上限・metadata
  を一か所に固定する。Notebook の `uploaded_file` ingest はこの関数を呼ぶだけにし、AI
  エージェント添付ファイルも同じ関数を再利用する。抽出はストレージ・ネットワークに触れない純粋
  処理とし、スキャン PDF は `ocr_required` で拒否する。
- **追記（2026-12-15）Web-Extract の共通 Tavily 層と登録＋自動取得**: `manual` URL 参照とは
  別に `web_extract` Provider を追加し、`POST /notebooks/{id}/sources/web-extract` の1操作で
  URL 登録・membership・pending Representation・fetch job を1 transaction で作成して自動取得
  する。既存 Agent `web_extract` ツールは `obsidian_ai_hub.web_extract` の型付き
  `extract_web_pages` / `normalize_web_url` を共有し、Notebook Provider が LangChain ツール出力
  を解析しない。外部送信は利用者の明示操作時のみ、URL は http(s)・非ローカル・credentials なし
  に限定する。取得 worker は `notebooks/fetch_worker.py` で queued job を処理し、成功後に
  `passages.index_representation` を呼ぶ。Tavily 失敗時は failed Representation を残し、旧
  ready 版は維持して既存 `/fetch` で再取得できる。これによりエージェント添付・Notebook の双方が
  同じ Tavily 依存・URL 規則・エラーコードを共有する。
