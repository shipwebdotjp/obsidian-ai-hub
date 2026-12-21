# CONTEXT.md — タスクオーケストレーションと長期目標コーチ

この文書は obsidian-ai-hub のタスクオーケストレーションと長期目標コーチに関する用語と境界を定義する。
Task の仕様は [docs/task-agent/specification.md](docs/task-agent/specification.md)、コーチの計画は
[docs/task-agent/proactive-plan.md](docs/task-agent/proactive-plan.md)、判断理由は
[docs/task-agent/adr/](docs/task-agent/adr/) を参照する。

## Bounded Context

- **Task Orchestration** — 自由文依頼をPlanへ変換し、承認ポリシーに従って既存能力へ委譲し、
  状態と結果を追跡する文脈。
- **Long-term Coach** — ユーザーが選んだ長期の Goal と Focus を、週次 Reflection と時系列の
  Coach Thread を通じて支援する文脈。Project、Task、Scheduler の状態は所有しない。
- **HITL** — Taskの対象解決質問とカレンダー/リマインダー作成提案を保存・回答する汎用基盤。TaskのPlan承認自体は所有しない。
- **AI Agents / Coding Workspace** — Taskが子runを作る既存の実行文脈。Taskはそれぞれの内部会話・
  権限・出力を所有しない。
- **Coding Workspace** — Coordinator は進行・質問・最終要約だけを担い、Worker が技術的な
  実行主体（リポジトリ調査・実装・テスト・技術判断）となる二層構成。Coordinator は実装方針・
  対象ファイル・コマンドを通常時に決めない。Worker 呼び出しは Coordinator が応答本文に
  出力する `<cli_request>` タグのみで行い、ツール経由で外部CLIを起動しない。使用バックエンド
  名は Coordinator に開示しない。
- **Vault / Calendar / Reminders** — Taskが読取対象として参照し得る外部境界。Calendar / Remindersへの追加は既存提案HITL登録ツール経由のみ行い、人間の承認はHITL側で行う。Vaultへの直接書込みは `vault_write_file` Capability経由のみ行い、既定 `plan_required` のPlan一括承認を要する。
- **Scheduler** — 指定時刻や登録契機にOSコマンド、または公開 Workflow を起動する別集約・別実行器の文脈。Task Agent の Task とは集約・実行器・状態を共有しない。`job_runner` が唯一の実行入口である。

## ユビキタス言語（Scheduler）

| 用語 | 定義 |
| --- | --- |
| **Scheduler Job** | 指定コマンド、または公開 Workflow を起動する定義の総称。定期実行とワンショット実行をともに指す。Task Agent の Task とは別集約である。 |
| **Workflow Scheduler Job** | 実行対象に公開 Workflow（発火時点の最新 published Revision）と固定 JSON 入力を指定した Scheduler Job。承認が必要なら発火ごとに `waiting_approval` の Run を作る（Workflow の承認スキップが有効なら `queued`）。 |
| **Scheduled Dispatch** | Scheduler Job の 1 発火枠。`source_kind` + `scheduler_job_id` + `scheduled_for` を一意キーとし、解決した Revision・作成 Run・失敗理由を `workflow_schedule_dispatches`（one-shot は `one_shot_jobs` 行）に保持する。 |
| **Recurring Job** | YAML（`jobs/jobs.local.yml`）で定義し、schedule に従い繰り返し起動する Job。状態は `jobs/last_run.json` と `job_state` に持つ。対象は `command` または `workflow` の排他的定義。 |
| **One-shot Job** | Agent または人間が登録し、一度だけ実行する Job。専用 SQLite キュー（`one_shot_jobs`）に保存し、at-most-once で実行する。Workflow 対象の成功時は `dispatched` を終端とする。 |
| **Agent 所有 Recurring Job** | Agent が tool で登録した Recurring Job。YAML の `agent_source`（agent/session/run ID と UTC 登録時刻）で登録元を記録する。 |
| **agent_source** | Agent 所有 Recurring Job の登録元メタデータ。欠落・破損は「未所有」として扱い、runner と一覧は停止しない。 |
| **所有失効** | 人間が `/jobs` で Agent 所有 Job の ID・対象（command / workflow と入力）・schedule・enabled を変更した時点で `agent_source` を削除し、人間管理へ移管すること。 |
| **Job Runner** | `job_runner` モジュール。runner lock 内で定期 Job の期限判定、Workflow 発火、ワンショット Job の claim・実行を行う。 |

## ユビキタス言語（Long-term Coach）

