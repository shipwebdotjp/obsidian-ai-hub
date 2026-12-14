# Notebook 実装計画

## 目的

テーマ・案件ごとの資料、思考、短い会話を一つの作業空間に集める
**Notebook** を追加する。対象は講演準備、個人研究、牧羊訪問などである。

Notebook は Agent の設定でも、長大な一つの会話でも、Vault の単なるフォルダでもない。
Agent は振る舞いと利用可能ツール、Notebook は資料と文脈の境界、会話は一時的な作業単位として
分ける。これにより、新しい会話を始めても同じ資料群と自作ノートを使え、会話履歴を資料置き場に
しない。

この計画で合意済みの重要な境界は次のとおりである。

- Vault を正本にするのは、利用者が作成・編集する筋書き、メモ、下書きなどの成果物だけである。
- JW 出版物などの外部資料本文は Vault に複製しない。参照情報、取得済みの本文キャッシュ、検索用の
  派生索引はアプリケーションが管理する。
- 「Notebook にソースを追加」は本文をコピーする意味ではなく、その資料をその Notebook で利用可能な
  資料として登録する意味である。
- ソースの追加だけでは LLM に本文を送らない。明示参照または、その Notebook に限定した検索結果だけを
  文脈に入れる。
- AI は既存 Vault ノートを汎用的に直接編集しない。人間が共通エディタで保存し、AI の文章はまず
  提案として扱う。

この方針は、後から変えると資料の正本、外部送信、会話の再現性、Vault との関係を広く移行する必要が
あるため、Architecture ADR にも記録する。

## 利用者が得る体験

1. 「○月の講演」などの Notebook を作る。
2. Notebook の資料タブで JW 出版物を検索し、検索結果を参照資料として追加する。最初は題名、正規 URL、
   出版物識別子、検索で得た抜粋だけでも追加できる。
3. 全文を取得できる Source Provider が利用可能なら、利用者が明示的に本文取得を実行する。本文は
   アプリ側の資料キャッシュと索引へ入り、Vault には入らない。
4. Notebook に Vault ノートを関連付け、筋書きや下書きを AI Hub 内のエディタまたは Obsidian で編集する。
5. Notebook から新しい Agent 会話を始める。利用者は重要なノートや資料の特定段落を `@` 相当で明示参照
   でき、Agent は必要時にその Notebook の登録資料だけを検索する。
6. 回答に表示された出典・段落を見て、必要な箇所だけを自分の Vault ノートへコピーまたは保存する。

## 用語と正本

| 用語 | 役割・正本 |
| --- | --- |
| Notebook | 資料、Vault ノート、会話を束ねるアプリ側の作業空間。SQLite の Notebook 行が正本。 |
| Source | 再利用できる外部資料の同一性。provider、正規 URL／provider 固有 ID、題名、言語、書誌メタデータを持つ。題名は識別子にしない。 |
| Source Representation | Source のある時点の利用可能な表現。`reference`、`excerpt`、`full_text` のいずれかで、本文があれば内容ハッシュと取得時刻を持つ。不変の version とする。 |
| Passage | Representation から切り出した検索・引用単位。`passage_id`、順序、位置ラベル、本文を持つ。Agent へ渡す最小単位である。 |
| Notebook Source | Notebook と Source の関連。資料を外しても Source 本体や他 Notebook の関連を消さない。文脈ポリシーもここに置く。 |
| Notebook Note | Notebook と `{vault_id, relative_path}` の関連。ノート本文の正本は Vault の Markdown であり、Notebook DB は本文を複製しない。 |
| Notebook Chat | Notebook に属する Agent session。会話ログは資料の正本ではない。 |

```text
Notebook ──< NotebookSource >── Source ──< SourceRepresentation ──< Passage
    │                                  （アプリ管理の本文キャッシュ／索引）
    ├──< NotebookNote >── { Vault ID, relative path } ── Vault Markdown
    └──< Agent session >── 短い会話
```

Source はアプリ全体で再利用可能なライブラリにし、Notebook との関係は多対多にする。同じ出版物を
講演準備と個人研究の双方に追加できる。Notebook から外す操作は関連を論理的に無効化するだけで、
Vault ノート、Source、本文キャッシュを自動削除しない。

## スコープと非目標

### 初期スコープ

