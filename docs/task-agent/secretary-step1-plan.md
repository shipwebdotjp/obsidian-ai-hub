---
title: Step 1 日次インタビューMVPの実装プラン（HITL基盤利用）
status: implemented
created: 2026-12-17
---

# Step 1: 日次インタビューMVP（HITL基盤利用）

親計画: [プロアクティブ・パーソナルAIの構想](secretary-plan.md)
前提: [Step 0 詳細プラン](secretary-step0-plan.md) の文脈タイムライン（`day_context`）

## 目的

- その日の活動履歴を手がかりに、観測できない内面（考え、感情、理由、決定）を1分以内で補える質問を1〜3問作る。
- すべて任意・催促なしで、回答した分だけをその日の原記録（デイリーノート）に残す。
- 回答はAI Vaultの観察者と既存の長期メモリ抽出が読める形にし、自動で承認済みメモリにはしない。

Step 1 は「毎日の内面データを低負荷で集める」段階である。Step 2の長期変化分析やStep 3の未回答の問いは扱わない。

> **2026-12-18 更新: 通常 HITL 共通フォームへ統合。** フロントエンド共通化の決定により、日次インタビューは確認待ち一覧・サイドバー件数バッジ・通常の確認待ち通知に含める。回答は `/hitl` 詳細の `completion_mode="explicit"` 共通フォーム（`complete_run`）で行い、`/daily-interview` 画面と `/api/v1/daily-interviews/today` は削除した。以下の初期設計にある一覧除外・`reminder` 通知・専用画面の記述はこの更新で置換される。詳細は [ai_wiki/10-Decisions-HITL.md](../../ai_wiki/10-Decisions-HITL.md)。

## 基本方針: 既存HITL基盤を使う

日次インタビューの保存・質問・回答・期限・ハンドラ実行には、既存のHITL基盤（`hitl_runs` / `hitl_questions` / `hitl.service` / `hitl.dispatcher` / `hitl-worker`）を使う。

HITLをそのまま使うと、全問任意の質問は「必須質問が0件」と判定されて登録直後に `ready_to_resume` になり、回答前にハンドラが走ってしまう。またHITLの既存通知は「【要対応】確認待ち」として配信される。そこで、日次インタビューに必要な最小限の拡張だけをHITL側に入れ、通知は既存のリマインダー通知として配信する。

| 決定 | 理由 |
| --- | --- |
| 日次インタビューは `display_type="daily_interview"` のHITL Runとして登録する | 質問・回答・期限・回答競合・ワーカー実行・ハンドラ登録を既存基盤に乗せる。専用テーブルを作らない |
| 質問は既存の `hitl_questions` を使う | 選択式は `question_type="select"` ＋構造化choices、自由記述は `question_type="text"`。回答は `answer` に `{value, comment}` で保存される。自由記述式は `value` に本文、選択式は `value` に選択肢ID、`comment` に任意の短い補足を入れる |
| 全問 `is_required=0` にする | 1〜3問のうち、どれを答えても答えなくてもよい |
| HITLに `completion_mode` を追加し、日次インタビューは `explicit` にする | `required`（既存）は必須質問が全て答わると自動再開。`explicit` は一括完了・キャンセル・期限切れまで `pending_user` を保つ。既存のHITL利用箇所には影響しない |
| HITLに一括完了 `complete_run` とAPIを追加する | 画面で入力した複数回答を1トランザクションで保存し、未回答の任意質問を `skipped` にして `ready_to_resume` にする。1問ずつ送る方式だと全問任意のRunを完了にできない |
| 回答の保存先は `hitl_questions`、原記録への書き込みはハンドラ `daily_interview.apply_answers` が既存の `hitl-worker` 経由で行う | 回答保存とデイリーノート追記を分離し、HITLの実行・再実行・失敗表示の仕組みに乗せる。ハンドラは `append_block_once` で1回だけ追記する |
| スキップは既存の `cancel_run`（HITLキャンセル）を使う | Runを `cancelled` にし、ハンドラを呼ばない。Vaultには何も書かない |
| 日次インタビューは要対応の確認待ち一覧・サイドバーバッジから除外する | 任意の振り返りを「要対応」と混ぜない。HITL一覧APIに `exclude_display_type` を追加し、既存のHITL画面とサイドバーバッジは `daily_interview` を除外する。日次インタビューは専用画面で扱う |
| 通知は既存の通知基盤の `reminder` カテゴリで配信する | 新カテゴリ・通知設定を増やさない。HITLの【要対応】通知は `daily_interview` では抑止し、生成後に `publish_notification_result` でリマインダー通知を1件だけ作る。既存の通知設定に従って LINE・Web Push・ntfy へも配信され、通知がオフなら受信箱のみになる |
| 専用の `daily_interviews` テーブルは作らない | 実行状態はHITLのRun/質問が正本。対象日は決定的なRun IDとcheckpointに持つ。長期的な理解の保存はしない |

