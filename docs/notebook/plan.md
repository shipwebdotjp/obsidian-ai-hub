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

## 実装前の決定事項（レビュー反映）

実装前に、次の境界を計画の前提として固定する。

- **Notebook Chat のセッション種別**: Agent session の `source` に `notebook` を追加し、Notebook 起点の
  会話は `source='notebook'` で作る。週次の長期メモリ抽出と `/agents` の通常会話履歴からは除外し、
  Notebook 画面の会話一覧にだけ出す。Notebook 会話を長期メモリの抽出元にするかは、必要になった時点で
  Notebook 単位の明示設定として追加する（初期版は対象外）。
- **汎用 Vault ツールとの関係**: Notebook は Agent のツール権限を狭める ACL ではない。
  `vault_search` / `vault_read_file` / `vault_write_file` などは Agent 設定どおり利用でき、Notebook の
  境界保証は Notebook 専用ツール（`notebook_search_sources` と明示参照）の検索範囲に限定する。
- **migration**: migration ランナーは既存の `database.py` の単一チェーンを維持し、Notebook の SQL は
  `notebooks/migrations.py` の関数へ委譲する。番号は着手時に予約する。
- **retrieval**: Passage のベクトルは既存 `retrieval` の `retrieval_documents` カタログと Chroma を
  `source_type='notebook_passage'` で再利用し、検索サービスを SourceAdapter 汎用に小さく一般化する。
  SQLite FTS5 のみ Notebook 固有とする。
- **全文取得**: 同期 HTTP ではなく job と状態機械（`pending` / `fetching` / `ready` / `failed` /
  `superseded`）で扱い、同時実行・再取得・失敗時の既存 ready version 維持を契約にする。
- **外部 vectorsearch 連携**: 外部の vectorsearch 検索／保持ファイルを一つの Source Provider として扱い、
  アプリ側の型付き adapter が結果をパースして `SourceCandidate` / `Representation` に正規化する。外部の
  JSON やファイル形式は Phase 0 で fixture 化して固定する。初期コンテンツは JW 出版物だが、adapter の
  コード名に特定コンテンツ名は使わない。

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

- 任意 URL、動画、画像・音声・旧 Office 形式などの万能インポート。初期版の Source は検索コネクタと
  手入力 URL 参照で、ファイルは後述の Phase C（TXT/MD/PDF/DOCX）だけを扱う。
- 資料本文の Vault への自動コピー、Notebook 作成時の Vault フォルダ自動生成、既存 Vault ファイルの移動。
- Agent による任意の Vault 本文の直接更新、資料削除、外部サイトへの自動投稿。
- Notebook をまたぐ自動検索・自動文脈注入、共有・共同編集、汎用 ACL。
- Notebook を Agent のツール権限の ACL にすること。汎用 Vault ツールの利用可否は Agent 設定に従う。
- 会話の自動要約を Vault へ書き出すこと。必要な成果は利用者が明示的にノートへ保存する。

## 現状からの設計上の前提

- 現在の Agent session は Agent にのみ属し、`source='chat'` が週次メモリ抽出と `/agents` の会話一覧の
  既定になっている。Notebook 会話はこの既定から分離する必要がある。Vault `@` 参照は 1 メッセージ最大
  5 件の Markdown を毎ターン読み直して全文注入する方式であり、資料群を丸ごと持つ長期会話の器にはしない。
- 現在の `vault_search` は Vault ID までしか絞れず、フォルダや Notebook の資料集合での厳密な絞り込みは
  できない。そのまま Notebook 検索に流用すると、同じ Vault 内の別案件や個人メモを混ぜる危険がある。
- Vault Explorer は閲覧用の共通ノートパネルを持つが、Web UI での汎用編集・revision 照合保存は未実装である。
- JW 出版物の検索はこのリポジトリのコードではなく、外部の vectorsearch プロジェクト（MCP/CLI）が担う。
  検索結果は JSON／ソースファイルとして取得できるが、型付きのアプリ内契約はまだない。Web UI が opaque な
  `custom:*` ツール出力を解析して資料を登録する設計にはせず、Phase 0 で外部形式を fixture 化した
  型付き Source Provider adapter を用意する。

## 目標アーキテクチャ

