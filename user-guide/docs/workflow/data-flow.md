---
sidebar_position: 5
title: データの受け渡し
---

# データの受け渡し

Node 間のデータ連携は文字列のテンプレート展開ではなく **型付き参照** だけで行います。
参照は `{"$ref": "<path>"}` の形で書き、リテラル値はそのまま渡ります。

## 参照できるパス

| 参照 | 意味 | 使える場所 |
| --- | --- | --- |
| `run.inputs.<field>` | Run 開始時の入力値 | 全体 |
| `run.context.reference_time` | Run 作成時に固定された基準時刻（date-time） | 全体 |
| `nodes.<node_id>.output.<field>` | 先行 Node の出力 | 同一スコープ内 |
| `loop.state.<field>` | Loop の現在の反復状態 | Loop 子グラフ内のみ |
| `loop.input.<field>` | Loop の初期入力（`input_mapping`） | Loop 子グラフ内のみ |
| `loop.iteration` | Loop の反復番号 | Loop 子グラフ内のみ |

参照の例は次のとおりです。

```json
{
  "relative_path": {"$ref": "run.inputs.output_path"},
  "content": {"$ref": "nodes.plan_node.output.plan"}
}
```

Capability Node の出力には出力契約クラスがあり、参照できる範囲が決まっています。

| クラス | 対象の例 | 参照 |
| --- | --- | --- |
| `structured` | `vault_read_file`、`calendar_read`、`reminders_read`、`periodic_note_read`、`research_context_snapshot`、`summary_search`、`hitl_wait` | 宣言済みの必須フィールドのみ。参照する側ではなく、出力を提供する Node（参照先）の strict（`fail_on_output_mismatch: true`）がオンのときだけ |
| `receipt` | 書込み・提案・ジョブ登録・画像生成・Gmail 下書きなど | 参照不可（schema は監査・表示用のみ） |
| `mixed` | `coding_cli`、`specialist_agent`、`research_agent` | 観測事実の `receipt` と自由文の `narrative` を分離。`narrative.text` は本文・表示用入力（`vault_write_file` の `content` など）とテキスト組立、narrative を明示受理した単発 LLM だけに渡せる。`receipt.status`（と `coding_cli` の `report_truncated`、`research_agent` の `is_published`）は条件 Edge で使える。ID 系（`child_run_id` / `session_id` / `job_id` など）は参照不可 |
| `opaque` | plugin、`skills`、外部検索、未整備の読み取り系 | 参照不可（`output_schema` は `null`） |

出力全体（`nodes.<node_id>.output`）への参照、未宣言フィールド・未宣言ネスト、
欠落し得る必須でない経路の参照もできません。たとえばスナップショットの出力全体を
Agent の `context` に渡すのではなく、`nodes.<id>.output.recent_activities` のように
宣言済みの個別フィールドを渡します。`hitl_wait` の出力は `nodes.<id>.output.answer`
（文字列）です。

### narrative（自由文）の扱い

`mixed` の `narrative.text` は自由文として扱われ、渡せる入力先が決まっています。

- 渡せるのは、Capability の本文・表示用入力（`vault_write_file` の `content`、
  `calendar_create_proposal` の `title` / `location` / `content`、`reminder_create_proposal` の
  `title` / `content`、`gmail_create_draft` の `subject` / `body_text`）、テキスト組立の `inputs`、
  そして narrative を明示的に受理した単発 LLM Node の変数です。
- 条件 Edge、識別子（ID）、パス、コマンド、URL、宛先、Capability の target、Loop の状態
  （`input_mapping` / `continuation_condition`）には渡せません。
- narrative を入力に持つテキスト組立の出力 `text` も narrative のまま扱われ、制御やパスの用途へは
  流せません。
- narrative を受理した単発 LLM Node は、出力が `output_schema` に一致した時点で新しい
  structured の値になります。Agent Node はこの解除の対象外です。

`coding_cli` の `narrative.text` は UTF-8 で先頭 64 KiB まで保持され、超過すると
`receipt.report_truncated` が真になります。

Agent Node と単発 LLM Node は `output_schema` を宣言するため、そのプロパティを型付きで参照できます。
Agent Node の `instruction` にも文字列へ解決される structured の型付き参照を渡せます
（`run.inputs.*` に束縛すれば Run 引数として実行時に指定できます。自由文 `narrative` は渡せません）。

## 解決のタイミング

1. **静的検証**: 参照が解決可能で、スコープ規則に合うかを確認します。
   - `nodes.<node_id>.output.*` は同一スコープの Node だけを参照できます。
   - `run.inputs.<field>` は `inputs_schema.properties` に存在する必要があります。
   - `loop.*` は Loop 子グラフ内でのみ有効です。