## HITLへの拡張

### スキーマ変更（1マイグレーション）

`hitl_runs` に完了モード列を追加する。既存行は `required` になる。

```sql
ALTER TABLE hitl_runs
ADD COLUMN completion_mode TEXT NOT NULL DEFAULT 'required'
CHECK (completion_mode IN ('required', 'explicit'));
```

- `hitl/store.py` の `RUN_COLUMNS` に `completion_mode` を追加する。
- HITLのRunモデル・upsert・テストのシードで新列を扱う。デフォルトは `required`。

### `register_run_and_questions` の拡張

- 引数 `completion_mode: Optional[str] = None` を追加する（`required` / `explicit` のみ許可）。
- 新規Runで省略時は `required`。既存Runへの更新で `None` のときは既存値を保持する。
- `register_run_and_questions` の最終ステータス判定:
  - `required`: 従来どおり、pendingの必須質問が0件なら `ready_to_resume`、それ以外は `pending_user`
  - `explicit`: 常に `pending_user`（全問任意でも即再開させない）

### `submit_answer` の拡張

- `completion_mode == "explicit"` のRunでは、個別回答を保存しても自動で `ready_to_resume` にしない（`pending_user` を維持する）。
- 既存の `required` の動作は変えない。
- 日次インタビュー画面は個別回答APIではなく、次項の一括完了APIを使う。

### 一括完了 `complete_run`

`hitl/service.py` に `complete_run(run_id, answers, conn=None)` を追加する。`hitl` のAPI/サービスから呼べるようにする。

- 対象: `status == "pending_user"` かつ `completion_mode == "explicit"` のRunのみ。それ以外は409相当の `ValueError`。
- `answers` は `[{"question_key": "q1", "answer": "c1", "comment": "任意"}]` のリスト。
  - `question_key` はアクティブな質問セットに存在する `pending` の質問のみ許可。未知のキー・重複キー・既に確定した質問への回答は拒否する。
  - 値の検証は既存の `submit_answer` と同じ関数（選択肢の `value` と一致するか等）を共通化して使う。 `answer` は `{value, comment}` に正規化して保存する。
- 1トランザクションで、指定された質問を `answered` にし、残りの `pending` 質問を `skipped` にする。その後Runを `ready_to_resume` にする。
- 1問も回答がないリクエストは400。全問スキップしたい場合は既存の `cancel_run` を使う。
- 検証に失敗した場合は部分保存しない（トランザクションをロールバック）。
- `complete_run` は回答のみを確定し、デイリーノートへの書き込みは既存の `hitl-worker` がハンドラを実行して行う。

### 期限切れ `process_expired_questions` の拡張

- 既存の `required` の挙動（必須質問が期限切れならキャンセル、任意質問はskip）は維持する。
- `explicit` のRunでは、期限切れの任意質問を `skipped` にした後、**pendingの質問が0件になったときだけ** `ready_to_resume` にする。未期限の任意質問が残っている間は `pending_user` を維持する。
- 日次インタビューは全質問が同じ期限（翌朝09:00 JST）なので、期限到来時は全問 `skipped` → `ready_to_resume` になる。ハンドラは回答0件で呼ばれ、何も書かずに `HitlResult.complete()` を返す（Runは `completed`、デイリーノートには何も書かない）。
- 必須質問が期限切れの扱いとキャンセル処理は変えない。