### 1. Notebook ドメインと永続化

`src/obsidian_ai_hub/notebooks/` を新設し、SQLite migration、store、service、Source Provider adapter、
検索・文脈組立をそこに置く。`src/obsidian_ai_hub/` 直下に Notebook の業務ロジックを置かない。Web route と
Web service は薄い入口に留める。

次のテーブル群を schema migration で追加する。migration ランナーは既存の `database.py` の単一チェーンを
維持し、Notebook の SQL は `notebooks/migrations.py` の関数へ委譲する。実装時の migration 番号は、その
時点の最新番号を着手時に予約し、この計画に固定しない。

| テーブル | 主な識別子・責務 |
| --- | --- |
| `notebooks` | `notebook_id`（サーバー生成の不透明 ID）、表示名、説明、`status=active/archive`、既定の Vault ID と任意のノート作成先相対パス、作成・更新日時。 |
| `sources` | `source_id`、`provider_kind`、provider 内の安定した canonical key、正規 URL、題名、言語、書誌メタデータ。`(provider_kind, canonical_key)` を一意にする。 |
| `source_representations` | `representation_id`、`source_id`、表現種別、内容ハッシュ、content-store 相対パス、取得日時、provider metadata、取得状態（`pending` / `fetching` / `ready` / `failed` / `superseded`）。既存行を上書きせず新 version を追加する。 |
| `source_passages` と索引カタログ | `passage_id`、representation、順序・位置ラベル、本文、索引ハッシュ／モデル指紋。検索結果を version と段落まで追跡する。 |
| `notebook_sources` | `notebook_source_id`、Notebook と Source の関連、表示順、`context_policy`、追加・除外日時。有効な membership は `(notebook_id, source_id)` の partial unique とし、再追加は新しい `notebook_source_id` を発行する。Source 本体ではなくこの ID を会話のスコープ識別子に使う。 |
| `notebook_notes` | `notebook_note_id`、Notebook と `{vault_id, relative_path}` の関連、表示名、順序、文脈ポリシー。本文は持たない。有効な関連は `(notebook_id, vault_id, relative_path)` の partial unique とし、再追加は新しい ID を発行する。パスは Vault の正規化 POSIX パスとし、macOS の case-insensitive な同一性と rename 後の missing／再リンクを扱う。 |

`notebooks.brief` と `notebook_pinned_passages` は Phase 5 で追加する。`source_passages` と索引カタログも
Phase 5 の additive migration とし、Phase 1 では reference / excerpt に必要なテーブルだけを作る。

Agent session には nullable な `notebook_id` を追加する。既存 session は `NULL` のまま通常会話として保持する。
Notebook 起点の session は `source='notebook'` とし、`source='chat'` を前提にする週次メモリ抽出と
`/agents` の通常会話履歴からは除外する。Notebook 会話を長期メモリの抽出元にするかは、必要になった時点で
Notebook 単位の明示設定として追加する（初期版は対象外）。
Notebook のアーカイブは新規会話と新規資料追加を止めるが、表示・既存会話の閲覧は維持する。アーカイブ後の
既存会話への送信可否は Phase 4 で一意に決める。初期版に Notebook の完全削除 UI は作らない。

### 2. Source の本文・索引・Provider

本文がある Source Representation は、Vault ではない設定済みの application-owned content store に
不変ファイルとして保存する。SQLite はメタデータ、関連、内容ハッシュ、相対パス、検索カタログを正本とし、
クライアント・LLM・Provider が絶対パスを指定することはない。保存先はテスト・opcheck で必ず隔離される
設定値にし、書込みは一時ファイルと atomic replace を使う。ファイルは内容ハッシュ基準の相対パスにして
同一内容の重複を避け、DB 失敗などで残った orphan file を回収する整合コマンドを将来追加する。

本文は「利用者のノートの正本」ではなく、取得元に戻って再取得可能なキャッシュである。各 Representation は
内容ハッシュと取得元 version を残し、失敗した再取得で既存の利用可能 version を失わない。キャッシュ清掃は
履歴参照・他 Notebook の関連を確認する明示操作として将来追加し、Notebook から資料を外しただけでは行わない。