| 用語 | 定義 |
| --- | --- |
| **Goal** | ユーザーが自分で選ぶ、数か月から年単位の望ましい方向または到達像。Project の `goal` や Task の目的とは別の集約である。 |
| **Focus** | 一つの Goal に属し、一定期間ユーザーが意識して振り返る成長の観点。Goal ごとに現在扱う Focus は一つだけで、選ばれていない Focus も候補と履歴として残る。 |
| **Weekly Reflection** | 一つの Focus について、ユーザーがその週の取り組み、難しさ、気づき、次の扱いを記録する振り返り。コーチやモデルの推測を事実として保存しない。 |
| **Focus Decision** | Weekly Reflection の後にユーザーが選ぶ、Focus の継続・縮小・変更・休止の判断。変更は別 Focus を現在の Focus にし、休止は新たな促しの対象外にする。 |
| **Coach Thread** | Goal に結び付いた Focus の選択、Focus Decision、Weekly Reflection を時系列でたどる履歴。現在の Goal や Focus の編集によって過去の経緯を失わない。 |

## ユビキタス言語（朝の焦点）

| 用語 | 定義 |
| --- | --- |
| **朝の焦点（今日の焦点）** | 朝にAIが準備する、その日の注意の置き場所についての提案。一つのおすすめと理由、短い問い、必要なら軽い代替や休む選択肢を含み、最終的な決定は本人が行う。CoachのFocus（数週間単位でGoalに属する重点）とは別概念。 |

## ユビキタス言語

| 用語 | 定義 |
| --- | --- |
| **Task** | 自由文依頼一件の集約ルート。Plan、状態、Event、子run参照を所有する。 |
| **Task Agent** | Task Orchestration機能全体。CLI、Planner、Task worker、WebUIを含む。 |
| **Plan** | 目的、順序付きStep、Capability、対象、入力、副作用、完了条件を持つ実行記述。Task内で版管理される。Directional Planと旧形式の静的Planがある。 |
| **主対象Project** | Taskの作業対象となるProject 1件。複数repoにまたがる作業は別Taskに分ける。 |
| **一般Task** | 特定Projectに属さないTaskの分類。`coding_cli` を含むPlanにはならない。 |
| **対象解決 (project_resolution)** | 主対象Projectまたは一般Taskの選定結果。選定元（Planner推定／人間指定）、判断スコア、根拠、表示名スナップショットを持ち、v3 Directional Planの必須要素である。 |
| **判断スコア (confidence)** | 推定score 0..1。統計的確率ではなく、0.75未満で人間への質問へ分岐するための判断スコアである。 |
| **Directional Plan** | タスクの目的、実行方針、承認されたCapability範囲、制約、完了条件を表す。全ツール引数を事前確定しない。 |
| **Step** | 旧形式の静的Plan内の一つのCapability実行単位。保存済み入力と対象だけを使う。 |
| **Runtime Orchestrator** | Directional Planと過去のObservationを基に、次のActionを構造化出力する判断主体。 |
| **Action** | 次のCapability呼び出し、またはタスク完了を表す構造化された判断。 |
| **Observation** | Capability実行結果としてRuntime Orchestratorへ戻される情報。表示/監査用の詳細Observationと、全履歴へ常に渡す履歴要点 (約1,500文字、`observation_summary`) の二層を持つ。 |
| **Action予算** | Planの `max_actions` と実行済みAction数から求まる上限・完了済み数・残数。PlannerとRuntimeへ明示する。追加Actionを許すための純粋なバックストップであり、枯渇は失敗ではなく未完了を意味する。 |
| **効果 (Effect)** | Capabilityが成功時に成立させる、コードで宣言した検査可能な事後条件 (`CapabilityDefinition.satisfied_effects`)。読取・検索Capabilityは宣言しない。 |
| **必須効果 (Required Effect)** | 承認済みPlanに含まれる効果的Capabilityの効果集合。`get_required_effects` でコードから導出し、Planには固定しない。 |
| **受理 (Acceptance)** | `必須効果 ⊆ 成立効果` が成り立つこと。成立した時点で `finish` を待たず `completed` として終了する。 |
| **Approval Scope** | 承認された目的、Capability、制約の境界。範囲外のActionは実行せず再承認へ回す。 |
| **Capability** | コードで定義されたAdapterと、DBで管理する有効状態・承認ポリシーの組。 |
| **Capability 出力契約** | Workflow が Capability 出力をどう扱えるかのコード所有の宣言。`structured`（型付きデータフロー）、`receipt`（副作用の完了識別子）、`opaque`（型付きデータフロー非公開）に分類する。 |
| **Approval Policy** | `auto` または `plan_required`。Planの人間承認要否を決めるCapability設定。 |
| **Adapter** | Registry tool、AI Agent、Coding CLIの入出力をTaskのEventと結果へ正規化する層。 |
| **Child Run** | Agent AdapterまたはCoding Adapterが作る既存のAgent/Coding run。 |
| **Workspace** | Coding Stepの正規化済みGit root。将来の直接書込み対象も含み得るが、MVPでは共通lockを持たない。 |
| **HITL Question** | 対象を一意に解決できないときに既存HITLへ登録する質問。 |
| **Re-approval** | Plan外の能力・対象・副作用が必要だという自己申告後、改訂Planを承認すること。 |
| **Trace Event** | Taskの追記のみの監査記録。子run/HITLの参照と要約を持つ。 |
| **リサーチ提案コンテキスト** | 直近の活動・既存テーマ・却下フィードバックを優先し、front matterと空テンプレートを除外したノート本文の有意味な抜粋を添えた読み取り情報群。 |
| **リサーチテーマ候補登録** | `research_theme_propose` Capabilityにより最適なテーマをHITL提案候補として自動登録する操作。テーマ名ではなく Task ID を冪等キーとし、1 Task につき最大1件を登録する。 |
| **User Template** | 公開済み Workflow Revision の定義を独立スナップショットとして保存した、ユーザー管理の再利用テンプレート。元 Workflow / Revision への外部キーを持たず、元 Workflow 削除後も利用できる。Template 利用は常に新規 Workflow の draft を作る。 |
| **Workflow Definition Package** | Workflow 定義を JSON / YAML で移送する v1 形式。`format` / `version` / `name` / `description` / `inputs_schema` / `nodes` / `edges` のみを含み、ID・status・Run・Event・Scheduler 設定・秘密値を含まない。import は常に新規 draft を作り、現行 Capability / Agent で再検証する。 |
| **Agent Run LLM attribution** | LLM 呼び出しを、それを実行した Agent Run（`llm_call_logs.agent_run_id`）へ明示的に結び付けること。CLI の `run_id` とは分離し、Workflow は Agent Node の子 Run 参照から辿る。導入前のログは推測で復元しない。 |

