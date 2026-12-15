# Web AI エージェント 今後のロードマップ

v1（エージェント管理・会話・ツール境界）と、その後の UX 基盤（モバイル1ペイン、下書き保存、
入力欄2段化、ピン留め、横断検索、`/` コマンド、会話タイトル自動生成）は実装済み。
実装済み項目の詳細は `ai_wiki/10-Decisions-Web.md` / `ai_wiki/10-Decisions-Architecture.md` を正とする。

本書は**未実装の今後の候補**のみを扱う。実装の確約ではなく、目的・着手条件・依存関係を示す。
音声入力・読み上げの逐次化は [ストリーミング音声I/O ロードマップ](../voice/roadmap.md) に分離している。

## 未実装の候補

### 1. `@` でコンテキスト参照（Vault ファイル・Notebook 資料・人物・プロジェクト）

- **状態**: Vault ファイル参照と Notebook 資料参照は実装済み。Vault ファイルは
  `@` と `+` メニューの共通ピッカーから `.md` を最大5件までチップ選択し、サーバー側で本文を
  毎ターン注入する（[ADR](../adr/agent-vault-context-refs.md)）。Notebook 資料は Notebook セッションの
  `+` メニューから明示参照でき、Vault ファイル参照と合算で最大5件（[Notebook 計画](../notebook/plan.md)）。
  残りは人物・プロジェクト参照（未着手）。
- **背景**: 現在は「Vault の〇〇ノートを見て」と自然文で頼むしかなく、LLM が見落としやすい。
- ~~**案**: `@` で autocomplete を開き、`@vault:相対パス` / `@person:人物名` / `@project:プロジェクト名`
  のプレースホルダを挿入する。LLM には通常テキストとして渡し、実体はツールで参照させる。~~
  → 実装ではプレースホルダ方式を採らず、チップ選択＋サーバー側本文注入とした（理由は ADR）。
- **依存・着手条件**: 検索ソースとして既存 `/api/v1/vault-search`・`/api/v1/people` を再利用する。
  プロジェクト一覧 API が無ければ新設が必要（要確認）。`/` コマンドパレットの実装パターンを踏襲できる。
- **見込**: 2-3 日。読取り専用 UI で低リスク。

### 2. LLM が参照した外部情報へのリンク表示

- **状態**: Notebook の資料検索ツール（`notebook_search_sources`）は結果に構造化された
  `sources[]` を返し、runtime が tool trace と SSE に載せ、回答の出典カードとして表示する
  （再読込後も tool trace から復元）。汎用の `memory_search` / `vault_search` / `web_search` の
  結果へのリンク表示は未着手。
- **背景**: `memory_search` / `vault_search` / `web_search` の結果を「LLM がこの情報を見て答えた」と
  UI で示したい。透明性・信頼性の向上。
- **案**: runtime が `tool_call_end` に `metadata`（source_paths / memory_ids / urls）を付与し、
  フロントが該当ツール結果に `Source:` リンクを描画する。
- **依存・着手条件**: 検索結果には既に `metadata` が含まれるため、抽出と描画の追加が主。SSE 契約の
  後方互換な拡張として実装できる。
- **見込**: ~2 日。読取り・UI のみ。

### 3. 会話履歴の要約と Vault 保存

- **背景**: 長くなったセッションを要約して Vault に残したい。既存のデイリーサマリー（1 日粒度）とは
  粒度が異なり（1 セッション）、共存価値はある。
- **案**: `POST /api/v1/agent-sessions/{id}/summarize-to-vault` で LLM 要約 → Vault ノートへ書出し。
- **依存・着手条件**: 自動書出しか HITL 確認かを先に決める（Vault への書込みを伴うため、既存 HITL /
  `vault_write_file` の承認方針との整合が必要）。Notebook の会話では自動保存を初期版の対象外とし、
  必要な成果は利用者がコピーして保存する。明示確認付きの保存は Notebook 計画の将来候補
  （[Notebook 計画](../notebook/plan.md)）として個別に検討する。