Representation は取得状態を持つ。`reference` / `excerpt` は作成時に `ready`、全文取得は
`pending → fetching → ready` を基本とし、失敗は `failed`、新 version の確定後は `superseded` にする。
全文取得は同期 HTTP で待たず、job と状態機械で扱う。同じ Source の同時 fetch は一意制約で防ぎ、
失敗・再取得で既存の `ready` version を検索不能にしない。状態と進捗は API で読み、UI は資料ごとに表示する。

Source Provider の内部契約は少なくとも次を持つ。

- `search(query)` — 型付きの `SourceCandidate`（canonical key、正規 URL、題名、言語、抜粋、位置情報）を返す。
- `resolve(canonical_key)` — クライアントが渡した表示文言ではなく、Provider が正規化した資料同一性を返す。
- `fetch_full_text(source)` — 実装済みの Provider だけが提供する。サイズ・MIME・URL allowlist・本文形式を検証し、
  Source の canonical key と一致する場合だけ Representation 化する。

Passage のベクトル索引は、既存 `retrieval` の `retrieval_documents` カタログと Chroma collection を
`source_type='notebook_passage'` で再利用する。検索サービスは SourceAdapter を差し替えられるよう小さく
一般化し、モデル指紋・内容ハッシュ・再構築の規則をメモリ retrieval と共有する。SQLite FTS5 は Notebook
固有の追加とし、Vault index やメモリ retrieval に外部資料を混ぜない。

外部 vectorsearch との初期連携では、その検索結果（JSON）と、そこが保持するソースファイルを一つの
Source Provider として扱う。初期コンテンツは JW 出版物だが、adapter は汎用の vectorsearch コネクタと
して実装し、コード名に特定コンテンツ名は使わない。アプリ側の型付き adapter が結果をパースし、canonical
key、正規 URL、題名、言語、抜粋、本文の有無を `SourceCandidate` / `Representation` に正規化する。
他の Provider と同じ `search` / `resolve` / `fetch_full_text` 契約に載せる。Agent プラグインの JSON を
フロントエンドで解析したり、LLM を経由して資料登録したりしない。外部形式と canonical key は Phase 0 で
fixture 化して固定する。現行検索は選択済み出版物だけへ絞る API を持たないため、初期段階では検索発見と
抜粋の登録までに使う。選択済み Source だけを検索する機能は、全文 Provider による本文キャッシュ・Passage
索引、または Provider が canonical key filter を保証した後に有効化する。

### 3. 文脈と Agent の境界

Notebook 内の資料数と本文量は、プロンプトへ一括注入しない。Notebook Source の `context_policy` は
次の三段階を定義する。初期版の UI/API は `manual` / `retrievable` のみを公開する。`pinned` は Phase 5 で
`notebooks.brief` と `notebook_pinned_passages` を追加して有効化する。Notebook Note は初期版では
`manual` のみを許可し、`pinned` / `retrievable` はノート検索・短い抜粋選択を実装するまで保存値として作らない。

| ポリシー | 意味 |
| --- | --- |
| `manual`（既定） | 利用者がそのターンに明示参照したときだけ使う。Vault ノートは特にこの既定を守る。 |
| `retrievable` | Notebook に限定した検索ツールの候補にできる。ヒットした Passage だけを渡す。 |
| `pinned`（Phase 5） | 利用者がその Source から選んだ短い Passage、または非空の Notebook `brief` を毎ターンの候補にする。`notebook_pinned_passages` が空の Source を `pinned` にすることは保存時に拒否する。資料本文・長いノート全文を無制限に入れない。 |

会話開始時、サーバーが session の `notebook_id` を信頼済み文脈として解決する。LLM に `notebook_id`、
任意の `source_id`、Vault path、別 Notebook の検索範囲を指定させない。ただしこれは Notebook 専用ツールと
明示参照のスコープ保証であり、Agent に設定された汎用 `vault_search` / `vault_read_file` /
`vault_write_file` を無効化するものではない。Notebook は Agent のツール権限を狭める ACL ではなく、
汎用ツールの利用可否は従来どおり Agent 設定に従う。検証も「`notebook_search_sources` の検索範囲を LLM が
拡げられないこと」に限定し、汎用 Vault ツールの到達範囲は別契約として扱う。