2. **実行直前**: 参照を実際の値へ解決し、Pydantic / JSON Schema で完全に検証します。

参照が未解決、または schema に合わない場合、Node は実行されず失敗します。
動的検証エラー（参照未解決・schema 不一致）は再試行されません。

## 日時式（`$expr`）

「今日」「今週の月曜〜日曜」のような実行時の日付は、`{"$expr": ...}` で書きます。値の位置
（Capability / Agent / 単発 LLM の `inputs`、テキスト組立の `inputs`、Loop の
`input_mapping` / `output_mapping`、Run 入力）でリテラルの代わりに使えます。
フォームの「式」ボタンから入力できます。

```json
{
  "$expr": {
    "kind": "date_math",
    "version": 1,
    "anchor": "now",
    "math": "/w+6d",
    "timezone": "Asia/Tokyo",
    "week_starts_on": "monday",
    "result": "date"
  }
}
```

- `anchor` は `"now"`（基準時刻）または date / date-time 型の参照です。Run 入力の式では
  `"now"` か `run.context.reference_time` だけを使え、Node 出力や Loop 状態は参照できません。
- `math` は左から順に適用する演算列です。単位は `y M w d h m s`（大文字小文字を区別）。
  - `-1d` … 1 日前、`+2h` … 2 時間後
  - `/w` … 週の先頭へ切り下げ、`/M` … 月初へ切り下げ、`/d` … 0 時へ切り下げ
  - `/w+6d` … 週の先頭から 6 日後（月曜始まりなら日曜）。例として `calendar_read` の
    終了日に渡せます。
- `timezone`（既定 `Asia/Tokyo`）と `week_starts_on`（既定 `monday`）は式ごとに変更できます。
- `result` は `date`（`YYYY-MM-DD`）または `datetime`（オフセット付き ISO 8601）です。

日時式の基準時刻は **Run ごとに一度だけ固定** されます。

| Run の種類 | 基準時刻 |
| --- | --- |
| 手動実行 | Run を作成した時刻 |
| 定期 Scheduler | 発火枠（`scheduled_for`） |
| one-shot | 実行予定時刻（`run_at_utc`） |
| Rerun | 新しい作成時刻 |
| 再開・retry | 保存済みの基準時刻を再利用 |

## 日付のスキーマ（`format`）

JSON Schema の `format` に `date` / `date-time` を指定できます。フォームは日付入力として
表示し、値の形式を検証します。`$expr` の `result` は配置先の `format` と一致させてください
（`date` には `result: "date"`、`date-time` には `result: "datetime"`）。

## パイプ（`pipe`）

参照先の値を入力境界で軽く加工したいときは、`$ref` に `pipe` を付けます。エディタでは参照の
下に演算子エディタが表示され、順序変更・引数編集ができます。

```json
{
  "$ref": "nodes.<node_id>.output.events",
  "pipe": [
    { "op": "slice", "args": { "limit": 5 } },
    { "op": "pluck", "args": { "key": "title" } },
    { "op": "join", "args": { "sep": "\n" } },
    { "op": "truncate", "args": { "max_len": 500 } }
  ]
}
```

| op | 対象 | 引数 |
| --- | --- | --- |
| `upper` / `lower` | 文字列 | なし |
| `truncate` | 文字列 | `max_len`（文字数、省略記号なし） |
| `slice` | 文字列 / 配列 | `limit`、`offset`（任意、既定 0） |
| `replace` | 文字列 | `frm`、`to`（任意、既定は空文字） |
| `pluck` | object 配列 | `key`（要素に無ければ失敗） |
| `join` | 配列 | `sep`（任意、既定は空文字。object は JSON 化） |
| `default` | 任意 | `value`（`null` / `""` / `[]` のとき置換） |
| `filter` | 配列 | `key`、`op`（比較方法。既定 `eq`）、`value`、`as`（`auto` / `date`、既定 `auto`） |
| `sort` | 配列 | `key`（任意）、`order`（`asc` / `desc`、既定 `asc`） |
| `unique` | 配列 | `key`（任意） |

- 演算子は左から順に適用されます。1 つの `pipe` に指定できる演算子は 20 個までです。
  演算子の引数に `$ref` / `$expr` は入れられません。
- 型が合わない・`pluck` / `sort` / `unique` のキーが無い場合は **その Node が失敗**し、
  error Edge があればそちらへ進みます。Capability / Agent は呼び出されません。
- `$expr` にはパイプを付けられません。日時式を文章に含めるときは「テキスト組立」Node の
  `inputs` に置きます。