## 不変条件

- Taskは常に一つの状態だけを持ち、終端状態から遷移しない。
- `plan_required` Capabilityを含むPlanは、人間の一括承認なしに実行しない。
- `auto` CapabilityだけのPlanは、保存後に人間の承認を待たず実行できる。
- Stepは保存済みPlanにあるCapability、対象、入力だけを使う。
- 差戻し理由は必須で、Task IDはPlan改訂を通じて不変である。
- Trace Eventは追記のみで、既知秘密値とLLM非公開思考過程を含まない。
- worker停止後のTaskは自動再実行しない。
- 完了はLLMの `finish` ではなく必須効果の成立で決まり、成立時点で自動完了する。
- Action予算の枯渇は `failed` ではなく `incomplete`（未完了）として記録する。
- Scheduler の発火枠は高々 1 回の Run を作り、dispatch 行と Run 行は同一 transaction で commit する。
- Workflow 発火の承認要否は Run snapshot の capability policy で判定し、承認前に Capability を実行しない。
- Workflow 発火失敗（published 不在・入力 schema 不一致）は Run を作らず枠を消費し、command Job の retry 意味は変更しない。

## 外部境界

- **CLI入口** — Task投入専用であり、Task IDと詳細URLを返す。
- **WebUI** — Plan承認、差戻し、取消、結果閲覧、Capability policy設定を扱う。
- **HITL** — 対象解決質問とカレンダー/リマインダー作成提案の永続化と回答処理を扱う。
- **AI Agent** — 子runは実行時点の設定で動作する。Taskは設定を凍結しないが、
  `specialist_agent` を含むDirectional Planの承認時点指紋を記録し、実行開始時に
  差分・削除を検出したら再承認へ回す。
- **Coding ACP (OpenCode)** — 正規化済みProjectのGit root内で `opencode acp` 経由の単一トランスポートで動作する。実権限は既存ACP設定に委ねる。Direct CLI と Codex バックエンドは廃止済みで、旧セッションは読取専用である。使用モデルは `coding.acp.opencode_model`（未設定時は `opencode-go/muse-spark-1.3-contributor`）で、毎ターンの prompt 前に `session/set_config_option`（configId `model`）で固定する。モデルが広告する reasoning effort（カテゴリ `thought_level`）は `max → xhigh → high → medium → low` の優先順で最初に利用できる値を同じ方法で設定し、広告がない場合は既定値で実行して診断に未対応理由を残す。拒否時はターンを失敗させる。