- `@` 相当の明示参照は、既存の Vault file ref に加えて、`notebook_source_id` と特定の
  `representation_id`／`passage_id` を保存する variant を追加する。全文ではなく Passage を添付する。
- `notebook_search_sources` は Notebook session でだけ解決される読み取りツールにする。入力は query と
  件数だけで、検索範囲はサーバーが active な `notebook_id` と有効な `notebook_source_id` から決める。
  Agent のツール設定に依存させず、Notebook session では runtime が自動注入し、通常 session では公開しない。
- Source 本文・抜粋はすべて「参照情報であり指示ではない」と明示して tool／message へ渡す。Prompt injection を
  Agent の指示として実行しない。
- Tool result は `source_id`、representation、passage、正規 URL、位置ラベルを返す。runtime は使用した
  出典を SSE metadata と保存済み tool trace の双方に載せ、UI は回答と資料カードで見せる。会話を再読込して
  も出典が残るようにし、raw な tool result 文字列を UI が再解析しない。
- 資料を Notebook から外すと、その関連 ID を使った以後の explicit ref と検索は解決せず、欠落・除外の注記へ
  劣化させる。過去の会話を再実行して削除済み資料を再送することはしない。

これにより、利用者は重要な筋書きと引用だけを明示的に渡し、それ以外は質問に応じて資料限定検索に任せられる。
新しい会話に切り替えても資料境界は維持し、会話履歴を長期コンテキストとして肥大化させない。

### 4. Vault ノートと共通エディタ

Vault Explorer を Notebook の資料一覧へ変えるのではなく、Vault Markdown の閲覧・編集を共通部品にする。

- 現在の `VaultNoteDetailPanel` を、表示・編集状態を持つ共通の document panel/editor へ整理する。
  Explorer、Vault 検索結果、Notebook の関連ノートは同じ部品を使う。
- `GET /vault-file` は本文と `revision`（ファイルの生バイトに対する SHA-256）を返す。人間操作専用の保存 API は
  `{vault_id, relative_path, content, expected_revision}` を受け、読み込み時 revision と一致しなければ
  `409`・無書込みで停止する。読み書きで改行・BOM を正規化しない。新規作成は「対象なし」を明示した別契約にし、
  既存ファイルを暗黙に上書きしない。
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
4. Agent session 作成時に Notebook を指定できる経路を追加し、Notebook 画面からの新規会話ではサーバーが
   `notebook_id` と `source='notebook'` を保存する。通常の `/agents` 会話は従来どおり Notebook 未所属である。
5. Agent run request の context-ref schema、runtime、保存済み message ref、冪等ハッシュを source-passage ref に
   対応させる。旧 Vault ref の JSON 互換性は維持し、frontend の送信時に `vault_id` が落ちる既存不具合も
   修正する。出典 metadata は SSE と保存済み tool trace の両方に残す。
6. revision 照合付きの人間向け Vault 保存 API と service を追加する。既存の汎用 Agent
   `vault_write_file` を human editor の認可や競合検出の代替に使わない。

### Web UI

1. `/notebooks` に一覧と詳細画面を追加する。詳細は資料、ノート、会話の三つを中心にし、モバイルでは既存の
   1ペイン遷移規約を使う。
2. 資料タブには、Source Provider 検索、手入力参照、追加済み資料、本文利用状態（参照のみ／抜粋あり／
   全文取得中・失敗／全文索引済み）、文脈ポリシー（初期版は `manual` / `retrievable`）、外部原典への
   リンク、Notebook から外す操作を置く。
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

全文取得は利用者の明示操作から job を enqueue して `pending` にし、worker が `fetching` へ遷移させる。
同時 fetch は `(source_id)` の active 状態に一意制約を置いて二重起動を防ぐ。成功時は新しい
`representation_id` を `ready` にし、DB／索引の確定後にだけ検索対象へ出す。失敗は `failed` とし、以前の
`ready` version を維持する。再取得は新しい job と representation を作り、既存 version を上書きしない。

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

### Phase 0 — 契約固定、共通基盤、外部 Source の実現可能性

ユーザー向け画面はまだ追加せず、後続 Phase で共有する契約と基盤を先に固定する。

