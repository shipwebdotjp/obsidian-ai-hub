# ドメイン用語集

## 主対象Project

Taskの作業対象となるProject 1件。複数repoにまたがる作業は別Taskに分ける運用とし、主対象は常に1件である。

## 一般Task

特定Projectに属さないTaskの分類。`coding_cli` を含むPlanにはならない。Project分類は非Coding Taskにも記録するが、実行先制限として使うのは `coding_cli` のみである。

## 対象解決 (project_resolution)

主対象Projectまたは一般Taskの選定結果。kind（`project` / `general`）、project_id、表示名スナップショット、判断スコア（confidence 0..1）、短い根拠、選定元（Planner推定 `inferred` / 人間指定 `user`）を持ち、Directional Plan v3の必須要素である。

## AI エージェント

利用者が作成した、システムプロンプト、LLM 設定、利用を許可する登録ツールの組である。ツール実装を任意コードとして保存せず、サーバーが持つツールレジストリの識別子だけを選択できる。

## 会話セッション

一つの AI エージェントとの継続対話。通常は明示的に削除されるまで保持し、削除時には配下のメッセージと実行記録も削除する。ただし Web chat の既定タイトル「新しい会話」でメッセージがないものは、作成日の翌日以降、日次の実行ログクリーンアップで自動削除される。

## 一時会話

履歴・実行ログを残さない会話セッション（`is_ephemeral=1`）。一覧に表示せず、長期メモリ抽出・横断検索・日次サマリー・通知・LLM 呼び出しログの対象外とする。終了時の削除に加え、最終更新から 24 時間で日次クリーンアップが回収する。承認済み HITL 等の外部副作用は残る。

## 最終表示会話

`/agents` で最後に選択・表示対象となった会話セッション。同一ブラウザプロファイルの `localStorage` に保存し、`session_id` なしアクセス時の会話復元に使う。

## 会話復元

`/agents` を `session_id` なしで開いたときに最終表示会話を再選択する動作。有効な deep link が最優先され、保存値が無効な場合は先頭会話へフォールバックする。

## メッセージ

会話セッションに属する user / assistant の発話。ユーザー入力と、ツール利用後に確定した最終応答を保存する。応答の生成途中のトークン列は保存しない。

## ツールレジストリ

エージェントに公開できる、安全性と引数スキーマがサーバー側で定義されたツールの一覧。エージェント設定はこの一覧からツール ID を選ぶだけで、任意の関数名・URL・コードは登録できない。

## 書込み提案

カレンダーまたはリマインダーへの新規作成を求めるエージェントのツール呼び出し。直接の副作用ではなく既存の HITL Run を作成し、承認後にだけ Apple のデータを変更する。

## Agent Skills (スキル)

エージェントが参照・利用できる手順書（`SKILL.md`）、補助テキストリソース、および直結スクリプトの集まり。1次ルート（`~/.agents/skills`）および2次ルート（`agent_skills.root` / `OBSIDIAN_AI_HUB_SKILLS_DIR`）から自動発見・インデックス化され、同名 Skill は2次ルートが優先される。エージェントが `skills` ツールを選択した際、`load_skill`（手順書取得）、`read_skill_resource`（リソース読取）、`run_skill_script`（スクリプト直接実行）、`read_skill_script_output`（切り詰めたスクリプト出力の続き読み）の4ツールに展開される。本文・リソース・出力は `next_offset` を辿って全文を読める。

## 任意シェル実行 (run_shell)

`agents.registry` にネイティブツールとして登録されたシェルコマンド実行機能。任意シェル実行は有効化したエージェントへアプリ権限で直接与える。エージェント編集画面で明示選択された場合のみ利用可能であり、HITL なしで実行され、`exit_code` / `stdout` / `stderr` / `timeout` を構造化 JSON で返す。

## Coding 単発CLI

`python -m obsidian_ai_hub --coding` による Coding Orchestrator の非対話・単発実行形態。位置引数（複数可）と非TTY stdin を `"\n\n"` で結合した1プロンプトを、`coding_sessions`（新規は `--project-id`、再開は `--resume-session`）へ1ターン送信し、 `coding_messages / coding_runs` に永続化する。通常は最終 orchestrator 応答のみを `stdout`、セッション・run・git_status・進捗は `stderr`、 `--json` 指定時は最終結果の単一JSON（`ok / response / session / run`）を `stdout` に出力する。

## Relation Type (関係タイプ)

2人物間の関係性の分類・方向性・表示ラベル（正方向・逆方向）を定義する台帳レコード（`person_relation_types`）。組み込み型（25件）および利用者が作成するカスタム型が存在し、一意な `slug`、`directionality` (`directed` / `symmetric`)、`forward_label` / `reverse_label` を持つ。

## Person Relation (人物間リレーション本体)

特定の2人物間で、ある Relation Type が成立しているという継続的な状態・構造の主張レコード（`person_relations`）。有向型では正方向（`subject` → `object`）、対称型では端点辞書順に正規化保存される。期間（`started_on` / `ended_on`）とメモ（`note`）を保持し、同一5要素（型・両端点・開始日・終了日）の重複は1件に統合される。

## Relation Evidence (根拠)

特定の Person Relation を登録・採用した根拠情報レコード（`person_relation_evidence`）。1つのリレーションに対して0件以上登録され、由来源種別（`source_type`）、引用文（`quote`）、参照先（`source_ref`）、補足メモ（`note`）、および観測日（`observed_at`）を保持する。

## Person Event / Action (人物イベント／アクション)

特定時点または期間に発生した単発の出来事や行為（例: 「資金を援助した」）。継続的な関係状態である Person Relation（例: 「援助関係にある」）とは区別される概念であり、v1 対象外として将来の拡張領域に位置づけられる。

## 日次人物変更候補 (daily_person_changes)

日次要約の保存および確定人物の同定後に、専用プロンプト（`config/prompts/extract_person_candidates.md`）を用いて抽出される、DB専用属性および既存リレーションタイプの変更（create/update/delete）の提案候補。LLM生成時点ではDB正本を変更せず、決定的な HITL Run（`display_type = "daily_person_changes"`）として登録される。承認（「適用」）時に候補ごとの独立トランザクションで現行DB状態に対し再検証した上で反映され、リレーション適用時には `summary:{summary_id}` Evidence が記録される。

## 人物メモリ (Person Memory)

特定の人物に紐づく事実、好み、傾向、約束、および人生の重要転機に関する長期記憶（`scope = 'person'`）。日次サマリの人物メモから週次バッチ（`extract_person_memories`）で自動抽出され、1メモリを複数人物（`memory_people`）で共有できる。利用者自身の全般記憶（`scope = 'user'`）とはCopilot投影・重複統合において分離される。承認済み有効メモリのAIコンテキストへの露出は、`people_get` ツール実行時、および人物文脈を扱う purpose（日次・週次要約など `include_person = true` のポリシー）でのコンパイル時に、人物表示名つきの別セクションとして最小投影に限定される。