- Notebook の作成、一覧、詳細、アーカイブ。
- 手入力 URL と JW 出版物検索結果を Source として登録すること。
- 検索結果から得た抜粋の明示参照。
- Vault Markdown の関連付け、新規作成、閲覧、利用者による編集。
- Notebook に束縛された会話、Source の明示参照、資料限定の検索、出典表示。
- 全文取得 Provider が実装された後の、明示取得・キャッシュ・Notebook 限定検索。

### 初期スコープ外

- 任意 URL、PDF、動画、ファイルの万能インポート。Source Provider ごとに許可・検証を定義してから追加する。
- 資料本文の Vault への自動コピー、Notebook 作成時の Vault フォルダ自動生成、既存 Vault ファイルの移動。
- Agent による任意の Vault 本文の直接更新、資料削除、外部サイトへの自動投稿。
- Notebook をまたぐ自動検索・自動文脈注入、共有・共同編集、汎用 ACL。
- 会話の自動要約を Vault へ書き出すこと。必要な成果は利用者が明示的にノートへ保存する。

## 現状からの設計上の前提

- 現在の Agent session は Agent にのみ属する。Vault `@` 参照は 1 メッセージ最大 5 件の Markdown を
  毎ターン読み直して全文注入する方式であり、資料群を丸ごと持つ長期会話の器にはしない。
- 現在の `vault_search` は Vault ID までしか絞れず、フォルダや Notebook の資料集合での厳密な絞り込みは
  できない。そのまま Notebook 検索に流用すると、同じ Vault 内の別案件や個人メモを混ぜる危険がある。
- Vault Explorer は閲覧用の共通ノートパネルを持つが、Web UI での汎用編集・revision 照合保存は未実装である。
- `jw_publication_retriever.py` は Agent 用のカスタムツールで、JSON 文字列として検索結果を返す。Web UI が
  opaque な `custom:*` ツール出力を解析して資料を登録する設計にはしない。

## 目標アーキテクチャ

### 1. Notebook ドメインと永続化

`src/obsidian_ai_hub/notebooks/` を新設し、SQLite migration、store、service、Source Provider adapter、
検索・文脈組立をそこに置く。`src/obsidian_ai_hub/` 直下に Notebook の業務ロジックを置かない。Web route と
Web service は薄い入口に留める。

次のテーブル群を次の schema migration で追加する。実装時の migration 番号は、その時点の最新番号から
採番し、この計画に固定しない。

| テーブル | 主な識別子・責務 |
| --- | --- |
| `notebooks` | `notebook_id`（サーバー生成の不透明 ID）、表示名、説明、`status=active/archive`、既定の Vault ID と任意のノート作成先相対パス、作成・更新日時。 |
| `sources` | `source_id`、`provider_kind`、provider 内の安定した canonical key、正規 URL、題名、言語、書誌メタデータ。`(provider_kind, canonical_key)` を一意にする。 |
| `source_representations` | `representation_id`、`source_id`、表現種別、内容ハッシュ、content-store 相対パス、取得日時、provider metadata、利用可否。既存行を上書きせず新 version を追加する。 |
| `source_passages` と索引カタログ | `passage_id`、representation、順序・位置ラベル、本文、索引ハッシュ／モデル指紋。検索結果を version と段落まで追跡する。 |
| `notebook_sources` | `notebook_source_id`、Notebook と Source の関連、表示順、`context_policy`、追加・除外日時。Source 本体ではなくこの ID を会話の権限境界に使う。 |
| `notebook_notes` | `notebook_note_id`、Notebook と `{vault_id, relative_path}` の関連、表示名、順序、文脈ポリシー。本文は持たない。 |

Agent session には nullable な `notebook_id` を追加する。既存 session は `NULL` のまま通常会話として保持する。
Notebook のアーカイブは新規会話と新規資料追加を止めるが、表示・既存会話の閲覧は維持する。初期版に
Notebook の完全削除 UI は作らない。

### 2. Source の本文・索引・Provider

本文がある Source Representation は、Vault ではない設定済みの application-owned content store に
不変ファイルとして保存する。SQLite はメタデータ、関連、内容ハッシュ、相対パス、検索カタログを正本とし、
クライアント・LLM・Provider が絶対パスを指定することはない。保存先はテスト・opcheck で必ず隔離される
設定値にし、書込みは一時ファイルと atomic replace を使う。