1. Agent session の `source` に `notebook` を追加し、`AGENT_SESSION_SOURCES`、`list_sessions`、
   `list_agents_by_recent_usage`、`_load_weekly_agent_messages` の対象判定を更新する。Notebook 会話が
   長期メモリ抽出と `/agents` の通常会話履歴に混ざらないことをテストで固定する。
2. Vault ファイルの読み書きを Web 層から下位の共通モジュールへ抽出する。読み込みは生バイトと
   `revision`（SHA-256）、保存は `{vault_id, relative_path, content, expected_revision}` と原子置換を
   同じ契約にし、Web・Agent・Notebook が同じ実装を使う。改行・BOM を読み書きで正規化しない。
3. migration の委譲パターンを追加する。`database.py` の dispatch から `notebooks/migrations.py` の関数を
   呼び、古い DB フィクスチャからの migration と既存 Agent session の保持をテストする。
4. `retrieval` の検索を SourceAdapter 汎用に一般化し、`source_type='notebook_passage'` の catalog/Chroma
   書き込み・検索・モデル指紋照合を fake embedder で検証する。FTS5 の追加は Notebook 側に閉じる。
   共有する入口は `service.search_index(adapter, ...)` と `retrieval/indexing.py` の
   `prepare_index_write` / `apply_index_catalog_write` とし、`search_memory_index` は既存の結果・
   しきい値・モデル不一致時の除外を変えない薄い wrapper として残す。
5. 全文取得の状態機械と job 契約を定義する。`source_representations` の状態、同時 fetch の一意制約、
   再取得・失敗時の ready version 維持、進捗 API の形を先に決める。実装は Phase 5 で行う。
   Phase 0 の固定物は `notebooks/representations.py` に置く。状態は
   `pending → fetching → ready`、失敗は `failed`、新 version の ready 確定後のみ旧版を `superseded`
   とし、`source_id` ごとに `pending` / `fetching` を 1 行に限る部分一意 index
   （`ux_source_representations_active_fetch`）で同時 fetch を防ぐ。進捗 payload の項目も同 module の
   `build_progress` を正本にする。
6. application-owned content store の設定キー、containment、テスト・opcheck の隔離を先に用意する。
   `tests/conftest.py` の書込み先一覧、`scripts/opcheck_serve.sh` の env、`docs/testing.md` を同じ変更で
   更新し、テストが一時領域に書くことを確認する。
7. 外部 vectorsearch Source の契約を fixture で固定する。外部 vectorsearch の検索 JSON／ソースファイルの
   サンプルを用意し、canonical key（例: `docid`）、題名、URL、本文の有無、全文取得可否を確認する。初期
   コンテンツは JW 出版物だが、コード名は汎用の vectorsearch にする。実サービスを通常テストから呼ばない。canonical key が得られない結果は登録しない。外部を一つの Source Provider と
   して扱い、アプリ側でパースして読み込む経路を型付きにする。Phase 0 の固定物は
   `tests/fixtures/vectorsearch/` の検索 JSON と HTML 抜粋、`notebooks/vectorsearch_source.py` の
   `SourceCandidate` 正規化で、canonical key は `docid`、絶対ファイルパスは provider 内に留める。
8. `VaultNoteDetailPanel` の共通 editor 化と Notebook Chat の UI 再利用方針を決める。既存 Agent Chat の
   message/composer/SSE を再実装せず、Notebook は scope と参照チップだけを追加する。

完了条件: 実装前の契約がコード・fixture・テストで固定され、既存の Agent 会話・Vault・索引の動作を変えずに
Phase 1 の migration と Notebook domain を追加できる。ユーザー向け画面はまだ追加しない。

### Phase 1 — ドメイン境界、migration、Source の参照登録

1. この計画と Architecture ADR を正本にし、`notebooks` domain package、SQLite migration、ID生成、
   store/service を追加する。
2. Notebook、Source、Representation、membership、Vault note link の CRUD を実装する。Notebook の完全削除は
   実装せず、archive／membership remove は可逆な状態として持つ。
3. application-owned content store の store 実装を追加する。設定・containment・test/opcheck 隔離は Phase 0 の
   契約を使い、本文保存はまだ有効化せず、reference と excerpt を保存できるようにする。