### 通知

- `hitl.service._notify_hitl_if_needed` は `display_type == "in_conversation_question"` に加えて `daily_interview` も抑止する（HITL標準の「【要対応】確認待ち」通知や `action_required` 通知を出さない）。
- 日次インタビュー生成サービスが、Runと質問のコミット後に既存の `publish_notification_result` でリマインダー通知をベストエフォートで1件作る。
  - `event_type="daily_interview"`, `target_id=run_id`, `category="reminder"`
  - タイトルは「今日の振り返り」、本文は質問内容を含めない短い案内、`relative_link="/daily-interview?run_id=<run_id>"`
  - 既存の通知設定（`reminder` カテゴリの LINE / Web Push / ntfy）に従って外部チャネルへも配信される。設定がオフのチャネルは既存どおり `skipped` になる
  - 通知は生成時の1回だけ。回答がない場合の再通知・催促は行わない
  - 通知作成・配信に失敗してもRunは残り、専用画面から回答できる

### HITL一覧のフィルタ

- `hitl.store.list_runs` / 一覧APIに `exclude_display_type` クエリ引数を追加する（必要なら `display_type` 指定も追加）。
- Webのサイドバー（HITL pendingバッジ）と既存のHITL画面は `exclude_display_type=daily_interview` を指定し、日次インタビューを「確認待ちタスク」として数えない・表示しない。
- 既存のHITL API `GET /api/v1/hitl/runs/{run_id}` はそのまま日次インタビューのRun取得にも使う。

## 日次インタビューのドメイン

新規 `src/obsidian_ai_hub/daily_interview/` を追加する。HITLのテーブルは増やさず、このパッケージは質問生成・ハンドラ・日次ノート整形・今日のRun解決だけを担当する。

- `context.py`: 質問生成用の文脈パック
- `generator.py`: LLM呼び出し、出力検証、HITL Run登録
- `handler.py`: `daily_interview.apply_answers`（HITLハンドラ）
- `service.py`: 生成の冪等制御、今日のRun解決、管理用の再適用
- `prompt`: `config/prompts/daily_interview_questions.md`

### Runと質問の形

- `run_id`: `dint_YYYY-MM-DD`（対象日 JST）。1日1 Runで冪等。
- `handler`: `daily_interview.apply_answers`
- `checkpoint`: `{"target_date": "YYYY-MM-DD"}`
- `question_set_id`: `daily`
- `title`: `今日の振り返り`
- `description`: 対象日の短い説明（例: `2026-12-17 の振り返り（任意）`）
- `display_type`: `daily_interview`
- `completion_mode`: `explicit`
- 質問1〜3件。`question_key` は `q1`〜`q3` をサーバーが採番する。
  - 選択式: `question_type="select"`, `choices=[{"value":"c1","label":"...","description":...}]`（2〜4件）、`is_required=0`
  - 自由記述式: `question_type="text"`, `choices=None`, `is_required=0`
  - `expires_at`: 翌日09:00 JST（全質問共通、tz付きISO 8601）
  - `prompt` / `display_text`: 質問文、`title`: 短い見出し（任意）、`context_json`: `{"reason": "..."}`（内部用の生成理由。画面には出さない）

### 質問生成

#### 文脈パック

対象日（既定は今日 JST）について次を1つの入力にまとめる。LLM呼び出しは質問生成の1回だけ。

1. Step 0の `day_context.service.build_day_timeline(target_date, max_items=30)` のイベント一覧
2. 当日のデイリーノートから、ユーザーが書いた節（`今日の目標` / `今日のタスク` / `メモ` / `今日の気づき・振り返り`）の抜粋。`aihub-context` 行と `## 🗣️ 日次インタビュー` 節は除く。長すぎる場合は切り詰める
3. 直近7日間の日次インタビューの質問文（同じ質問の繰り返しを避ける。HITL questionsから取得）
4. 直近3日間の日次インタビューの回答（昨日の決定への軽いフォローアップを許す。詰問はしない）

