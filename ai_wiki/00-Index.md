# ai_wiki Index

- 決定記録は、最も関係の深い領域のファイルに追加する。過去の `10-Decisions.md` へのリンクは、[互換案内](10-Decisions.md) から移転先を辿れる。

## 決定記録

- [アーキテクチャ・運用](10-Decisions-Architecture.md)
- [Web・フロントエンド](10-Decisions-Web.md)
- [HITL](10-Decisions-HITL.md)
- [外部連携](10-Decisions-Integrations.md)
- [テスト・開発環境](10-Decisions-Testing.md)
- [人物同定・人物管理](10-Decisions-People.md)
- [LINE会話を人物候補・人物メモリの根拠ソースに接続する](10-Decisions-People.md#line会話を人物候補人物メモリの根拠ソースに接続する)（2026-12-03）
- [LINE人物対応をGUIで確認し、除外を可逆な状態として持つ](10-Decisions-People.md#line人物対応をguiで確認し除外を可逆な状態として持つ)（2026-12-04）
- [LINE会話束を部屋×期間単位にし、共有グループの抽出を1回にする](10-Decisions-People.md#line会話束を部屋期間単位にし共有グループの抽出を1回にする)（2026-12-04）
- [LINE会話束を暦月単位にし、完了月だけを既定で処理する](10-Decisions-People.md#line会話束を暦月単位にし完了月だけを既定で処理する)（2026-12-04）

## 用語集

- [ドメイン用語集](30-Glossary.md)
- [タスクオーケストレーション CONTEXT.md](../CONTEXT.md)（Bounded Context とユビキタス言語）
- [Workflow 文書群](../docs/workflow/README.md)（人間が GUI で設計する Node/Edge グラフ。制御は決定的、Agent Node 出力は JSON Schema で検証）
  - [Capability 入出力契約の段階的厳格化](../docs/workflow/adr/capability-input-output-contracts.md)（ADR: structured / receipt / mixed / opaque、receipt-narrative 分離と taint-aware データフロー）
  - [Workflow 値パイプラインと Text Template Node](../docs/workflow/adr/workflow-value-pipeline-and-text-template.md)（ADR）
  - [Workflow 型付き日時式 `$expr`](../docs/workflow/adr/workflow-date-expressions.md)（ADR）
  - [エディタのガイド型フォーム（自前スキーマフォーム）](../docs/workflow/adr/workflow-editor-guided-forms.md)（ADR）
  - [Workflow 本体削除ポリシー（非終端 Run・Scheduler 参照を拒否）](../docs/workflow/adr/workflow-deletion.md)（ADR）
  - [User Template と Workflow Definition Package（独立スナップショット・公開 Revision 限定・新規 draft import）](../docs/workflow/adr/workflow-graph-and-agent-node.md#amendment-user-template-と-workflow-definition-package)（ADR amendment）
  - [会話型 Agent と単発 LLM Node の責務分離](../docs/workflow/adr/workflow-graph-and-agent-node.md#amendment-会話型-agent-と単発-llm-node-の責務分離)（ADR amendment）
  - [Agent Run への LLM call 帰属](../docs/workflow/adr/workflow-graph-and-agent-node.md#amendment-agent-run-llm-attribution)（ADR amendment）

## 開発ガイド

- [不可逆変更の設計・実装品質ガイド](../docs/development-quality-playbook.md)
- [実データベースでの動作確認と後片付け](../docs/testing.md#実データベースでの動作確認と後片付け)（`__opcheck_` 命名・失敗系の確認・終端 Run 削除・隔離サンドボックス）
- [画像生成・生成メディア ロードマップ](../docs/image-generation/roadmap.md)（画像編集・ギャラリー・削除/保持などの今後の計画）
- [ストリーミング音声I/O ロードマップ](../docs/voice/roadmap.md)（逐次STT・サーバー直Run・文単位TTS）と
  [決定記録](../docs/voice/adr/progressive-voice-io.md)
- [リアルタイム音声会話 v2 候補ロードマップ](../docs/realtime-agent/roadmap.md)（v1 仕様は
  [specification.md](../docs/realtime-agent/specification.md)）

## 主要な決定

- [個人開発ではブラウザ E2E を追加・更新しない](10-Decisions-Testing.md#個人開発ではブラウザ-e2e-を追加更新しない)
- [フロントエンドのツールチェーンポリシー (Vite 6 + Vitest 4)](10-Decisions-Testing.md#フロントエンドのツールチェーンポリシー-vite-6--vitest-4)
- [タスク管理 Web UI (loopback または tailnet + トークン)](10-Decisions-Web.md#タスク管理-web-ui-loopback-または-tailnet--トークン)（2026-08-15 の [Bearer 認証一元化](10-Decisions-Web.md#web-api-の-bearer-認証一元化ループバックtailnet-免除の廃止) で置換）
- [LINE通知から既存Webフォームへ誘導するHITL v1](10-Decisions-HITL.md#line通知から既存webフォームへ誘導するhitl-v1)（2026-08-15）
- [Inbox分類にカレンダー登録カテゴリとHITL承認を追加](10-Decisions-Integrations.md#inbox分類にカレンダー登録カテゴリとhitl承認を追加)（2026-08-15）
- [Inbox分類にリマインダー登録カテゴリとHITL承認を追加](10-Decisions-Integrations.md#inbox分類にリマインダー登録カテゴリとhitl承認を追加)（2026-08-15）
- [pytestプロセスからの本番シークレット遮断（conftest強制ENV=test）](10-Decisions-Testing.md#pytestプロセスからの本番シークレット遮断conftest強制envtest)（2026-08-15）
- [HITLモバイル一覧詳細のスクロール修正（列フレックス min-height 問題）](10-Decisions-Web.md#hitlモバイル一覧詳細のスクロール修正列フレックス-min-height-問題)（2026-08-16）
- [AIプランナー提案のプレイグラウンド（スキーマ v20）](10-Decisions-Integrations.md#aiプランナー提案のプレイグラウンドスキーマ-v20)（2026-08-19）
- [AIプランナーは明示的な用件だけを提案する（0件が既定）](10-Decisions-Integrations.md#明示的な用件だけを提案する2026-10-30-追記)（2026-10-30）
- [プランナーの時間ログと週タイムグリッド（スキーマ v84）](10-Decisions-Integrations.md#プランナーの時間ログと週タイムグリッドスキーマ-v84)（2026-11-22）
- [活動ログ候補をPC時間層の粗いブロックへ接続する（段階5A）](10-Decisions-Integrations.md#活動ログ候補をpc時間層の粗いブロックへ接続する段階5a)（2026-12-18）
- [活動ログ正本を区間レコードへ置き換える（段階6）](10-Decisions-Integrations.md#活動ログ正本を区間レコードへ置き換える段階6)（2026-12-19）
- [Apple予定の確定と日またぎ記録（スキーマ v87）](10-Decisions-Integrations.md#プランナー-apple予定の確定と日またぎ記録スキーマ-v87)（2026-11-23）
- [プランナーと活動ログのカテゴリ管理（スキーマ v88/v89）](10-Decisions-Integrations.md#プランナーと活動ログのカテゴリ管理スキーマ-v88v89)（2026-11-23）
- [NEWS ページは外部 PostgreSQL を最小権限ロールで読み取る](10-Decisions-Integrations.md#news-ページは外部-postgresql-を最小権限ロールで読み取る)（2026-11-10）
- [トレンド画面は NEWS と同じ外部 DB から OSS と急増キーワードを読む](10-Decisions-Integrations.md#追記2026-11-19-トレンドの分離)（2026-11-19）
- [ヘルスケア: Apple Health export の分離DB・全種raw保存（スキーマ v1）](10-Decisions-Integrations.md#ヘルスケア-apple-health-export-の分離db全種raw保存スキーマ-v1)（2026-08-24）
- [ヘルスケア: 取込停滞のリマインダーと期間要約（スキーマ v96）](10-Decisions-Integrations.md#ヘルスケア-取込停滞のリマインダーと期間要約スキーマ-v96)（2026-12-12）
- [Safari の検索結果リストの隙間（inline-block ボタンのラインボックス問題）](10-Decisions-Web.md#safari-の検索結果リストの隙間inline-block-ボタンのラインボックス問題)（2026-08-26）
- [Coding Coordinator を進行役、CLI Worker を主体にする](10-Decisions-Architecture.md#coding-coordinator-を進行役cli-worker-を主体にする)（2026-09-14）
- [Direct CLI 削除・ACP 一本化（OpenCode のみ）](10-Decisions-Architecture.md#direct-cli-削除acp-一本化opencode-のみ)（2026-09-15）
- [コーディング実行のトークン使用量積算と試行単位の合算方針](10-Decisions-Architecture.md#コーディング実行のトークン使用量積算と試行単位の合算方針)（2026-09-16）
- [Scheduler Task から Job への完全改称とワンショット実行ジョブ導入](10-Decisions-Architecture.md#scheduler-task-から-job-への完全改称とワンショット実行ジョブ導入)（2026-09-17）
- [定期ジョブの Web UI 手動実行（ワンショットキュー再利用・スキーマ v64）](10-Decisions-Architecture.md#定期ジョブの-web-ui-手動実行ワンショットキュー再利用スキーマ-v64)（2026-09-25）
- [エージェント会話を長期メモリ抽出ソースに追加（user発話限定・chatセッション限定・スキーマ v65）](10-Decisions-Architecture.md#エージェント会話を長期メモリ抽出ソースに追加user発話限定chatセッション限定スキーマ-v65)（2026-09-25）
- [クエリ関連の長期記憶注入と汎用 Retrieval 基盤](10-Decisions-Architecture.md#クエリ関連の長期記憶注入と汎用-retrieval-基盤)（2026-10-04）
- [画像生成 Capability（`generated_media`・スキーマ v66）](10-Decisions-Integrations.md#画像生成-capabilitygenerated_mediaスキーマ-v66)（2026-09-26）
- [画像編集の入力契約（media_id 正本 + 入口での自動取り込み）](../docs/image-generation/adr/image-edit-input-contract.md)（ADR、2026-09-26）
- [生成メディアの削除ポリシー（親連動削除 + 手動削除）](../docs/image-generation/adr/media-deletion-policy.md)（ADR、2026-09-26）
- [Activity・サマリーの正本を SQLite へ移行（JSONL 廃止）](10-Decisions-Architecture.md#activityサマリーの正本を-sqlite-へ移行jsonl-廃止)
- [ToDo の正本を Obsidian Markdown にする](10-Decisions-Architecture.md#todo-の正本を-obsidian-markdown-にする)（2026-12-09）。仕様は [docs/todo/specification.md](../docs/todo/specification.md)。AI ツールは読取、追加・チェック切替の直接書込み（`ai_access: write` かつツール選択時のみ）、本文編集の HITL 提案とする
- [AI の Vault 書込みは宛先ではなく有界性と可逆性で許可する](10-Decisions-Architecture.md#multi-vault-v1-の導入と認可設定起動境界)（2026-12-09 追記）
- [Notebook: 資料カタログと Vault 成果物を分離する](10-Decisions-Architecture.md#notebook-資料カタログと-vault-成果物を分離する)（2026-12-14）
- [エージェント／コーディング会話の送信キューはクライアント側に置く](10-Decisions-Web.md#エージェント会話の送信キューはクライアント側に置く)（2026-09-17）
- [一覧のページングはページ送りを標準、会話履歴のみ逆方向キーセット](10-Decisions-Web.md#一覧のページングはページ送りを標準会話履歴のみ逆方向キーセット)（2026-09-19）
- [Agent Skills 明示呼び出しの Per-Run 文脈注入設計](../docs/adr/agent-skills-explicit-per-run-context-injection.md)（ADR）
- [Agent 会話の Vault ファイル参照（Per-Turn 文脈注入設計）](../docs/adr/agent-vault-context-refs.md)（ADR）
- [エージェント応答の読み上げを BFF + 設定可能な TTS プロバイダにする](../docs/tts/adr/local-tts-architecture.md)（ADR、2026-10-30。2026-10-31 に `openai_compatible` を追加。仕様は [docs/tts/specification.md](../docs/tts/specification.md)）
- [Composer 音声入力は文字起こしを直接送信する](../docs/stt/adr/composer-voice-input.md)（ADR、2026-10-31。仕様は [docs/stt/specification.md](../docs/stt/specification.md)）
- [Task Agent MVP 仕様](../docs/task-agent/specification.md)（2026-09-14）。文書群の入口は [docs/task-agent/README.md](../docs/task-agent/README.md)。判断記録は [docs/task-agent/adr/](../docs/task-agent/adr/) 配下:
  - [SQLiteをTask状態の正本とする](../docs/task-agent/adr/sqlite-as-task-state-source-of-truth.md)
  - [CLI投入・WebUI操作・Webサーバー同居worker](../docs/task-agent/adr/cli-intake-webui-hitl-resident-worker.md)
  - [承認ポリシー付きPlanを実行境界にする](../docs/task-agent/adr/approved-plan-as-execution-boundary.md)
  - [コード定義AdapterとDB管理Capabilityポリシー](../docs/task-agent/adr/capability-manifest-and-delegate-adapters.md)
  - [Coding対象解決と既存実行境界](../docs/task-agent/adr/workspace-resolution-and-coding-cli-trust-boundary.md)（主対象Projectのconfidence付き解決、単一対象の実行境界を含む）
  - [自動ロールバックを行わず、要約Eventと人間判断で復旧する](../docs/task-agent/adr/no-automatic-rollback-recovery-via-trace-and-hitl.md)
  - [完了を効果契約から導出する](../docs/task-agent/adr/effect-contract-completion.md)
  - [GoalをProjectから分離し、コーチ履歴を時系列で保持する](../docs/task-agent/adr/coach-goal-and-history.md)
  - [週次チェックインをHITLの問いとして配信し、先週の一歩を参照する](../docs/task-agent/adr/weekly-checkin-hitl-question.md)