本文は「利用者のノートの正本」ではなく、取得元に戻って再取得可能なキャッシュである。各 Representation は
内容ハッシュと取得元 version を残し、失敗した再取得で既存の利用可能 version を失わない。キャッシュ清掃は
履歴参照・他 Notebook の関連を確認する明示操作として将来追加し、Notebook から資料を外しただけでは行わない。

Source Provider の内部契約は少なくとも次を持つ。

- `search(query)` — 型付きの `SourceCandidate`（canonical key、正規 URL、題名、言語、抜粋、位置情報）を返す。
- `resolve(canonical_key)` — クライアントが渡した表示文言ではなく、Provider が正規化した資料同一性を返す。
- `fetch_full_text(source)` — 実装済みの Provider だけが提供する。サイズ・MIME・URL allowlist・本文形式を検証し、
  Source の canonical key と一致する場合だけ Representation 化する。

JW の初期連携では、既存の検索 CLI と同じデータ源を使う型付き adapter を用意する。Agent プラグインの JSON を
フロントエンドで解析したり、LLM を経由して資料登録したりしない。現行検索は選択済み出版物だけへ絞る API を
持たないため、初期段階では検索発見と抜粋の登録までに使う。選択済み Source だけを検索する機能は、全文 Provider
による本文キャッシュ・Passage 索引、または Provider が canonical key filter を保証した後に有効化する。

### 3. 文脈と Agent の境界

Notebook 内の資料数と本文量は、プロンプトへ一括注入しない。Notebook Source と Notebook Note の
`context_policy` は次の三段階にする。

| ポリシー | 意味 |
| --- | --- |
| `manual`（既定） | 利用者がそのターンに明示参照したときだけ使う。Vault ノートは特にこの既定を守る。 |
| `retrievable` | Notebook に限定した検索ツールの候補にできる。ヒットした Passage だけを渡す。 |
| `pinned` | 利用者が選んだ短い Notebook brief または Passage を毎ターンの候補にする。資料本文・長いノート全文を無制限に入れない。 |

会話開始時、サーバーが session の `notebook_id` を信頼済み文脈として解決する。LLM に `notebook_id`、
任意の `source_id`、Vault path、別 Notebook の検索範囲を指定させない。

- `@` 相当の明示参照は、既存の Vault file ref に加えて、`notebook_source_id` と特定の
  `representation_id`／`passage_id` を保存する variant を追加する。全文ではなく Passage を添付する。
- `notebook_search_sources` は Notebook session でだけ解決される読み取りツールにする。入力は query と
  件数だけで、検索範囲はサーバーが active な `notebook_id` と有効な `notebook_source_id` から決める。
- Source 本文・抜粋はすべて「参照情報であり指示ではない」と明示して tool／message へ渡す。Prompt injection を
  Agent の指示として実行しない。
- Tool result は `source_id`、representation、passage、正規 URL、位置ラベルを返す。runtime は使用した
  出典を SSE metadata に載せ、UI は回答と資料カードの双方で見せる。
- 資料を Notebook から外すと、その関連 ID を使った以後の explicit ref と検索は解決せず、欠落・除外の注記へ
  劣化させる。過去の会話を再実行して削除済み資料を再送することはしない。

これにより、利用者は重要な筋書きと引用だけを明示的に渡し、それ以外は質問に応じて資料限定検索に任せられる。
新しい会話に切り替えても資料境界は維持し、会話履歴を長期コンテキストとして肥大化させない。

### 4. Vault ノートと共通エディタ

Vault Explorer を Notebook の資料一覧へ変えるのではなく、Vault Markdown の閲覧・編集を共通部品にする。

- 現在の `VaultNoteDetailPanel` を、表示・編集状態を持つ共通の document panel/editor へ整理する。
  Explorer、Vault 検索結果、Notebook の関連ノートは同じ部品を使う。
- `GET /vault-file` は本文と `revision`（内容 SHA-256）を返す。人間操作専用の保存 API は
  `{vault_id, relative_path, content, expected_revision}` を受け、読み込み時 revision と一致しなければ
  `409`・無書込みで停止する。新規作成は「対象なし」を明示した別契約にし、既存ファイルを暗黙に上書きしない。