承認済み長期メモリや過去の人物情報は含めない。今日の文脈に集中し、週次インタビューの役割と混ぜない。

#### プロンプト

新規 `config/prompts/daily_interview_questions.md`。入力変数は `target_date`、`day_timeline`、`daily_note`、`recent_interviews`、`max_questions`。

出力は生JSONの配列のみ:

```json
[
  {
    "prompt": "午後は設計資料を読んでいましたが、引っかかったことはありましたか？",
    "type": "choice",
    "choices": ["まだ曖昧な点がある", "おおむね固まった", "特に気にならなかった"],
    "context": "設計資料の閲覧が長かったことから"
  }
]
```

要件:

- 0〜`max_questions`（既定3）件。有益な問いがなければ `[]` を返す。
- 観測した事実の確認ではなく、本人にしか分からない内面（考え、感情、理由、決断、納得度、気がかり）を聞く。
- 観測していない出来事を作らない。提供された文脈にない固有名詞・予定・人物を持ち出さない。
- 予定と違う行動、長く続いた作業、中断、未完了メモ、直近の決定を優先する。監視・評価・説教の口調にしない。
- 直近の質問と同じ趣旨を繰り返さない。回答が「特にない」だった話題も繰り返さない。
- 1問は短く答えられる形。選択式を中心にし、必要なら自由記述式を混ぜる。
- 健康・精神状態の診断、性格の決めつけ、機微な第三者の情報を聞かない。

#### 出力検証と登録

- Pydanticで検証し、`prompt` 空・選択肢数不正・重複・文字数超過の質問は個別に捨てる。`prompt` 最大300文字、選択肢ラベル最大40文字、選択肢は2〜4件、1〜3問。
- 正規化後に0件ならRunも通知も作らない。LLM失敗・JSON不正も同様にログを残して何も作らない。
- 文脈が空（タイムライン0件・ノート抜粋なし・直近の回答なし）なら生成をスキップする。
- `run_id` が既に存在すれば何もしない（冪等）。既存Runの質問は再生成しない。
- 登録は既存の `register_run_and_questions` で行い、全質問 `is_required=0`、Runは `completion_mode="explicit"` を渡す。登録コミット後に既存の仕組みでリマインダー通知を作成する。
- 設定: `daily_interview.provider` / `daily_interview.model`（未設定時は `make_today_target` にフォールバック）、`daily_interview.max_questions`（既定3、1〜3に丸める）、`daily_interview.prompt_path`（任意）。新規プロンプトは `config/prompts/daily_interview_questions.md`。

### 回答ハンドラ `daily_interview.apply_answers`

HITLの `HitlContext` を受け取り、既存の `hitl-worker` から呼ばれる。`hitl/composition.py` の `HANDLER_TARGETS` に登録する。

1. `checkpoint` から `target_date` を読む。Runとアクティブ質問セットを取得する。
2. `context.raw_answers_by_question_key` から、`status == "answered"` かつ回答が空でない質問だけを集める。
3. 回答を人が読めるQ&A形式に整形する。
   - 選択式: 選んだ `value` に対応する `label` を表示し、`comment` があれば併記する。
   - 自由記述式: `value` の本文を表示する。
4. 回答が0件（期限切れで全問skipped、または全問未回答）なら何も書かず `HitlResult.complete()` を返す。
5. 回答があれば `daily_note_writer.append_block_once` でデイリーノートに追記する。
   - 見出し: `## 🗣️ 日次インタビュー`
   - マーカー: `<!-- daily-interview:2026-12-17 -->`
   - 本文例:

   ```markdown
   ## 🗣️ 日次インタビュー
   <!-- daily-interview:2026-12-17 -->
   - 質問: 午後は設計資料を読んでいましたが、引っかかったことはありましたか？
     - 回答: まだ曖昧な点がある ／ 認証の設計がまだ固まっていない
   ```

