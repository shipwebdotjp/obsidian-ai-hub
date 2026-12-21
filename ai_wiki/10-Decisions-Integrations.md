# 外部連携の決定記録

## OpenCode Go へ User-Agent および x-opencode-session ヘッダーを送る

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-03（2026-09-11 拡張） |
| カテゴリ | LLM連携 |
| 決定内容 | `provider: opencode_go` の OpenAI 互換（`ChatOpenAI`）および Anthropic 互換（`ChatAnthropic`）の両経路へ `User-Agent: obsidian-ai-hub/1.0` を固定付与し、会話 ID に応じた `x-opencode-session` ヘッダーを送信する |

### 結論に至った経緯

OpenCode Go 呼び出しにおいて、obsidian-ai-hub からのトラフィック識別と会話セッションの適切な紐付け・分離を行うため、以下のヘッダー仕様を全 OpenCode Go 経路に適用する。

1. **User-Agent ヘッダーの固定付与**:
   - `provider: opencode_go` のすべての呼び出し（OpenAI 互換 `ChatOpenAI` および Anthropic 互換 `ChatAnthropic`）に対し、一律で `User-Agent: obsidian-ai-hub/1.0` を付与する。呼び出し側の `default_headers` に既存の `User-Agent` が指定されていても、この固定値で上書きする。

2. **会話 session_id の優先順位と固定フォールバック**:
   - `x-opencode-session` ヘッダーの値は以下の優先順位で決定する:
     ① 明示的に渡された会話 `session_id`（AI エージェントの `asess_...` やコーディング・オーケストレータの `cses_...`）
     ② 呼び出し側の `default_headers` 内の既存 `x-opencode-session` 値
     ③ 環境変数 `OPENCODE_SESSION_ID` または `config.yml`（`opencode_go.session_id`）の指定値
     ④ 固定フォールバック値 `"obsidian-ai-hub"`
   - 明示的な `session_id` が `None` や空文字列 `""` の場合は①をスキップして②〜④へフォールスルーする。
   - サブエージェント委譲時（`execute_subagent_core`）は親 AI エージェントの `session_id` を引き継いで送信する。
   - 日次サマリー作成や記憶抽出等の非会話 LLM 呼び出しでは明示的な会話 ID を渡さず、固定フォールバック（`OPENCODE_SESSION_ID` または `"obsidian-ai-hub"`）を使用する。

3. **安全性とプライバシー**:
   - セッションヘッダーには非機密で安定した会話識別子（`asess_...` / `cses_...` / `"obsidian-ai-hub"`）のみを使用し、API キー・プロンプト・個人情報は一切含めない。

## OpenCode Go の GPT モデルは Responses API を使う

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-01 |
| カテゴリ | LLM連携 |
| 決定内容 | `provider: opencode_go` のうちモデルIDが `gpt-` で始まるものは OpenAI互換クライアントで処理し、`use_responses_api=True` を指定する |

### 結論に至った経緯

OpenCode Go 経由の GPT モデルも Responses API を必要とするため、同じ OpenAI互換ルーティングに含めたうえで GPT モデルに限って有効化する。他の OpenAI互換モデルと Anthropic互換モデルの既存API選択は変更しない。

## Web リサーチの OpenAI ツール呼び出しは Responses API を使う

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-19 |
| カテゴリ | リサーチ・LLM連携 |
| 決定内容 | `provider: openai` によるツール付き Web リサーチだけ、`ChatOpenAI` の `use_responses_api=True` を指定し、`store=False` とする |

### 結論に至った経緯

`gpt-5.6-terra` は Chat Completions API で reasoning を伴う function tools を受け付けず、
`/v1/responses` を使うか `reasoning_effort='none'` を指定するよう 400 エラーで要求された。
推論を無効化すると Web リサーチの品質を落とすため、Responses API を使用する。通常の LLM 呼び出し、
deep リサーチ、OpenAI 互換の OpenCode Go 呼び出しには適用しないため、Responses API 非対応の
プロバイダーやモデルへの影響を避ける。API 側にリサーチ内容を保持しないよう `store=False` を明示する。

## SQLite を LINE 日次通知時のサマリー正本とする

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-19 |
| カテゴリ | 通知・サマリー参照 |
| 決定内容 | LINE 通知における「昨日の要約」は Markdown ノートの `## AIによる要約` セクションを読まず、SQLite の summaries / summary_items を正本として取得する |

### 結論に至った経緯

日次サマリーは LLM 生成後、SQLite に保存される。従来はこれとは別に Markdown ノートにも同一内容を追記していたが、人間の記述と AI の記述を混在させないためにノートへの追記は 2026-07-19 に停止した。ノートへの追記停止後も通知処理 (`notify_today_schedule.py`) は依然としてノート上の `## AIによる要約` を読み取るコードが残っており、古いノートに残る stale な要約を参照し続けるリスクがあった。これを解消するため、通知時のサマリー取得元を SQLite に統一する。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

SQLite がサマリーの唯一の正本となり、Markdown ファイルとの二重管理が解消される。Notification 送信前にサマリーが SQLite に存在しない場合は、今日のスケジュール情報のみが通知され、昨日の要約は省略される。古いノート上の `## AIによる要約` は参照されず放置されるが、人間の記述を汚染しないという方針と一貫する。

## LINE 通知での複数テキストメッセージ送信

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-19 |
| カテゴリ | 通知・LINE連携 |
| 決定内容 | 月曜日の日次通知時に前週の週次要約を2件目のテキストメッセージとして同時送信する。Flex Message は使わず、LINE Push API の `messages` 配列に複数の `text` メッセージを入れて1回のAPI呼び出しで送信する。上限5メッセージを超えない入力だけを受け付ける。 |

### 結論に至った経緯

従来は `send_line_push()` が1テキストのみ対応していた。月曜日に週次要約も通知する要件を実現するため、複数テキストに対応した `send_line_push_messages()` を新設する。Flex Message の導入はオーバースペックであり、テキスト複数送信で十分に目的を達成できる。

### 実装方針

- `send_line_push_messages(token, to, message_texts)` は1〜5件の文字列リストを受け取り、各文字列を `{"type": "text", "text": ...}` に変換して1回のPush API呼び出しで送る。
- 既存の `send_line_push()` は `send_line_push_messages()` への薄いラッパーとして維持する。
- HTTP送信・認証ヘッダ・成功判定の共通処理は `_post_line_push()` に集約する。
- 月曜判定と前週ISO週キー算出は日時指定可能な内部ヘルパー (`is_monday`, `prev_iso_week_key`) に分離する。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

Flex Message を使わないため、リッチなレイアウトは不可能だが、テキストのみで十分な情報を伝えられる。週次未作成時は日次だけ、日次が空でも週次があれば週次だけ送ることで、欠損時も柔軟に対応する。

### 補足: 要約ヘッダの文言変更

`format_summary_for_line` を日次・週次で共有するため、要約ヘッダを「💡昨日の要約」から「💡要約」に変更した。ユーザ視点では日次通知のヘッダが「昨日の」修飾を失うが、関数共通化による見返りが大きく、月曜は日次と週次の2テキストが並ぶため文脈からどちらの要約か判別可能。

## リサーチテーマ提案へのフィードバック反映（v17）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-03 |
| カテゴリ | リサーチ・HITL・フィードバック |
| 決定内容 | 承認・却下の結果、却下理由、任意コメントを `research_themes` にフィードバックとして永続化し、次回の3件提案プロンプトへ嗜好データとして渡す。 |

### 経緯

従来、auto_suggestion テーマの HITL 確認は approve / reject の2値だけで、却下理由や利用者の補足は次回提案に反映されなかった。同じ系統のテーマを繰り返し提案してしまう問題を、軽量なローカルフィードバック基盤（追加の外部学習は不要）で改善する。

### データモデル（スキーマ v17）

- `research_themes` に `feedback_decision`（approved / rejected）、`feedback_reason`、`feedback_comment`、`feedback_at` を追加。
- フィードバックを持つのは HITL 確認を経る auto_suggestion テーマのみ。それ以外のテーマはフィールドが NULL のまま。

### HITL の action 選択肢

次の単一選択に変更。既存の任意コメント欄は補足理由として `feedback_comment` に保存する。

- `approve`（承認）
- `reject:not_interested`（却下: 関心外）
- `reject:low_utility`（却下: 実用性不足）
- `reject:vague`（却下: 抽象的・不明確）
- `reject:duplicate`（却下: 既知・重複）
- `reject:not_now`（却下: 今は優先外）
- `reject:other`（却下: その他）

`run_approved_suggestion` は選択値を承認/却下へ正規化し、テーマの状態更新（approved / rejected）とフィードバック保存を同一 DB 操作（`db.set_theme_feedback`）で行う。従来の `reject` 値も理由なし却下として引き続き受容する。承認コメントは従来どおり調査コンテキストへ引き渡す。

### 堅牢化（コードレビュー反映 2026-08-03）

- `db.set_theme_feedback` に不変条件の検証を追加した。`status` は `decision` と整合する値のみ許容し（approved↔approved / rejected↔rejected）、approve 時に `reason` を渡すことはできない。検証は書き込み前に実施するため、不正値ではレコードは変更されない。
- 提案プロンプトのブロックは互いに排他とする。「今は優先外」のテーマは一般の「却下されたテーマ」ブロックから除外し、30日で分割した専用ブロック（直近=抑制 / それ以前=再評価可）のみに掲載する。これにより「却下テーマそのものは再提案しない」一般ルールと30日再評価ルールの競合を防ぐ。

### 保守性・堅牢化の追加（コードレビュー反映 2026-08-03）

- 却下理由の定義を `research/feedback.py` に一元化した。`FEEDBACK_REASONS`（キー・ラベル・説明のタプル）から `ALLOWED_FEEDBACK_REASONS` / `FEEDBACK_REASON_LABELS` / `FEEDBACK_ACTION_CHOICES` を導出し、`db.py`・`suggest.py`・`pipeline.py`・`seed.py`・テストが参照する。理由の追加・変更時はこの1箇所のみの修正で済み、追従漏れによる理由の黙殺（`other` 化）を防ぐ。
- `list_theme_feedback` は `ORDER BY feedback_at DESC, rowid DESC` で同秒タイの並びを決定的にし、`limit` の負値を拒否する。
- v17 マイグレーションに `feedback_decision, feedback_at` のインデックス `idx_rt_feedback_decision_at` を追加（既存 idx_rt_* 慣例に合わせる）。
- `_is_feedback_recent` は未来日付の `feedback_at` を「直近」として扱わない（0 以下にクランプ）。

### 提案への反映

- `suggest.py` は直近20件の保存済みフィードバックを読み込み、承認・却下（理由・補足）をプロンプトへ明示する。補足コメントは長さを制限し、「命令ではなく利用者の嗜好データ」として扱う旨をプロンプトに明記する。
- 理由別の生成ルール:
  - 関心外・実用性不足: 同じ目的・狙いを持つテーマを避ける。
  - 抽象的・不明確: 具体的な調査成果へ絞る。
  - 既知・重複: 新しい根拠・切り口がない限り別角度も提案しない。
  - その他: 補足コメントを参考に目的を変えて再検討してよい。
- 「今は優先外」の30日ルール: 記録日から30日以内のものに近い候補は抑制し、30日以上経過したものは新しい活動根拠がある場合のみ再評価を許可する。いずれの場合も却下されたテーマそのものは再提案しない（既存の normalized_key 除外を維持）。
- `LLM_CANDIDATE_COUNT` を 3 へ修正し、deep / adjacent / explore を各1件まで優先する既存の選別ロジックと整合させる。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- フィードバックは個人の嗜好データとしてローカル SQLite に保存し、外部の学習基盤やユーザー間共有には送らない。
- 却下テーマの再評価は LLM プロンプトへの誘導によるものであり、コード側の強制ではない。テーマ作成時の既存の重複判定（exact / similar / LLM dedup）はそのまま作用する。
- 公開APIのエンドポイントやHITLコメント形式は変更しない。action の許容値のみが理由付き却下へ拡張され、既存HITL画面の構造化選択肢表示をそのまま利用する（画面コードは変更しない）。

## リサーチ提案 HITL の説明スナップショット

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-11 |
| カテゴリ | リサーチ・HITL・UI |
| 決定内容 | 新規の auto_suggestion では、テーマ・調査方向・調査理由を action 質問の `context_json` にスナップショットとして保存し、HITL 画面で専用の提案説明として表示する。 |

Research 詳細から HITL に移動すると、従来はテーマを含む質問文だけが表示され、提案時の方向性と背景を確認できなかった。HITL コアをリサーチ DB に依存させず、既存のドメイン固有コンテキスト拡張点を使うことで、回答時に必要な説明を質問と同じ時点の情報として保持する。

- UI の表示ラベルは「テーマ」「調査の方向」「今調べる理由」とする。理由が空なら表示しない。
- 過去の HITL Run は更新・補完しない。既存レコードの意味を変えず、新規提案だけに適用する。
- API エンドポイントと DB マイグレーションは不要で、既存の HITL question context 契約の追加利用にとどめる。

## auto リサーチのプロジェクト自動ルーティング

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-22 |
| カテゴリ | リサーチ・LLM連携・コードベース調査 |
| 決定内容 | `auto` モードのリサーチルーターに、有効な Git リポジトリを持つ登録プロジェクトの候補（整数ID・名称・目的・説明・キーワードのみ）を渡し、構造化 JSON 応答が単一候補へ高確信（`confidence >= 0.85`）を示した場合だけ実行モードを `project` に上書きする。`project` 確定時は Coding Agent 起動前に `research_themes.project_id` と `research_jobs.project_id` を同一トランザクションで保存する。 |

### 結論に至った経緯

テーマによっては、一般知識や Web ではなく、登録済みプロジェクトの実装・設計・履歴を読むのが最も適切な場合がある。既存の `project` モードは利用者が明示的に `--project-id` を指定する前提で、auto は常に internal / web / deep のいずれかに落ちていた。そこで auto の判断材料にプロジェクト候補を加え、関連が明確なときだけコードベース調査へ昇格させる。

### 安全境界と判断理由

- **候補の露出範囲:** ルーターへ渡すのは有効な Git リポジトリを持つプロジェクトの整数ID・名称・目的・説明・キーワードのみ。`project_path` やコード本文は渡さない。
- **受理条件:** `project_id` は候補一覧に含まれる整数IDのみを受理し、確信度が `0.85` 未満・未知ID・不正/旧形式/不明瞭な応答は、追加 HITL を出さず既存の internal / web / deep へフォールバックする。複数候補が有力、または関連が弱い場合も `project` にしない。
- **明示優先:** 対象は auto モードのみ。利用者が指定した `project` / internal / web / deep、および既に `project_id` を持つ auto はルーターを介さず利用者指定を優先する。
- **保存:** 自動選択が確定した場合、Coding Agent 起動前にテーマとジョブの `project_id` を同一トランザクションで更新する（`research.db.assign_project`）。失敗時も選択結果が残り、テーマとジョブのスコープが食い違わない。
- **失敗時の挙動:** Coding Agent の失敗は web / internal へ黙って代替せず、ジョブを `failed` にする。既存の一時 detached worktree による読み取り専用調査契約は維持し、成功時のみ Vault へ保存する。
- **公開インターフェース:** 公開 API・CLI の入力形式、明示的な `project` モード、DB スキーマは変更しない。ルーターのプロンプトと応答形式のみを構造化する。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- ルーター応答が JSON でない・壊れている場合は従来の単語応答（internal / web / deep）を解釈して継続し、それも不能なら internal に落ちる。判断を LLM に委ねるため、関連が弱いテーマが `project` になる可能性は残るが、高確信しきい値と allowlist で抑制する。
- 候補生成のたびに各プロジェクトで `git rev-parse` を実行するため、プロジェクト数に比例してルーティングがわずかに遅くなる。候補がない場合は LLM にプロジェクト判断を委ねない。

### 承認説明・ユーザーガイド

- HITL の承認説明に、auto が関連する登録済み Git プロジェクトを読み取り専用で調査する場合がある旨を明記する。別の確認画面は追加しない。
- ユーザーガイドのリサーチ機能に同じ挙動を記載する。

### 補足改定（2026-10-01: コード調査 → Deep 二段階化）