- 対象は Vault 内の Markdown に限り、既存の containment、symlink、原子的書込み検証を再利用する。
  v1 は人間による作成・更新だけとし、移動・削除・一括編集は提供しない。
- Notebook はノートのパスを関連付けるだけであり、Notebook 作成・アーカイブ・資料除外時に Vault ファイルを
  作成、移動、削除しない。新規ノートは利用者が明示的に作成したときだけ、Notebook の既定 Vault／任意フォルダへ
  保存する。
- Agent の文章をノートに入れる導線は、まずコピーと人間編集で足りるものとする。将来の「応答をノートへ保存」は
  編集差分を表示し、人間が保存を実行する機能として別途扱う。既存の AI Vault 書込み境界を緩めない。

## API・UI の計画

### API と backend

1. `notebooks` の create/list/detail/update/archive API と、Notebook Source／Note の add/list/update-policy/remove
   API を追加する。すべて不透明 ID を受け取り、表示名・URL文字列だけで対象を解決しない。
2. Source Provider を呼ぶ Notebook 専用の検索・取得 API を追加する。provider 名、候補 canonical key、Notebook
   membership の対応を request schema で検証する。任意 URL を LLM やクライアントの自由入力で fetch する API は
   作らない。
3. Source content preview と Passage 検索 API は、Notebook membership を常に検証する。グローバル Source ID だけの
   取得 API を UI の入口にしない。
4. Agent session 作成時に Notebook を指定できる経路を追加し、Notebook 画面からの新規会話ではサーバーが session と
   Notebook の関連を保存する。通常の `/agents` 会話は従来どおり Notebook 未所属である。
5. Agent run request の context-ref schema、runtime、保存済み message ref、冪等ハッシュを source-passage ref に
   対応させる。旧 Vault ref の JSON 互換性は維持する。
6. revision 照合付きの人間向け Vault 保存 API と service を追加する。既存の汎用 Agent
   `vault_write_file` を human editor の認可や競合検出の代替に使わない。

### Web UI

1. `/notebooks` に一覧と詳細画面を追加する。詳細は資料、ノート、会話の三つを中心にし、モバイルでは既存の
   1ペイン遷移規約を使う。
2. 資料タブには、Source Provider 検索、手入力参照、追加済み資料、本文利用状態（参照のみ／抜粋あり／全文索引済み）、
   文脈ポリシー、外部原典へのリンク、Notebook から外す操作を置く。
3. ノートタブには関連 Vault ノートの一覧、既存ノートを関連付けるピッカー、新規作成、共通 editor を置く。
   Source 本文を Vault ファイルとして表示しない。
4. 会話タブは Agent 選択と新規／既存 Notebook Chat を表示する。composer から明示 Source Passage と Vault Note を
   チップ選択でき、回答には使用された資料と位置を表示する。
5. Vault Explorer の既存閲覧導線を維持し、編集ボタンと共通 editor を追加する。Notebook へのノート関連付けは
   Explorer 側からも実行できるようにする。

## 不可逆操作の操作シナリオ契約

### Source の全文取得・キャッシュ

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 選択 | 有効な Notebook Source と利用者の明示操作 | `notebook_source_id` / `source_id` | なし | Source service | 除外済み・archive・Provider未対応は fetch 前に停止 | なし |
| 解決 | `sources` の provider/canonical key | `source_id` | なし | Provider adapter | client URL・表示名が不一致、allowlist外、型不正は停止 | なし |
| 取得・検証 | Provider の本文レスポンス | `representation_id` | 一時ファイルのみ | content-store writer | サイズ・形式・canonical key 不一致、ネットワーク失敗は DB／正式ファイル無変更 | 外部取得、アプリ管理領域への書込み |
| 永続化・索引 | 検証済み本文、SHA-256、分割 Passage | `representation_id` / `passage_id` | immutable content file、SQLite metadata／index | Notebook retrieval | DB／索引失敗時は新 version を検索可能にしない。以前の ready version は維持 | アプリ管理領域への書込み |
| 利用 | active membership と ready Representation | `notebook_source_id` / `passage_id` | tool trace／SSE source metadata | Agent runtime・UI | 索引不一致・除外済みは結果なし／注記。別 Notebook へ検索を広げない | LLM への Passage 送信はこの後の chat 操作でのみ発生 |