6. 書き込みに失敗した場合は `HitlResult.fail` を返す（Runは `failed`、回答は `hitl_questions` に残る）。`append_block_once` はロック＋原子置換＋マーカー重複防止なので、部分書き込みや二重追記は起きない。
7. 回答は元の `hitl_questions.answer` に残るため、失敗後の復旧用に `daily interview apply --run-id <run_id>`（同じQ&A整形・追記を再実行し、成功時にRunをcompletedへ戻す）を用意する。MVPの画面には再適用ボタンを置かず、エラーとRun IDを表示する。

### デイリーノートと既存機能との関係

- `utils/daily_note_writer.py`: マーカー付きブロックを1回だけ追記する `append_block_once(daily_file, header, marker, lines)` を追加する。既存のロック（有界待ち）と原子置換を再利用し、本文に `marker` がすでにあれば何もしない。
- `memory/extraction.py`: `MEMORY_SOURCE_HEADERS` に `## 🗣️ 日次インタビュー` を追加する。週次メモリ抽出と週次インタビューの材料になる。
- `planner/notes.py`: 変更不要（`日次インタビュー` 節は引用対象の見出しキーワードに含まれない）。テストで候補にならないことを固定する。
- 日次サマリはデイリーノート全体を読むため回答を含む（本人の発言なので問題ない）。
- 23:40の日次観察者はDaily Noteをそのまま読むので、それより前の回答は同じ日の観察に反映される。それ以降の回答は週次編集者・週次メモリ抽出が拾う。
- 自動で承認済みメモリにはしない。回答のための専用の要約や仮説保存もしない。

## APIと画面

### HITL APIの追加

| メソッド / パス | 内容 |
| --- | --- |
| `POST /api/v1/hitl/runs/{run_id}/complete` | explicit Runの回答を一括確定する。本文 `{"answers":[{"question_key":"q1","answer":"c1","comment":"任意"}]}`。`complete_run` を呼び、成功時 `{"success": true, "status": "ready_to_resume"}` を返す |
| `GET /api/v1/hitl/runs` の拡張 | `exclude_display_type`（任意）クエリを追加。既存のHITL画面・サイドバーバッジは `daily_interview` を除外する |

- 既存の `require_bearer_token` を使う。
- `complete` の失敗: 存在しないRunは404、explicitでない・pendingでないRunは409、未知キー・選択肢不正・空回答は400。トランザクション内で検証し、失敗時は部分保存しない。
- 回答・コメントはAPIスキーマで上限（回答300文字、コメント300文字）を設ける。既存の選択肢検証は `submit_answer` と共通関数にする。

### 日次インタビュー専用API（薄い解決用）

新規 `web/routes/daily_interviews.py` を `web/api.py` に登録する。状態は持たず、HITL Runの解決だけを行う。

| メソッド / パス | 内容 |
| --- | --- |
| `GET /api/v1/daily-interviews/today` | サーバーの今日（JST）から `dint_YYYY-MM-DD` を決め、既存のHITL Run詳細を返す。なければ `{"run": null}` |

画面は、通知リンクの `?run_id=...` があれば既存の `GET /api/v1/hitl/runs/{run_id}` を、なければ `/today` を使う。既存のHITL Run詳細に質問・回答・期限・ステータスがすべて入っている。

### 画面 `/daily-interview`

新規ルート `/daily-interview` と `frontend/src/features/daily-interview/DailyInterviewPage.tsx` を追加する。サイドバーから開けるようにし、通知のリンクからは `?run_id=...` で対象Runを開く。既存のHITL確認待ち画面には混ぜない。

- Runが `pending_user`: 質問カードを表示。
  - 選択式: 選択肢ボタン＋任意の短いテキスト入力（`comment`）。選択肢を選んだ場合だけその質問の回答として扱い、コメントだけの入力は未回答として無視する
  - 自由記述式: テキスト入力
  - 全問任意。1問以上入力すると送信ボタンが有効になる。送信は `complete` APIを1回呼ぶ
  - 「今日はスキップ」で既存の `cancel` APIを呼ぶ（Runは `cancelled`）