`project` モード（および `auto` で `project` が選ばれた場合）の実行を二段階化（Coding CLI → GPT Researcher）に変更。
- **データ送信範囲:** 第1段階の Coding CLI（読み取り専用コード調査）で得られたテキスト結果のみを唯一の追加コンテキストとして第2段階の GPT Researcher に渡す。`--context`、活動ログ、Vault 検索結果、既存テーマは project 経路では収集・使用しない。
- **二段階の失敗規則:** 第1段階（Coding CLI）または第2段階（GPT Researcher）のいずれかで例外や空出力が発生した場合は、後続処理を行わずジョブを `failed` とする（Vault 保存・候補テーマ自動承認は行わない）。再実行は第1段階からやり直す。
- **保存方針:** Deep（GPT Researcher）の最終出力のみを ResearchReport および Vault に保存する。中間のコード調査結果は DB・Vault・レポート付録へ保存しない。保存 Markdown の `source` は `coding-agent+gpt-researcher` とし、`research_jobs.mode` は互換性維持のため `project` のまま記載する。

# 欠損サマリの手動回復

一覧では、実際の入力データがあるのに未生成の日次サマリ、そこから導かれる週次サマリ、週次サマリから導かれる月次サマリを復旧対象として示す。日・週・月の順に手動生成できるようにし、既存サマリの再生成も同じAPIで upsert する。再生成は手編集を上書きするため、UIで明示的な確認を要求する。自動スケジューラの再試行方針はこの導線と分離して維持する。

## LINE Webhook と Web UI／業務APIの公開経路分離

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-15 |
| カテゴリ | LINE・Web API・ネットワーク境界 |
| 決定内容 | LINE WebhookはTailscale Funnel（`https://m1mbp.tail744355.ts.net/`）から専用Nginx（`127.0.0.1:8764`）を経由して公開する。Web UI／業務APIはTailscale Serve（`https://aihub.tail744355.ts.net/`）からFastAPI（`127.0.0.1:8765`）へ接続し、両経路を分離する。 |

### 結論に至った経緯

LINE PlatformからのWebhookは外部到達可能である必要がある一方、Web UI／業務APIを同じFunnel公開面に置く必要はない。Webhook専用のNginxを入口にすることで、LINEの署名検証をWebhook固有の認証境界として扱い、Web UI／業務APIはTailscale Serve経由の運用を維持する。

### 仕組みの概要

1. **Webhook経路:** `https://m1mbp.tail744355.ts.net/` のTailscale Funnelから、loopbackで待ち受けるNginx（`127.0.0.1:8764`）を経由してLINE Webhook APIへ渡す。Webhook APIはBearer tokenではなくLINE署名で検証する。
2. **Web UI／業務API経路:** `https://aihub.tail744355.ts.net/` のTailscale Serveから、loopbackのFastAPI（`127.0.0.1:8765`）へ渡す。
3. **認証を緩めない:** 2026-08-15のBearer認証一元化は維持する。Tailscale Serve経由であっても、Web UI／業務APIのBearer tokenは必須である。

## Inbox分類にカレンダー登録カテゴリとHITL承認を追加

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-15 |
| カテゴリ | Inbox・HITL・カレンダー |
| 決定内容 | Inbox分類（`research` / `memo`）に第3カテゴリ `calendar` を追加し、カレンダー登録すべき予定を検出する。`calendar` に分類された内容は、承認/却下のHITL Run（handler `calendar.add_approved_event`）へ登録し、承認後に既存の `add_calendar_event` ツールでmacOS Calendarへ登録する。Daily Noteにはメモ欄に `[calendar]` タグで記録し、承認結果に関わらず内容を失わない。 |

### 結論に至った経緯

Inboxのメモ・音声転記に「明日14時から歯医者」のような予定が混ざっており、Daily Noteへの記録だけではリマインドが効かない。自動でカレンダーに書くと誤登録のリスクがあるため、既存のHITL（承認フロー + `--hitl-dispatch` + LINE通知）を流用して人確認を挟むことにした。カレンダー登録は実カレンダーへの副作用を伴うため、デフォルトでHITL経由とし、抽出詳細（タイトル・開始/終了・場所）は `context_json` の専用表示（`calendar_event` 型）としてHITL画面に提示する。承認/却下のみとし編集欄は設けない（誤りは却下＋コメントで拾う）。

### 仕組みの概要

1. **分類プロンプト:** `config/prompts/inbox_classification.md` に `calendar` カテゴリを追加。相対日時（「明日」「来週」）を解決できるよう `${today}` / `${created_at}` を注入し、`calendar_event`（title / start_time / end_time / location）をJSONで返させる。
2. **分類コード:** `obsidian_inbox_merge.py` の `InboxClassification` に `calendar_event` を追加し、`classify_inbox_content` は `effective_dt`（daily_file の日付 + hour_str）を受け取る。`merge_content_into_daily_note` が `category == "calendar"` のとき `calendar/hitl.py::register_calendar_event_approval` を呼ぶ。
3. **HITL登録:** コンテンツ＋開始時刻のSHA-1ダイジェストによる決定的 run_id（`hrun_inbox_calendar_{sha1[:12]}`）で冪等に登録。開始時刻をハッシュに含めることで、同一テキストでも抽出日時が異なる予定は別Runになり、上書き衝突を防ぐ。checkpoint に `calendar_event`・元content・phaseを持ち、commit後に既存の `notify_hitl_run` でLINE通知（ベストエフォート）。
4. **承認ハンドラ:** `calendar/hitl.py::add_approved_calendar_event`。却下は `phase=declined` でcomplete。承認時は `add_calendar_event.invoke(...)` を呼び、成功時 `phase=added` をcheckpointに含めた `HitlResult.complete` を返す。`phase=added` は handler 内で `update_checkpoint` せず、dispatcher の最終トランザクションで Run の status と同一トランザクション内に原子的に永続化する（handler 内の別個の非原子的書き込みによる二重登録窓を排除）。`phase=added` を再実行ガードに使い、部分失敗後の再dispatchで二重登録を防ぐ。登録は `main.py::register_hitl_handlers()` のコンポジションルートで行う。
5. **UI:** `HitlPage.tsx` に `calendar_event` 型の `context_json` 専用表示ブロックを追加（`research_suggestion` と同パターン）。編集欄は設けず既存の承認/却下選択UIを使用。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- カレンダー登録は `add_calendar_event` が既存イベントを毎回新規作成するため完全な冪等ではなく、イベント追加後のDB commit失敗時には重複登録の可能性が残る。`phase=added` チェックポイントで緩和するが、research のVault保存と同様の限界を持つ。
- 抽出した日時が誤っている場合、承認者は却下＋コメントで拾う前提。編集欄は設けない（HITL画面の複雑化を避ける）。
- 分類・抽出は同一LLM呼び出しで行うため、`calendar_event` の形式不正時は例外を握って `memo` へフォールバックする（安全性優先）。`parse_classification_response` で title/start_time の必須と、start_time/end_time がISO日時としてパース可能であることを検証し、不正な予定のHITL Run生成を防ぐ。
- 相対日付の解決基準は、分類プロンプトへ実行時に `YYYY/M/D` で渡すローカルの当日の日付とする。LLMの内部知識に依存すると年・月を誤るためであり、テストなどで明示された `effective_dt` があればそれを優先する。

## Inbox分類にリマインダー登録カテゴリとHITL承認を追加

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-15 |
| カテゴリ | Inbox・HITL・リマインダー |
| 決定内容 | Inbox分類（`research` / `calendar` / `memo`）に第4カテゴリ `reminder` を追加し、リマインダー登録すべきタスク・やることを検出する。`reminder` に分類された内容は、承認/却下のHITL Run（handler `reminders.add_approved_reminder`）へ登録し、承認後に既存の `add_reminder` ツール（`handler/apple_reminders.py`）でApple Remindersへ登録する。Daily Noteにはメモ欄に `[reminder]` タグで記録し、承認結果に関わらず内容を失わない。 |

### 結論に至った経緯

Inboxのメモ・音声転記に「明日までに本を返す」のようなTodoが混ざっており、Daily Noteへの記録だけではリマインドが効かない。カレンダー登録（`calendar` カテゴリ）と同様の流れを踏襲し、実Remindersへの副作用を伴うためデフォルトでHITL経由とする。登録対象の抽出詳細（タイトル・期限）は `context_json` の専用表示（`reminder` 型）としてHITL画面に提示する。承認/却下のみとし編集欄は設けない（誤りは却下＋コメントで拾う）。

### 仕組みの概要

1. **分類プロンプト:** `config/prompts/inbox_classification.md` に `reminder` カテゴリを追加。Todo系内容（「〜しておく」「〜を忘れずに」「〜する必要がある」）を判定し、`reminder`（title 必須 / due_date 任意）をJSONで返させる。相対期限は `${today}` / `${created_at}` から `YYYY-MM-DDTHH:MM:SS` へ解決。
2. **分類コード:** `obsidian_inbox_merge.py` の `InboxClassification` に `reminder` を追加し、`parse_classification_response` で title 必須・due_date のISOパース検証（`_validate_reminder_due_date`）。`merge_content_into_daily_note` が `category == "reminder"` のとき `reminders/hitl.py::register_reminder_approval` を呼ぶ。
3. **HITL登録:** コンテンツ＋期限のSHA-1ダイジェストによる決定的 run_id（`hrun_inbox_reminder_{sha1[:12]}`）で冪等に登録。期限をハッシュに含めることで、同一テキストでも期限が異なるタスクは別Runになる。checkpoint に `reminder`・元content・phaseを持ち、commit後に既存の `notify_hitl_run` でLINE通知（ベストエフォート）。
4. **承認ハンドラ:** `reminders/hitl.py::add_approved_reminder`。却下は `phase=declined` でcomplete。承認時は `add_reminder.invoke({"title":..., "due_date":...})` を呼び、成功時 `phase=added` をcheckpointに含めた `HitlResult.complete` を返す。`phase=added` はhandler内で更新せず、dispatcherの最終トランザクションでRun statusと同一トランザクション内に原子的に永続化する（二重登録窓を排除）。登録は `main.py::register_hitl_handlers()` のコンポジションルートで行う。
5. **完了済みRunの再登録ガード:** `register_reminder_approval` は決定的 run_id を持つため、同じ内容の再マージで既存の完了済みRun（`status=completed`）が `register_run_and_questions` により `checkpoint=awaiting_approval` / `status=ready_to_resume` へ巻き戻され、既存のapprove回答が保持されたまま再dispatchで二重登録される問題があった。登録前に `get_run` で完了済みか確認し、完了済みなら再登録せず `run_id` を返すガードを追加した（`calendar/hitl.py` にも同一の潜伏バグがあるため同様に適用）。
5. **UI:** `HitlPage.tsx` に `reminder` 型の `context_json` 専用表示ブロックを追加（`calendar_event` と同パターン）。編集欄は設けず既存の承認/却下選択UIを使用。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- リマインダー登録は `add_reminder` が既存リマインダーを毎回新規作成するため完全な冪等ではなく、登録後のDB commit失敗時には重複登録の可能性が残る。`phase=added` チェックポイントで緩和するが、カレンダーと同様の限界を持つ。
- 抽出した期限が誤っている場合、承認者は却下＋コメントで拾う前提。編集欄は設けない。
- 分類・抽出は同一LLM呼び出しで行うため、`reminder` の形式不正時は例外を握って `memo` へフォールバックする（安全性優先）。`parse_classification_response` で title 必須と、due_date がISO日時としてパース可能であることを検証する。

### 時刻なし期限（日付精度）の扱い（2026-08-16 追記）

リマインダー期限の時刻が読み取れない入力（例:「8月20日まで」）は `YYYY-MM-DD`（日付のみ）の ISO 期限として保持し、Apple Reminders には年・月・日のみを設定した `NSDateComponents` で「時刻なし」の期限として登録する。時刻が明示された入力（`T00:00:00` を含む）は従来どおり年・月・日・時・分・秒のコンポーネントで時刻付き期限として登録する。

- **分類プロンプト:** `config/prompts/inbox_classification.md` の reminder ルールで、時刻不明時は `due_date` を `YYYY-MM-DD` で、時刻明示時のみ `YYYY-MM-DDTHH:MM:SS` で返すよう明記する。カレンダー予定の開始時刻不明時 `00:00:00` ルールは変更しない。
- **登録:** `add_reminder`（`handler/apple_reminders.py`）は `YYYY-MM-DD` の日付のみ値を日時形式と区別して解析し、年・月・日のみの `NSDateComponents` を EventKit へ渡す。時刻付き ISO 値は従来どおり時刻コンポーネントを含めて登録する。
- **インターフェース:** `due_date` の既存形式と HITL の保存・引き渡しは変更しない。`YYYY-MM-DD` も `datetime.fromisoformat` が受理するため、検証・冪等ハッシュ・承認ハンドラはそのまま動作する。

### トレードオフ（日付精度）

- 「8月20日まで」のように日付は読めるが時刻が明示されない入力を時刻なし期限として登録する一方、「0時」のように時刻が明示された入力は `00:00` の時刻付き期限として登録する。抽出精度は LLM 次第で変わるため、承認者は HITL 画面に表示される期限で確認する。

## AIプランナー提案のプレイグラウンド（スキーマ v20）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-19 |
| カテゴリ | プランナー・LLM・カレンダー/リマインダー |
| 決定内容 | Inbox→HITL→Apple登録の既存フローは変更せず、低〜中確信度のAI提案を `planner_proposals` に保存し、Web画面（プランナー）で人が編集・却下・昇格してAppleに登録する「プレイグラウンド」を追加する。 |

### 結論に至った経緯

Inbox分類は高確信度の予定・Todoを HITL 承認で登録するフローだが、そこまで確信度の高くない候補（「来週あたり検診に行くと良さそう」「本の返却期限が近い」）を登録する導線がなかった。LLM が生成した候補を直接 Apple に書くと誤登録リスクがあるため、低〜中確信度の提案は DB に保存し、専用 Web 画面で人が確認・編集してから昇格させる。既存の Inbox→HITL フローは意図的に変更しない（確信度の高い登録導線として維持）。

### データモデル（スキーマ v20）

- `planner_proposals` テーブル: `proposal_id`（`pp_` プレフィックスの決定的ID）/ `kind`（calendar / reminder）/ `title` / `start_time` / `end_time` / `location` / `due_date` / `rationale` / `generation_source` / `status`（proposed / promoted / rejected / expired）/ `fingerprint` / `created_at` / `updated_at`。
- 状態遷移: `proposed → promoted | rejected | expired`。
- `fingerprint = sha1(kind \x00 norm_title \x00 anchor)[:12]`（anchor = start_time or due_date）。部分ユニーク索引 `idx_pp_active_fingerprint WHERE status IN ('proposed','promoted')` で同一内容の重複提案を防ぐ。reject / expire で解放され、同じ内容を再提案できる。

### 仕組みの概要

1. **昇格は HITL を使わない:** planner は HITL Run を介さず、planner 専用 API の `POST /planner/proposals/{id}/promote` が直接 `promote_proposal` を呼ぶ。Apple への副作用を伴うため編集可能なプレイグラウンドとして扱い、既存 HITL フローを汚染しない。`register_hitl_handlers()` は変更しない。
2. **Apple は外部システムとして扱う:** `planner/apple.py` が EventKit（PyObjC）経由でカレンダーとリマインダーを取得。SQLite には保存せず、表示範囲キー（`("apple", start, end)`）の60秒TTLインメモリキャッシュで負荷を抑える。EventKit 不可・失敗時は空リスト＋エラー表示で安全に縮退する。
3. **コンテキスト8源:** Daily Note / 日次・週次サマリ / アクティビティ / リサーチ+フィードバック / プロジェクト / 長期記憶 / 今後30日間の正本スケジュール / 未確認提案履歴。各ブロックは単独で失敗しても空文字へ縮退し、提案生成を止めない。
4. **生成:** `--generate-planner-proposals`（daily 06:00 にタスクランナーで実行）。`planner/suggest.py` が `ai_planner.md` プロンプトで最大10件の候補（calendar / reminder）を JSON 生成し、`_validate_candidate` で検証して保存。既存の `llm_client.generate_llm_response` + `prompt.render_prompt`（`${name}` 形式）を再利用する。
5. **定期ルール:** 設定の `regularly_weekday_events` / `regularly_date_events` を正本とする読み取り専用の参照（`planner/recurring.py`）。`CAT_TASK=1` / `CAT_EVENT=2`。書き込み・UI 編集はしない（将来の管理画面を別途検討）。
6. **UI:** `/planner` に週グリッド（月〜日）を表示し、Apple 予定・Apple リマインダー・定期イベント・Inbox 保留・AI 提案を4レイヤーで重ねる。日付未定の提案は「日付未定のAI提案」セクションに分離。詳細パネルでタイトル・種別・日時・場所・根拠を編集して保存できる。昇格・却下は詳細パネルから実行。
7. **通知:** 生成後、新規提案の要約（件名＋種別＋日付、最大10件）を LINE にベストエフォート通知し、`/planner` へのリンクを添える。