### 選別・並べ替え・重複排除（`filter` / `sort` / `unique`）

予定やリマインダーの一覧から「必要なものだけ」を決定的に後続へ渡すための演算子です。

```json
{
  "$ref": "nodes.<node_id>.output.events",
  "pipe": [
    { "op": "filter", "args": { "key": "start", "op": "gte", "value": "2026-09-21T00:00:00+09:00", "as": "date" } },
    { "op": "sort", "args": { "key": "start" } },
    { "op": "unique", "args": { "key": "title" } },
    { "op": "pluck", "args": { "key": "title" } }
  ]
}
```

- `filter` は `key` の値を `op` で比較し、一致した要素だけを残します。`op` は `eq` / `ne` /
  `gt` / `gte` / `lt` / `lte` / `in` / `not_in` / `contains` / `exists` です。
  - 数値同士は数値比較、文字列同士は辞書順で比較します（同じタイムゾーンの ISO 8601 なら時系列順）。
  - `as: "date"` を付けると `value` と要素の値を日時として解釈し、時系列で比較します（比較系の
    `op` のみ）。パースできない値は Node 失敗です。
  - `in` / `not_in` の `value` は配列、`contains` は文字列（部分一致、配列なら要素の包含）です。
  - 対象の `key` が要素に無い場合、その要素は結果から除外されます（失敗にはなりません）。
- `sort` は `key` の値で安定ソートします。`key` を省略するとスカラー配列をそのまま並べ替えます。
  `null` は常に末尾、要素の型が混在していると Node 失敗です。
- `unique` は最初に現れた要素を残します。`key` を省略すると要素全体の等値で判定します。

## テキスト組立（text_template）

複数値から文章を作るときは **テキスト組立** Node を使います（[Node リファレンス](nodes.md#text_template-nodeテキスト組立)）。
出力は常に `nodes.<node_id>.output.text`（string）です。

## 単発 LLM（llm）

会話を残さずに構造化データだけが欲しいときは **単発 LLM** Node を使います
（[Node リファレンス](nodes.md#llm-node単発-llm)）。出力は `output_schema` に沿った JSON で、
そのプロパティを `nodes.<node_id>.output.<field>` として型付き参照できます。Agent Node と違い
会話・ツールを持たず、出力参照候補にも `output_schema` のフィールドが表示されます。
narrative を受け取るには、`inputs` の変数ごとに `input_flow_contracts` で受理を宣言します。

## 分岐（条件付き Edge）

Edge は `condition` オブジェクトを持てます。

```json
{
  "from_path": "nodes.review.output.approved",
  "operator": "equals",
  "value": true
}
```

| operator | 内容 | `value` |
| --- | --- | --- |
| `equals` | 参照値と `value` が等しい | 必須 |
| `exists` | 参照値が `null` でない | 不要 |
| `in` | 参照値が配列 `value` に含まれる | 必須（配列） |

- source Node の outgoing Edge を `order_index` 順に評価し、最初に真になった 1 本だけを通ります（排他的）。
- 参照先が存在しない `from_path` は偽として扱われ、次の Edge を評価します。条件付き Edge は
  条件なしの Edge より小さい `order_index` にしてください。
- どの条件も真にならず、条件なし（常に真）の Edge もない場合、Run は `failed` になります。
- 分岐で選ばれなかった Node は `skipped` になります。

条件は **Edge 一覧** の **条件** から編集できます（`from_path` は参照ピッカーで選択）。
Loop の `continuation_condition` も同様の条件エディタで編集します。

## 合流（OR 合流）

複数の source Node から同じ target Node へ Edge を張れます。
target Node は最初に到達した経路で一度だけ実行されます。並列実行は行いません。

## Loop 内のデータフロー

```mermaid
flowchart TD
    A[input_mapping で loop.state を初期化] --> B[entry_node_id から子グラフを実行]
    B --> C[loop_result の output_mapping が次の loop.state]
    C --> D{continuation_condition が真?}
    D -->|真| B
    D -->|偽| E[親へ final_state / iterations / exit_reason]
```

- 各反復の開始時に子グラフを `entry_node_id` から実行します。
- 子グラフ内の Node は `loop.state` / `loop.input` / `loop.iteration` を参照できます。
- `loop_result` の `output_mapping` が次の `loop.state` になります。
- `continuation_condition` が真の間、`max_iterations` まで反復します。
- 反復ごとに Activation が新規作成されます（retry 時は同一 Activation を再利用）。

## 次に読む

- [Run・承認・復旧](runs.md)
- [テンプレート](templates.md)