- **見込**: 2-3 日。

### 4. 書込み提案のチャット内編集と、承認後の会話自動再開

- **背景**: 予定・リマインダーの提案は現在 HITL 画面での承認のみ。会話内で編集・承認し、承認後に
  同じ会話を再開できると導線が短くなる。
- **依存・着手条件**: 既存の書込み提案 HITL と `ask_user` の会話再開機構を接続する設計が必要。
  外部書込みの承認境界は既存 Plan / HITL を維持する。

### 5. 予定・リマインダーの更新・削除・完了

- **背景**: エージェントのカレンダー/リマインダーツールは read と create proposal のみ。
- **依存・着手条件**: 更新・削除・完了には安定した対象識別子と HITL 承認設計が前提
  （`ai_wiki/10-Decisions-Architecture.md`「既存の `add_calendar_event` / `add_reminder` は作成専用…」）。

### 6. ユーザー定義の外部ツール／MCP

- **背景**: エージェントのツールを外部サービスへ広げたい。
- **依存・着手条件**: 権限・監査・ネットワーク境界を別途設計してから導入する。Python プラグイン機構
  （`ai_wiki/10-Decisions-Architecture.md`）は実装済みだが MCP は未対応。

## Notebook 関連の今後の候補

Notebook の初期版（[Notebook 実装計画](../notebook/plan.md)）では、次の機能を意図的に対象外として
おり、利用者の実例を見てから個別に検討します。

- **貼り付けテキスト**: 実装済み（Provider `pasted_text`。本文を SHA-256 の内容アドレスで保存し、
  `full_text` として明示参照・Notebook 限定検索に使う）。
- **ファイルアップロード（Phase C）**: 実装済み（Provider `uploaded_file`。TXT/MD/PDF/DOCX を
  対応）。テキスト抽出は Notebook 非依存の共通モジュール
  `obsidian_ai_hub.documents.extraction.extract_document` にあり、AI エージェント会話の添付
  ファイル（TXT/MD/PDF/DOCX）も同じ依存・検証・上限・metadata 契約を再利用する（画像は従来どおり
  マルチモーダル添付）。スキャン PDF の OCR は
  未対応（`ocr_required` で拒否）。詳細は
  [Notebook 実装計画](../notebook/plan.md#追加拡張--source-種別とユーザー入力資料)。
- **Web-Extract（Phase D）**: 実装済み（Provider `web_extract`）。URL 登録と最初の全文取得
  job を1操作・1 transaction で作成し、既存 Agent `web_extract` ツールと共通の型付き Tavily
  クライアント（`obsidian_ai_hub.web_extract`）を使う。取得結果は既存の `full_text`・Passage・
  索引パイプラインを再利用し、失敗時は旧 ready 版を維持して再取得可能。詳細は
  [Notebook 実装計画](../notebook/plan.md#追加拡張--source-種別とユーザー入力資料)。
- **引用を Vault ノートへ挿入する補助**: 出典付きの引用を人間が確認してノートへ保存する導線。
  Agent による Vault 本文の直接編集は緩めない。
- **明示確認付きの会話要約保存**: 会話内容を自動で Vault へ書き出さず、利用者が確認した要約だけを
  ノートへ保存する。既存の HITL / Vault 書込み境界と整合させる。
- **Notebook・Source の完全削除とキャッシュ清掃**: 参照関係・履歴・復元手順を設計してから追加する。
  初期版はアーカイブと関連解除のみで、本文キャッシュは自動削除しない。

## 注記

- 決定的な実装判断は `ai_wiki/10-Decisions-Web.md`（Web）/
  `ai_wiki/10-Decisions-Architecture.md`（バックエンド）に ADR として記録する（AGENTS.md 準拠）。
- フロントエンドは Vitest、バックエンドは `uv run pytest tests/` で検証する。ブラウザ E2E は追加しない。