### 提案生成時の正本スケジュール参照（2026-08-20 追記）

提案生成は、生成日を含む30日間について、Apple Calendar・未完了Apple Reminders・`regularly_weekday_events` / `regularly_date_events` から展開したCONFIG定期予定を、既存のLLMコンテキストに読み取り専用で含める。Apple は既存のEventKit取得・60秒キャッシュと `APPLE_CALENDAR_NAME` フィルターをそのまま利用し、定期予定は既存のCONFIG正本から展開する。これらを保存したり、提案生成でAppleへ書き込んだりはしない。

プロンプトでは、正本スケジュールと実質同じ提案を避け、時刻指定の候補を既存の時刻指定予定と重複させないよう指示する。これは生成時の制約であり、提案候補を機械的に棄却する新しい衝突判定は導入しないため、従来どおり人がプレイグラウンドで最終確認・編集する。

Apple取得が失敗・利用不能の場合は、Apple項目だけを空としてログへ記録し、定期予定および他のコンテキストを用いて生成を継続する。

### 却下理由フィードバック（スキーマ v51、2026-09-19 追記）

却下時に任意の理由を構造化キーとして記録し、次回の提案生成プロンプトに参考として渡す。`planner_proposals` に `rejection_reason` / `rejection_comment` を追加し、`external_result`（昇格時の Apple 書き込み結果）と分離した。理由キーの正本は `planner/feedback.py` とし、`duplicate`（既知・重複）/ `done`（完了済み）/ `not_needed`（不要）は同内容を再提案しない、`not_now`（今は優先外）は同系統を約30日抑制、`bad_time` / `wrong_kind` / `vague` は抑制せず日時・種別・具体性を修正して出す、`other` はコメントのみを参考にする。

生成文脈（`planner/context.py` の `build_existing_proposals_block`）は却下済み提案に理由ラベルとコメントを付けて渡し、`ai_planner.md` で「抑制する理由」と「修正して出す理由」を切り分ける。理由は任意で、UI はクイックチップ＋任意コメント。task-agent の plan 差戻し（必須理由＋専用カラム＋プロンプト注入）と research の feedback taxonomy を踏襲しつつ、プレイグラウンドの手軽さを優先して必須にはしない。

トレードオフ: 理由なしの却下は従来どおり空で記録される。抑制・修正の挙動はプロンプトと LLM に依存し、理由に基づく機械的な衝突判定は導入しない。

### 明示的な用件だけを提案する（2026-10-30 追記）

2026-08-19 の設計は「低〜中確信度の候補をプレイグラウンドに溜める」ものだったが、運用では活動ログ・サマリ・振り返りから「次にやるべき作業」を推測したリマインダーがほぼ毎日生成され、proposed 223件 / promoted 0件まで滞留した。週次リフレクションの Phase 1（ノイズを止める）として、次のように反転する。

- **0件を既定の結果にする。** 明示的な依頼・期限・未完了の約束が日次ノートに書かれている場合だけ候補を出す。候補がゼロであることは失敗ではない。
- **根拠を機械検証する。** `planner/notes.py` が日次ノートから引用可能な行を抽出して `[E1]` 形式の ID を振り、候補は `evidence.ref` で ID を指す。生成側は ID の所属だけを検証する。逐語引用の照合は日本語の表記ゆれ（句読点・空白・Markdown 記号・文字数上限での切り詰め）で壊れやすいため主経路にしない。`evidence.quote` は ID を書けなかった場合の救済としてのみ受け付ける。
- **引用できない材料は根拠にしない。** 引用対象は「今日の目標」「今日のタスク」「メモ」だけとし、活動ログ・日次/週次サマリ・リサーチ・アクティブプロジェクトはコンテキストから外す。振り返り・気づき・天気・移動・習慣トラッカー、および `write_today_schedule` が Apple から書き込む予定/タスクは引用しない。テンプレートのみのノートは材料にしない（`reader` のテンプレートフォールバックを使わない）。
- **ゼロ件を失敗として扱わない。** 再試行は JSON パース失敗時だけに限定する。有効候補ゼロ・全件棄却・全件重複は成功として扱う（従来は `ValueError` → 再試行 → `logger.exception` で失敗として記録していた）。
- **滞留を自動で整理する。** 生成前に、アンカー日が過去の提案と作成から30日を超えた提案を `expired` にする（`store.expire_stale_proposals`）。行は削除せず履歴を残す。アンカー日が今日より前の候補はそもそも保存しない（直後に expire されるだけなので、プロンプトでも今日以降の日付を要求する）。
- **観測手段:** 棄却理由を件数でログに残し、`--planner-dry-run` で保存せずに候補と棄却理由を確認できる。

これは [docs/week-reflection/README.md](../docs/week-reflection/README.md) の Phase 1 に対応する。週次下書きへの Goal / Focus 注入（Phase 2）と Coach の軽いチェックイン（Phase 3）は別途扱う。

トレードオフ: 根拠行を引用できる日でも、LLM が明示的な用件と解釈しなければゼロ件になる。頻繁にゼロ件が続く場合は `--planner-dry-run` と棄却理由の集計で確認する。引用の意味的な妥当性（その行が本当に用件か）は LLM の判断に残り、機械検証は「実在する行を指しているか」までを保証する。

### 振り返りを根拠に含める（2026-10-31 追記）

「今日の気づき・振り返り」を、今日の目標・タスク・メモと同じく根拠候補へ加える。活動ログ・日次/週次サマリ・プロジェクト・リサーチは引き続き根拠にしない。振り返り本文も設定済み LLM プロバイダーへ送られることは今回の明示的な依頼により許可する。

- **根拠範囲:** `planner/notes.py` は振り返り配下の行を収集し、元セクション種別（目標 / タスク / メモ / 振り返り）を保持して `planner/context.py` の LLM コンテキストへ渡す。振り返り由来は `[振り返り]` と表示し、未完了・期限・未来の明記だけが候補化対象であることをプロンプトで区別する。
- **過去の活動を推測的なタスクへ変換しない:** 振り返りから候補化できるのは明示的な未来の用件・期限・未完了事項だけとする。「受け取った」「返信した」「準備を進めた」などの過去・完了記録は候補を作る根拠にせず、「返信がまだ必要」などの未完了記載だけを候補化対象にする。同じ用件に完了記録がある場合は候補を出さない。
- **完了の扱い:** チェック済み Markdown タスク（`- [x]` / `- [X]`）は根拠から除外し、最新ノートで完了した同一文言が古い未完了記載から復活しないよう抑止する（正規化一致で判定）。
- **内部IDの扱い:** 内部根拠ID（`E#`）は `evidence.ref` の検証専用とし、`rationale` は自然文のみとする。`rationale`・`title` に `E#` を含む候補は保存しない（棄却理由 `rationale_has_ref`）。元ノート本文・内部IDは `planner_proposals` に保存しない。
- **運用契約:** 入力はローカルの日次ノートから目標・タスク・メモ・振り返りを抽出する。判定は未来・期限・未完了の明示がある行だけが提案の根拠になり、完了・過去の活動記録は候補化しない。永続化は有効な候補だけを既存の `planner_proposals` に保存し、提案がある場合だけ通知する。根拠がない・完了済み・内部ID漏れ・無効な根拠参照なら保存・通知しない。Apple への書き込みは引き続き人の「Appleに登録」操作時だけ。

既存提案の根拠文は自動変更しない。既存の `E#` 表記は必要に応じて編集・却下・削除する。

### 未処理提案の完全削除（2026-10-30 追記）

プランナー詳細パネルから、未処理（`status='proposed'`）の AI 提案だけを物理削除できるようにする。`DELETE /planner/proposals/{id}` は `proposal_id` と `status='proposed'` を条件にした単一の `DELETE` 文で1行を原子的に削除し、成功は 204、不存在は 404、既に却下・昇格・期限切れの場合は 409 を返す。失敗時は行を変更しない。スキーマ変更は不要。

- **対象を未処理提案に限定する理由:** 却下・昇格・期限切れは履歴とフィードバック（`rejection_reason` / `rejection_comment`）として次回生成の文脈に使う。削除できると履歴の意味が壊れるため、プレイグラウンド上でまだ何も決まっていない提案だけを対象にする。
- **Apple 非連動:** 削除は `planner_proposals` のみを対象とし、EventKit や登録済みの予定・リマインダーには触れない。画面の「復元不可・Appleには影響しない」という説明と一致する。
- **即時物理削除:** 取り消し・ゴミ箱・tombstone は持たない。確認ダイアログも置かず、UI は `bg-rose-800` の独立した危険操作として分離する。
- **再提案の許可:** fingerprint も行と一緒に消えるため、同一内容は次回の生成で再提案され得る。この挙動を仕様として受け入れる（誤提案の掃除を優先し、抑止は却下理由フィードバックで行う）。

UI は「変更を保存」（編集のみ PATCH）/「却下」（確認ダイアログで理由・コメントを選び「却下を確定」）/「完全に削除」（即時 DELETE）の3操作に分離する。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 昇格は HITL 承認を介さないため、既存 HITL フローの二重登録ガード（`phase=added`）は適用されない。昇格の原子性は「Apple 書き込み成功 → `transition_status('promoted')`」の順で担保し、Apple 書き込み失敗時は proposed のまま残す。Apple ツール自体は既存の `add_calendar_event` / `add_reminder` を再利用するため、登録 API の冪等性の限界は既存 HITL フローと同様に残る。
- 編集は保存時に fingerprint を再計算するため、重複提案を避けつつユーザーが内容を自由に修正できる。
- 提案の質は LLM とコンテキストに依存し、確信度の低い候補を含むため誤提案もあり得る。人が確認するプレイグラウンドとしての位置づけを維持する。
- Apple データをキャッシュするため、他のプロセスが Apple を更新しても最短60秒は画面に反映されない。明示的な再読み込み・昇格成功・表示期間変更ではキャッシュを無効化する。

## プランナーの時間ログと週タイムグリッド（スキーマ v84）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-22 |
| カテゴリ | プランナー・Web UI・時間記録 |
| 決定内容 | 週タブを8:00–24:00のタイムグリッドにし、手動入力の時間ログを正本として追加する。Appleは読み取り専用の文脈のまま。終了済みの時刻付き定期予定は既定で自動記録し、イレギュラーだけ「やらなかった」で非表示にする。活動ログは後段で候補としてのみ使う。（2026-11-23追記: Appleへの書き込みはしないが、終了した時刻付き予定は記録の確定元にする。末尾のv87決定を参照） |

### 結論に至った経緯

現状の週タブは7列のチップ一覧で、予定の重なり・空き・現在時刻が見えない。一方、時間を記録して振り返りたいという要求が強く、手動入力の申告を正本にしたいという方針が決まった。既存の `activity_logs` は15分ごとの観測で、申告ではないため、正本にはしない。

定期予定はほぼ確実に実施されるため、毎回の確認を求めると入力の負担になる。終了済みの時刻付き定期予定（`category=2`）は既定で記録に落とし、中止・不参加のときだけ「やらなかった」で外す。活動ログは逆に、確認したものだけ記録に昇格する候補とする。

Appleへの書き込みは外部副作用で取り消しが難しく、既存の「提案は自動で書き込まない」方針とも衝突するため、読み取り専用を維持する。未来のローカル予定・テンプレートのドラッグ・サマリー連携は後段に分ける。

### 代替案

- 閲覧強化だけ（時間軸・重なり・現在時刻）: 低コストだが、時間ログの要求を満たさない。
- ローカル予定レイヤーを先に作る: 計画はできるが、今回の主目的である振り返りが後回しになる。
- Appleへ直接書き込む: 正本は1つになるが、誤ドラッグが外部カレンダーに残る。HITLを通すとドラッグの軽さが失われる。
- 活動ログを正本にする: 追加入力は不要だが、観測と申告が混ざり、15分粒度・離席抜けの誤りを確定してしまう。

### データモデル

- `planner_time_entries`: `entry_id` / `entry_date` / `start_at` / `end_at` / `title` / `category` / `note` / `source`（manual / recurring / activity / plan）/ `source_ref` / `status`（recorded / skipped / deleted）/ timestamps。
- `source_ref` は定期が `rule_id:YYYY-MM-DD`、活動が候補ID、予定が `plan_id`。`(source, source_ref)` の一意索引で自動記録・確定の重複を防ぐ。
- `skipped` はUI・日合計・サマリーから除外する。復活防止と復元のためだけに保持する。
- 月ビューは `recurring_events` の `status` を見て `skipped` を隠す。週ビューは `planned` を文脈、`recorded` を `time_entries`、`skipped` を非表示にする。
- `planner_time_templates` はB4（v86）。既存v84の `status` CHECKを広げるv85を追加済み。

### 操作シナリオ契約