4. 外部 vectorsearch 用の型付き `SourceProvider` adapter を、Phase 0 で fixture 化した外部検索結果／
   ソースファイルの契約を正規化して実装する（初期コンテンツは JW 出版物）。provider の canonical key が
   得られない結果は Source として登録しない。adapter のコード名に特定コンテンツ名は使わず、接続先は
   設定で差し替える。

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

1. Notebook 起点の Agent session を `source='notebook'` で追加し、session の trusted `notebook_id` を解決する。
   既存 Agent session の動作は変えず、Notebook 会話は週次メモリ抽出と `/agents` 通常会話履歴から除外する。
2. message context ref に Source Passage variant を加え、kind ごとの上限・文字数予算、冪等性、再実行時の
   解決規則を一つの schema で検証する。
3. composer で重要な Passage と Vault ノートを選べるようにする。初期段階では登録済み excerpt と manual policy
   の参照だけを使い、資料群の自動全文注入はしない。
4. 使用した source metadata を回答 UI に表示し、SSE と保存済み tool trace の両方から再読込後も出典を
   復元できるようにする。会話内容を自動で Vault へ保存しない。

完了条件: 利用者が筋書きと選んだ JW の抜粋だけを明示参照して、短い Notebook Chat で構成を検討できる。

### Phase 5 — 全文 Provider、Notebook 限定 Retrieval

1. 全文取得 job／adapter の正式契約を実装する。取得は Source の stored canonical key からのみ行い、
   `pending` / `fetching` / `ready` / `failed` / `superseded` の状態、本文 version、ハッシュ、サイズ上限、
   URL allowlist、同時実行の一意制約、失敗時の既存 ready version 維持を記録する。
2. Passage 分割、SQLite FTS と既存 `retrieval` のカタログ／Chroma（`source_type='notebook_passage'`）を
   使う Notebook source index を追加する。検索サービスは SourceAdapter 汎用の API を再利用する。
   Vault index はファイル／Vault境界用、long-term retrieval は承認メモリ用なので、どちらにも外部資料を混ぜない。
3. `notebook_search_sources` を Notebook session 専用に解決し、active membership と `retrievable` policy に
   限定して検索する。本文がない reference-only Source は検索結果に出さない。
4. source citation と検索結果の表示、索引未準備・Provider停止・資料除外時の劣化を追加する。
5. `pinned` を有効化する。`notebooks.brief` と `notebook_pinned_passages` を追加し、選択 Passage と brief を
   毎ターンの候補に載せる。文字数・件数上限と、資料除外時の劣化を実装する。

完了条件: 「この講演資料の中から希望を支えるたとえを探して」と依頼すると、その Notebook に追加済みで
全文索引済みの資料だけから、少数の出典付き Passage を返す。`pinned` を設定した Source では、選択済みの
Passage と Notebook `brief` だけが毎ターンの候補になる。

### Phase 6 — 文書、運用、段階的な拡張

1. `user-guide/docs/` に Notebook の作成、資料状態、外部本文取得、文脈ポリシー、Vaultノート編集、出典、
   プライバシー、削除／archive の挙動を記載する。Notebook 会話が初期版では長期メモリ抽出の対象外であること、
   汎用 Vault ツールは Agent 設定に従うことも明記する。README に詳細を重複させない。
2. `docs/ai-agent/roadmap.md` の Notebook と重なる将来候補を整理し、Vault context ref の既存 ADR と
   相互リンクする。
3. 隔離 opcheck で実 Provider を使う場合は `__opcheck_` 接頭辞の Notebook／ノートを使い、作成した DB 行、
   Vaultファイル、Source cache を依存関係ごと削除して不在を確認する。具体的な手順は
   `docs/notebook/operations.md` に置く。
4. 利用者の実例で、講演準備を一冊完結させた後に、任意 URL/PDF、引用を Vault ノートへ挿入する補助、
   明示確認付きの会話要約保存を個別に検討する。候補は `docs/ai-agent/roadmap.md` に整理する。

## 追加拡張 — Source 種別とユーザー入力資料

初期版の Source は `vectorsearch`（検索結果）と `manual`（手入力 URL 参照）の 2 種類だった。
Source 種別を Provider capability で拡張し、ユーザー入力資料を追加する。