- Runが `ready_to_resume` / `running`: 送信済み・処理中として表示し、既存の `getHitlRun` を短くポーリングして `completed` / `failed` を待つ（既存の `waitForHitlSettled` を再利用してよい）
- Runが `completed`: 回答済みの質問と回答を表示する。回答が0件で全質問がskippedの場合は「回答なし（期限切れ）」として表示する
- Runが `cancelled`: スキップとして表示する
- Runが `failed`: エラーメッセージとRun IDを表示する（回答は残っている。再適用は運用手順）
- Runがない: 今日の振り返りはない旨を表示する

フロントエンドのAPIクライアント・型（`frontend/src/api/client.ts`、`frontend/src/api/types.ts`）に `completeHitlRun`、`getTodayDailyInterview` と関連型を追加する。`frontend/src/constants/routes.ts` と `App.tsx` にルートを追加する。

## 生成コマンドと実行タイミング

- CLI: `uv run -m obsidian_ai_hub daily interview`（任意で `--date YYYY-MM-DD`、`--json`）
- 復旧用CLI: `uv run -m obsidian_ai_hub daily interview apply --run-id <run_id>`
- 実行時刻: 毎日21:00 JST（`jobs/jobs.local.yml` に日次ジョブを追加。実装後 `make restart`）
- 冪等性: `target_date` のRun `dint_YYYY-MM-DD` が既にあれば生成しない。失敗したRunも自動で作り直さない
- 期限: 質問の `expires_at` は翌日09:00 JST。催促・再通知・自動延長はしない

## 操作シナリオ契約（不可逆変更ゲート）

Vaultへの回答書込み、LLMへの文脈送信、HITLの状態遷移を含むため、`docs/development-quality-playbook.md` に従いシナリオを固定する。

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 生成 | 対象日（JST）、Step 0タイムライン、当日ノートのユーザー記述、直近の質問・回答 | `target_date`、`run_id=dint_YYYY-MM-DD`、`question_key=q1..q3`、`choice=c1..c4` | `hitl_runs`（pending_user、explicit）、`hitl_questions`（pending、任意）、受信箱通知 | HITLワーカー、日次インタビュー画面、通知 | 既存Runがあれば何もしない。文脈空・LLM失敗・検証後0件はRunも通知も作らない | 文脈を設定済みLLMへ送信 |
| 通知 | 登録済みpending Run | `event_type=daily_interview`, `target_id=run_id` | `notification_inbox`（category=reminder）と、既存の通知設定に従う外部チャネル配信 | 通知受信箱、LINE / Web Push / ntfy | 通知失敗はログのみ。Runは残り専用画面から回答可能 | 外部通知送信（LINE / Web Push / ntfy、設定が有効な場合） |
| 回答確定 | 画面の回答リスト、pendingかつ期限内のexplicit Run、質問のchoices | `run_id`, `question_key`, `answer.value`, `comment` | `hitl_questions`（answered / skipped）、`hitl_runs`をready_to_resumeに更新 | `hitl-worker`、画面 | 検証失敗・既回答・期限切れ・非explicitは部分保存せず拒否。期限切れはRunをexpired相当に処理 | なし（DB更新のみ） |
| ハンドラ実行 | ready_to_resumeのRun、answeredの質問 | `run_id`, `checkpoint.target_date`、マーカー `<!-- daily-interview:YYYY-MM-DD -->` | デイリーノートの `## 🗣️ 日次インタビュー`、Runをcompletedに更新 | 本人、日次観察者、週次メモリ抽出、日次サマリ、画面 | 回答0件なら書かずcomplete。書込み失敗はHitlResult.failでRunをfailedにし、回答はHITLに残す。マーカーで再実行時の二重追記を防ぐ。復旧は `daily interview apply --run-id` | Vaultデイリーノートへの追記（append_block_once） |
| スキップ | pendingのRun | `run_id` | `hitl_runs`をcancelled、pending質問をcancelledに更新 | 画面 | pending以外は拒否。Vaultには何も書かない | なし |
| 期限切れ | `expires_at < now` のpending質問 | `question_id`, `expires_at` | 任意質問をskippedに更新。explicitはpendingが0件ならready_to_resume、そうでなければpending_user | HITLワーカー、画面 | 必須質問が期限切れの既存挙動は維持。日次インタビューは全問skipped→ハンドラが回答0件でcomplete | なし |
| 回答の参照 | デイリーノートの日次インタビュー節 | 見出し `## 🗣️ 日次インタビュー`、マーカー `<!-- daily-interview:YYYY-MM-DD -->` | Vault（原記録） | 観察者、週次メモリ抽出、日次サマリ | 見出しがなければ従来どおり。自動承認済みメモリにはしない | なし |