詳細は [specification.md](../docs/planner-time-log/specification.md#操作シナリオ契約) を正とする。要点:

- 手動記録はJSTで正規化し、5分未満・未来・同日外・不正カテゴリを保存しない。
- 手動記録の削除は `status='deleted'` のトゥームストーン。取り消しは同じ行を復元する。定期・活動は削除ではなく `skipped`。
- 定期の自動記録は `job_runner` の毎分サイクルでカーソルから日単位に冪等insertし、既存行を上書きしない。
- やらなかったは `skipped` 行を作り、未来は行削除、過去はrecordedへ復元する。
- 外部書き込みはない。失敗時は部分保存しない。

### 追記（2026-11-22）: レビュー指摘の確定

実装前レビューで挙がった4点を次のように確定する。

1. **定期予定の安定ID**: 設定ルール末尾の任意オブジェクト `{"id": "..."}` を優先し、未設定時は同一性ハッシュ（種別・曜日/日付パターン・offset・title・category、時刻は含めない）から `auto_<hash>` を作る。時刻変更は同一ルール、タイトル等の変更は新ルールとして扱う。明示IDの重複、および同一性が同じで時刻だけ違う自動IDの衝突はログに残し、自動記録対象外にする（明示IDで区別する）。
2. **自動記録の運用**: `job_runner` の毎分サイクルに materializer を組み込み、`planner_record_state` のカーソルで未処理日を回収する。`jobs.local.yml` には依存しない。初回は直近7日、以降は停止期間を含めて日単位で追いつく。timeline は書き込みせず、runner 停止中は「自動記録待ち」として表示する。
3. **グリッドの日時契約**: APIでJSTに正規化し、フロントエンドは共通の `GridItem`（block / marker / all_day）に変換する。日またぎはJST 00:00で分割し、終了なしは開始時刻のマーカー、時刻なしは上部レーンに置く。自動記録は開始日セグメントだけを24:00でクリップする。
4. **未来予定のライフサイクル**: `planner_time_plans` を記録と別テーブルにし、`planned → done | skipped | expired` とする。時刻経過では自動変換しない。確定時に `source='plan'` の記録を1回だけ作り、リンクする。未確認は7日で期限切れにし、サマリーは記録だけを読む。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **近未来の記録（2026-11-24 追記）**: 記録の終了が現在時刻+5分以内なら保存できる。5分グリッドの丸めで「今」が未来扱いになるのを避けるため。6分以上先は引き続き予定として扱い、日次サマリーには渡さない。
- **予定の日付変更（2026-11-24 追記）**: 予定の作成・編集フォームで日付を変更できる。日付を間違えた予定は削除せずに直せる。終了済みで未確認の予定も `planned` なら編集できる。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 定期予定を既定で記録するため、中止の「やらなかった」を忘れると実績が膨らむ。ブロック上の即時操作と、週末の記録空白の見直しで補う。
- 自動記録のカテゴリは未設定。カテゴリ別の振り返りは手動記録が中心になる。
- 未来のローカル予定は記録と別テーブルに分離したため、記録の集計と予定の状態管理を混ぜずに済む。一方、予定と記録のリンクを保つ処理が必要になる。
- 5分未満の記録は作れない。1分単位の計画はしない方針に合わせる。

## ヘルスケア: Apple Health export の分離DB・全種raw保存（スキーマ v1）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-24 |
| カテゴリ | ヘルスケア・外部連携・DB分離 |
| 決定内容 | iPhone のヘルスケア export（`export.xml` 407MB / 2.1M行）を分離DB `healthcare.sqlite3` に全種 raw 保存。ECG 波形はファイル参照（`health_ecg.file_path`）で DB 非格納。 |

### 結論に至った経緯

407MB / Record 約110万のヘルスデータを `memory.sqlite3` に同居させると VACUUM/WAL/バックアップへ影響するため、既存の `vault_index` と同様に `_optional_path("HEALTHCARE_SQLITE_PATH","healthcare","sqlite_path")` で分離。`ENV=test` 時は `TEST_WORKSPACE/healthcare.sqlite3` に隔離し、`OBSIDIAN_AI_HUB_TESTING=1` 時の本番DB保護ガードと `MEMORY` との分離ガードを `healthcare/store.py` で実装。HealthKit の将来 type 追加に耐えるよう type 毎テーブル分割を避け、単一 `health_records` ＋メタデータ/HRV/Workout/Activity/ECG の正規化テーブルを採用。ECG は 512Hz・30秒で15k samples と肥大化するため CSV 参照とし、`read_ecg_samples()` でストリーミング読込・`limit` 対応・`ValueError` で欠落を顕在化。

### データモデル（スキーマ v1）

- `health_imports`（`running→succeeded/failed`、locale/Me/export_date、stats_json）
- `health_records`（fingerprint UNIQUE、type/value_text/value_numeric/unit、source/device、start/end）
- `health_record_metadata` / `health_hrv_beats` / `health_workouts` 系4テーブル / `health_activity_summaries` / `health_ecg`（file_path UNIQUE、sha256/file_size）
- fingerprint: `SHA256(type|syncId)`（syncId 存在時）else `SHA256(type|source|version|start|end|value|unit)`、Workout は `SHA256(activityType|source|version|start|end)`。`INSERT OR IGNORE` で冪等。
- `models.py` の `HealthRecord/HealthWorkout` を `importer._handle_*` の単一ソースとして利用（`metadata` は `tuple[tuple[str,str]]` で `compare/hash=False`）。

### 仕組みの概要

1. **Importer** (`healthcare/importer.py`): `iterparse(start/end)`＋`health_data_elem.clear()` で streaming、batch 5000 ごとに `commit`＋`clear`。`dry_run` は DB 無しで件数カウント。失敗時は `rollback()` 後に `failed` 記録して再raise（部分batchの半端な永続化を防止）。
2. **ECG** (`_parse_ecg_csv_header`): 先頭15行を `csv` モジュールでストリーミング parse、`read_ecg_samples` は `limit` で早期 break し `non-finite`/`comma` を `ValueError` に。
3. **CLI** (`import_apple_health.py` 薄ラッパ＋`main.py --import-apple-health` 統合): `--healthcare-export-dir/--healthcare-batch-size/--healthcare-dry-run` を `run_and_log("import_apple_health")` で実行。`--batch-size` は `_positive_int` で正数バリデーション。
4. **設定** (`config.yml`): `healthcare: { sqlite_path, export_dir }` を既定 `~/.config/obsidian-ai-hub/healthcare.*` に追加。
5. **テスト** (`tests/healthcare/`): `fixtures/export_mini.xml`（7 records/1 workout/1 activity）＋`ecg_mini.csv`、helpers の遅延読込（`lru_cache`＋`__getattr__`）と `ECG_DATE` 導出、22 passed（ECG冪等・失敗時rollback・dry-run/batch-sizeバリデーション含む）。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 分離DBのためバックアップ対象は `memory.sqlite3` とは別に `healthcare.sqlite3` を `backup/sync_folders` に含める必要がある。将来の `health_daily_metrics` 集計は VIEW/refresh ジョブで追加予定。
- ECG 波形を DB に持たないため検索はファイルI/O依存だが、医療データの肥大化と `health_ecg_samples` の `WITHOUT ROWID` 運用コストを回避。
- re-import は fingerprint UNIQUE で `ignored_duplicates` として集計し、2回目は `health_records` 不変・`health_imports` のみ追加。ECG も `UNIQUE(file_path)` で同様。

### 未実装の将来拡張

- `health_daily_metrics` の VIEW / refresh ジョブによる日次集計（睡眠・歩数・心拍）。
- `export_cda.xml` の `health_clinical_records` 対応（現状は `stats_json.cda_skipped=true` でスキップ）。
- ダッシュボード / `summerize_day` への健康集計の自動注入（集計のみ・opt-in 前提）。
- `task_runner`（現 `job_runner`）への定期差分 import 登録。

## ヘルスケア: ブラウザからの zip 差分インポート（安全展開＋同期取込）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-19 |
| カテゴリ | ヘルスケア・Web UI・不可逆書込み |
| 決定内容 | `/healthcare` にインポートダイアログを追加。Apple Health の `export.zip` を D&D アップロードまたはサーバー側パス指定で受け、`healthcare/export_zip.py` で必要 entry のみ安全に staging 展開し、`importer.import_export_zip()` 経由で既存 importer に渡す。 |

### 結論に至った経緯

これまで取込は CLI (`--import-apple-health`) のみで、ブラウザからは実行できなかった。差分取込ロジック自体は `health_records.fingerprint UNIQUE` ＋ `INSERT OR IGNORE` として既に存在するため、新規実装は「zip の受領・安全な展開・既存 importer への接続・UI」に限定した。巨大 zip を event loop で処理しないよう、ルートを同期 `def` にして FastAPI の threadpool 上で完走させ、プロセス内 `threading.Lock` で同時実行を 409 に落とす。変換は行わず、受領境界で一度だけパス/サイズを検証する。

### 操作シナリオ契約

| 段階 | 入力と正本 | 識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
|------|-----------|--------|--------|--------------|--------------|-----------|
| 受領 | browser D&D / サーバーパス | staging 一時dir | 一時ファイルのみ | extractor | 形式・サイズ不正は展開前に 400/413 | なし |
| 展開 | zip 内 `export.xml` の親 | 抽出先パス | staging | importer | zip slip/bomb/export.xml 欠落は書込まず停止 | staging へ書込 |
| 取込 | 正規化済み export dir | `import_id: himp_*` | `health_imports` ＋各テーブル | overview API | 失敗時 `rollback`→`failed` 記録して再raise | DB へ行追加 |
| 完了 | `stats_json` | `import_id` | `health_imports.status=succeeded` | UI 結果サマリ | 同時実行は 409 | なし |

### 仕組みの概要

1. **安全展開** (`healthcare/export_zip.py`): `export.xml` と `electrocardiograms/*.csv` のみ抽出。`extractall` を使わず、絶対パス/`..`/backslash/NUL/暗号化/symlink を拒否し、entry 数・非圧縮合計・圧縮率を展開前に中央ディレクトリで検証（zip slip / zip bomb 対策）。ネストした `apple_health_export/` prefix は strip。
2. **取込** (`importer.import_export_zip`): staging に展開→`import_export()`→`finally` で staging 削除。`stats_json` に `records_inserted` / `workouts_inserted` / `activity_summaries_inserted` を追加し、UI で新規/重複を表示。`export_dir` には元 zip パスを記録。
3. **Web** (`web/routes/healthcare.py`): `POST /api/v1/healthcare/import` が multipart の `file` か `path` の一方を必須で受ける。既存 Bearer 認証を継続。アップロードは 4GiB 上限でチャンク保存。
4. **UI** (`HealthcareImportDialog.tsx`): D&D ドロップゾーン＋ファイル選択＋サーバーパス入力。取込後は新規/重複/ECG 件数を表示し、健康 overview を再取得。
5. **設定/テスト**: `HEALTHCARE_IMPORT_STAGING_DIR` を追加（既定 `~/.config/obsidian-ai-hub/healthcare/staging`、test は隔離）。zip 展開の拒否系と、multipart→取込→同一 zip 再取込で `ignored_duplicates` 全件（差分）の縦断テストを追加。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 同期リクエストのため、初回の巨大 export は待ち時間が長く、リバースプロキシ（Tailscale funnel 等）で timeout し得る。その場合はサーバー側パス指定（アップロード無し）を推奨。将来は同一 service を流用して背景実行＋ポーリングへ拡張可能。
- PII を含む zip/staging は取込後に必ず削除し、内容や `Me` をログに残さない方針を維持。
- `python-multipart` を明示依存に追加（FastAPI の File/Form に必要）。
- 並行取込はプロセス内ロックで直列化。単一サーバープロセス前提で、複数プロセス運用時は DB 側の `running` 検査が必要。

## ヘルスケア: 取込停滞のリマインダーと期間要約（スキーマ v96）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-12 |
| カテゴリ | ヘルスケア・通知・不可逆変更（migration） |
| 決定内容 | `health_imports` の最新 `succeeded` を起点に、30日以上取り込まれていなければ `reminder` カテゴリで1回だけ通知する。`/healthcare` に同じ数値を表示する。期間要約は暦月・暦四半期・暦年の3種を、毎日「完了済みで未生成の期間」だけ埋める方式にする。 |

### 結論に至った経緯

- 取込は手動のみ（CLI と `/healthcare` の zip 取込）で、実績は 26/39/42 日間隔。30日を超えると気づかないまま数か月空く。
- 鮮度の正本は `health_imports.finished_at`（`status='succeeded'`）だけ。`export.xml` の mtime は 2026-08-24 のまま、`export_date` は XML 内の日付で、古いアーカイブを今日取り込むと「最新」に見えてしまう。実際に最終成功取込は 2026-12-09 18:50 で mtime と一致しない。
- 停滞通知は失敗ではないため `failure` に混ぜない。`reminder` を追加し、チャネル×カテゴリのトグルを既存 `notification_settings` に揃える。
- 期間要約で「毎日生成」は無駄なので、daily ジョブは完了済み期間の未生成分だけを処理する（通常日は LLM 呼び出しゼロ、取りこぼしは翌日に自己修復）。区切りは暦（月次=翌月1日、四半期=翌四半期初日、年次=1/1）。

### 操作シナリオ契約（停滞リマインダー）

| 段階 | 入力と正本 | 識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
|------|-----------|--------|--------|--------------|--------------|-----------|
| 判定 | `health_imports` の最新 `succeeded` | `import_id` / `finished_at` | state JSON（`jobs/healthcare_import_watchdog_state.json`） | 次回判定・抑止 | 成功取込が無い・解釈できないときは `first_seen_at` から猶予し通知しない。DB 自体が読めないときはジョブを失敗させ次サイクルで再試行する（誤検知を出さない） | なし |
| 通知 | 正規化済みイベント（`category=reminder`） | `notification_id` | `notification_inbox` | 通知一覧・詳細 | inbox 作成に失敗したら抑止マーカーを残さず翌日再試行 | LINE / Web Push / ntfy へ最大1回 |
| 抑止 | `last_stale_for`（= 停滞中の `import_id`） | `import_id` | state JSON | 次回判定 | 新しい成功取込で解除 | なし |

at-most-once の単位は「停滞エピソード（同じ最終成功取込）」で、外部チャネルが失敗しても inbox 行が作られていれば再送しない（重複より取りこぼしを許容）。新規インストール直後に鳴らさないよう、成功取込が無い場合は初回実行時刻から猶予する。

### 実装（この決定で入れたもの）

1. **可視化**: `GET /api/v1/healthcare/import-status`（最終成功取込・経過日数・データ最新日・記録数・`stale_after_days`・`is_stale`）と `/healthcare` の「取り込み状況」カード。通知と同じ計算を画面でも見られるようにしてから通知を信頼する。
2. **カテゴリ**: `notification_inbox.category` の CHECK に `reminder` を追加（v96 でテーブル再作成、既存行の category は不変）＋ `notification_settings` に `web_push_reminder` / `line_reminder` / `ntfy_reminder`。`NotificationCategory` と `NOTIFICATION_CATEGORIES` を単一正本にし、publisher のゲートと一覧フィルタが同じ定義を読む。
3. **監視**: `obsidian_ai_hub.healthcare.import_watchdog`（`line/export_watchdog.py` と同型）。`--dry-run` / `--force` / `--stale-days`。ジョブ `healthcare_import_watchdog`（daily 09:00）。
4. **閾値**: `healthcare.import_stale_days`（既定 30、`HEALTHCARE_IMPORT_STALE_DAYS` でも上書き可）。実績が 39/42 日を含むため、通知が煩ければ 40 に上げる。

### 期間要約（実装済み・スキーマ v2）

- 期間: `month`（`2026-11`）/ `quarter`（`2026-Q4`）/ `year`（`2026`）。生成順は month → quarter → year で、子の要約が欠けていれば生成しない（不完全な上位要約を作らない）。
- 入力: 生レコードではなく SQL 集計（11指標の `days_with_data / mean / median / min / max / total / days_missing`、ワークアウトは種別とセッション数）。四半期・年次は子の要約を入力にする。直近30日で 52,153 行 ≒ 120 万トークン超のため生投入は不可。
- 保存: `healthcare.sqlite3` に `health_summaries`（`UNIQUE(period_type, period_key)`、`input_json` を残す）。memory.sqlite3 の `summaries` は day/week/month 前提が dashboard/search に波及するため拡張しない。
- 外部送信: 集計 JSON のみを既存の外部 LLM に送る。`Me`（生年月日）・`HKDevice`・ECG 波形・生レコードは送らない。出力は narrative と highlights だけで、モデル出力は保存前に JSON として検証する（narrative 空・非 JSON は保存せず、max_tokens を倍にして1回だけ再試行。打ち切りの主因が予算超過のため）。ある期間が失敗しても他の期間は生成し、失敗分は次回リトライする。
- 遡及: `healthcare.summary_lookback_months`（既定 12）。年次は前年全年の子が必要で、1月の実行なら既定で足りる。取りこぼしても子が保存済みなら後から生成できる。
- 操作: `--health-summaries`（daily ジョブ `health_summaries` 08:40）、`--from` / `--dry-run` / `--force`。`/healthcare` の「要約」タブと `GET /api/v1/healthcare/summaries` で読む。

### トレードオフ

- `notification_inbox` の再作成は後方互換がない（ロールバックには旧 CHECK の再作成が必要）。実施前にバックアップを取る。
- `reminder` を増やすとチャネル×カテゴリの設定が3列増える。将来カテゴリを増やすたびに同じ migration が必要になるため、次に増やすときは設定を縦持ち（category 行）へ正規化する判断をする。
- 通知本文は `sanitize_notification_body` の80文字制限に収める（日付と経過日数だけを載せ、判断材料は `/healthcare` に置く）。
- 期間要約の `health_summaries` は memory.sqlite3 側の検索・ダッシュボードに出ない。横断検索が必要になった時点で専用の検索入口を足す。

## AIエージェントの高度なパラメーターとプロンプトテンプレート（スキーマ v23）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-25 |
| カテゴリ | LLM連携・Web UI |
| 決定内容 | エージェント単位に `max_tokens` / `reasoning.effort` を `agents.advanced_params_json` で保持。`max_tokens` は UI で1フィールド（max_completion_tokens / max_output_tokens の区別を隠蔽）。`reasoning.effort` はフェーズ1では自由入力。プロンプトテンプレートは `agent_prompt_templates` でエージェント単位に管理し、チャット入力欄で選択すると入力を置き換える。フェーズ1はプレーンテキスト固定、変数展開はフェーズ2以降。 |

### 結論に至った経緯

OpenAI Responses API は `max_output_tokens`、Chat Completions は `max_completion_tokens`、Ollama は `num_predict` と名称が異なるが実質同一。UI では1つの「最大トークン数」として統一し、LangChain `ChatOpenAI(max_tokens=...)` のエイリアス機構と Responses API 時の自動 `max_output_tokens` 変換を活用。`reasoning.effort` も `ChatOpenAI(reasoning_effort=...)` が Responses API 時に `reasoning.effort` へ正規化されることを確認。Ollama のみ `num_predict` / `reasoning` へ明示マッピングする。

### データモデル（スキーマ v23）

- `agents.advanced_params_json TEXT NOT NULL DEFAULT '{}'`：`{"max_tokens": int, "reasoning": {"effort": str}}`。範囲制限は設けず、構造のみサニタイズ。欠損列の既存DBでは `try/except` で `{}` にフォールバック。
- `agent_prompt_templates`：`template_id` / `agent_id` FK CASCADE / `name` / `content` / `display_order` / `created_at` / `updated_at`。索引 `idx_apt_agent_order(agent_id, display_order)`。
- API：`advanced_params` は `AdvancedParamsRequest{max_tokens?: int, reasoning?: {effort?: string}}`、`prompt-templates` は `GET/POST /agents/{id}/prompt-templates` と `GET/PATCH/DELETE /agent-prompt-templates/{id}`。
- 実行時：`agents/runtime.py` で `advanced_params` を解釈し `create_langchain_llm(provider, model, max_tokens, reasoning_effort)` へ渡す。provider 別マッピングは `utils/llm_client.py` に集約（openai/opencode_go → `reasoning_effort`、ollama → `reasoning`、gemini/local は無視）。

### 仕組みの概要

1. **UI（`AgentsPage.tsx`）**：エージェント編集フォームに「高度なパラメーター」折り畳み（`<details>`、既定で閉）。`max_tokens` は数値入力、`reasoning.effort` は自由入力。保存時に `buildAdvancedParams()` で `{max_tokens?: int, reasoning?: {effort}}` を構築。プロンプトテンプレート管理は編集時のみ表示（追加・編集・削除）、チャット入力欄の「テンプレート」ボタンでドロップダウンを表示し選択で入力を置き換え。
2. **将来拡張**：変数展開（例 `{{今日の日付}}`）はフェーズ2へ延期。AI側はまだ何もしない。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 1フィールドで `max_tokens` を統一したため、Responses API の `max_output_tokens` との厳密な差異を UI で意識できないが、LangChain の吸収により実用上の問題はなく複雑性を下げられる。
- `reasoning.effort` を自由入力にしたため無効値を送る可能性があるが、provider 側のエラーは `runtime` の例外として `fail_run` へ集約され、DB への永続化は防がれる。
- プロンプトテンプレートの並び替えは `display_order` で管理するが、フェーズ1ではドラッグ並替えは提供せず追加順のみ。

## Vault検索のインデックス操作は専用ワーカースレッドに固定する

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-11 |
| カテゴリ | 外部連携（Obsidian Vault検索） |
| 決定内容 | md-hybrid-search の `SearchIndex` への全アクセス（構築・検索）を `handler/obsidian_vault_retriever.py` 内の `ThreadPoolExecutor(max_workers=1)` 経由に限定する。md-hybrid-search 側に `check_same_thread` 相当のオプション追加や接続の作り変えはしない |

### 結論に至った経緯

`/api/v1/vault-search`（同期 `def` ルート）が FastAPI のスレッドプールで実行される一方、インデックスはモジュールレベルの遅延シングルトンだったため、作成スレッドと異なるスレッドからの `index.search()` で `sqlite3.ProgrammingError`（`check_same_thread=True` の既定契約）が発生し 500 になった。md-hybrid-search は `sqlite3.connect()` を既定設定で開くため、これは使い方の問題である。

ライブラリ作者が同一人物でありライブラリ側の修正も可能だったが、`check_same_thread=False` の追加だけではスレッド安全が保証されず（直列化は利用者責任になる）、直列化ロックの追加もライブラリの公開契約を広げる変更になるため見送った。アプリ側で `max_workers=1` のexecutorに固定すれば、SQLite契約を遵守しつつ同時検索の直列化も得られる。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 全検索が1スレッドで直列化されるため、同時検索のスループットは頭打ちになる。検索負荷が課題になったら、md-hybrid-search 側のスレッド安全化（`Database` への RLock 追加、将来は per-operation 接続による並行読み取り）を再検討する。
- `web/services/vault.py` の `_vault_search_lock` はexecutorが直列化を保証するため削除した。
- テストは `tests/test_obsidian_vault_retriever.py` で、異スレッドからの呼び出しが同一ワーカースレッドで実行されること（旧実装では失敗すること）を検証する。

## 画像生成 Capability（`generated_media`・スキーマ v66）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-26 |
| カテゴリ | 外部連携（画像生成 API）・Capability・Web UI |
| 決定内容 | OpenAI Images API（モデルは設定可、既定 `gpt-image-2.5-sunburst`。`gpt-image-2.5` エイリアスは存在しない）で画像を生成する `image_generate` を Agent Registry の builtin tool として追加する。生成物は設定ディレクトリ（既定は Vault 外、Vault サブフォルダも指定可）へ原子的に書き込み、新設 `generated_media` テーブル（`type=image`）に `media_id` を正本として記録する。UI は認証付き `GET /api/v1/media/{media_id}` から Blob 取得してインライン表示・ダウンロードする。Task Capability の既定承認ポリシーは `plan_required` |

### 結論に至った経緯

- Registry の builtin tool を1つ追加すれば、Agent ツール・Task Capability・Workflow Capability に自動公開される既存の派生機構（[コード定義AdapterとDB管理Capabilityポリシー](../docs/task-agent/adr/capability-manifest-and-delegate-adapters.md)）をそのまま利用できる。Capability 側の手動登録は不要。
- ツール結果は `agent_runs.tool_calls_json` に文字列として保存され、生 SSE は2000文字、DB は20000文字で切り詰められる。画像バイト列を返すと失われるため、結果は小さな参照（`media_id`/`url`/`mime_type`/寸法）に限定する。
- ファイルパスをクライアントに渡すと path traversal の検証点が増える。`media_id` を唯一の識別子にし、行の `relative_path` と設定ルートの containment を serving 時に再検証する。
- アプリ外へのファイル書込みと外部API送信を伴うため、`docs/development-quality-playbook.md` の操作シナリオ契約に従い、provider を fake に差し替えた縦断テスト（`tests/test_image_generate.py`）で保存→記録→配信→失敗補償を通す。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 画像は Vault 外が既定のため Obsidian からは見えない。Vault の重さとのトレードオフであり、`output_dir` の設定で選択できる。
- 保存（ファイル→DB 行）間にクラッシュすると孤児ファイルが残り得る。ただし行が欠落ファイルを指す状態は作らない（配信は行が正本）。孤児の回収は将来の保守処理に委ねる。
- `image_generate` は副作用を持つため `READ_ONLY_TOOL_IDS` には含めず、`AUTO_POLICY_TOOL_IDS` にも含めない（既定 `plan_required`）。
- 画像編集（入力画像つき生成）は same 決定の改訂として追加した（下記 Amendment と
  [画像編集の入力契約 ADR](../docs/image-generation/adr/image-edit-input-contract.md) を参照）。

## Amendment (画像編集 `image_edit` と LLM 品質ロック)

Status: Accepted (2026-09-26)。

- `image_edit` を追加する。入力は `media_id` を正本とし、会話添付 / `source_path` /
  `source_media_id` のいずれか1つを `media/ingest.py` で `generated_media` に正規化してから
  provider へ送る（詳細は [画像編集の入力契約 ADR](../docs/image-generation/adr/image-edit-input-contract.md)）。
  既定 policy は `plan_required`。
- **LLM 品質ロック**: AIエージェント / Task Agent では LLM が `quality` を `high` にしがちで
  コストが増える。`image_generation.lock_llm_quality`（既定 `true`）のとき、LLM 主導の
  ツール呼び出し（trusted ctx の `llm_decides_params`）では `quality` を無視し
  `image_generation.llm_quality`（既定 `low`）に固定する。
  - 対象: Agent runtime（サブエージェント委譲を含む）と Task Orchestrator。
  - 対象外: ワークフローの Capability Node（`workflow/runners.py` が
    `allow_param_override` を渡し、明示入力を保持する）と、ctx なしの直接呼び出し。
- 代替案（スキーマから `quality` を外す / ツールを分ける）は、Workflow の明示指定を
  残せない・Capability スキーマが単一正本でなくなるため不採用。実行時に文脈で切り替える。

## Amendment (メディア削除と Workflow 実行紐付け)

Status: Accepted (2026-09-26)。

- `generated_media.workflow_run_id` を追加（migration v68）。Workflow の bridge Task から
  実行 ID を trusted ctx 経由で伝播して記録し、実行単位の削除を可能にする。
- 削除は親連動 + 手動の2経路:
  - 会話セッション削除 / 終端 Task パージ（既定30日）/ Workflow 実行削除に連動し、
    その親の **`source='generated'` の行とファイルのみ**を削除する。入力（upload/import）は
    共有・再利用され得るため残す。
  - 手動 `DELETE /api/v1/media/{media_id}`（未知 id は 404）。
- 失敗時は best-effort: 先にファイルを unlink（欠落・失敗はログして継続）してから行を削除し、
  親の削除はメディア処理の失敗で止めない。孤児ファイル回収は見送り。
- 保持期間の設定は追加しない（親の既存ライフサイクルに合わせる）。
- 詳細・操作シナリオ契約は
  [生成メディアの削除ポリシー ADR](../docs/image-generation/adr/media-deletion-policy.md) を正本とする。

## Gmail Desktop OAuth 連携（スコープ・ローカル保存・at-most-once下書き契約）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-02 |
| カテゴリ | 外部連携（Gmail API）・認証・冪等性 |
| 決定内容 | 個人利用・単一アカウント専用の Gmail 連携を `google-api-python-client` / `google-auth-httplib2` / `google-auth-oauthlib` で追加する。認可スコープは最小限の `gmail.readonly` と `gmail.compose` に限定し、送信（`messages.send`）機能はコード境界レベルで一切公開しない。下書き作成は `gmail_draft_requests`（スキーマ v71）による at-most-once 契約を強制し、不確実な失敗時は重複作成を防ぐため自動再試行をブロックする。 |

### 結論に至った経緯

1. **認可スコープと個人利用前提:**
   - 外部配布・サードパーティ配布や検証を前提としない、個人利用・単一 Google アカウントの統合とする。
   - スコープは `gmail.readonly` および `gmail.compose` のみ要求する。過剰な権限である `gmail.modify` や `mail.google.com` は一切要求しない。
   - Google の仕様上 `gmail.compose` はメール送信権限も含むが、本アプリケーションでは送信機能（`users.messages.send` や `users.drafts.send`）をコード境界レベルで一切提供しない。下書き作成（`users.drafts.create`）のみを最終的な外部副作用とする。

2. **認可フローとローカル認証情報保護:**
   - 認可フローは独占的 CLI フラグ `--gmail-authorize` からのみ対話的に実行する。`InstalledAppFlow.run_local_server` を `127.0.0.1`（ランダムポート）で起動し、オフラインアクセスを要求する。成功時は `users.getProfile` でアカウントを確認し、トークン・クライアントシークレット非表示で結果を出力する。
   - 実行時ツール（`gmail_search_messages`, `gmail_read_message`, `gmail_create_draft`）はブラウザフローを一切起動しない。トークン欠落・無効・期限切れ（リフレッシュ不能）・スコープ不足時は再認可コマンド（`--gmail-authorize`）を促す行動可能なエラーで即座に失敗させる。
   - トークンファイル（デフォルト: `~/.config/obsidian-ai-hub/gmail/token.json`）およびクライアントシークレット（デフォルト: `~/.config/obsidian-ai-hub/gmail/client_secret.json`）は所有者限定パーミッション（0600 / ディレクトリ 0700）で原子的に読み書きする。`ENV=test` 時はテストワークスペース配下に完全隔離する。

3. **at-most-once 下書き作成と重複防止:**
   - 外部副作用である下書き作成（`gmail_create_draft`）は、重複下書き作成を防ぐため `gmail_draft_requests` テーブル（スキーマ v71）により at-most-once 動作を強制する。
   - リクエストキー（`request_key`）は信頼された実行コンテキスト（Task/Agent）および入力の正規化 SHA-256 ハッシュから決定的に生成される。
   - API 呼び出し前に `creating` ステータスを永続化し、Gmail API の `users.drafts.create` 成功後に受領情報（`gmail_draft_id`, `gmail_message_id`, `gmail_thread_id`）とともに `created` へ更新する。
   - 同一の `request_key` で完了済みの呼び出しは、Gmail API を再呼び出しせず保存済みの受領情報を返す。
   - 呼び出し途中のクラッシュやネットワーク不確実性が発生した場合は `unknown` ステータスに遷移し、同じキーでの自動再試行を禁止する。人間が Gmail の「下書き」を確認した上で再投入を行う安全設計とする。

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- 送信機能を提供しないため、メール送信は人間が Gmail Web / アプリ上で下書きを確認して手動送信する必要がある。これは安全性を最優先した設計判断である。
- 不確実な失敗時に自動リトライを行わないため、一時的な通信障害時にも人間の下書き確認が必要となるが、重複下書きの乱立を確実に防ぐことができる。

## 通知受信箱・送信履歴 v1（クロスカット通知イベント永続化・配信結果可視化）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-03 |
| カテゴリ | 通知基盤・永続化・外部連携（LINE / Web Push） |
| 決定内容 | 既存の `NotificationEvent` (`action_required` / `failure`) を SQLite `notification_inbox`（スキーマ v74）に不変スナップショットとして永続化する。パブリッシャーは通知を受信箱へ保存してからチャネル配信を一度だけ試行（ベストエフォート）し、結果（`line_status`, `web_push_status`, 送達数等）を可視化する。自動・手動再送は行わない。 |

### 結論に至った経緯

1. **通知イベントの永続化と不変性:**
   - 従来は外部チャネル（LINE / Web Push）への配信のみでアプリ内に通知履歴が保持されなかった。
   - `action_required`（要対応）および `failure`（処理失敗）の全通知を発生時点で `notification_inbox` テーブルへ不変スナップショット（題名、本文要約、深いリンク、発生時刻）として永続化する。
   - 後続のタスク完了や手動操作によって過去の通知内容や既読状態が自動変化しない履歴独立性を確保する。

2. **チャネル配信の順序と再送しない方針 (Best-Effort):**
   - パブリッシャーはまず受信箱通知を DB 保存し、その後に外部チャネルへ一度だけ配信試行する。
   - 配信失敗が発生した場合でも本体処理（タスクやワークフロー等）を失敗させず、未読通知と配信結果を受信箱に残す。
   - 自動再送・手動再送は導入せず、シンプルなベストエフォート運用を維持する。

3. **配信結果可視化と「閲覧保証」の定義:**
   - 各通知に対し、LINE (`sent`, `failed`, `disabled`, `not_configured`, `skipped`) および Web Push (`sent`, `partial_success`, `failed`, `disabled`, `no_subscriptions`, `skipped`) の配信集計を保持・可視化する。
   - 受信者トークンや宛先 endpoint、生レスポンスなどの機密情報は保存・非開示とする。
   - 「配信成功」は「外部チャネル（LINE API / Web Push サービス）による正常受理」を意味し、ユーザーの実際の閲覧完了を保証するものではない。

### Amendment: v2 のチャネル状態とリサーチ提案統合

Status: Accepted (2026-10-03)。

v74 の初期値 `skipped` は、API 呼出し中の例外や停止後にも「意図的に送らなかった」と読めるため、v75 でチャネルごとに `pending`、`in_progress`、`skipped`、`accepted`、`failed`、`unknown` を記録する。Web Push は複数宛先の一部受理を `partial_accepted` として追加する。全遷移で状態確定時刻を保存し、理由は `channel_disabled`、`no_active_subscriptions`、`publisher_interrupted` 等の安全な固定コードだけを保存する。例外文、API 応答本文、宛先や認証情報は保存しない。

`NotificationEvent` を DB へ `pending` として commit してから、各チャネルを個別に `in_progress`、終端状態へ commit する。予期しない例外では未確定のチャネルを `unknown` にする。自動・手動再送は引き続き行わない。これにより、外部 API 呼出し後に永続化前で失敗した場合も、履歴は受理済みと推測せず「結果不明」と示す。

### Amendment: ntfy 配信結果の記録（v94、2026-12-05）

ntfy を第3の外部チャネルとして追加したことに伴い、`notification_settings` に `ntfy_enabled` / `ntfy_action_required` / `ntfy_failure`、`notification_inbox` に `ntfy_status` / `ntfy_status_at` / `ntfy_failure_reason` を追加する。ntfy の状態は `pending`、`in_progress`、`skipped`、`accepted`、`failed`、`unknown` とし、複数宛先がないため `partial_accepted` は使わない。既存通知は `channel_not_available_at_creation` としてスキップ扱いにし、Web Push / LINE の履歴と集計は変更しない。

リサーチ提案は旧来の LINE 専用 helper を通さず、同じ `NotificationEvent(action_required)` として publisher に渡す。日次予定・週次レビューは情報通知で、長文・複数メッセージの別契約を必要とするためこの v2 には含めない。

| 段階 | 入力と正本 | 永続化 | 停止・失敗時 | 外部操作 |
| --- | --- | --- | --- | --- |
| 通知作成 | 正規化済み `NotificationEvent` | 両チャネルを `pending` として受信箱へ commit | 保存失敗なら送信しない | なし |
| チャネル判定 | 設定と購読一覧 | `skipped` と理由コード・時刻 | 設定読取失敗は未確定チャネルを `unknown` | なし |
| API送信 | `in_progress` を commit 済みの単一チャネル | API 結果を `accepted` / `partial_accepted` / `failed` と時刻・安全な理由で commit | 例外では残る未確定チャネルを `unknown`。再送しない | LINE / Push API に一度だけ送信 |

## 週次レビュー下書きへの Coach Goal / Focus 視点注入（Phase 2）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-30 |
| カテゴリ | 週次リフレクション・Coach・LLM連携 |
| 決定内容 | 週次レビュー下書き生成時に、現在の Coach の Goal / Focus を参照データとしてプロンプトへ注入する。Goal / Focus は達成度の採点基準ではなく出来事を思い出すための視点とし、情報が存在する場合のみ条件付き見出し `## Focus との関係` を `## 来週の一歩` の直前に挿入した6見出し形式とする。Coach 情報が空または取得失敗時は従来の5見出し形式で生成・保存・送信する。 |

### 結論に至った経緯

[docs/week-reflection/README.md](../docs/week-reflection/README.md) Phase 2 に基づき、日曜夕方の週次レビュー下書きに Coach の Goal / Focus を振り返りの視点として組み込む。

1. **抽出・フィルタリング規則:**
   - 状態が `status = 'active'` の Goal のみを含める。
   - 各 Goal の Focus は `status` が `active` または `paused` のもののみを含め、`candidate` やその他の状態は除外する。各 Focus の状態（active / paused）をプロンプト上で明示する。
   - Goal は `created_at` 降順（最新順、上限 `review_draft.max_goals`、既定 5 件）、Focus も `created_at` 降順（最新順、上限 `review_draft.max_focuses_per_goal`、既定 3 件）で取得・制限する。
   - DB エラーや形式不整合等で Coach 情報の取得に失敗した場合、または対象の Goal / Focus が存在しない場合は、ログに警告を出力して空文字列へ縮退し、下書き生成処理全体を止めない（`_compile_long_term_memories` と同等のデグレード継続ポリシー）。

2. **出力ルールと条件付き見出し:**
   - Coach 情報が存在する場合（非空）：次の 6 見出しをこの順番通りに必ず使用する。
     1. `## 今週の達成`
     2. `## 目標の振り返り`
     3. `## 気づき・学び`
     4. `## 改善したいこと`
     5. `## Focus との関係`
     6. `## 来週の一歩`
   - Coach 情報が空または取得失敗の場合：`## Focus との関係` を出力せず、従来の 5 見出し（`## 今週の達成`〜`## 来週の一歩`）の順で出力する。
   - フォーマット検証（`_has_expected_format`）は Coach 情報の有無に応じた見出しセット（5 件または 6 件）の完全な順序性を検証する。Coach 情報があるのに `## Focus との関係` が欠落している場合、または見出し順序が崩れている場合はフォーマット違反として棄却する。

3. **保存済み下書きの再送信ポリシー:**
   - 保存済み下書きの再送信（`_get_saved_draft` → `_send_review_draft`）は、現在の Coach 状態に対する再検証を行わず、保存された 5 見出し・6 見出しのテキストをそのまま送信する。

4. **設定:**
   - `review_draft.max_goals`（既定: 5）および `review_draft.max_focuses_per_goal`（既定: 3）を `config.py` に追加。正の整数として評価し、無効値・欠損時は既定値へフォールバックする。
   - ON/OFF トグル設定は設けず、Coach 情報の有無に応じて常時自動的に判定・適用する。

## NEWS ページは外部 PostgreSQL を最小権限ロールで読み取る

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-10 |
| カテゴリ | 外部データベース・Web UI |
| 決定内容 | NEWS ページの表示元を ai-news-brief-ja の PostgreSQL `articles` に限定し、専用ロール `ai_news_reader` の DSN（`POSTGRES_DB_URL`）で読み取り専用接続する。表示は保持期間内（現状最大 7 日）の記事に限り、書込み・別 DSN へのフォールバック・ローカルコピーは行わない。※2026-12-05 追記: 記事自体は無期限に保持される（7 日なのは `fetched_urls` 等）。選別の印とメモだけをローカルに保存する。 |

### 結論に至った経緯

ニュースの収集・要約・タグ付けは ai-news-brief-ja が担っており、obsidian-ai-hub に
記事を複製すると、要約の更新・削除・重複排除のたびに二重管理が発生する。表示だけを
必要とするため、外部 DB の `articles` と `rss_sources` を直接読む薄いリポジトリを置く。

接続は `POSTGRES_DB_URL` の 1 本だけとし、ロール `ai_news_reader` に次だけを許可する。

- 対象 DB の `CONNECT`
- `public` スキーマの `USAGE`
- `articles` と `rss_sources` の `SELECT`
- 既定トランザクションの read-only

権限付与はアプリ起動時ではなく、管理者が
[`scripts/create_ai_news_reader.sql`](../scripts/create_ai_news_reader.sql) を明示実行する。
未設定・接続不能・SELECT 拒否のときは `GET /api/v1/news` を `503` で停止し、
書込み可能な別 DSN や別テーブルへは切り替えない。予期しない例外は 503 に変換せず
そのまま表面化させる。

### 比較した選択肢

| 選択肢 | 判断 |
| --- | --- |
| 外部 PostgreSQL を専用読み取りロールで参照 | 採用。正本が 1 つで、保持期間の変更にも追従できる。 |
| 定期的に SQLite へコピー | 不採用。保持・削除・要約更新の二重管理と同期失敗が増える。 |
| ai-news-brief-ja の API を経由 | 不採用。この環境に参照用 API がなく、追加のサービス境界を運用する必要がある。 |
| 書込み可能な既存ロールを流用 | 不採用。表示だけの機能に書込み権限を与えない。 |

### 操作シナリオ契約

| 段階 | 入力と正本 | 識別子 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- |
| 接続 | `POSTGRES_DB_URL`（`ai_news_reader` の DSN） | ロール ACL（PostgreSQL が正本） | NEWS リポジトリ | 未設定・接続不能・SELECT 拒否は 503。フォールバックなし | なし |
| 読取 | `articles.id` / `rss_sources.id` | 記事 ID・ソース ID | Web API の正規化・フィルタ | 予期しない例外は 500 として表面化 | なし |
| 表示 | API 応答（保持期間内） | `articles.id` | React NEWS 画面 | 取得失敗はエラー表示。ローカル保存なし | なし |
| 印 | 記事 ID・status・note（アプリ SQLite が正本） | `news_marks.article_id` | Web API → React NEWS 画面 | DB 書込み失敗は印の保存エラー表示。記事表示は継続 | 解除でメモも削除（確認あり） |

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- ai-news-brief-ja のスキーマ変更（列名・保持期間）に追従する必要がある。契約は
  `docs/DB_SCHEMA.md` に記録し、変更時は NEWS API のテストを更新する。
- 7 日より前を指定する期間フィルタは空結果になる。これは保持期間をアプリ側で
  延長しないという方針による。（2026-12-05 追記: 記事は無期限に保持されるため、
  この制約は解消した。7 日なのは `fetched_urls` 等）

### 追記（2026-12-05）: 選別の印とメモはローカルに持つ

週次の振り返り動画で取り上げる記事を選ぶため、記事に **候補 / 採用** の 2 段階の印と、
取り上げ方のメモを付けられるようにした。記事本文は引き続き外部 DB が正本で、
ローカルに複製しない。印とメモだけをアプリの SQLite `news_marks`（スキーマ v95）に
記事 ID で保存する。

- `article_id` を主キーに、`status`（`candidate` / `selected`）、`note`、`marked_at`、
  `updated_at` を持つ。記事のタイトルや本文は保存しない。
- `GET /api/v1/news` はローカルの印を記事 ID で突き合わせ、`mark` として返す。
  `mark=any|selected|none` で絞り込める。
- 印の更新は `PUT /api/v1/news/{article_id}/mark`、解除は `DELETE`。外部 DB へは
  直接書き込まない（2026-12-07 追記のスター同期を除く）。
- 並び順とページングは記事日付順のまま。印を付けた順の一覧は持たない。
- 使い終わった `selected` は戻さない。週の振り返りは期間フィルタで行う。

**保持期間の訂正**: ai-news-brief-ja の `cleanup_old_articles()` は `fetched_urls`
（重複排除用 URL 履歴）だけを削除し、`articles` は永久保存する（`src/user_db.py`）。
2026-11-10 時点の「記事は最大 7 日」という前提は誤りだったため、記事は参照だけで
扱える。7 日より前の期間フィルタも空にはならない。
- フィルタ選択肢は絞り込み前の保持記事全体から作るため、選択中の条件で 0 件でも
  他の選択肢は消えない。

### 追記（2026-12-07）: スターを元記事のピックへ同期する

NEWS のスターを、ai-news-brief-ja の編集用ピック（`article_picks`）へ
同期する。ローカルの `news_marks` が引き続き正本で、外部同期は付随処理として
best-effort で行う。（2026-12-21 追記: 元側の仕様変更に合わせ、旧コメント収集
優先マーク `article_comment_marks` / `tools/comment_jobs.py` から
`article_picks` / `tools/picks.py` へ移行した。以下の記述は移行後の契約。）

- `PUT /api/v1/news/{article_id}/mark` はローカル保存後に
  `tools/picks.py --pick <article_id>` を実行する。`DELETE` は
  `--unpick <article_id>` を実行する。
- 新規の星とメモ変更時は `--note=<text>` も渡して外部メモを同期する。ローカルで
  メモを消したときは `--note=` で外部メモも消す。候補/採用の状態だけの変更では
  外部 CLI を呼ばない。
- obsidian-ai-hub は `POSTGRES_DB_URL`（read-only）のまま。外部 DB への書込みは
  ai-news-brief-ja の CLI に委譲し、その `.env` の資格情報を使う。
- 有効化は `.env` の `AI_NEWS_BRIEF_DIR`。未設定なら同期は `skipped` で、ローカルの
  星とメモだけが動く。元側は事前に `tools/migrate_db.py` で `article_picks` を
  作成しておく必要がある。
- 外部同期が失敗してもローカル印は保存/解除し、API は 200 と
  `source_sync=failed` を返す。画面は警告を表示する。自動リトライはせず、
  ユーザーが星を付け直すかメモを変更したときに再試行する。
- ピックは取得済み記事にも付けられ、コメント収集後も `--unpick` まで残る。
  未取得のピックはコメント収集で優先されるが、ピック自体は消費されない。
- 旧マーク時代に外部側で消費された分はローカル `news_marks` から復元できないため、
  移行後におよそ一度 `uv run -m obsidian_ai_hub news backfill-picks --apply` を実行し、
  既存のローカルスターとメモを外部ピックへ流す（既定は dry-run）。
- 書込み可能な DSN を追加して直接 INSERT/DELETE する案は、認可境界の拡大・
  スキーマ結合・取得済み判定の再実装が必要なため不採用。

#### 操作シナリオ契約（2026-12-21）

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| スター / メモ保存 | NEWS API の記事とリクエスト | `articles.id`（完全 UUID） | ローカル `news_marks` | LOCAL NEWS API / 外部同期 | ローカル保存失敗は 500。外部同期はしない | なし |
| 新規ピック / メモ更新 | `news_marks.article_id` と正規化済み `note` | 同上 | ai-news-brief-ja の `article_picks` | 元プロジェクトのコメント収集・週次一覧 | CLI 失敗はローカル印を維持し `failed` を返す | 外部 DB への書込み（CLI 経由） |
| 解除 | `DELETE` の記事 ID | 同上 | ローカル `news_marks` / `article_picks` | 元プロジェクト | 外部削除失敗でもローカルは解除し `failed` を返す | 外部 DB からの削除（CLI 経由） |
| 既存スターのバックフィル | ローカル `news_marks` 全件 | 同上 | `article_picks` | 元プロジェクト | dry-run は副作用なし。`--apply` は記事ごとに結果を記録し、失敗時は非ゼロ終了 | 外部 DB への書込み（CLI 経由） |

### 追記（2026-11-19）: トレンドの分離

GitHub Trending（`category = 'opensource'`）は「人気」の軸で動き、ニュースは
「新規性」の軸で動く。同じ `articles` の `published_at` 時間軸に載せていたため、
再登場した定常人気 OSS の `published_at` が毎回更新され、NEWS の新着上位に
居座っていた。そこで NEWS から opensource を外し、トレンドを別画面・別 API に
分けた。

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-19 |
| カテゴリ | 外部データベース・Web UI |
| 決定内容 | NEWS API は `category IS DISTINCT FROM 'opensource'` で GitHub Trending を除外する。トレンド画面（`/trends`）は同じ外部 DB から、現在の OSS ランキング（`articles`）と急上昇キーワード（`tag_daily_stats`）を読み取り専用で表示する。トレンドの履歴・コピーは保存しない。 |

### 結論に至った経緯

「ニュースで同じ OSS を毎回見る」という不満と、「トレンドを候補として一覧し、
興味のあるものを深掘りしたい」という要求は別の軸である。表示元は同じ外部 DB の
まま、読み取り対象と画面を分けることで、収集・要約の二重管理を避ける。

スキーマ変更は行わず、既存の `articles`（opensource 行）と
`tag_daily_stats`（90 日保持）で第 1 段を実装する。初登場・常連・スター増加を
履歴として正確に追う必要が出た時点で、ai-news-brief-ja 側に `trending_repos`
専用テーブルを置く第 2 段へ移行する。

### 読み取り権限

`ai_news_reader` の `SELECT` を `articles`、`rss_sources`、`tag_daily_stats` の
3 テーブルに広げる。`scripts/create_ai_news_reader.sql` を更新し、管理者が
明示実行する。書込み権限・別 DSN へのフォールバックは追加しない。

### 操作シナリオ契約（トレンド）

| 段階 | 入力と正本 | 識別子 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- |
| 接続 | `POSTGRES_DB_URL`（`ai_news_reader` の DSN） | ロール ACL（PostgreSQL が正本） | トレンドリポジトリ | 未設定・接続不能・SELECT 拒否は 503。OSS とキーワードは独立して失敗する | なし |
| 読取（OSS） | `articles.category = 'opensource'` | `articles.id` | Web API の正規化 | 予期しない例外は 500 として表面化 | なし |
| 読取（キーワード） | `tag_daily_stats` の直近 N 日 / 直前 M 日 | `tag` | Web API の velocity 計算 | 同上 | なし |
| 表示 | API 応答（現在のランキングと保持期間内の記事） | `articles.id` / `tag` | React トレンド画面 | 取得失敗はエラー表示。ローカル保存なし | なし |

### 追記（2026-11-22）: B3/B4の実装

- **活動ログ候補（B3）**: `activity_logs` を同一カテゴリ・30分ギャップでセッション化し、最終サンプル+15分を終了とする。未来・確定記録と50%以上重なる候補・確定/却下済み `source_ref` は出さない。候補IDは `act_<date>_<HHMM>_<sha1(category)[:8]>`。確定は `source='activity'` の記録、却下は `skipped` 行で永続化し、活動ログは書き換えない。
- **テンプレート（B4）**: `planner_time_templates` にCRUDを追加。パレットのクリックで選択日（なければ今日）に既定長の記録を作り、ドラッグで落とした時刻から作る。未来へ落とした場合は予定を作る。テンプレート削除は過去の記録に影響しない。
- **未来の予定（B4）**: `planner_time_plans` は `planned → done | skipped | expired`。時刻経過では自動変換せず、7日で `expired`。確定は記録作成とリンクを同一トランザクションで行い、二重確定は409。リンク付き予定の削除は409、リンク先記録の削除は予定を `planned` に戻す。
- **ドラッグ（B4）**: 記録ブロックの移動・下端リサイズを5分スナップで実装。移動は日付を変えず、日またぎは作らない。
- **サマリー（B4）**: 日次サマリーは `status='recorded'` の時間記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。週次は日次を入力にする。
- **スキーマ**: v86でテンプレートと予定テーブルを追加。v85は旧v84の `status` CHECKを `deleted` 許可へ広げる。

### トレードオフ

- トレンドの履歴は持たない。`created_at` は現在の連続ランキング期間の初日で、
  ランキングから外れて戻るとリセットされる。常連判定やスター増加速度は第 2 段まで
  提供しない。
- `published_at` は opensource 行では毎回のクロール日時であり、公開日ではない。
  トレンド画面の「最終取得」にだけ使う。
- `tag_daily_stats` には opensource のタグも含まれる。キーワードの件数は
  「ニュース記事だけの話題」に限定されない。
- velocity の日付境界はデータベースの `CURRENT_DATE` に依存する。
- キーワードに添える関連記事は NEWS の保持期間（最大 7 日）内に限られる。

### 追記（2026-11-21）: タグ概念レイヤー

ai-news-brief-ja 側に `tag_aliases` / `tag_concepts` / `tag_surfaces` が追加された。
急上昇キーワードは表記キーではなく概念単位で集計し、`NEW` / `RISING` /
`RESURGENT` / `RECURRING` のラベルを返す。成長率は窓長を揃えた
`(recent / N) / (baseline / M + 0.05)` に変更した。

- `ai_news_reader` の SELECT 対象に上記 3 テーブルを追加する
  （`scripts/create_ai_news_reader.sql` を更新済み）。
- 概念テーブルが未作成、または権限がない場合は `tag_daily_stats` だけを使う
  旧クエリへ自動フォールバックする。画面は壊れないが、表記揺れは統合されない。
- 関連記事の照合も `tag_aliases` を通した概念キーで行う。
- 読み取りのみという方針、書込み・別 DSN へのフォールバックを行わない方針は
  変更しない。

## プランナー: Apple予定の確定と日またぎ記録（スキーマ v87）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-23 |
| カテゴリ | プランナー・外部連携・時間記録 |
| 決定内容 | Apple予定は書き込み先にはしないが、終了した時刻付き予定をローカル記録の確定元にする。記録はJSTの日付をまたげる（最大24時間）。予定は同日のみ。プランナーに生活カテゴリを追加し、活動ログの分類には渡さない。 |

### 結論に至った経緯

Appleカレンダーには実際の予定が入っているが、記録は別途入力する必要があり、同じ内容を二度手間で入れることになる。既存の「予定を記録にする」「活動候補を記録にする」フローと同じ型で、Apple予定も確定元にできる。Appleへの書き込みは外部副作用が大きく、既存方針とも衝突するため維持しない。

睡眠・食事・入浴・身支度は1日の生活時間を構成するが、画面の活動ログからは判別できない。プランナーのカテゴリだけに追加し、活動ログの分類プロンプトとダッシュボードは仕事カテゴリのままにする。日をまたぐ睡眠を記録するため、記録の同日制約を外す。予定は計画であり、実績の日またぎとは別なので同日のままにする。

### 代替案

- 予定クリックで手動記録フォームを前埋めするだけ: 実装は最小だが、予定と記録が紐付かず、二重記録と「記録済み」判定ができない。
- Apple予定をローカル予定に取り込む: 予定レイヤーが二重になり、Apple側の変更・削除とズレる。
- 過去のApple予定を自動記録する: 入力ゼロだが、不参加・中止・終日まで記録され、申告を正本とする方針と衝突する。
- カテゴリを仕事と生活で分ける: 一貫したタイムラインで見たいという要求に合わない。グループ別集計も不要。
- 活動ログの分類にも生活カテゴリを渡す: 睡眠・入浴・身支度は画面から判別できず、食事も誤分類しやすい。

### データモデル

- `planner_time_entries.source` に `apple` を追加（v87でCHECKを再構築）。
- `source_ref` は単発が `apple:<eventIdentifier>`、繰り返しが `apple:<eventIdentifier>:<occurrence start>`、IDなしが `apple:fallback_<hash>`。
- `entry_date` は開始日。日をまたぐ記録も1行で持ち、日合計・日ログパネル・日次サマリーで日ごとにクリップする。
- 記録の最大長は24時間。`manual` / `apple` は日付変更可、`recurring` / `activity` / `plan` は元の日付固定。
- 確定済みApple予定は週グリッドから隠し、月表示は `✓`。記録を削除すると予定が未確定に戻る。
- カテゴリは `ACTIVITY_CATEGORIES`（活動ログ9個）と `PLANNER_CATEGORIES`（+ `睡眠・昼寝` / `食事` / `入浴` / `身支度`）に分ける（この固定リストはv88/v89のカテゴリ管理で置き換える）。

### 操作シナリオ契約

詳細は [specification.md](../docs/planner-time-log/specification.md#操作シナリオ契約) を正とする。要点:

- Apple確定は終了した時刻付き予定のみ。二重確定は409、Apple側は変更しない。
- 記録は5分以上24時間以内。未来の終了は保存しない。カテゴリはプランナー用リストのみ。
- 日をまたぐ記録は日ごとに交差を計算し、日合計・日次サマリーで二重計上しない。
- Apple予定を後から編集しても記録は同期しない。繰り返し予定はoccurrenceキーが変わり未確定に戻る。
- 外部書き込みはない。失敗時に部分保存しない。

## プランナーと活動ログのカテゴリ管理（スキーマ v88/v89）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-23 |
| カテゴリ | プランナー・活動ログ・時間記録 |
| 決定内容 | カテゴリをユーザー管理の `categories` テーブルへ移し、プランナーと活動ログで共有する。`category_id` は `c01` 形式の短い不変ID、色は `#RRGGBB` の自由設定にする。C2でプランナー、C3で活動ログ分類を実装する。 |

### 結論に至った経緯

カテゴリがPythonとTypeScriptの定数に二重定義されており、ユーザーごとの追加・削除ができない。色もカテゴリ名からTailwindクラスを引く固定表で、自由に選べない。リネームの要望が出ることは確実で、名前をキーにすると既存の記録・予定・テンプレート・活動候補IDが壊れる。

そこで、表示名と独立した不変の `category_id` を導入する。LLMが活動ログの分類結果として返すため、長いUUIDは取り違えのもとになる。カテゴリは多くて十数個なので、`c01` 形式の短い連番で十分に一意を保てる。

プランナーと活動ログを別テーブルにすると、同じ「開発」のリネームが2箇所必要になり、過去ログの名寄せも二重になる。1つの `categories` を共有し、活動ログの分類に使うかどうかだけを `activity_enabled` で切り替える。活動ログ専用カテゴリは許可せず、すべてプランナーでも使えるカテゴリにする。

活動ログ側は15分ごとのバックグラウンド分類と過去ログの移行を伴うため、C2（共通スキーマ＋プランナー）とC3（活動ログ分類）に分ける。C2でスキーマと `stable_key` を入れておけば、C3はUIとデータ移行だけで済み、プランナーの再移行が不要になる。

### 代替案

- `config.yml` にカテゴリ一覧を書く: UIからのCRUDに設定ファイル書き込みが必要で、リネームのトランザクションも張れない。
- プランナー用と活動ログ用で別テーブルにする: 共通カテゴリのリネームが二重になり、名寄せも二重になる。
- カテゴリ名を主キーにする: リネームで既存参照と活動候補IDが壊れる。`stable_key` を別に持つ必要がある。
- 長いUUIDを `category_id` にする: LLMの返り値取り違えが増える。
- 活動ログ専用カテゴリを許可する: 分類 taxonomy とプランナー taxonomy が分岐し、同じ概念のリネームが二重になる。

### データモデル

- `categories` は `category_id`（`c01` 形式の不変ID）、`stable_key`（リネームしない内部キー）、`name`、`color`、`sort_order`、`activity_enabled`、`is_fallback`、`archived`、`created_at`、`updated_at` を持つ。
- 初期13件は `c01`–`c13`。仕事8個と `その他` は `activity_enabled=1`、生活4個は0。`その他` は `is_fallback=1` でアーカイブ不可。
- `stable_key` は初期13件では元の名前、新規カテゴリでは `category_id`。リネームしても変えない。活動候補IDは `sha1(stable_key)[:8]` を使うため、既存の候補IDが変わらず、却下済み候補が復活しない。
- プランナーの記録・予定・テンプレートに `category_id` を追加し、既存の `category` 名からバックフィルする。`category` は表示名のキャッシュとして残し、リネーム時に `category_id` 一致で一括更新する。
- 色は `#RRGGBB`。フロントはインラインstyleで描画し、Tailwindの動的クラス生成を避ける。文字色は背景輝度から白/濃色を選ぶ。
- 削除はアーカイブのみ。過去データは `category_id` と表示名を保持し、復元できる。

### 操作シナリオ契約

詳細は [specification.md](../docs/planner-time-log/specification.md#カテゴリ) を正とする。要点:

- カテゴリ追加は `name` と任意の `color` を受け取り、`category_id` を採番する。重複は409。
- リネームは `categories.name` と各テーブルの `category` キャッシュを1トランザクションで更新する。`category_id` と `stable_key` は変えない。
- アーカイブは `archived=1`。選択肢と分類候補から外れるが、既存行の表示・編集と活動候補の確定では参照できる。
- `is_fallback=1` のアーカイブと `activity_enabled=0` は409。
- 外部書き込みはない。失敗時に部分保存しない。

### C2/C3の境界

- **C2**: `categories` とプランナー3テーブルの `category_id`、設定 > カテゴリのCRUD、色、リネーム、アーカイブ。活動ログの分類プロンプトは固定のまま。活動候補は `activity_logs.category` を `stable_key` → `name` で解決する。
- **C3**: `activity_logs.category_id` と `categories.description` を追加。分類プロンプトに `category_id` と表示名を渡し、LLMにはIDを返させる。`activity_enabled` と説明文を設定画面から編集する。
- migration は v88（C2）と v89（C3）に分ける。v88で `activity_enabled` と `is_fallback` を先に持たせ、C3は説明文と活動ログの移行だけにする。

## ディープリサーチは活動ログをクエリに混ぜず、固定の役割プロンプトで書く

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-11-25 |
| カテゴリ | リサーチ・プロンプト |
| 決定内容 | `deep` の収集コンテキストから活動ログと既存テーマ一覧を外し、GPT Researcher には `agent` / `role` を明示して固定の役割プロンプト（`llm.research.deep.role_prompt_path`）でレポートを書かせる。`output_style` の `short` / `medium` / `long` は具体的な文字数・見出し数・表の数の指示に変換する |

### 結論に至った経緯

GPT Researcher は `query` 全体を調査対象として扱い、そこからエージェント役割とサブクエリを生成する。活動ログを `## 参考文脈` として同じ文字列に連結すると、ログ中の作業名（例: 別プロジェクト名、ターミナル名）がサブトピック化し、個人の未検証の記録が「確認すべき主張」として本文に現れる。実際に、テーマと無関係なアプリ名やプロジェクト名がレポート本文へ混入し、「〜は証拠ではありません」といった留保が増えていた。

活動ログはテーマ提案時に `direction` / `why_now` へ蒸留済みであり、調査時にも同じ生ログを渡す必要はない。Vault 検索はテーマ自体をクエリにしているため残す。既存テーマ一覧は重複判定用であり、研究文脈には含めない。`internal` / `web` は従来どおり活動ログを使うが、`research.context.max_notes`（既定3件）で件数を制限する。

また、GPT Researcher に `agent` / `role` を渡さない場合、役割プロンプトもクエリから自動生成され、「客観的・公平・方法論的」な文体になりやすい。固定の役割プロンプトで、結論を先に述べ、留保は末尾の「限界・未確認」節にまとめ、日本語の短い文で書くよう指定する。出典形式は GPT Researcher の既定（文末のリンク付き引用と末尾の参考文献）を維持する。

`output_style` の `long` のようなラベルはモデルへの指示として機能していなかったため、既知のラベルを具体的な長さ・構成の指示へ変換する。未知の文字列は後方互換のためそのまま渡す。

### 代替案

- 活動ログをテーマとの関連度で絞ってから渡す: 関連度の判断自体が失敗の元であり、テーマ提案時の蒸留と二重になる。
- 「テーマと関係する文脈だけ使う」とプロンプトで指示する: 指示は既にあり、無関係な文脈を渡すこと自体をやめる方が確実。
- `custom_prompt` で既定レポートプロンプトごと置き換える: 出典形式を維持したいため、今回は `agent` / `role` の指定に留める。

### 追記（2026-11-25）: MCPサーバーの個別無効化

`retriever` に `mcp` を含めると、GPT Researcher は毎回 MCP サーバーを起動し、元クエリ全体を1回渡す（`mcp_strategy=fast`）。LLMが必要と判断したときだけ呼ぶ動作ではないため、テーマによっては余分な情報が必ず混入する。

`research.deep.gpt_researcher.mcp.my_knowledge_search` と `mcp.last30days` で個別に無効化できるようにする。既定はどちらも `true` で従来動作を維持する。`last30days` は `last30days_mcp_bin` が空なら有効でも登録しない。両方を無効にした場合は `RETRIEVER` から `mcp` を外し、空の MCP リトリーバーが毎回エラーを出すのを避ける。設定は `config.yml` のみで、DBやスキーマには影響しない。

### 追記（2026-11-26）: Vaultを執筆時コンテキストへ分離し、リンクを実ファイル名に正規化

`deep` のクエリには `theme` / `direction` / `why_now` / 補足文だけを渡し、Vault検索結果は GPT Researcher の調査完了後に `write_report(ext_context=...)` で執筆時コンテキストにだけ追加する。Vault検索結果がクエリの大半を占めると、初回Web検索が「Vault」という語に引っ張られ（保険会社のページなど）、MCPのツール選択も長い抜粋に影響されるため。

Vault検索結果はファイル単位で重複チャンクをまとめ、見出し・パス・抜粋のMarkdownに整形する。過去の調査レポート（`research/` 配下）も蓄積された調査結果として文脈に含める。レポート内の参照は `[[ノート名]]` に変換し、macOSのNFDファイル名とLLMのNFC出力の差は、Unicode正規化して一致を判定したうえで実ファイル名（NFD）へ書き換える。Markdownリンクで出力されたVault参照もWikilinkへ変換する。

`project` の第2段階はコード調査結果を根拠として扱う専用プロンプト（`config/prompts/research_project_deep.md`）に分離し、通常の `deep` から「一般的知見とリポジトリ固有の事実を区別する」指示を外す。`output_style: long` は10,000字目安（8,000〜12,000字）へ変更する。

## 活動ログ候補をPC時間層の粗いブロックへ接続する（段階5A）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-18 |
| カテゴリ | プランナー・活動ログ・時間記録 |
| 決定内容 | プランナー活動候補の生成を、15分観測の単純セッションから、Activity pilot のPC時間層を時間軸に15分画面要約を注釈し、任意でfacts-v2カメラ事実を重ねた粗い候補ブロックへ移行する。候補の表示は読み取り専用、確定・却下のみ既存 `planner_time_entries` 経路へ書く。並行活動・背景情報は候補の表示・根拠に含めるが初期接続ではDB保存しない。カメラの日常撮影・保存自動化は行わない。 |

### 結論に至った経緯

15分観測の画面要約は内容理解の精度が高い一方、在席・並行活動・不在を誤断定し、5分未満の切り替えを拾えない。Activity pilot の10秒サンプルは既に長時間取得できており、PC時間軸と短い切り替え・未申告時間を扱える。カメラの追加シーン検証（facts-v2）では在席と `object_use`（使用中／置いてあるだけ）が有望だったが、自然日での連続支持・カメラ運用はまだ限定的で、カメラなしでも候補生成が成立する必要がある。

段階3のフレーム試作と段階4のローカル試作フィードバック（7件すべて記録へ到達、6件修正、並行活動3件・背景情報1件追加）から、候補の枠組み（主活動・並行活動・背景・根拠・確かさ）と既存の確定経路を使う方向を採用する。一方で画面由来の主活動カテゴリは修正が多く、カテゴリ選択肢はユーザー管理カテゴリ（独自カテゴリ含む）を read-only で読む。3-2の追加比較と試作の改善は省略し、限定接続で利用指標を見る。

### 代替案

- 15分観測セッションのまま: 画面外の事実と短い切り替えを扱えず、誤断定が候補に残る。
- カメラ日常撮影・facts-v2常時取得を初回に含める: ローカル推論・保存期間・削除運用の決定が先に必要で、カメラなしの日も成立する構成を遅らせる。
- 並行活動・背景情報を新規DBスキーマへ保存する: 候補UIで有用そうだが、初期確定は主活動のみで十分に検証でき、スキーマ変更を後から判断できる。
- 候補を自動確定する: 本人の意味付け・誤断定防止の境界に反する。

### 境界とデータ

- 観測アダプタは `activity/observations.py`、粗い候補ブロック生成は `activity/shadow_candidates.py`。どちらも本番DBへ書かない読み取り専用。
- 候補生成は日の範囲について、Activity pilot の区間がある日は PC時間軸＋画面注釈（＋設定されたローカルカメラ事実）の粗いブロックを使い、パイロット区間がない日は従来の15分観測セッションへフォールバックする。
- 候補IDは従来の `act_<date>_<HHMM>_<sha1(stable_key)[:8]>` 形式を維持し、`source_ref` の一意制約・確定/却下済み非表示・50%以上重複除外をそのまま使う。
- カメラの採用属性は `person_present` と `object_use` のみを許可し、`head_direction` などは渡さない。設定は `ACTIVITY_PILOT_DIR` / `ACTIVITY_CAMERA_RUN_DIR`（検証コード削除後は `ACTIVITY_CAMERA_FACTS_DIR` のみ）。
- 候補表示項目は既存項目に `status`、`confidence`、`concurrent_activities`、`background_info`、`evidence` を加える。`unknown` / `unknown_conflict` は表示するが生成時に記録を書かない。
- 確定は既存 `planner_time_entries` に `source='activity'` の1行を作る。並行活動・背景情報はDB列・テーブルに追加しない。

### 操作シナリオ契約

詳細は [stage5-connection.md](../docs/activity-log/stage5-connection.md) を正とする。要点:

- 候補表示は読み取り専用。カメラなし・観測不足でも動作する。
- 確定は候補IDと本人が編集した主カテゴリ・タイトル・時刻（既存の任意 note を除く新規構造化情報は持たない）。不正カテゴリ・5分未満・未来・既処理・候補不一致は書き込まない。
- 元のカテゴリがない未確定候補は、カテゴリとタイトルを明示しない限り400で拒否し、書き込まない。
- 却下は `status='skipped'` の行を作り、復元可能。`activity_logs`・観測ファイルは変更しない。
- 自動確定はしない。カメラ事実による並行活動・背景情報は表示のみで永続化しない。

## カメラ観測を日次JSONLで常設化する（段階5B）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-18 |
| カテゴリ | プランナー・活動ログ・時間記録・プライバシー |
| 決定内容 | デスクカメラの取得・ローカル推論・保存を任意の常駐samplerとして実装する。設定は `config.yml` の `activity_camera`（既定OFF）で、カメラはindex優先・名前部分一致で選び、外部送信は `allow_external: true` の明示時だけ `opencode_go` を許可する。画像は既存スクリーンショットと同じ `SCREENSHOT_PATH/YYYY/MM/DD/`、事実は `logs/activity_camera/YYYY-MM-DD.jsonl` に保存する。 |

### 結論に至った経緯

段階5Aではカメラ事実を任意のローカル検証フォルダから読むだけで、日常運用の取得・推論・保存先がなかった。facts-v2の検証で在席と `object_use`（使用中／置いてあるだけ）は採用できる見込みが立ち、カメラが無効・エラー・ロック中の期間もPC時間層＋画面要約だけで候補生成が成立する構成にできる。一方、カメラ画像は本人や部屋の情報を含みうるため、既定でローカル完結とし、外部送信は明示的なオプトインに限る必要がある。

画像は既存の画面スクリーンショットと同じ保存先に置くことで運用上の置き場所を増やさず、事実は日別JSONLに分けて5Aの読み取り専用アダプタから採用属性だけを読む。1フレームから区間全体を断定しない境界は5Aの候補ブロック方針を継承する。

### 代替案

- カメラ画像を専用フォルダへ分離する: 保存先が二重になり、既存の画像運用と分断される。
- 取得・推論を15分観測やjob_runnerへ同居させる: カメラ権限・ffmpeg・長時間推論が既存のバッチやWebプロセスを巻き込み、任意機能として切り離せない。
- 既定で外部プロバイダーを使う: 応答は速いが画像が外部送信されるため、既定ローカルの方針に反する。
- カメラ画像・事実JSONLの自動保持期限や清掃ジョブを同時に導入する: 既存スクリーンショットの保持・清掃主体が未整備で、削除対象の境界を先に決める必要がある。今回は自動削除を設けず、既存の画像運用と本人による手動削除に委ねる。
- 外部送信の日次件数・費用上限を独自に設ける: 明示有効化とモデル側制御で足り、設定と状態管理を増やさない。

### 境界とデータ

- 取得プロセスは `activity/camera_sampler.py`、日別事実ストアは `activity/camera_store.py`。`activity_logs`・プランナーDB・既存APIは書き換えない。
- 画像は `camera_YYYY-MM-DD_HH-MM-SS.jpg` として一時ファイル経由で原子配置し、失敗時に部分ファイルを残さない。画面ロック中はデバイスを開かず `capture_skipped` を記録する。
- カメラ選択は `device.index` を優先し、なければ正規化部分一致。見つからない・複数一致・権限不足は別カメラへフォールバックせずスキップする。
- 事実JSONLは1フレーム1行で、`frame_id`、`captured_at`、`image_path`、`status`、採用属性 `person_present` / `object_use`、来歴（provider/model/prompt_version/attempt/latency/usage/list_cost_usd）、`error` だけを持つ。生レスポンス全文と `head_direction` などの診断属性は保存しない。
- 設定は `activity_camera.enabled`（既定false）、`interval_seconds`（既定300）、`warmup_frames`、`device`、`inference`（`enabled` / `provider` / `model` / `base_url` / `allow_external` / `prompt_version` / `timeout_seconds` / `max_attempts`）、`storage.facts_dir`。不正設定は取得を無効化してフェイルクローズする。
- 5Aの観測アダプタは `ACTIVITY_CAMERA_FACTS_DIR`（`activity_camera.storage.facts_dir` 由来）の `status=done` 行だけを採用属性に限定して読み、検証コード削除に伴い旧 `ACTIVITY_CAMERA_RUN_DIR` 検証フォルダ形式は廃止した。
- 事実JSONLの保持期限、画像の自動清掃、外部送信の独自上限、ロック中撮影は今回の対象外。

### 操作シナリオ契約

詳細は [stage5-camera.md](../docs/activity-log/stage5-camera.md) を正とする。要点:

- 無効時はカメラデバイスを開かず、画像・事実を作らない。
- ロック中・カメラ選択失敗・取得失敗は撮影せず、部分ファイルを残さず理由を記録する。
- ローカル推論は loopback Ollama のみ。外部送信は `opencode_go` かつ `allow_external: true` かつ実行時の外部アクセス許可がある場合だけ、正規化・EXIF除去済み画像1枚と最小限の時刻文脈を送る。
- 推論失敗・形式不正・allowlist外は推測補正せず最大2回で `failed`。設定不正は送信せず `inference_skipped`。生レスポンスは保存しない。
- 候補生成は `facts_dir` を読み取り専用で参照し、画像を読まない。自動確定・自動却下はしない。既存の確定・却下契約は5Aのまま。

## 活動ログ正本を区間レコードへ置き換える（段階6）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-19 |
| カテゴリ | プランナー・活動ログ・時間記録・プライバシー |
| 決定内容 | 活動ログの正本を15分点観測 `activity_logs` から区間ネイティブの `activity_segments` へ置き換える。時間・割合・主ウィンドウは決定論的に計算し、LLMは区間の意味付けだけを翌日バッチで判断する。在席はローカルVisionで高頻度化し、画面証拠は変化トリガーで収集する。新しい常駐プロセスは増やさず、画像の自動削除・専用削除機能は作らない。旧 `activity_logs` テーブルは削除せず実行経路から外す。 |

### 結論に至った経緯

点観測＋同一タイトル重複スキップは、タイトルが同じまま内容が変わる変化を取りこぼし、
時間配分を点の件数から推定するしかなかった。10秒samplerとカメラ常設・facts-v2が既に
あるため、区間を正本にして時間会計を決定論的に持ち、解釈だけを分離する方が、既存資産の
上に「何をどれくらい見ていたか」「在席だったか」を直接表現できる。在席検出をローカル
Vision（実測: 既存VLMラベル比で検出率87.8%・誤検出0/35・約13ms/枚）で行えば、区間境界の
精度を上げながら計算負荷と外部送信を増やさない。

### 代替案

- dedupを外して点観測を増やすだけ: LLMコストと重複記録が増え、時間配分の正本にならない。
- 旧15分ログを互換ビュー・フォールバックとして残す: 正本が二重になり、集計の意味が曖昧になる。
- `activity_logs` をDROPする: 履歴を壊す非可逆操作で、実行経路から外すだけで目的は達する。
- 画面証拠を別LaunchAgentにする: 10秒ポーリングとScreen Recording権限が二重化し、運用対象が増える。既存sampler内の単一ワーカーで足り、重くなれば後から分離できる。
- 本人フィードバックで精度を学習する: 確認負担が増え、本目的（記録を楽にする）に反する。

### 境界とデータ

- 正本は `activity_segments`（v103）。決定論的フィールド（時間・集計・証拠）と解釈フィールドを分け、解釈は `evidence_hash` で冪等に再実行する。LLM出力はallowlist検証後に原子的に書き込む。
- 観測根拠は sampler JSONL、画面証拠 JSONL、カメラ facts JSONL、presence JSONL。画像は既存の `SCREENSHOT_PATH` に置く（画面スクリーンショットの保持ルールは後続の決定で追加、カメラ画像の自動削除はしない）。
- カメラ採用属性は従来どおり `person_present` / `object_use`。在席Visionは画像を保存せず生検出結果だけを残し、失敗を不在とみなさない。
- 読み手（サマリー・ダッシュボード・プランナー候補・検索・day-context）は区間正本だけを読む。確定・却下の書き込み先は従来どおり `planner_time_entries` のみ。
- 区間は `state='sealed'` と `state='provisional'` を分ける。当日は既存 sealed 区間を凍結し、未確定サフィックスだけを再分割する。最新観測から300秒（設定可）より前に終わった区間を sealed、末尾の進行中区間を provisional とし、provisional は LLM 解釈の対象にせずプランナーに主アプリ・主ラベルのみ表示する。確定区間の LLM 解釈は8区間（設定可）を1リクエストにまとめ、増分ジョブが15分ごとに回収する。

### 操作シナリオ契約

詳細は [segment-log.md](../docs/activity-log/segment-log.md) を正とする。要点:

- 画面証拠・区間生成・解釈の各段階で失敗を記録し、推測で補完しない。
- 解釈バッチの検証失敗は区間単位で failed として再試行可能に残し、部分書き込みをしない。
- 旧テーブルは変更・削除せず、実行経路から参照しない（フォールバックなし）。

## 画面スクリーンショットの取得をフォーカスウィンドウに限定し古い画像を間引く

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-21 |
| カテゴリ | プランナー・活動ログ・ストレージ・プライバシー |
| 決定内容 | 活動ログの画面証拠は全ディスプレイPNG保存から、フォーカスウィンドウ1枚のJPEG保存（失敗時はフォーカスディスプレイのJPEG）へ変更する。保持は7日未満を全量、7〜29日を1時間に1枚、30日以上を1日最大4枚とし、7日以上経過した保持PNGはJPEGへ変換する。掃除は `activity prune-screenshots`（既定dry-run、`--apply`で実行）だけが行い、証拠JSONL・区間DB・Vaultは書き換えない。 |

### 結論に至った経緯

段階6の変化点collector導入後、全ディスプレイPNG保存で2026-12-20は1日1.6GB（933ファイル）、総量は27.6GBに達した。画像は区間解釈LLMへ渡しておらず、解釈に使うのは証拠JSONL側のOCRテキスト・クリップボードだけである。一方で画像は「あの時何をしていたか」の確認と、Vaultのデータ消失時に内容を復元する最後の保険として残す価値がある。このため画像を捨てずに取得範囲・形式・保持密度を段階的に落とす。

フォーカスウィンドウだけをJPEGで撮れば、容量が大きく減るうえ、OCRに対象外ディスプレイの文字が混ざらず切り詰めの影響も減る。既存の `capture_screen` はウィンドウID撮影に対応済みで、失敗時のみディスプレイ撮影へフォールバックすれば取得欠落を抑えられる。保持は、直近は全量・中長期は時間/日単位の代表へ落とし、テキスト証拠はJSONLに永続化したまま画像だけを減らす。

証拠JSONLの `screenshot_paths` は区間の `evidence_hash` に含まれる。掃除に合わせてパスを書き換えると過去区間の再解釈が走り、保存済みの解釈やLLMコストに影響する。そのため削除・変換後は参照先なしのパスを許容し、JSONLと区間DBは触らない。

### 代替案

- フォーカスディスプレイだけ撮る: 非フォーカスのディスプレイを撮らないだけで、ウィンドウ外の余白や他窓が残り削減もOCR改善も小さい。
- 全ディスプレイPNGのまま保持期間だけ短くする: 1日1.6GBの発生が続き、30日保持では48GB規模になる。
- 画像を一切残さない: OCRテキストは残るが、Vault消失時の復元や目視確認の保険を失う。
- 画像パスを保つためJSONL・区間DBを書き換える: `evidence_hash` が変わり過去区間の再解釈が発生する。
- 専用のLaunchAgentやcronを追加する: 常駐プロセスを増やさない段階6の方針に反する。CLIを用意し、自動化する場合も既存ジョブへ相乗りさせる。

### 境界とデータ

- 取得は `activity/evidence.py` と `take_screenshot.py`。ファイル名は `YYYY-MM-DD_HH-MM-SS_win.jpg` / `_d<N>.jpg` とし、証拠レコードへ `capture_scope`（`window` / `display_fallback`）を追加する。`evidence_hash` の計算対象には加えない。
- 保持計画・実行は `activity/screenshot_retention.py`。対象は `SCREENSHOT_PATH` 配下の画面キャプチャ命名だけで、`camera_*.jpg`・隠しファイル・その他ファイル・シンボリックリンクには触れない。判定はファイル名のローカル時刻から決定し、ディスク上のファイルだけから再計算するため再実行で冪等に収束する。
- 7日以上の保持画像はPNGならJPEG品質85へ変換してから元PNGを削除し、30日以上の選定では平均ハッシュが同じ画像を可能な限り避ける。
- 実行は既定dry-run。`--apply` 時のみ削除・変換し、失敗ファイルは元を残して件数とエラーを記録する。
- 定期実行は新しいLaunchAgentを追加せず、既存の `activity log` ジョブが引数なし実行のJST 03:00以降に1日1回だけ適用し、実行日を `logs/activity_pilot/screenshot_retention_state.json` に記録する。日付指定の `activity log --from/--to` では実行しない。
- JSONL・区間DB・Vaultは書き換えず、期限切れ画像への参照は参照先なしとして扱う。カメラ画像とカメラ事実JSONLは引き続き自動清掃の対象外。

### 操作シナリオ契約

詳細は [screenshot-retention.md](../docs/activity-log/screenshot-retention.md) を正とする。要点:

- dry-runはファイルを変更しない。`--apply` 明示時だけ対象外画面キャプチャを削除し、古い保持PNGをJPEG化する。
- 画面キャプチャ命名以外、`camera_*.jpg`、シンボリックリンク、`SCREENSHOT_PATH` 外は対象にしない。
- 削除失敗は対象を残し、変換失敗は元PNGを残す。中断後の再実行は同じ保持セットへ収束する。
- 取得はウィンドウ失敗時にフォーカスディスプレイへフォールバックし、両方失敗しても推測画像を作らず証拠なしで記録する。