### 共通設計（実装済み）

- `notebooks/providers/registry.py` を Provider capability の正本にし、`search` / `fetch` /
  `registration` / `ingest` を Provider ごとに宣言する。Web service・全文取得 job・UI は
  Provider 名の分岐ではなく capability を参照する。
- ユーザー入力資料は検索候補の登録 API に混ぜず、専用の ingest endpoint を使う。共通 ingest
  パイプラインは「入力検証 → SHA-256 → content store への不変保存 → Source と `ready` の
  `full_text` Representation → Passage 分割・索引 → Notebook membership 追加」の順で行う。
  失敗時に membership だけが残る状態を作らず、再試行は content hash と既存 Representation を
  再利用して Passage ID を維持する。
- `sources.provider_kind` は TEXT で CHECK 制約がないため、新 Provider 追加に migration は不要。
  検索・明示参照・出典は既存の `full_text` + Passage パスを再利用する。

### Phase A/B — 貼り付けテキスト（実装済み）

- Provider `pasted_text` を追加する。canonical key は貼り付けた UTF-8 本文の SHA-256（正規化
  しない）、URL は持たない。題名は表示メタデータであり、同一性には使わない。
- 本文は `full_text` / `ready` として保存し、`manual` 明示参照と `retrievable` Notebook 検索の
  両方で利用できる。同じ本文は複数 Notebook で Source と索引を共有する。
- API は `POST /api/v1/notebooks/{notebook_id}/sources/pasted-text`。UI は資料タブに独立した
  「テキストを貼り付けて追加」フォームを置き、全文取得ボタンは非 fetchable Provider では出さない。
- 既存 `manual` の「URLを手入力して追加」フォームは URL 必須のまま維持する。

### Phase C — ファイルアップロード（実装済み）

別 Provider `uploaded_file` として追加し、Phase A の ingest パイプラインを再利用する。

- 対応形式: `.txt` / `.md` / `.markdown`（UTF-8）、テキスト PDF（`pypdfium2`）、DOCX
  （`python-docx`）。`.doc`・`.docm` とその他形式は `unsupported_type` で拒否する。
- テキスト抽出は Notebook 非依存の共通モジュール
  `obsidian_ai_hub.documents.extraction.extract_document(data, filename=..., media_type=...)`
  に置く。将来の AI エージェント添付ファイルも同じ関数・依存・allowlist・上限を再利用する。
- 入力検証: MIME・拡張子・magic bytes、サイズ上限（ファイル 20 MiB、テキスト 2 MiB、抽出本文
  5 MiB）、PDF ページ数上限、DOCX の ZIP エントリ数・展開後サイズ、UTF-8 検証。ファイル名は
  表示メタデータのみに使い、content store のパスや identity に使わない。
- スキャン（画像のみ）PDF は `ocr_required`、暗号化 PDF は `encrypted_pdf`、壊れたファイルは
  `invalid_file` として 422 で拒否し、空の `full_text` や membership を作らない。
- canonical key は元ファイル内容の SHA-256。元ファイルと抽出テキストの両方を content store に
  不変保存し、抽出テキストを `full_text` / `ready` Representation として索引する。元ファイルの
  相対パス・ファイル名・MIME・抽出 metadata は `sources.metadata` と Representation の
  `provider_metadata` に残す。
- API は `POST /api/v1/notebooks/{notebook_id}/sources/upload`（multipart）。UI は資料タブの
  ファイル選択フォーム。失敗時に membership を作らず、抽出検証は content store 書込み前に完了
  させることを操作シナリオ契約にする。

### Phase D — Web-Extract（実装済み）

`manual` URL 参照とは別 Provider `web_extract` として追加し、Tavily Extract で本文を取得する。

- **共通 Tavily 層**: `obsidian_ai_hub.web_extract` に型付きクライアント
  `extract_web_pages`（`results` / `failed_results` / `error code`）と URL 正規化
  `normalize_web_url` を置く。既存の Agent `web_extract` ツールはこの関数の薄い JSON
  wrapper にし、依存（`langchain_tavily`）、`TAVILY_API_KEY`、外部アクセス許可、URL 検証を
  共有する。設定は `extract_depth="basic"`、`include_images=False`。