守る規則:

- 表示ラベルを内部IDとして使わず、`question_key` / 選択肢 `value` / `run_id` で照合する。
- 回答の状態はHITLの既存状態（pending / answered / skipped / cancelled）とRun状態（pending_user / ready_to_resume / running / completed / failed / cancelled）を使う。日次インタビュー用の別状態機械を作らない。
- 一括完了は1トランザクションで、検証失敗時に部分保存しない。
- ハンドラは `append_block_once`（ロック＋原子置換＋マーカー重複防止）で書き、失敗時は黙って成功扱いにしない。
- 通知は生成時に1回だけ、既存のリマインダー通知設定に従って配信する。HITL標準の要対応通知は出さず、催促・再通知もしない。

## 実装順序

### Phase 1a: HITL基盤の拡張

1. `hitl_runs.completion_mode` のマイグレーション、`hitl/store.py` の `RUN_COLUMNS`、`register_run_and_questions` の `completion_mode` 対応を追加する。
2. `submit_answer` の explicit 対応、`complete_run`、`process_expired_questions` の explicit 対応を実装する。
3. `_notify_hitl_if_needed` の `daily_interview` 抑止を追加し、日次インタビュー生成サービスから既存の `publish_notification_result`（`reminder` カテゴリ）で通知を配信する。
4. HITL一覧API/storeの `exclude_display_type` を追加し、サイドバーバッジと既存HITL画面から `daily_interview` を除外する。
5. `POST /api/v1/hitl/runs/{run_id}/complete` を追加する。

完了条件:

- 既存の `required` Runの挙動（登録・回答・期限切れ・キャンセル・通知）が変わらない。
- 全問任意のexplicit Runが登録直後に再開せず、`complete_run` でのみ `ready_to_resume` になる。
- 一括完了の不正入力・重複・既回答・期限切れが部分保存なしで拒否される。
- explicit Runの期限切れは全質問skipped後にハンドラが0回答で完了する。
- `daily_interview` は要対応のHITL一覧・バッジに出ず、HITL標準の要対応通知は出ない。日次インタビュー用のリマインダー通知は既存通知設定に従って配信される。

### Phase 1b: 日次インタビューの生成とハンドラ

1. `daily_interview` パッケージ（`context.py`、`generator.py`、`handler.py`、`service.py`）とプロンプトを追加する。
2. `utils/config.py` に provider/model/max_questions/prompt_path を追加する。
3. `utils/daily_note_writer.py` に `append_block_once` を追加する。
4. `daily_interview.apply_answers` を `hitl/composition.py` に登録し、`memory/extraction.py` の `MEMORY_SOURCE_HEADERS` に `## 🗣️ 日次インタビュー` を追加する。
5. CLI `daily interview` と `daily interview apply --run-id` を追加する。

完了条件:

- 同じ日付で2回生成してもRun・質問・通知が増えない。
- 文脈が空、LLM出力が空、検証後0件なら何も作らない。
- 1〜3問、選択肢2〜4件、全問任意、期限翌朝09:00のHITL Runが作られる。
- ハンドラ実行でデイリーノートにマーカー付きQ&Aが1回だけ追記され、再実行しても重複しない。
- 0回答（期限切れ）ではデイリーノートに何も書かれない。
- 週次メモリ抽出の入力に日次インタビュー節が入り、プランナー候補には入らない。