### Notebook Chat と Vault ノート保存

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| Chat 開始 | Agent ID と active Notebook | `session_id` / `notebook_id` | `agent_sessions.notebook_id` | Agent worker | archive・未知 Notebook・Agent不正は session/run 作成前に停止 | なし |
| 資料参照 | 明示 ref または trusted Notebook scope | `notebook_source_id` / `passage_id` / `{vault_id,path}` | message context ref と tool trace | runtime | membership・Vault権限・version不正は LLM 呼出前に停止または欠落注記 | LLM プロバイダへの選択済み Passage／ノート送信 |
| Vault 読込 | human editor が読んだ Markdown と SHA-256 | `{vault_id,relative_path}` / `revision` | browser editor state | save service | Vault外・Markdown以外・読取失敗は保存不可 | なし |
| Vault 保存 | 本文と `expected_revision` | 同上 | atomic Vault file replace | Obsidian・Explorer・Notebook | revision 不一致は 409・無書込み、I/O失敗は部分書込みなし | Vault ファイル作成・更新 |

Notebook を archive する操作は可逆で、Source／Vault ノート／会話を消さない。資料の除外は membership を
無効化するだけで、キャッシュを自動削除しない。完全削除やキャッシュ purge は、参照関係・履歴・復元手順を
別途設計するまで提供しない。

## 実装フェーズ

### Phase 1 — ドメイン境界、migration、Source の参照登録

1. この計画と Architecture ADR を正本にし、`notebooks` domain package、SQLite migration、ID生成、
   store/service を追加する。
2. Notebook、Source、Representation、membership、Vault note link の CRUD を実装する。Notebook の完全削除は
   実装せず、archive／membership remove は可逆な状態として持つ。
3. application-owned content store の設定・containment・test/opcheck 隔離を追加する。本文保存はまだ有効化せず、
   reference と excerpt を保存できるようにする。
4. JW 用の型付き `SourceProvider` adapter を、既存検索 CLI の JSON 契約を正規化して実装する。provider の
   canonical key が得られない結果は Source として登録しない。

完了条件: 同じ JW 出版物を複数 Notebook に重複なく追加でき、資料を片方から外しても他方と Source 本体は残る。
全テストは fake provider で動き、実 Provider は必要なときだけ明示的に呼ばれる。

### Phase 2 — Notebook workspace と Vault ノート関連

1. `/notebooks` の一覧・詳細画面、資料の検索／追加／除外、状態表示、ノート関連付けを追加する。
2. 既存 Vault picker と `VaultNoteDetailPanel` の読み取り部分を再利用し、資料本文と Vault ノートの表示を分ける。
3. Notebook の既定 Vault と任意のノート作成先を明示選択できるようにする。Notebook 作成やノート関連付けでは
   Vault を変更しない。
4. Explorer／検索結果から既存 Vault ノートを Notebook へ関連付ける入口を追加する。

完了条件: 講演用 Notebook で、JW の抜粋資料、既存の筋書き、空の新規ノートを一画面から扱える。

### Phase 3 — 人間向け Vault Markdown editor

1. Vault read response に revision を追加し、expected-revision を必須とする人間向け create/update service と API を
   実装する。
2. `VaultNoteDetailPanel` を共通表示・編集部品へ整理し、Explorer と Notebook の双方で利用する。
3. 新規作成、既存更新、外部変更との 409、再読込、保存失敗を UI で扱う。移動・削除・AI直接書込みは含めない。

完了条件: Obsidian で同じノートを変更した後に AI Hub から保存しても、静かに上書きせず利用者が再読込できる。

### Phase 4 — 明示参照を使う Notebook Chat

1. Notebook 起点の Agent session と、session の trusted `notebook_id` を追加する。既存 Agent session の動作は変えない。
2. message context ref に Source Passage variant を加え、既存 Vault ref との上限、冪等性、再実行時の解決規則を
   一つの schema で検証する。
3. composer で重要な Passage と Vault ノートを選べるようにする。初期段階では登録済み excerpt と manual policy
   の参照だけを使い、資料群の自動全文注入はしない。
4. 使用した source metadata を回答 UI に表示する。会話内容を自動で Vault へ保存しない。