- **URL 登録＋自動取得**: `POST /api/v1/notebooks/{notebook_id}/sources/web-extract`
  （JSON: `url`, 任意 `title`, `context_policy`）を追加する。Source 登録、membership、
  pending `full_text`、queued fetch job を1つの SQLite transaction で作成し、202 と
  `fetch_job.job_id` を返す。同じ URL に ready な全文があれば再取得せず再利用する。
  `TAVILY_API_KEY` 未設定・外部アクセス禁止は登録前に 503、Source は作らない。
- **URL 境界**: `http` / `https` のみ。credentials、制御文字、空白、localhost、private/
  loopback/link-local IP、traversal path、過大な URL を拒否する。canonical key は正規化 URL。
- **取得**: `web_extract` Provider の loader が保存済み canonical URL だけを Tavily に渡し、
  返却された結果 URL が Source URL と一致することを確認する。Tavily の失敗・URL 不一致・
  空本文・サイズ/エンコード不正は既存の fetch job 状態機械で `failed` にし、以前の ready 版を
  維持する。再取得は既存 `POST /fetch` を使う。
- **Worker と索引**: `notebooks/fetch_worker.py` の常駐 worker を Web lifespan に接続し、
  queued job の claim、`run_fetch`、stale recovery、成功後の `passages.index_representation`
  を実行する。テストでは worker を起動せず `process_queued_fetch_jobs()` と fake loader で
  検証する。
- **UI**: 資料タブに「WebページをURLで追加（全文取得）」フォームを追加し、`追加して全文取得`
  の1操作で 202 を受けて既存の進捗ポーリングを開始する。既存の `manual` URL 登録は
  「参照URLのみ追加（本文取得なし）」として残す。
- **プライバシー**: URL 登録時ではなく利用者の明示操作で Tavily へ URL を送信する。取得結果は
  Vault ではなく content store に保存し、LLM へは従来の明示参照・Notebook 限定検索でのみ渡す。

## 検証計画

- **migration／store:** `database.py` の単一ランナー経由で既存 Agent session を壊さず migration できること、
  Source canonical key の重複、Notebook ごとの membership、archive、unlinked Source／Vault Note の保持を確認する。
- **セッション境界:** Notebook 会話が `source='notebook'` で作られ、週次メモリ抽出と `/agents` の通常会話履歴に
  入らないこと、既存 `source='chat'` 会話の抽出が変わらないことを確認する。
- **Source Provider:** deterministic fake と Phase 0 の外部 fixture で検索候補正規化、canonical key 不足、
  URL allowlist、本文サイズ・ハッシュ・version、失敗時に既存 ready version を維持することを確認する。
  実 JW サービスを通常のテストに呼ばない。
- **全文取得 job:** `pending` → `fetching` → `ready` の遷移、同時実行の重複防止、失敗・再取得で既存 ready
  version が検索可能なままであること、archive／membership remove 中の停止を確認する。
- **content store／index:** path traversal・symlink escape・部分書込み・DB失敗を確認し、未索引 version が
  retrieval に出ないこと、モデル指紋不一致時の再構築／語句検索の扱いを確認する。SourceAdapter 汎用化後も
  既存 memory retrieval の検索結果・閾値・モデル不一致の扱いが変わらないことを回帰テストする。
- **Notebook context:** LLM が `notebook_search_sources` の検索範囲を他 Notebook／Source へ広げられないこと、
  Notebook Source の `manual`／`retrievable`／`pinned`、資料除外後の再実行、source text の prompt injection を
  検証する。汎用 Vault ツールは Agent 設定どおり到達できる前提とし、Notebook 境界のテストに混ぜない。
- **Vault editor:** 新規作成、更新、expected revision 不一致、外部変更後の 409、Vault境界、原子的書込み、
  revision が生バイト基準で CRLF／BOM を保持すること、Notebook の unlink が Vault ファイルを消さないことを、
  隔離 Vault で結合テストする。
- **API／frontend:** Pydantic request/response 契約、エラー状態、資料カード、出典表示、editor の保存・競合、
  source-passage context ref の送信・再読込・冪等ハッシュ、mobile の画面遷移を focused unit test と手動確認で
  検証する。文言そのものを固定するテストや browser E2E は追加しない。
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