### Phase 1c: APIと画面

1. `web/routes/daily_interviews.py` の `GET /api/v1/daily-interviews/today` を追加し、`web/api.py` に登録する。
2. フロントエンドの型・APIクライアントに `completeHitlRun`、`getTodayDailyInterview` を追加する。
3. `DailyInterviewPage` を追加し、`/daily-interview` ルートとサイドバー導線を追加する。
4. 保留・処理中・回答済み・スキップ・期限切れ・失敗・該当なしの各状態を表示する。

完了条件:

- 通知の「対象画面を開く」から `/daily-interview?run_id=...` へ遷移し、質問に任意回答して送信できる。
- 全問未入力では送信できず、スキップではVaultに何も書かれない。
- 送信後、HITLワーカーの完了を待って回答済み表示になる。再読み込みしても状態が保たれる。
- デスクトップ・モバイル幅で操作でき、文言を固定するテストは追加しない。

### Phase 1d: ジョブ・ドキュメント・確認

1. `jobs/jobs.local.yml` に毎日21:00の `daily_interview` ジョブを追加する（サンプルにも追記）。実装後 `make restart`。
2. ユーザーガイドに日次インタビューの画面、任意回答、スキップ、期限、通知が既存の通知設定（リマインダー）に従って届くこと、回答がデイリーノートに残ることを追記する。
3. 隔離サンドボックスで、生成→通知→一括回答→ハンドラ完了→デイリーノート追記→スキップ→期限切れ→失敗時再適用を確認する。

## テスト方針

- 単体テスト:
  - HITL `completion_mode` の既存互換とexplicitの状態遷移
  - `complete_run` の正常系・未知キー・重複キー・不正選択肢・既回答・期限切れ・トランザクション原子性
  - `process_expired_questions` の required / explicit 両モード
  - 通知が `reminder` カテゴリで `publish_notification_result` 経由で1件だけ作られ、既存の通知設定に従うこと（HITL標準の要対応通知が重複しないこと）
  - 通知がオフのチャネルは skipped になり、受信箱には記録が残ること
  - 文脈パック、プロンプト、出力検証、0件時の不生成
  - `append_block_once` のロック・重複防止・原子性
  - 日次サマリ・メモリ抽出・プランナー候補との関係
- 結合テスト:
  - 一時DB・一時Vaultで生成→一括回答→ワーカー実行→デイリーノート確認→再実行で重複なし
  - 期限切れで何も書かれないこと、スキップで何も書かれないこと
  - ハンドラ失敗でRunがfailedになり回答が残ること、再適用CLIで復旧すること
  - HITL一覧・バッジから日次インタビューが除外されること
  - API認証・エラーコード・completeエンドポイント
- CLIパースと生成・再適用のテストを追加する。テストは `uv run pytest tests/` の隔離環境で行う。
- フロントエンドはブラウザE2Eを追加せず、影響画面を手動確認する。文言を固定するテストは追加しない。

## ドキュメント

- ユーザーガイドに日次インタビューのページを追加する（例: `user-guide/docs/daily/daily-interview.md`）。回答は任意、翌朝9:00まで、既存の通知設定（リマインダー）に従って通知され、受信箱にも残ること、回答はデイリーノートの `## 🗣️ 日次インタビュー` に残ること、AIの助言ではないことを説明する。
- `docs/task-agent/secretary-step1-plan.md` を実装状況に合わせて更新する。

## この段階でやらないこと

- 回答をきっかけにした即時の長期メモリ候補抽出・承認
- 未回答インタビューの再通知・催促・自動延長（生成時の通知は1回だけ）
- 日次インタビュー専用の通知カテゴリ・通知設定の追加
- 質問の自動編集・再生成・複数ターンの深掘り対話
- 日次インタビュー履歴の分析画面（Step 2以降）
- 音声入力・ウェイクワード
- HITLの確認待ち画面への混在、HITL通知カテゴリの新設