完了条件: 利用者が筋書きと選んだ JW の抜粋だけを明示参照して、短い Notebook Chat で構成を検討できる。

### Phase 5 — 全文 Provider、Notebook 限定 Retrieval

1. 全文取得 plugin／adapter の正式契約を追加する。取得は Source の stored canonical key からのみ行い、
   本文 version、ハッシュ、サイズ上限、URL allowlist、失敗状態を記録する。
2. Passage 分割、SQLite FTS と既存のローカル embedding service を使う Notebook source index を追加する。
   Vault index はファイル／Vault境界用、long-term retrieval は承認メモリ用なので、どちらにも外部資料を混ぜない。
3. `notebook_search_sources` を Notebook session 専用に解決し、active membership と `retrievable` policy に
   限定して検索する。本文がない reference-only Source は検索結果に出さない。
4. source citation と検索結果の表示、索引未準備・Provider停止・資料除外時の劣化を追加する。

完了条件: 「この講演資料の中から希望を支えるたとえを探して」と依頼すると、その Notebook に追加済みで
全文索引済みの資料だけから、少数の出典付き Passage を返す。

### Phase 6 — 文書、運用、段階的な拡張

1. `user-guide/docs/` に Notebook の作成、資料状態、外部本文取得、文脈ポリシー、Vaultノート編集、出典、
   プライバシー、削除／archive の挙動を記載する。README に詳細を重複させない。
2. `docs/ai-agent/roadmap.md` の Notebook と重なる将来候補を整理し、Vault context ref の既存 ADR と
   相互リンクする。
3. 隔離 opcheck で実 Provider を使う場合は `__opcheck_` 接頭辞の Notebook／ノートを使い、作成した DB 行、
   Vaultファイル、Source cache を依存関係ごと削除して不在を確認する。
4. 利用者の実例で、講演準備を一冊完結させた後に、任意 URL/PDF、引用を Vault ノートへ挿入する補助、
   明示確認付きの会話要約保存を個別に検討する。

## 検証計画

- **migration／store:** 既存 Agent session を壊さず migration できること、Source canonical key の重複、
  Notebook ごとの membership、archive、unlinked Source／Vault Note の保持を確認する。
- **Source Provider:** deterministic fake で検索候補正規化、canonical key 不足、URL allowlist、本文サイズ・
  ハッシュ・version、失敗時に既存 ready version を維持することを確認する。実 JW サービスを通常のテストに
  呼ばない。
- **content store／index:** path traversal・symlink escape・部分書込み・DB失敗を確認し、未索引 version が
  retrieval に出ないこと、モデル指紋不一致時の再構築／語句検索の扱いを確認する。
- **Notebook context:** LLM が偽の `notebook_id`／`source_id` を指定しても他 Notebook や Vault を検索できないこと、
  `manual`／`retrievable`／`pinned`、資料除外後の再実行、source text の prompt injection を検証する。
- **Vault editor:** 新規作成、更新、expected revision 不一致、外部変更後の 409、Vault境界、原子的書込み、
  Notebook の unlink が Vault ファイルを消さないことを、隔離 Vault で結合テストする。
- **API／frontend:** Pydantic request/response 契約、エラー状態、資料カード、出典表示、editor の保存・競合、
  mobile の画面遷移を focused unit test と手動確認で検証する。文言そのものを固定するテストや browser E2E は追加しない。
- **操作シナリオ:** `uv run pytest tests/` で隔離 DB／Vault／content store を使う。コード実装時は Source fetch、
  LLM送信、Vault保存それぞれの上記契約を通る focused backend integration test を先に追加する。
- **レビュー／運用:** 不可逆操作を含む実装差分は、操作シナリオ、外部取得・LLM送信・Vault書込み、ID境界、
  失敗時の停止規則を背景として `ocr review` に渡す。実装後は `make restart` と隔離 `make opcheck-start` を使い、
  影響画面を手動確認する。

## 完了の判断

最初の完了シナリオは、利用者が講演用 Notebook に JW 出版物の参照資料を追加し、Vault 上の筋書きを開いて
編集し、その筋書きと選択済み資料を明示参照して短い会話で構成を練れることである。全文取得 Provider が導入
された後の完了シナリオは、同じ Notebook の資料だけを検索し、根拠となる出版物・位置を示しながら会話できる
ことである。
