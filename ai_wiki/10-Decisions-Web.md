# Web・フロントエンドの決定記録

## サマリ編集の上書きポリシー

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-18 |
| カテゴリ | サマリーダッシュボード |
| 決定内容 | ダッシュボード UI からの手動編集・削除は一時的なものであり、次回の自動再生成で上書きされる |

### 結論に至った経緯

サマリー生成パイプラインがソースオブトゥルースである。手動編集は再生成サイクルの間の
quick correction を意図している。編集の発生源を追跡する仕組みは、パーソナルツールとして
複雑性が高く、価値が薄い。

### トレードオフ

ユーザーは再生成後に編集を再適用する必要がある。再生成の頻度は予測可能で、編集は通常
minor であるため、これは許容可能である。

## タスク管理 Web UI (localhost 専用)

> **置換済み（2026-09-19 注記）**: 本節の `/api/v1/task-config` は 2026-09-17 の Job 改称で
> `/api/v1/scheduler-jobs` に、`/tasks` 画面は `/jobs` に置換され、旧 URL は 404。
> 認証も 2026-08-15 の Bearer 一元化で置換済み。現行は
> [Scheduler Task から Job への完全改称](10-Decisions-Architecture.md#scheduler-task-から-job-への完全改称とワンショット実行ジョブ導入)
> と [Web API の Bearer 認証一元化](#web-api-の-bearer-認証一元化ループバックtailnet-免除の廃止) を正とする。

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-21 |
| カテゴリ | タスク管理・セキュリティ |
| 決定内容 | タスク YAML の Web UI 編集機能は、セキュリティ上の理由から localhost 専用 (ループバック限定) の高権限機能とし、LAN経由のアクセスは無条件で 403 Forbidden とする。 |

### 結論に至った経緯

タスク configuration の Web UI 編集は、実質的にローカル実行権限を委譲する高権限の操作である。もし Web サーバー全体を LAN や外部に公開して他のデバイスから長期記憶レビューなどを行う場合でも、タスク管理機能だけは同一マシン（localhost）からのみ操作される必要がある。

### 仕組みの概要

1. **アクセス制限:** FastAPI エンドポイント `GET`/`PUT` `/api/v1/task-config` および `/task-config/preview` は、接続元の IP がループバックアドレス（127.0.0.1, ::1）または testclient でない場合、トークンの有無にかかわらず無条件で `403 Forbidden` を返却する。
2. **プロセス間ロック:** `tasks/.task-config.lock` を共有の排他ファイルロック (`fcntl.flock`) として用い、YAML や `last_run.json` の読込・検証・書込操作を短時間のみ排他する。長時間にわたるタスクコマンドの実行中はロックを保持しないため、UI の描画や編集がブロックされない。
3. **安全な保存とアーム（Arm）:**
   - YAML の書き換えは一時ファイルへの書き出しと `os.replace` によるアトミック置換とする。
   - 新規タスクの追加、無効から有効への変更、スケジュール定義の変更、コマンドの変更があった場合は、保存時刻を `last_run.json` の `last_run` に設定（アーム）し、次回以降の未来の予定枠から実行されるようにする（過去枠の遡及実行を抑止）。

## タスク管理 Web UI (loopback または tailnet + トークン)

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-12 |
| カテゴリ | タスク管理・セキュリティ |
| 決定内容 | 「タスク管理 Web UI (localhost 専用)」を部分緩和し、Tailscale tailnet 内からのアクセスに限り、`OBSIDIAN_AI_HUB_API_TOKEN` の Bearer 認証と組み合わせてタスク管理 API の閲覧・編集を許可する。Funnel（インターネット公開）利用時の許可は明示的に禁止する。 |

### 結論に至った経緯

2026-07-21 の決定（本ファイル上の「タスク管理 Web UI (localhost 専用)」）は、タスク YAML 編集がローカルコマンド実行権限の委譲にあたるため、トークンを持っていても非ループバックからのアクセスを無条件 403 としていた。これは Web サーバーを LAN や外部に公開した場合の保険だった。

実運用では Web サーバーは Tailscale Serve（`tcp:443 -> http://127.0.0.1:8765`）経由で tailnet 内にのみ公開されており、FastAPI には tailnet クライアントの IP（100.64.0.0/10 帯）がそのまま到達する。tailnet は Tailscale 認証済みデバイスのみが入れるゼロトラスト境界であり、さらに既存の `OBSIDIAN_AI_HUB_API_TOKEN` による Bearer 認証を併用すれば、ローカル実行権限の委譲リスクは受容可能な水準と判断した。

### 仕組みの概要

1. **許可条件:** `GET`/`PUT` `/api/v1/task-config` および `/task-config/preview` は、以下のいずれかを満たす場合のみ許可する。
   - 接続元 IP がループバックアドレス（127.0.0.1, ::1, IPv4-mapped loopback）または testclient
   - 接続元 IP が tailnet 帯（IPv4 `100.64.0.0/10` / IPv6 `fd7a:115c:a1e0::/48`）**かつ** `OBSIDIAN_AI_HUB_ALLOW_TAILNET_TASKS` が有効 **かつ** `OBSIDIAN_AI_HUB_API_TOKEN` の Bearer 検証が成功
2. **明示有効化（fail-closed）:** `OBSIDIAN_AI_HUB_ALLOW_TAILNET_TASKS` 未設定（既定 0）では tailnet 経由の許可は発動しない。有効化時は `OBSIDIAN_AI_HUB_API_TOKEN` が必須で、未設定なら起動時に RuntimeError。
3. **Funnel 禁止:** Tailscale Funnel（インターネット全体公開）はタスク管理 API の許可対象外。Funnel でアクセスした場合も外部 IP として 403 が返る（tailnet 帯の判定で除外されるため）。
4. ループバック・テスト・YAML 保存の仕組み（プロセス間ロック・アトミック保存・アーム）は既存決定のまま変更しない。

## サマリダッシュボード統計タブの時間帯×カテゴリーヒートマップ

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-22 |
| カテゴリ | ダッシュボード統計 |
| 決定内容 | 統計タブに活動ログの `category` を用いた `時間帯 × カテゴリー` ヒートマップを追加する。母数は各時間帯のログ件数、セル値はその時刻内のカテゴリ構成比（%）とする。 |

### 実装方針

1. **データ元:** サマリートピックではなく `activity_logs.category` を使用する。
2. **集計単位:** 30分カバー時間の配分問題を避けるため、活動ログ1件を1観測として扱う。
3. **割合定義:** 時間帯内の構成比（各時刻の全ログを100%とし、カテゴリ別比率を出す）。
4. **未分類ログ:** `category = null` は `その他` に合算する。
5. **API:** 新規エンドポイントは作らず、既存 `GET /api/v1/summary-dashboard/stats` のレスポンスに `activity_categories` と `hourly_category_buckets` を追加する。
6. **フロントエンド:** 既存の手書き SVG チャート群に加えて、横スクロール可能な HTML テーブルベースのヒートマップを描画する。濃淡は青系で0%が白、100%が最も濃い色。新しいチャートライブラリは追加しない。
7. **カテゴリ定義:** `activity/categories.py` に固定9カテゴリを唯一の定義元として切り出した。`logging_activity.py` はそこから import する。

### トレードオフ

- 活動カバー時間ではなくログ件数を分母とするため、短時間に多数ログが集中すると実際の時間割合と乖離しうる。しかし重複カテゴリの時間配分ルールを導入する複雑さを回避でき、実装も単純である。
- カテゴリが存在しない時間帯はゼロ埋めせず「データなし」表示とし、0%との混同を防ぐ。

## プロジェクト別活動メモの導入

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-07-22 |
| カテゴリ | サマリーダッシュボード・プロジェクト管理 |
| 決定内容 | サマリーに紐付く既存プロジェクトごとに簡潔な活動メモ（自由文）を記録・表示・編集できるようにする。日次はLLMが抽出、週次・月次はサブ期間のメモを根拠にLLMが期間別要約を生成する。 |

### 詳細

1. **データモデル:**
   - `summary_projects` に `note TEXT` 列を追加（v12マイグレーション）。1サマリー・1既存プロジェクトにつき1つの自由文テキスト。
   - APIレスポンスに `project_notes: [{project_id, display_name, note, display_order}]` を追加。既存の `projects: string[]` と `project_ids: int[]` は後方互換のため維持。

2. **メモの所有と更新方針:**
   - メモの所有先は各サマリーの `summary_projects.note`。プロジェクトマスタにはメモを持たせない。
   - 日次プロンプトの `project_ids` 出力を `project_notes` に置換。LLMは既存プロジェクトごとに活動メモを抽出する。パーサーは存在するプロジェクトIDのみを受け入れ、空メモも許可する。
   - サマリー保存・取得・更新時に `summary_projects.note` を読み書きする。再生成では当該サマリーのメモをLLM出力で置き換える（手編集も上書き）。

3. **週次・月次要約:**
   - プロジェクトリンク（ID）の和集合継承は従来通り `inherit_projects_and_candidates` が行う。
   - 日次・週次の `project_notes` をプロンプトに渡し、LLM出力から継承済みプロジェクトだけの期間別要約メモを保存する。継承プロジェクトに含まれないIDの出力は無視する。
   - 継承プロジェクトのうちLLMがメモを出力しなかったものは空文字とする。

4. **編集API:**
   - サマリー更新APIに `project_notes: [{project_id, note}]` を追加。編集できるのは既に紐付くプロジェクトのメモだけとし、未紐付けID・重複IDはエラーにする。
   - プロジェクトの追加・削除はUIから行わない（現行通り）。

5. **UI:**
   - サマリーダッシュボード詳細でプロジェクトを「名称: 活動メモ」として表示。編集画面で人物メモと同様に編集可能。
   - プロジェクト詳細画面の関連サマリー一覧に `note` を含め、時系列表示する。

6. **対象外:**
   - 未解決プロジェクト候補には活動メモを追加しない。
   - プロジェクト候補の保存・解決・移管の挙動は変更しない。
   - LINE通知のプロジェクト表示にはメモを追加しない。

### トレードオフ

編集は次回自動再生成で上書きされる（既存方針と同じ）。メモはあくまでLLM抽出の補助情報であり、正確なプロジェクト進捗記録を意図していない。

## サマリダッシュボードのコンポーネント分割（ビュー抽出方式）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-01 |
| カテゴリ | フロントエンド・構成 |
| 決定内容 | 肥大化した `SummaryDashboardPage.tsx`（約2,091行）を、タブ/パネル/フォーム/チャート単位のファイルに分割する。state・ローダー・ハンドラはコンテナに残し、ビューは props 経由で受け取るプレゼンテーショナル分割とする。 |

### 構造

- `SummaryDashboardPage.tsx` — コンテナ。全 state、APIローダー、編集/削除ハンドラ、エフェクト、ヘッダ/タブ切替、削除確認モーダル。
- `utils.ts` — `PALETTE`, `groupSummaryItemsByKind`, `formatPeriodKey`。
- `charts.tsx` — `SVGLineChart`, `SVGStackedBarChart`, `SVGCategoryHeatmap` を1ファイルに集約。
- `EditSummaryForm.tsx` — 既存の `EditForm` を移設。
- `HomeTab.tsx` / `BrowseTab.tsx` / `BrowseList.tsx` / `DetailPanel.tsx` / `StatsTab.tsx` — タブ・パネル単位のビュー。

### 結論に至った経緯

`projects`, `memories`, `research`, `vault-search` 各機能で確立済みの「コンテナ Page + ビュー別コンポーネント」パターン（props による受け渡し、カスタムフックなし）に合わせる。`selectedSummary` / `selectedDay` 等は Home→Browse 遷移（`goToBrowseForSummary`）やヘッダでクロスタブに共有されるため state はコンテナに残す。ロジックは一切変更せず純粋な移動・抽出のみとし、レース条件ガード（request ref 等）はコンテナに維持する。カスタムフックによる state カプセル化は変更範囲と回帰リスクが大きいため採用しない。

### 検証

- `npm --prefix frontend test`（Vitest 81件）全通過。`SummaryDashboardPage.test.tsx` は Page 経由のため分割後も回帰カバレッジを担保。
- `npx --prefix frontend tsc -b` で型チェック通過。
- 表示のみの変更のため E2E は追加しない（E2E 限定方針と整合）。

## 未生成サマリは完了期間のみを提示する

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-09 |
| カテゴリ | サマリダッシュボード・手動回復 |
| 決定内容 | 未生成候補は既存の入力・依存関係の条件を満たし、かつ対象期間の終了日がアプリ実行環境の当日より前の場合にのみ表示する。 |

日次は翌日から、ISO週次は日曜日の翌日から、月次は月末翌日から候補となる。これにより進行中の期間を未生成として促さず、完了後の手動回復だけを案内する。判定基準日は内部ヘルパーでのみ注入可能とし、通常のHTTP API、生成API、UI、スケジューラの契約は変更しない。

## サイドメニュー「確認待ち」の件数バッジ

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-12 |
| カテゴリ | フロントエンド・UI |
| 決定内容 | サイドメニューの「確認待ち」リンクに pending_user 件数のバッジを表示する。新規APIやグローバルステートは追加せず、Sidebar 内で `GET /api/v1/hitl/runs?status=pending_user&limit=1` を呼び出し `response.total` のみを表示する。 |

バックエンド変更なしで済むよう既存APIを再利用する。データフロー層（react-query等）を持たないため、フェッチは `Sidebar` 内の `useEffect` に自己完結させ、`useLocation().pathname` を依存にルート遷移のたびに再取得する。これによりHITLページで回答送信後に別ページへ遷移すればバッジが更新される。0件時は非表示。スタイルは `pending_user` の既存パレット（`rounded-full bg-yellow-100 px-2 py-0.5 text-[10px] font-medium text-yellow-800`）に準拠し、E2EではなくVitestで表示・非表示を検証する。

## トークンの localStorage 移行と設定画面

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-12 |
| カテゴリ | フロントエンド・認証 |
| 決定内容 | APIトークンの保存先を `sessionStorage` から `localStorage`（キー `obsidian-ai-hub:api-token`）に変更し、サイドバー下部に設定リンクを追加して設定画面（`/settings`）からトークンを保存・削除できるようにする。401 応答時は `auth:expired` イベントを発火し、App がトークン認証画面へ戻る。 |

トークンをセッションをまたいで保持し、リクエストごとに `Authorization: Bearer` へ付与するため、保存先を `localStorage` へ変更した。設定UIはサイドバー下部の「設定」リンクから開き、パスワード入力で現在のトークンを表示する。保存時は `listMemories({status:"candidate"})` で検証し、失敗時はトークンを削除してエラーを表示する。トークン削除と401発生時は `auth:expired` イベントを `window.dispatchEvent` で通知し、App が認証必須サーバのときだけ `TokenPrompt` へ戻す（認証不要サーバでは何もしない）。

- XSSによるトークン漏えいの余地が残るため、httpOnlyクッキーへの移行は引き続きTODOとする。
- 初回認証は従来どおり `TokenPrompt` が担い、設定画面は認証後のトークン管理に使う。
- E2Eは追加せず、Vitest（`client.test.ts`・`SettingsPage.test.tsx`・`App.test.tsx`）で検証する。

## Web API の Bearer 認証一元化（ループバック・tailnet 免除の廃止）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-15 |
| カテゴリ | Web API・認証・セキュリティ |
| 決定内容 | Web API をインターネット公開可能にするため、認証を強化する。ループバック免除と tailnet 特例を全廃し、全エンドポイントで常に `Authorization: Bearer <token>` を強制する。 |

### 結論に至った経緯

Web API をインターネット公開するにあたり、従来の「ループバックは無条件許可」「tailnet は `ALLOW_TAILNET_TASKS` + token で許可」という境界は、接続元 IP に依存した判定であり公開時には意味をなさない。TLS はリバースプロキシ／トンネルで担保し、アプリは localhost bind 固定のまま、認証はすべてのクライアント（loopback・LAN・公開）で等しく単一の Bearer トークンに一本化する。これにより 2026-08-12 の「タスク管理 Web UI (loopback または tailnet + トークン)」決定は破棄・置換される。

### 仕組みの概要

1. **認証ヘルパー:** `web/routes/deps.py` は `require_bearer_token` に一本化。旧 `require_loopback_or_token` / `require_localhost_or_tailnet_token` / `require_localhost` と tailnet・loopback 判定ヘルパーは削除。`hmac.compare_digest` でトークンを検証し、失敗時は `401` + `WWW-Authenticate: Bearer`。
2. **起動時の fail-closed:** `create_app(..., token="")`（トークン空）は host によらず `RuntimeError`。`--serve` も `OBSIDIAN_AI_HUB_API_TOKEN` 未設定なら起動失敗。`/health` は `auth_required: true` を固定で返す（未認証でも疎通確認可能）。
3. **全ルーター:** 9 ルーターの全エンドポイントに `Depends(require_bearer_token)`。
4. **tailnet 廃止:** `OBSIDIAN_AI_HUB_ALLOW_TAILNET_TASKS` とそれに関わる分岐は全削除。
5. **フロントエンド:** `frontend/src/api/client.ts` が `localStorage`（キー `obsidian-ai-hub:api-token`）からトークンを読み `Authorization: Bearer` を付与。`auth_required` が true で保存済みトークンが有効な場合はトークンで自動認証し `TokenPrompt` をスキップする（401 の場合はトークンを削除して `TokenPrompt` へ戻す）。

### トレードオフ

- ループバックからの操作にもトークンが必須になるため、ローカル利用時の初期導線が増える。保存済みトークンの自動認証により、トークン設定後の再訪は `TokenPrompt` を経由しない。
- トークンは `localStorage` に保持され XSS による漏えい余地が残るため、httpOnly クッキーへの移行は引き続き TODO。
- テストでは実トークン（`tests/conftest.py` の `TEST_API_TOKEN`）を Bearer ヘッダーで渡し、E2E ではブラウザ `localStorage` にトークンを注入して認証済み状態を再現する。

## HITL モバイル一覧詳細のスクロール修正（列フレックス min-height 問題）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-16 |
| カテゴリ | フロントエンド・UI（モバイル対応） |
| 決定内容 | 一覧⇔詳細の2ペイン画面では、スクロールさせるパネル（詳細側）に `min-h-0` と `overflow-hidden`、外側コンテナに `overflow-hidden` を付与し、内側のスクロール領域を `min-h-0 flex-1 overflow-y-auto` で受ける構成を標準とする。 |

### 事件の経緯

HITL ページ（`frontend/src/features/hitl/HitlPage.tsx`）は従来 `lg:flex-row` の横並び2ペインで、モバイルでは一覧パネルが `h-full` を占めるため詳細パネルが高さ0になり「詳細が開かない」状態だった。Memory / Research ページと同じ `mobileDetailOpen` による一覧⇔詳細切替を導入したところ、次に「詳細画面へ遷移した後、下にスクロールできない」事象が発生した。

### 根本原因

モバイルでは外側コンテナが列フレックス（`flex-col`）になり、詳細パネルの高さがフレックス主軸となる。フレックスアイテムの既定 `min-height: auto` が内容の min-content 高さまで縮小を拒否するため、パネルはビューポート高さ（例 783px）ではなく内容全体の高さ（例 8771px）に成長する。`<main>` は `overflow-hidden` のためその先はクリップされ、どこにもスクロールバーが発生しない。デスクトップ（行フレックス）では高さが交差軸（stretch）になるためこの問題は起きない。

### 対処

1. 詳細パネルに `min-h-0 overflow-hidden` を付与し、内側の `min-h-0 flex-1 overflow-y-auto`（スクロール本体）が残り高さを占有してスクロールするようにする。
2. 外側コンテナに `overflow-hidden`、一覧パネルに `min-h-0` を付与（同種の回帰防止）。
3. モバイル専用の「← 一覧」戻るヘッダー（`lg:hidden`）を詳細パネル先頭に配置し、戻る操作で `run_id` を URL から除去して未選択状態へ戻す。

### 検証

- Playwright（モバイル 390×844 / デスクトップ 1280×800）で実ブラウザ確認。一覧（`<ul>`）・詳細（内側スクロール領域）とも `scrollHeight > clientHeight` のスクロールコンテナとして機能し、`scrollTop` の変更が反映される。戻るボタンはモバイルのみ表示され一覧へ復帰する。デスクトップ表示は不変。
- Frontend Vitest 103 passed、`tsc -b` クリーン。
- 以降の新規2ペイン画面は同構成を踏襲する。

## Web AI エージェント v1 の Web API / React UI 実装と動作契約

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-20 |
| カテゴリ | Web API・フロントエンド・AIエージェント |
| 決定内容 | エージェント管理・会話ストリーミング API (`/api/v1/agents`, `/api/v1/agent-tools`, `/api/v1/agent-sessions/*`) と `/agents` 画面を実装する。全 API は Bearer 認証を必須とし、応答は Fetch ReadableStream で SSE 解析し、HITL Run 作成時は承認待ち画面へのリンクを描画する。 |

### 詳細

1. **データモデル・永続化 (schema v21):**
   - SQLite スキーマ v21: `agents`, `agent_sessions`, `agent_messages`, `agent_runs` テーブルを作成。
   - 削除カスケード (`ON DELETE CASCADE`): セッション削除でメッセージ・実行記録を回収し、エージェント削除で配下セッションすべてを回収する。

2. **ツールレジストリと安全境界:**
   - 固定8ツール (`web_search`, `web_extract`, `vault_search`, `vault_read_file`, `calendar_read`, `reminders_read`, `calendar_create_proposal`, `reminder_create_proposal`) のみを公開。
   - カレンダー／リマインダーの新規作成提案は直接書き込まず、既存の HITL Run 登録ラッパーを介して `pending_user` 状態の HITL Run を登録する。

3. **SSE ストリーミングと UI 契約:**
   - `POST /api/v1/agent-sessions/{session_id}/messages/stream` エンドポイントが Bearer 認証付き Fetch ReadableStream を経由して `text` (逐次トークン), `done` (確定メッセージとHITL Run ID群), `error` イベントを送信する。
   - UI は `done` イベントで `hitl_run_ids` を受け取った場合、「承認待ちの登録申請が作成されました」のアラートと `/hitl` へのリンクを描画する。

## Web AI エージェントの逐次進捗表示（SSE thinking/tool_call_start/tool_call_end）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-23 |
| カテゴリ | Web API・フロントエンド・AIエージェント |
| 決定内容 | `/agents` 会話ストリーミングで「考え中」に代えて、LLM思考中・ツール呼び出し開始/終了を逐次 SSE イベントとして送出し、フロントエンドでライブ進捗パネル（思考インジケータ＋ツール呼び出し一覧＋結果）として描画する。LLMトークンの逐次ストリーミング（Phase 3）は見送る。 |

### 背景

v1 では `generate_agent_stream()` がツールループ中一切イベントを送らず、最後に `text` と `done` を一括送信していた。フロントエンドは長時間 `考え中…` のままとなり、ツール呼び出しも永続化後の再読込でしか表示されなかった。

### 仕様

1. **新規 SSE イベント型（既存 `text`/`done`/`error` に追加、破壊的変更なし）:**
   - `thinking` — 各 LLM invoke 直前に送出。`{"type":"thinking","iteration":int}`。最終フォールバック invoke 前も含む。
   - `tool_call_start` — ツール実行直前に送出。`{"type":"tool_call_start","call_id":str,"tool_name":str,"args":dict,"iteration":int}`
   - `tool_call_end` — ツール実行直後に送出。`{"type":"tool_call_end","call_id":str,"tool_name":str,"status":"succeeded"|"failed","result":str,"hitl_run_id":str|null,"error":str|null,"iteration":int}`。`result` はライブ表示用の軽量化として 2000 字で切り詰め（DB 永続化は 20000 字のまま、末尾に `…(truncated for live view)` を付与）。未知ツールの場合も `tool_call_end`（failed）を必ず送出する。
2. **バックエンド実装 (`src/obsidian_ai_hub/agents/runtime.py:194`):**
   - 定数 `_LIVE_RESULT_MAX_CHARS = 2000` を新設。`stored_result`（DB 用、20000 字）からさらに 2000 字へ二次切り詰めして `live_result` を生成。
   - `while iterations < max_iterations` 内の各 invoke 前とフォールバック invoke 前に `thinking` を yield。
   - `for call in tool_calls` 内で `tool_call_start` → invoke → `tool_call_end` の順に yield。
3. **フロントエンド契約 (`frontend/src/api/types.ts:658` / `frontend/src/features/agents/AgentsPage.tsx:65`):**
   - `AgentLiveToolCall`（`status: "running"|"succeeded"|"failed"`）と拡張 `AgentStreamEvent` 型を追加。
   - `streamingToolCalls` / `streamingPhase` / `streamingIteration` を state として保持。`thinking`/`tool_call_start`/`tool_call_end` をハンドルし、ストリーミング中は既存の永続化済みツール表示と同 UI（`<details>`）でライブ進捗パネルを描画する（`running` は amber バッジ＋スピナー、`succeeded`/`failed` は emerald/rose バッジ）。フェーズ表示は「LLMが考え中…」「ツール実行中…」のアニメーション付きインジケータ。
   - `done` でライブ state をクリアし `loadSessionDetail()` で確定データに切替。セッション/エージェント切替時もライブ state をクリア。
   - スクロール追従は `streamingToolCalls` / `streamingPhase` の変化でも発火する。
4. **トークンストリーミング（Phase 3）を今回見送る理由:**
   - `llm.invoke()` → `llm.stream()` 切替は `tool_call_chunks` の蓄積、`execution_logger` 対応、共有 `_logged_invoke` への影響など回帰範囲が広い。ツール進捗の可視化だけで UX の主要課題（「考え中」の真っ暗時間）は解消できるため、Phase 1+2 に絞る。

### 検証

- `uv run pytest tests/test_agents_runtime.py` の単純応答テストは `thinking`→`text`→`done` の順序と件数を検証、ツール呼び出しテストは `thinking`/`tool_call_start`/`tool_call_end` の順序と内容を検証。
- 既存の `done` 型フィルタで探すテスト（`tests/test_agents_integration.py` / `tests/test_memory_agent_tools.py`）は追加イベントに影響されないことを確認。

## Web AI エージェントのトークンストリーミングと安全なツール集約

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-24 |
| カテゴリ | Web API・フロントエンド・AIエージェント |
| 決定内容 | エージェントの全 LLM ターンを LangChain `astream()` で処理し、到着順の本文差分を SSE で配信する。同時にツール呼び出しはチャンク完結後にのみ検証・実行し、UI はフレーム単位で本文を反映する。 |

### 背景

2026-08-23 の逐次進捗表示では、ツール進捗だけを先行して可視化し、本文トークンの逐次表示は保留していた。待機時間をさらに明確にするには本文も即時表示する必要がある一方、provider ごとの差異があるツール引数チャンクを途中で解釈すると、未完結または不正な呼び出しを実行する危険がある。

### 仕様

1. **本文・実行ログの整合性**
   - 各 LLM ターンは `_logged_astream()` を通し、空でない本文差分を `text` SSE として到着順に送る。
   - `AIMessageChunk` は `+` で集約して通常の `AIMessage` に変換する。LLM 実行ログはストリーム完了時に集約済み本文、usage、finish reason を記録し、例外時は failed とする。
   - assistant 本文は送信済み全差分の連結値を保存する。これによりライブ Markdown、`done.message.content`、SQLite の内容が一致し、ツール前の中間本文も失われない。

2. **ツールチャンクの安全境界**
   - `tool_call_chunks` は `iteration:index` の `call_key` で追跡し、名前を初めて得た時点で `tool_call_detected` SSE を送る。`tool_call_start` と `tool_call_end` の `call_key` は optional とし、既存クライアントとの互換性を保つ。
   - 生のチャンク引数は実行用に復元しない。集約後の `tool_calls` だけを実引数として採用し、生 JSON は完結した object であることの検証に限る。
   - すべての call を、object 引数・allowlist 名・一意 ID として検証してから、既存順序で実行する。ID 欠落時はサーバーが一意な ID を採番する。不正 JSON、未完結、未知ツール、重複 ID はツール実行・HITL 登録を行わず run を failed にする。

3. **SSE クライアントと描画**
   - Fetch `ReadableStream` は行単位ではなく SSE イベント単位で解析する。`TextDecoder` のストリーム復号と CRLF 対応により、任意の byte 境界や UTF-8 分割でも JSON を壊さない。
   - `/agents` は本文差分を `requestAnimationFrame` ごとにまとめて Markdown へ反映する。完了・失敗・abort・エージェント/セッション切替時には保留フレームを無効化し、古いストリームが再表示されないようにする。
   - ライブツール表示は「準備中 → 実行中 → 成功/失敗」。準備中は部分引数を表示せず、`tool_call_start` 後の確定した構造化引数だけを詳細表示する。

4. **provider の扱い**
   - 既存の provider を同じ API パスで扱う。async token stream またはツール呼び出しを提供できないモデルは、provider 側の明確な実行失敗として run を failed にする。取消・再接続・バックグラウンド継続の扱いは変更しない。

### 検証

- Python の runtime/API テストで本文差分の順序・DB/`done` 整合、実行ログの usage/失敗、分割・交互ツールチャンク、ID 採番、不正 JSON の非実行を確認する。
- Vitest で CRLF/UTF-8 分割の SSE 解析、rAF 集約、準備中から完了までのツール表示、完了後の stale frame 抑止を確認する。

## ヘルスケア可視化ダッシュボード v1（小倍数・オンザフライ集計）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-24 |
| カテゴリ | ヘルスケア・Web API・フロントエンド |
| 決定内容 | `/healthcare` に Quantity 型の9指標（歩数・心拍数・安静時心拍・HRV・アクティブ/基礎エネルギー・距離・上階数・エクササイズ時間）の日次推移を small-multiples（1指標1カード＋ラインチャート）で概観できるダッシュボードを追加。集計は分離DB `healthcare.sqlite3` へのオンザフライ SQL、チャートはヘルスケア専用の手書き SVG。 |

### 背景

`docs/healthcare-import/plan.md` で `health_daily_metrics` VIEW は将来拡張扱いだった。v1 ではまず「一定期間ごとの各数値推移をグラフで概観」したいという要求を満たすため、スキーマ変更なしで `health_records` を直接 GROUP BY する方式を採用する。

### 仕様

1. **データソースと集計方式（オンザフライ）**
   - `healthcare/queries.py::get_daily_aggregates` が `health_records` を `substr(start_date,1,10)` で日次 GROUP BY し `AVG/MIN/MAX/SUM/COUNT` を返す。`idx_hr_type_start(type,start_date)` に対し `type = ? AND start_date >= ? AND start_date < ?` の範囲スキャンで活用する。
   - `web/services/healthcare.py::get_healthcare_overview` は curated 9指標をループして日次集計を取得し、Python 側で granularity（≤60d→day / ≤366d→week / それ以上→month）へロールアップする。week は ISO 週（`Wxx`）、month は `YYYY/MM`。バケットは連続生成しデータ無しは `value:null` で欠損を明示。`latest_value` は最新非null バケット、`delta_pct` は直前非null との比率。
   - `health_daily_metrics` VIEW / refresh job は性能要件が出るまで導入しない。API 契約（`{start_date,end_date,granularity,metrics[].buckets[]}`）は VIEW 導入後も互換を保てる。

2. **API**
   - `GET /api/v1/healthcare/overview?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`。`require_bearer_token` 必須、`ValueError→400`、`401` は deps 一元。日付は `YYYY-MM-DD` 正規表現と `datetime.strptime` で厳密検証、`duration>3660→400`。`web/schemas.py` に `HealthcareOverviewResponse / HealthcareMetricSeries / HealthcareBucket` を追加。

3. **Curated 指標（Phase 1 は Quantity のみ）**
   - `steps (sum, count)` / `heart_rate (avg, count/min)` / `resting_heart_rate (avg)` / `hrv (avg, ms)` / `active_energy (sum, kcal)` / `basal_energy (sum, kcal)` / `distance (sum, km)` / `flights (sum, count)` / `exercise_time (sum, min)`。Category 型（`SleepAnalysis` / `AppleStandHour`）は期間計算が必要なため Phase 2 に繰越。

4. **フロントエンド**
   - `frontend/src/features/healthcare/` — `HealthcarePage.tsx`（コンテナ。preset 7/30/90/年/期間指定、`requestRef` 競合ガード）、`MetricCard.tsx`（最新値・前回比・件数表示。`formatMetricValue` で指標別桁数）、`charts.tsx`（`HealthcareTrendChart`。手書き SVG、Yドメインは `min/max` から pad→0クランプ、null での polyline 分割、Xラベル間引き、sr-only table で a11y）。`summary-dashboard/charts.tsx` は流用せず専用実装とし回帰を回避。
   - ルーティング: `constants/routes.ts::HEALTHCARE`、`App.tsx` に `<Route>`、`Sidebar.tsx` に `ヘルスケア` NavLink（`summary-dashboard` の直後）。
   - APIクライアント: `api/client.ts::getHealthcareOverview`、`api/types.ts` に `HealthcareOverviewResponse` 等。
   - 空データ時は `uv run python -m obsidian_ai_hub.import_apple_health --export-dir <dir>` への誘導をカードグリッド下に表示。

5. **レイアウト**
   - ページ全体 `bg-slate-50`、ヘッダ `bg-white border-b`、フィルタバー `rounded-xl border bg-white shadow-sm`（`StatsTab.tsx:41` と同スタイル）。カードは `grid-cols-1 md:grid-cols-2 xl:grid-cols-3` の small-multiples。モバイルは1列、xlで3列。

### トレードオフ

- 110万 Record でも `(type,start_date)` インデックスで単一 type の範囲スキャンは効率的。30日×1指標=数千行の GROUP BY は sub-second、1年でも week に緩和される。事前集計 VIEW を持たないため書き込み不要だが、範囲が極めて広い場合や多指標同時取得は N (=9) 回の SELECT が発生。将来ボトルネックになれば `IN (types)` の単一クエリ化 or `health_daily_metrics` VIEW へ切替可能。
- 別実装のチャートは軽微な重複を許容するかわりに `summary-dashboard` への回帰リスクを排除。DRY より feature 隔離を優先（`AGENTS.md` の薄いラッパー方針と整合）。
- Category 型を v1 で除外したため睡眠・スタンド時間は表示されない。Phase 2 で `start_date/end_date` の期間差分集計を追加予定。

### 検証

- `uv run pytest tests/healthcare/test_queries.py tests/test_healthcare_web.py`（日次集計・week/month ロールアップ・平均/合計分岐・空DB・認証/バリデーション）。
- `npm --prefix frontend test -- src/features/healthcare/HealthcarePage.test.tsx`（描画・loading/error・preset遷移・空状態・最新値/delta・custom期間適用）。
- `npm --prefix frontend test` 138 passed、`uv run pytest tests/ 800 passed`、 `npx --prefix frontend tsc --project frontend/tsconfig.json --noEmit` クリーン。

## ヘルスケアダッシュボード v2（睡眠・スタンド Category 対応）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-24 |
| カテゴリ | ヘルスケア・Web API・フロントエンド |
| 決定内容 | Category 型の睡眠・スタンドをダッシュボードに追加。睡眠は `HKCategoryTypeIdentifierSleepAnalysis` の Asleep 系 `value_text` の `start/end` 期間を時間換算して日次合計、スタンドは `HKCategoryTypeIdentifierAppleStandHour` の `Stood` 件数を時間換算して日次合計する。 |

### 背景

v1 は Quantity 型（`value_numeric`）のみで、もっとも要望の高い睡眠時間とスタンド時間が未対応だった。Category 型は `value_numeric IS NULL` で `value_text/start/end` からの導出が必要なため別途実装が必要。

### 仕様

1. **バックエンド `healthcare/queries.py`**
   - `_parse_health_datetime(s)` — `"%Y-%m-%d %H:%M:%S %z"` を主とし `fromisoformat`（Python 3.11+ は `+0900` も許容）への単一フォールバックで `2026-08-20 23:00:00 +0900` / `T` 区切りを吸収。失敗は `None` で行スキップ（OCR で冗長な `:` 挿入分岐を削除）。
   - `get_daily_category_durations(conn, type_, start_date, end_date, allowed_values)` — `type = ? AND start_date >= ? AND start_date < ?` で取得後、カーソルを遅延イテレーション（`for row in cur:`）し Python で `(end-start).total_seconds()/3600` を `substr(start_date,1,10)` の開始日バケットへ加算。片方のみ tz-aware な場合は同一 offset を付与して `TypeError` を回避（`except TypeError` に限定）。`allowed_values` で `InBed/Awake` を除外し Asleep 系のみを合計。`0 < delta <=48h` のみ採用。
   - `get_daily_stand_counts(conn, start_date, end_date)` — `value_text='HKCategoryValueAppleStandHourStood'` を `COUNT(*) GROUP BY substr(start_date,1,10)` で集計。1レコード=1時間として扱う。
   - いずれも sparse（データ無し日は欠落）で返す。

2. **バックエンド `web/services/healthcare.py`**
   - `CURATED_METRICS` に `sleep (h, sum, category=sleep_duration)` と `stand_hours (h, sum, category=stand_count)` を追加し計11指標。`_SLEEP_ALLOWED_VALUES` は詳細 stage のみ `AsleepCore/Deep/REM/Unspec` の4値とし、umbrella の `Asleep` は詳細と重複期間で二重計上するリスクがあるため除外（OCR 指摘反映）。
   - Quantity 9指標は従来どおり `get_daily_aggregates_multi` で1クエリ集約。Category 2指標は `category` フラグで分岐し `get_daily_category_durations` / `get_daily_stand_counts` を呼び、日次 dict を `{day: {"sum": hrs, "count":1,…}}` に変換して既存のバケットロールアップ（`_bucket_key_for_date`）へ流用（`stand_hours` は `count=1` per day に統一し `sleep` と一貫）。週・月では日次合計の合算となり、週バケットは `52.5h`（7日×7.5h）のように正しく集計される。

3. **フロントエンド**
   - `MetricCard.tsx` の `PALETTE` に `sleep: #0ea5e9 / stand_hours: #84cc16` を追加。`formatMetricValue` で `sleep/stand_hours` は `toFixed(1)`、単位 `h`。
   - `HealthcarePage.tsx` の説明文を「Quantity 型と Category 型（睡眠・スタンド）」に更新。
   - チャートは既存 `HealthcareTrendChart` を流用。睡眠は 0–9h、スタンドは 0–12h の Y ドメインで描画される。

### トレードオフ

- 睡眠の帰属は `start_date` の日付（夜の開始日）に固定。23:00–07:00 の睡眠は開始日へ 8h として計上し、日跨ぎの案分は行わない。日次で概観する用途では十分で、案分の複雑さを回避。
- `get_daily_category_durations` は SQL 集計ではなく Python で期間計算するため、1年で睡眠~2k行・スタンド~3k行程度だがいずれも軽量。将来行数が増えてもインデックス `idx_hr_type_start` の範囲スキャンで賄える。
- 新たに2クエリ（睡眠・スタンド）がリクエスト毎に追加されるが、Category は件数が少なく N+1 の影響は軽微。将来的に `health_daily_metrics` VIEW へ移行する際は API 契約を維持したまま置換可能。

### 検証

- `uv run pytest tests/healthcare/test_queries.py::test_category_sleep_and_stand` — InBed を除外して AsleepCore 7h50m=7.83h が 2026-08-20 に集計されること、stand 1h、週次 52.5h の合算を確認。
- `tests/test_healthcare_web.py` の `len(metrics)==11` と `sleep/stand_hours` キー存在、`HealthcarePage` の表示は既存 Vitest で回帰確認。
- `uv run pytest tests/ 800 passed` 維持、`npx --prefix frontend tsc --noEmit` クリーン。

## ヘルスケアダッシュボード v3（相関散布図・専用エンドポイント）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-24 |
| カテゴリ | ヘルスケア・Web API・フロントエンド |
| 決定内容 | `/healthcare` に「推移 / 相関」タブを追加。相関タブで2指標の日次ペアを散布図（X/Y 異単位対応）+ Pearson 相関係数 + 回帰直線で可視化する。相関は専用エンドポイント `GET /healthcare/correlation` で強制日次で取得しサーバー側で統計計算する。 |

### 背景

v2 までの推移グリッドでは各指標の時系列は見えるが指標間の関係は読み取れない。「歩数が多い日は睡眠が短いか」等の仮説検証のため、2指標の日次値をペアにした散布図が欲しい。既存 overview の粒度（>60日で週別）は散布のポイント数を減らすため相関用には日次を強制したい。

### 仕様

1. **バックエンド `web/schemas.py`**
   - `HealthcareCorrelationPoint {date, x, y}` / `HealthcareCorrelationResponse {metric_x, metric_y, x_label/y_label, x_unit/y_unit, x_type/y_type, start_date, end_date, granularity="day", n, pearson_r, regression_slope, regression_intercept, points[]}` を追加。`pearson_r/slope/intercept` は `n<2` や分散0で `null`。

2. **バックエンド `web/services/healthcare.py`**
   - `_daily_values_for_metric(conn, mdef, start, end)` — curated metric の日次スカラーを返すヘルパ。Quantity は `get_daily_aggregates` の `sum`（aggregation sum）/`avg`（aggregation avg）、Category は `get_daily_category_durations`（睡眠は Asleep 4値の時間合計）/`get_daily_stand_counts`（スタンドは Stood 件数）をそのまま日次値とする。
   - `get_healthcare_correlation(metric_x_key, metric_y_key, start, end)` — `CURATED_METRICS` から key→def を解決（未知は `ValueError→400`）、`_validate_date_str` と `duration>3660` を共有、日次 dict を両指標で取得し `set(x) & set(y)` の共通日でソートして `points` 化。`n>=2` のみ Pearson `r = Σ((xi-x̄)(yi-ȳ))/sqrt(Σ(xi-x̄)²Σ(yi-ȳ)²)` と回帰 `slope = Σ((xi-x̄)(yi-ȳ))/Σ(xi-x̄)², intercept = ȳ - slope·x̄` を計算。分母0は `null` にフォールバックし `r` は `[-1,1]` にクランプ。

3. **バックエンド `web/routes/healthcare.py`**
   - `GET /healthcare/correlation?metric_x=&metric_y=&start_date=&end_date=` 追加。Bearer 認証、`ValueError→400`。既存 overview は変更なし。

4. **フロントエンド**
   - `api/types.ts` / `api/client.ts` に `HealthcareCorrelationResponse` と `getHealthcareCorrelation` を追加。
   - `features/healthcare/HealthcareScatterChart.tsx`（新規） — 手書き SVG。X/Y 各スケールに `xPad/yPad`（range 12%）と0クランプ、グリッド3本、点 `<circle>`、回帰直線 `<line strokeDasharray="6 4">`、軸タイトル、sr-only `<table>`。ヘッダに `r` と強弱ラベル（|r|>=0.7 強/0.4 中/0.2 弱）、`n`、回帰式を表示。空は「両方が揃った日がありません」。
   - `HealthcarePage.tsx` に `activeTab: "trend"|"correlation"` と `corrMetricX/corrMetricY/corrData/corrLoading/corrError` を追加。タブヘッダ、相関タブに X/Y `<select>`（`data.metrics` から生成、初期値 X=steps/Y=sleep）、散布図セクションを追加。期間 preset/カスタムは `load` と `loadCorrelation` の両方を発火。`requestRef/corrRequestRef` で競合ガード。

### トレードオフ

- 専用エンドポイントは overview と分離され相関計算をサーバーに集約できる。前端末は描画のみでよく、長期間でも常に日次ポイントを最大化（365日×1点/日）。代わりに `n=0/1` では統計量が `null` になることを UI で明示する必要がある。
- 既存 overview を流用する案はバックエンド不要だが、90日以上で週別になりポイントが激減し相関の診断力が落ちる。`force_daily` param 案は11指標全取得の無駄が大きい。専用エンドポイントが最もクリーン。
- UI は2指標選択の単一散布に絞り、全ペア行列は Phase 3b に回す。11×11 行列は一覧性は高いが実装量が増え、まず単一散布で相関の読み解き方を確立する。

### 検証

- `uv run pytest tests/test_healthcare_web.py::test_healthcare_correlation_success` — steps 3000+500*i と sleep 6+0.5*i の5日間で `n=5, r≈1.0, slope≈0.001` を検証。空・単一点・未知 metric の 400 も検証。
- `npm --prefix frontend test -- src/features/healthcare/HealthcareScatterChart.test.tsx` — 点描画・回帰線・Pearson 表示・空状態・負の相関。
- `HealthcarePage.test.tsx` に相関タブ切替と `getHealthcareCorrelation` 呼び出しを検証。
- `uv run pytest tests/ 807 passed`、`npm --prefix frontend test` 143 passed、`tsc --noEmit` クリーン。

## エージェント会話への画像添付（マルチモーダル LLM 渡し）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-25 |
| カテゴリ | AI エージェント・Web UI |
| 決定内容 | AgentsPage のチャット入力からローカル画像ファイルを添付し、LLM にマルチモーダル入力として渡す。画像はメッセージ履歴に永続化し、後続ターンでも LLM に再提示する。 |

### 結論に至った経緯

`llm_client.py` の `_prepare_messages` は既にマルチモーダル対応だったが、agent runtime（`runtime.py`）は system + 履歴 + 現在テキストで `HumanMessage(content=text)` を組み立てる経路のため、エージェントチャットに限っては LLM に画像を渡せていなかった。ChatGPT のように、ユーザーが手元の画像について会話したいユースケースが実用上あるため、軽量に実装する。

### 設計

- **送信方式**: 既存の `POST /agent-sessions/{id}/messages/stream` を JSON のまま拡張し、ボディを `{content, images: [{name, mime_type, data(base64)}]}` とする。`images` 省略時は従来動作で完全な後方互換。
- **永続化先**: `agent_messages.attachments_json TEXT NOT NULL DEFAULT '[]'`（migration v24）に `{name, mime_type, data}` の JSON 配列を保存する。ディスクストアは複雑性が高く不要。SQLite の TEXT 列に base64 そのまま保存する既存パターン（`used_tools_json` / `tool_calls_json` / `advanced_params_json`）に揃える。
- **runtime のマルチモーダル化**: `_build_user_message(provider, text, attachments)` を新設。`provider != "local"` なら `[text, ...image_url data:URL ブロック]` のリストを返し、`local`（llama-cpp）は画像非対応なのでテキストにフォールバックして warning をログする（既存 `llm_client` 挙動と一貫）。履歴の user メッセージも同じヘルパで再構築するため、後続ターンでも画像が LLM に届く。
- **上限**: 1 メッセージ 5 枚 / 1 枚 8MB（base64 含む）。`mime_type` は `image/*` のみ許可。バリデーション違反は 400。
- **UI**: AgentsPage に「画像」ボタン + 非表示 `<input accept="image/*" multiple>`。FileReader で dataURL 化し、`{name, mime_type, data, size, previewUrl}` を `PendingAttachment[]` に保持。送信前プレビュー行にサムネイル＋個別 ✕ ボタン。送信後クリア、楽観 user bubble と履歴 user bubble 両方にサムネイルを表示。
- **Phase 2 以降**: ドラッグ&ドロップ対応（入力フォームへの DnD、クリップボード貼付け対応）を別途計画。

### トレードオフ

- 永続化により、長大化したセッションで SQLite のサイズが大きくなり得る。1 枚 8MB 上限で現実的な線引きをする。
- 各ターンで履歴の user メッセージ（attachments 込み）を再送するため、画像は LLM トークン消費にも影響する。ChatGPT 同様、画像付き会話の自然な挙動として受け入れる。
- base64 の JSON ペイロードは multipart より約 33% 増。個人用途では十分小さく、エンドポイント契約の変更なしで済む点を優先して JSON を採用。
- 画像の実体検証（ピクセル数や正確な MIME）は緩め（`image/*` プレフィックスチェック + サイズ上限のみ）。悪意ある payload は業務用途ではないため深掘りしない。

### 検証

- backend: `uv run pytest tests/` 837 passed。新規 — `test_agents_api.py` の画像付与・MIME 不正・枚数上限・base64 不正の 4 ケース、`test_agents_store.py` の `attachments_json` 列追加と round trip、`test_agents_runtime.py` の現在ターン＋履歴の両方が LLM に `image_url` ブロックとして届くことと、`local` プロバイダで画像が無視されること（警告ログ）。
- frontend: `npm --prefix frontend test` 150 passed（既存 148 + 新規 2 — `client.test.ts` の `images` フィールドJSON化、`AgentsPage.test.tsx` の添付フロー + 非画像ファイルの拒否）、`tsc -b && vite build` クリーン。
- 手動確認: AgentsPage で画像添付→サムネイル→送信→履歴再表示で再表示されること、後続ターンで画像が文脈として LLM に届くこと。
- **画像のみ送信（テキスト空）も許可**: `start_user_run` / route の空コンテンツ禁止を撤廃し、image が 1 枚以上あれば text 空でも送れる。送信後のセッションタイトル自動付与では `画像を送りました` をフォールバックに使用。フロントの送信ボタンは「添付あり OR テキストあり」で活性化。
- **読み込み中ガード**: フロントで `attachmentReadsPending` カウンタを持ち、FileReader の read 中は「画像」ボタンに「読込中…」を出して非活性化、送信ボタンも非活性化して read 完了前の送信によるロスを防ぐ。
- **MIME 不正 attachment の安全な無視**: `_build_user_message` が空 `mime_type`/空 `data` のブロックを `application/octet-stream` フォールバックで送ってしまっていた。LLM 非互換なブロックを送らないために該当 attachment を skip + warning ログに変更。
- 最終: `uv run pytest tests/` 841 passed、`npm --prefix frontend test` 151 passed、`tsc --noEmit` クリーン。

### Phase 2: ドラッグ&ドロップ + クリップボード貼付け

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-25 |
| カテゴリ | AI エージェント・Web UI |
| 決定内容 | AgentsPage のチャット入力に DnD / ペースト経由の画像添付を追加。バックエンド・DB 変更ゼロで Phase 1 の `handleFilesSelected` パイプラインを再利用する。 |

### 結論に至った経緯

スクリーンショットやエクスプローラからのドロップでも同じ UX を提供したい。両経路とも最終的に `File` の配列になり既存の `handleFilesSelected` がそのまま使えるため、同一フェーズで実装する。共有部分は多い（上限検証、`attachmentReadsPending`、プレビュー、送信）。分割すると同じ箇所を2回触ることになり、ドリフトのリスクが高い。

### 設計

- **DnD**: 入力 `<form>` に `onDragEnter/onDragOver/onDragLeave/onDrop` を付与。`e.dataTransfer.types.includes("Files")` をガードとして、誤ドラッグ（テキストや URL の選択ドラッグ等）で反応しないようにする。`dropEffect = "copy"` を設定。`isDragOver` state で「ここに画像をドロップ」オーバーレイ（form 内の絶対配置、z-index で既存プレビューより上、`pointer-events: none`）を表示。`dragleave` のフリッカは `relatedTarget` が `currentTarget` 内のとき無視して抑制。
- **Paste**: `<textarea>` の `onPaste` で `clipboardData.items` を走査し、`kind === "file"` かつ `type.startsWith("image/")` の item を `getAsFile()` で `File[]` に変換して `handleFilesSelected` に渡す。画像 item が 1 つでもあれば `e.preventDefault()`（テキストのみの場合は何もしず、ブラウザ既定の動作を保持）。
- **共通化**: `handleFilesSelected` のシグネチャを `FileList | File[] | null` に拡張（中身は `Array.from(files)` で共通化）。`PendingAttachment.name` を `file.name || "image.png"` にフォールバック（ペースト画像は name が空になり得る）。
- **ガード**: `isStreaming` / `selectedSessionId` 未選択 / `activeAgent` 未選択時は DnD と paste を無視。
- **テスト**: `fireEvent.drop` と `fireEvent.paste` を `dataTransfer` / `clipboardData` を直接注入して実行（`userEvent.upload` の `accept` フィルタ問題を回避）。

### トレードオフ

- `dataTransfer.types` ガードがあるため外部アプリからのテキストドラッグ（例: URL）などを誤って処理しない。選択テキストの drag-drop は no-op になる。
- `dragleave` の `relatedTarget` 判定は単純実装。子要素が多数ある複雑なレイアウトでフリッカが出る場合は `dragenter`/`dragleave` カウンタ方式に切替（Phase 3 以降）。
- Safari の paste は一部 `getAsFile()` が画像を返さないケースがあり、その場合は添付されない（テキストに影響なし）。`navigator.clipboard.read()`（要権限）対応は Phase 3 候補。
- 画像のリサイズ/圧縮は未実装（8MB 上限の超過はエラー）。`canvas` で縮小してから base64 化する Phase 3 を検討。

### 検証

- `npm --prefix frontend test` 155 passed（Phase 1 末 151 から +4 件: DnD 画像添付成功、非画像 drop 拒否、画像 paste 添付成功、テキストのみ paste の no-op）。
- `tsc --noEmit` クリーン、`vite build` クリーン。
- バックエンド変更なしのため `pytest` は今回未実行。
- 手動確認: 入力フォームへの画像 drop、スクリーンショットを Ctrl+V で paste、テキスト paste が従来どおり動作、ストリーミング中は両方無効。

## エージェント会話履歴の横断メッセージ検索

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-26 |
| カテゴリ | Web API・AI エージェント・Web UI |
| 決定内容 | 会話履歴はエージェント単位ではなく全エージェントを横断して、保存済みメッセージ本文をメッセージ単位で検索する。 |

### 設計

- `GET /api/v1/agent-sessions/search?q=...` は Bearer 認証を必須とし、ヒットごとにエージェント名、会話情報、メッセージ ID、role、snippet を返す。`/agent-sessions/{session_id}` より先に静的ルートを登録する。
- SQLite の `agent_messages.content` に対するリテラル LIKE 検索を用いる。`%`、`_`、バックスラッシュは利用者の入力どおりに扱い、空白のみは 400、結果は最大100件とする。現時点では FTS5・スキーマ変更を導入しない。
- `/agents` は 200ms debounce で検索し、検索結果を通常の会話一覧の代わりに表示する。結果の選択では対象のエージェント／セッションを開き、レンダリング済みメッセージ要素へスクロールする。

### トレードオフ

- 先頭ワイルドカードを含む LIKE は大規模データでは最適化できないが、現状の個人利用規模ではスキーマと運用を増やさない利点を優先する。検索体感が悪化する、またはメッセージ数が十分に増えた時点で FTS5 を別途導入する。

## Safari の検索結果リストの隙間（inline-block ボタンのラインボックス問題）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-26 |
| カテゴリ | フロントエンド・UI（クロスブラウザ） |
| 決定内容 | エージェント会話履歴の横断検索結果で、Safari（Mac/iOS）のみ結果アイテム同士に余分な隙間が入る。原因は `<button>` を `inline-block` のままリスト要素にしていること。`display:block` にし、テキストの2行クリップは `line-clamp`（`-webkit-box`）ではなく `max-height` 方式を使う。 |

### 事件の経緯

`/agents` の会話履歴検索（`sessionSearchResults`）は、検索結果ごとに `<button>` を直接リスト要素として描画する。Chrome では結果が隙間なく並ぶ一方、Safari では結果同士に隙間が入り、その量が検索ワードやスニペット内容に応じて変わる不安定な挙動だった。

- 「イエス」検索: 3件すべての間に隙間。
- 「熱中症」検索: 1–2件目は隙間なし、2・3件目のスニペット**後**に余白。

### 根本原因

当初 `line-clamp-2`（`display:-webkit-box` + `-webkit-line-clamp`）の Safari ファントム行（クリップされる要素だけ末尾に空行が乗る）を疑い、`max-h-8 overflow-hidden` に置換した。しかし DOM には新クラスが正しく反映されているのに隙間は残ったため、原因はコンテンツ高ではなく**ボタンのレイアウト**だった。

`<button>` は UA スタイルシートで `inline-block` が既定。Safari は inline-block 要素を**ベースライン整列のラインボックス**で並べるため、各ボタンの下にラインボックス分の余白が入る。その余白量は各ボタンの内容（スニペットの行数→ベースライン位置）に依存するため、内容依存で不安定な隙間になる。Chrome は inline-block のラインボックス計算が異なり、また同じペインの会話一覧・エージェント一覧は `<div>` 要素のため、検索結果だけが顕在化した。

### 対処

1. 検索結果ボタン（`frontend/src/features/agents/AgentsPage.tsx`）に `block` を付与し `inline-block` を廃止。ブロック要素同士の `space-y-1` は均等マージンのみで、ラインボックス由来の余白は発生しない。
2. テキストの2行クリップは `line-clamp-2` ではなく `max-h-8 overflow-hidden leading-4` に変更（`text-xs` の line-height 1rem ×2 = 2rem）。スニペットの省略記号 `…` はバックエンド（`agents/store.py::_make_search_snippet`）が `" ".join(content.split())` で空白正規化後に付与済みのため、CSS 側の ellipsis は不要。

### 検証

- `npx vite build` クリーン。DOM 上のクラス反映を確認。
- Safari 実機（Mac/iOS）で検索結果の隙間が解消することを確認。

### トレードオフ

- `max-height` 方式はハードクリップのため、2行を超える長文は末尾が省略記号なしで切れるが、バックエンドが `…` を付与済みのため見た目は損なわれない。
- 今後 `line-clamp` を使う箇所は、Safari の `-webkit-box` ファントム行と inline-block のラインボックス問題の両方を踏まえること。

## Web AI エージェントの `/` コマンドパレット（プロンプトテンプレート呼び出し）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-26 |
| カテゴリ | AI エージェント・Web UI |
| 決定内容 | AgentsPage のチャット入力欄で先頭が `/` の時、既存の `PromptTemplate[]` を呼び出すインクリメンタルなコマンドパレットを表示する。既存の `+ → テンプレート` ボタンとスラッシュ入力が共存する。 |

### 結論に至った経緯

テンプレートの呼び出しにおいて、マウスでの `+ → テンプレート` ボタン操作に加えて、キーボード操作で完結するスラッシュ（`/`）コマンド入力の方が直感的かつ高速である。既存のボタン導線も発見性（Discoverability）のために維持し、両方の呼び出し方法を共存させる。

### 設計と動作契約

1. **コマンド構文と絞り込み規則:**
   - 入力の先頭が `/` の時に textarea 直上にパレットを表示。
   - `/` 単体で全テンプレート（最大 8 件）を表示。
   - 短縮形 (`/テンプレート名`) と明示形 (`/template テンプレート名`) の両方をサポート。
   - 末尾スペース無しの `/template` は名前に 'template' を含む/で始まる短縮形フィルターとして処理。
   - ケースインセンシティブにマッチングし、`startsWith` 該当候補を第 1 ランク、`includes` 該当候補を第 2 ランクとして順序付け。同ランク内では API から読み込まれた既存の `display_order`（配列順序）を維持。
   - 該当候補が 0 件の場合は「該当するテンプレートがありません」の空状態を表示。

2. **キーボード・ポインター操作:**
   - `ArrowUp` / `ArrowDown`: ハイライト表示中の候補位置をラップアラウンド移動。
   - `Enter`（単体）: ハイライト表示中のテンプレートを選択し、入力テキスト全体をテンプレート本文で置換。メッセージの送信は行わず、フォーカスを `<textarea>` に維持する。
   - `Escape`: 候補を選択せずにパレットを閉じる。
   - `Ctrl+Enter` / `Cmd+Enter`: パレット開閉状態にかかわらず現在の入力テキストを即時送信（テンプレート選択より送信を優先）。
   - マウスクリック: 対象候補を選択して入力テキスト全体を置換し、フォーカスを `<textarea>` に維持。

3. **入力状態と復帰:**
   - 入力が `/` で始まらなくなった時点でパレットは自動的に閉じる。
   - テンプレートを選択すると入力がテンプレート本文に置き換わり、パレットは閉じる。

### 検証

- Frontend Vitest（`AgentsPage.test.tsx`）で単体・結合テストを実施。`/` 単体での全件表示、短縮形/明示形/スペース無しの絞り込み、空状態、キーボードラップアラウンド、Enter非送信、Escapeでの閉鎖、Ctrl+Enter即時送信、および `+ → テンプレート` 既存導線の互換性を検証。
- TypeScript チェック (`tsc -b`) および Vite ビルド (`vite build`) がクリーンに通過。

## リサーチ重複先のテーマ名表示と詳細遷移

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-29 |
| カテゴリ | Web API・リサーチ UI |
| 決定内容 | リサーチテーマの重複情報はIDだけでなく重複先テーマ名を返し、一覧・詳細からそのテーマの詳細を開けるようにする。 |

### 設計と理由

- `ResearchTheme` API に後方互換の `duplicate_of_theme: {theme_id, theme} | null` を追加し、既存の `duplicate_of_theme_id` は維持する。重複先の解決は一覧クエリの自己結合と単体取得クエリで行い、一覧表示時のN+1取得を避ける。
- UI はテーマ名を主表示にして遷移可能な操作とする。IDは重複先レコードが存在しないデータ不整合時だけ補助情報として表示し、正常時に人がIDを解読する必要をなくす。
- 重複先が存在しない場合もテーマ一覧・詳細の取得自体は成功させる。参照は `null` とし、UIでは遷移操作を表示しない。

## Coding画面のPC左ペイン統合（2ペイン化）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-08-30 |
| カテゴリ | コーディング・Web UI |
| 決定内容 | CodingPage.tsx のPCレイアウトを、従来の2本の一覧列から幅 w-64 の左ペイン1本（上部：プロジェクト一覧、下部：セッション一覧の上下等分・独立スクロール）と右側会話領域の2ペイン構成へ統合する。 |

### 結論に至った経緯

AgentsPage と共通のデザインパターンを採用し、PC幅での情報密度と操作性を一貫させる。従来のセッションヘッダー内にあった「既定設定」ボタンおよび「+ 新規」ボタンは、下部のセッション一覧ヘッダーに維持する。

### 仕様と動作契約

1. **PC 2ペイン構造:**
   - 幅 `w-64` の単一左ペインへ統合。`flex-1 flex-col min-h-0` で上部（プロジェクト一覧）と下部（セッション一覧）に上下等分し、それぞれ独立したスクロール（`overflow-y-auto`）を持つ。
2. **非永続の開閉状態:**
   - 左ペイン上部に「サイドバーを畳む」ボタン（`ChevronLeft`, `aria-label="サイドバーを畳む"`）を配置。
   - 畳み込み時は、会話ヘッダー（セッション選択時）および空状態（セッション未選択時）から「サイドバーを展開」ボタン（`ChevronRight`, `aria-label="サイドバーを展開"`）で復帰可能。
   - 開閉状態 (`leftPaneCollapsed`) は React コンポーネント内の state でのみ保持し、ページ再表示時は常に展開された初期状態に戻す。
3. **モバイル挙動およびAPI・永続化の非変更:**
   - モバイル用のドロワー（`mobileDrawerOpen`）およびそのトリガー・選択・フォーカス管理挙動は変更せず維持する。
   - バックエンド API・型・SQLite 永続化層の変更は一切行わない。

### 検証

- Frontend Vitest（`CodingPage.test.tsx`）で2ペイン描画、畳み込み・復帰動作、セッション未選択状態での復帰動作を含め21件全テスト通過。
- `tsc -b` 型チェック通過。

## Coding Orchestratorのイベント駆動ツール可視化契約（generate_response_events）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-04 |
| カテゴリ | コーディング・Web UI |
| 決定内容 | `CodingOrchestrator` は `generate_response_events` で `detected/start/end/text` の構造化イベントを yield し、`service.py` がSSE転送と `coding_orchestrator_tool_calls` への永続化を行う。ツール呼び出し状態語彙は `running/completed/failed/interrupted (+cancelled)` に統一し、フロントの成功判定は `completed` を見る。 |

### 設計と理由

- 旧 `generate_response`（文字列一括返却）ではツール実行中の進捗がUIに出せず、jules反映版 `service.py` が要求する `generate_response_events` が未実装で11件のテストが失敗していた。`agents/runtime.py` の detected→start→end パターンを踏襲し、既存 `generate_response` は互換ラッパーとして残す。
- フォールバック採番の `call_id`/`call_key` は `phase_turn` でスコープする（`call_{phase_turn}_{iteration}_{call_index}`）。`service.py` は `phase_turn` ごとに呼び出すため、素の iteration 連番では2ターン目に PRIMARY KEY 衝突する。
- `GET /coding/sessions/{id}` は `orchestrator_tool_calls`（`list_orchestrator_tool_calls_for_session`）を含める。含めないと CodingPage の永続ツール表示が常に空になる。
- `CodingRun`/`AgentRun` の `hitl_run_id` と `waiting_user` 状態を API 型に含め、ask_user 系 HITL ハンドラは `HitlResult` 契約（dispatcher/worker が要求）を満たす。

### 検証

- `uv run pytest tests/` 985件通過、`tsc --noEmit` 通過、フロント Vitest 247件通過。

## ブラウザ接続から分離したRun実行と再接続可能SSE

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-04 |
| カテゴリ | Web API・AIエージェント・コーディングワークスペース |
| 決定内容 | `/agents` と `/coding` のLLM／CLI実行をHTTP SSE応答から分離する。開始APIがSQLiteへrunを作成し、同一FastAPIプロセス内の常駐ワーカーが実行する。SSEは永続イベントの再生・追従だけを担い、`Last-Event-ID`以降のイベントを再接続時に配信する。ブラウザ断・画面遷移・再読込では実行を継続するが、サーバー再起動後は未完了runを`interrupted`として自動再実行しない。 |

### 設計判断

- **正本とカーソル**: Agent／Codingごとのrun event tableに、単調増加`event_id`、run ID、種別、payloadを保存する。`sessionStorage`は最終適用event IDのUXキャッシュだけであり、復元の正本はSQLiteである。購読は `event_id > Last-Event-ID` を昇順で繰り返し、SSEの`id:`にも同じIDを設定する。配送はat-least-onceで、クライアントはID重複を除去する。
- **本文契約**: LLM本文の`text_append.delta`は追加文字列であり、全文ではない。SQLite書込みは250msまたは約4KB単位へ集約するが、保存済みdeltaの連結で画面を再構築できる。
- **切断の境界**: 旧`POST .../messages/stream`のようにHTTP generator内で実行するWeb経路を残さない。subscriberの切断は購読generatorだけを停止し、run・cancel event・ワーカー実行には触れない。明示キャンセルだけが実行を停止する。
- **起動時中断の安全性**: プロセス存続中exclusive lockとrunの`instance_id`所有情報を使う。lockを保持する生存中プロセスがある場合、新プロセスはワーカー起動も`interrupted`化も行わない。lock取得後にのみ、停止済み前インスタンス所有の非終端runを中断する。これはFastAPIプロセスの生死を対象とし、強制終了後のCLI子プロセス残留は自動再実行で隠さず、別途安全に扱う。
- **運用範囲**: 個人利用の単一ホスト・単一ASGI workerを前提にし、Redis／Temporal／別プロセスキューは導入しない。詳細仕様と実装チェックリストは [docs/run-sse](../docs/run-sse/README.md) を正とする。

### 実装結果（2026-09-04）

- **永続化**: `database.py:run_migration_v34` で `agent_runs`／`coding_runs` に `idempotency_key`／`idempotency_hash`／`created_instance_id`／`worker_instance_id`、`agent_run_events`／`coding_run_events`（`event_id AUTOINCREMENT`＋`(run_id, event_id)` index＋session内idempotency部分unique）を追加し、v35でsession単一active部分unique（`single_active`）を追加して同時開始レースをDBで直列化。状態遷移は `agents/store.py:AGENT_*`、`coding/store.py:CODING_*` に集約し、`queued`／`running`／`cancelling`／`waiting_user` を非終端、Agent `succeeded`／Coding `completed`＋`failed`／`cancelled`／`interrupted` を終端、遷移は `WHERE status=?` 条件更新で行消失を防止とした。
- **ワーカー**: `runs/agent_worker.py:execute_agent_run`、`runs/coding_worker.py:execute_coding_run` が `queued` claim後に既存 LLM／オーケストレーター／CLI を実行し、`text_append`（250ms／約4KB集約、`runs/events.py:TextAggregator`）を含む進捗を event log へ追記。`runs/manager.py:run_worker_lifespan` が FastAPI lifespan で Agent／Coding 各1本を起動し、`runs/instance.py:RunWorkerLock`（SQLite隣接lockファイル＋`fcntl.flock`）保持時のみ startup／shutdown recovery を行う。Coding は CLI 完了まで repo lock と cancel 登録を保持する。
- **API**: `POST /agent-sessions/{id}/runs`・`POST /coding/sessions/{id}/runs`（202＋`Idempotency-Key`再送は同一run、本文差分は409）、`GET /agent-runs/{id}/events`・`GET /coding/runs/{id}/events`（`Last-Event-ID`→`event_id > cursor`昇順replay＋15s heartbeat＋terminal close、`id:`付き）、`POST /agent-runs/{id}/cancel`・`POST /coding/runs/{id}/cancel`（`cancelling`経由）。旧 `POST .../messages/stream` は削除し、`agents/cli.py`／`coding/cli.py` は内部 generator を維持した。
- **フロント**: `api/runSse.ts:subscribeRunEvents`（Fetch＋`Last-Event-ID`＋指数バックオフ、terminal／401／明示cancel時は再接続しない、at-least-once重複除去）、`run-sse:{domain}:{run_id}:last-event-id` のみを `sessionStorage` に保持。Agents／Coding 両Pageで開始→即購読、active run初期復元（event fold→購読）、アンマウント／切替は購読Abortのみ、取消ボタンだけが cancel API を呼ぶ。Coding に `session_id` URL選択を追加し、Agent の既存 deep link を維持した。
- **検証**: `tests/test_run_sse_*.py`（冪等・replay・切断継続・取消・startup/shutdown・CLI取消・repo lock維持）、Vitest（`runSse.test.ts`、Agents／Coding再接続・重複排除・URL復元）、`uv run pytest tests/` 1009 passed（E2E 1件は本件と無関係な既存 people 失敗）、Vitest 284 passed、`tsc --noEmit` clean。

## Agents の最終表示会話の復元（localStorage）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-04 |
| カテゴリ | AI エージェント・Web UI |
| 決定内容 | `/agents` を `session_id` なしで開いたとき、同一ブラウザプロファイル内で最後に表示対象となった会話セッションを復元する。保存先は `localStorage`（キー `obsidian-ai-hub:agents-last-viewed-session:v1`、値 `{"session_id": "...", "savedAt": "..."}`）とする。有効な deep link を最優先し、無効値は安全に消去して先頭会話へ無言フォールバックする。 |

### 設計判断

- **localStorage を選ぶ理由:** 復元対象は「ブラウザ再起動後も維持する」最終表示であり、タブ寿命の `sessionStorage`（プロンプト下書き・SSEカーソル）では寿命が足りない。既存の `localStorage` 利用（APIトークン・送信モード・Vault検索履歴・画像下書き）の命名（`obsidian-ai-hub:` 接頭辞＋`:v1` 版管理）と防御方針（例外を投げず無視）に合わせる。
- **値形式:** 会話IDだけなら生文字列で足りるが、`agent-draft` と同じ JSON オブジェクト形状にしておくことで、将来の拡張（agent 解決補助など）をキー移行なしで吸収できる。`session_id` は snake_case で URL パラメータ名と一致させる。
- **deep link 優先と履歴維持:** `?session_id=` がある場合は既存の解決・検証順序をそのまま使い、保存値は参照しない。URL同期は `replace: true` を維持し、戻る／進むでの会話切替は今回導入しない。
- **無効値の扱いの分離:** deep link 無効時は URL パラメータ削除（現行維持）、保存値無効時は保存値消去と、いずれも先頭会話へ無言フォールバックする。原因・扱いを混同しないよう `pendingSessionIdRef` の由来（deep link／保存値）を ref で区別する。フォールバック先があればそれを新しい最終表示会話として保存する。
- **認証境界:** 接続先・ワークスペース識別子は Agents に存在しないため、保存値はグローバル一意な `session_id` を基準とする。認証変更後も保存値は残してよく、取得時の既存検証（404等）でアクセス不能なら上記のとおり消去・フォールバックする。
- **保存タイミングと競合:** 保存は詳細取得の成功時ではなく「選択・表示対象の確定時」とし、取得競合で古いリクエスト結果が後着した場合は `selectedSessionIdRef` 照合で保存しない。ストレージ例外時は通知・ブロックせず従来の先頭フォールバックに劣化する。

### 検証

- Vitest（`lastViewedSession.test.ts` 7件、キー・JSON往復・破損・例外耐性）、`AgentsPage.test.tsx` に復元8件（同一agent復元・別agent復元・deep link優先・無効時消去＋フォールバック保存・ストレージ例外・一覧選択保存・deep link保存・新規作成保存）。
- フロント Vitest 全体 304 passed、`tsc --noEmit` clean。

## Coding 左ペイン操作のデザイン統一（Agents画面との一貫性向上）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-04 |
| カテゴリ | コーディング・Web UI |
| 決定内容 | CodingPage.tsx のPC左ペインの「サイドバーを畳む」ボタンおよびセッション一覧ヘッダーの「既定設定」ボタンのスタイルを AI エージェント画面（AgentsPage.tsx）のトーン＆マナーへ統一する。 |

### 結論に至った経緯

AgentsPage と CodingPage の左ペイン構造は共通のレイアウトを採用しているが、ボタンのスタイルクラス（背景色・文字色・余白）が不一致だった。左ペイン畳み込みボタンをダーク背景から白地背景向けのグレーアイコン・淡いホバー背景（`text-slate-500 hover:bg-slate-100`）へ、セッション一覧の「既定設定」ボタンを枠線付き白背景（`border border-slate-300 bg-white text-slate-700 hover:bg-slate-50`）へ統一し、高さ・余白・文字サイズ（`px-3 py-1 text-sm font-medium`）を「+ 新規」ボタンと一致させることで操作感の一貫性を向上させた。

### 検証

- Frontend Vitest (`CodingPage.test.tsx`) でボタンのスタイルクラスおよび既存の開閉・設定操作を検証し、全テスト通過。
- `tsc -b` 型チェックおよび `vite build` クリーン通過。

## エージェント会話の送信キューはクライアント側に置く

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-17 |
| カテゴリ | Web UI・AI エージェント |
| 決定内容 | `/agents` と `/coding` の会話画面で、現ターンの処理中もユーザー入力を `sessionStorage` のセッション別キューに積み、ターン終端後に1件ずつ FIFO で自動送信する。バックエンドに複数の `queued` run を積む方式は採らず、既存の「1セッション1非終端 run」制約と単一ワーカー構成を維持する。 |

### 結論に至った経緯

- **代替案との比較:** バックエンドに複数 `queued` run を積めばリロード・タブ閉じに強いが、v35 の `idx_agent_runs_single_active` 部分 unique index、active-run 409 ガード、queued run の取消、`active_run` 単数前提の UI を変更する必要がある。さらに `get_instance_id()` はプロセス単位で、サーバー再起動時は前インスタンス所有の非終端 run が `interrupted` になるため、「サーバーに永続キューを置く」利点が実際には小さい。
- **既存決定との整合:** 個人利用の単一ホスト・単一 ASGI worker 前提で Redis／Temporal／別プロセスキューを導入しない決定（2026-09-04）と、`sessionStorage` をタブ寿命の補助キャッシュとする決定を踏襲する。
- **二重実行の防止:** 送信は既存の `Idempotency-Key`＋部分 unique index を再利用する。キーは enqueue 時に固定して項目と一緒に保存し、リロード後の再送や不確実なネットワーク失敗後の再送でも 202 replay で同一 run を返す。
- **順序と割り込みの扱い:** キューは選択中セッションのみを flush する。他セッションのキューは storage に保持し、そのセッションを開いて idle になった時点で再開する。実行中 run のキャンセルはキューを消さず、項目ごとの × で削除する。
- **質問待ち（`waiting_user`）:** 回答待ちの間は flush を止め、回答・再開後の終端、または取消後に再開する。ロード直後に `activeWaitingRun` が未確定でも、`runs` に非終端 run がある間は flush しない。
- **409 の扱い:** 他タブ等が run を持つ場合の 409 は項目を `pending` のまま保持して block し、詳細を再取得して次 terminal で再開する。失敗表示にもポーリングループにもしない。
- **制約:** タブを閉じるとキューは消える。他セッションのキューは開くまで送信されない。いずれも用途（処理中の連投を順に処理する）に対して許容する。

### 実装結果（2026-09-17）

- **キュー:** `frontend/src/features/agents/agentSendQueue.ts` にキー `agent-send-queue:{session_id}:v1`、約4MB上限、破損・例外時に空配列／無視、pure な append／remove／error 切替を実装した。
- **送信:** `useAgentChat.ts` の送信を composer 起点とキュー起点で共通の `sendRun` に整理し、`submitMessageViaRun` は idle なら composer 送信、busy またはキューに先行項目があれば enqueue する。`flushQueue` は選択中セッションが idle のとき先頭の `pending` を1件送信し、`onAccepted` で項目を削除、409 は block、その他失敗は `error` 表示＋再送とした。
- **UI:** `AgentChatInput.tsx` は処理中も入力・添付・スキル・送信を有効化し待機件数を表示、`AgentMessageList.tsx` はストリーミングパネル下に「送信待ち」バブル（×・再送・エラー）を描画する。セッション削除時は `useAgentSessions.ts` が対象キーの storage を削除する。
- **検証:** `agentSendQueue.test.ts`（永続化・順序・上限・破損・error 切替）と `AgentsPageSendQueue.test.tsx`（FIFO 自動送信・削除・リロード復元・409 保持・質問待ち停止）を追加。`npm run test` 487 passed、`tsc -b` clean。フロント変更は `make serve` で目視確認する（E2E は追加しない）。

### コーディングセッションへの適用（2026-09-17）

エージェント会話と同じ決定をコーディングセッション（`/coding`）にも適用する。サーバーの実行モデル（`start_queued_run` の active-run ガード、単一ワーカー）と `Idempotency-Key` による二重実行防止が共通のため、追加の恒久判断はなく、同じクライアント側キューの契約を再利用する。

- **キュー:** `frontend/src/features/coding/utils/codingSendQueue.ts` にキー `coding-send-queue:{session_id}:v1`、約1MB上限（添付なしのテキストとスキルのみ）、破損・例外時に空配列／無視、pure な append／remove／error 切替を実装した。
- **送信:** `useCodingRunStream.ts` の送信を composer 起点とキュー起点で共通の `sendRun` に整理し、`executeSend` は idle なら composer 送信、busy（streaming・質問待ち・非終端 run・キュー先行あり）なら enqueue する。`flushQueue` は選択中セッションの詳細ロード済みで先頭の `pending` を1件送信し、`onAccepted` で項目を削除、409 は block、その他失敗は `error` 表示＋再送とした。
- **UI:** `CodingChatInput.tsx` は処理中も入力・送信を有効化し待機件数を表示、`CodingMessageList.tsx` は「送信待ち」バブル（×・再送・エラー）を描画する。セッション削除時は `useCodingSessions.ts` が対象キーの storage を削除する。
- **検証:** `codingSendQueue.test.ts`（永続化・順序・上限・破損・error 切替）と `CodingPageSendQueue.test.tsx`（FIFO 自動送信・下書き保持・削除・リロード復元・409 保持・質問待ち停止）を追加。`npm run test` 501 passed、`tsc -b`／`vite build` clean。

## 一覧のページングはページ送りを標準、会話履歴のみ逆方向キーセット

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-09-19 |
| カテゴリ | フロントエンド・Web API |
| 決定内容 | 有限長の一覧（記憶・HITL・TaskAgent など）は「前へ/次へ＋全 N 件中 x-y 件」のページ送りを標準とする。会話ログのように直近を読みたまに遡る無限長ストリームのみ、上方向の逆方向キーセット読み込みを将来導入する。無限スクロールを原則採用しない。 |

### 結論に至った経緯

- **代替案との比較:** 無限スクロールはフィード閲覧では快適だが、一括選択（記憶の一括承認/却下/削除）と組み合わせると「全選択」の範囲が曖昧になり、編集後の再取得でスクロール位置と選択が破綻しやすい。カーソル管理も必要で、ページ送りより実装・テストの負担が大きい。
- **既存規範との整合:** 実行ログ（`ExecutionLogPage`）が既にページ送り＋総件数表示で実装済みであり、これを共通コンポーネント／フックへ抽出して全一覧の規範とする。
- **安定順序の要求:** offset ページングは非一意な `ORDER BY` だと同時書き込みで重複・欠落するため、一意タイブレーカ（既存 PK）を必ず付す。`usePagination` はページ・総件数の同期、総件数減少時の最終ページクランプ、フィルタ変更時の先頭ページ復帰を担う。

### 実装（2026-09-19）

- **共通基盤:** `frontend/src/hooks/usePagination.ts`（`resetKey` で先頭ページ復帰、総件数クランプ）と `frontend/src/components/PaginationBar.tsx`（「全 N 件中 x-y 件」「前へ/次へ」）を新設。`ExecutionLogPage` のインライン実装をこれに移行した。
- **記憶一覧:** `GET /api/v1/memories` に任意 `limit`（1–200）と `offset` を追加し、`total` を実カウントで返す。`limit` 省略時は従来どおり全件を返し後方互換を保つ。`MemoryList` は `limit=50` のページ送りとし、ページ・フィルタ変更で選択を解除、全選択は現ページのみを対象とする。フィルタと並び順は既存の Python 実装を維持し、`created_at DESC, memory_id DESC` で安定化した（DB へのフィルタ述語プッシュダウンは件数増加時に再検討）。
- **HITL・TaskAgent:** バックエンドは既に `limit/offset/total` 対応済みだったが UI が `limit=100` 固定で超過分を無言打ち切りしていたため、`limit=50` のページ送りコントロールを追加した。
- **スコープ外:** リサーチ一覧のページ送りは同方針で次フェーズ。人物・プロジェクト一覧は件数が小さく、`listPeople` をコンボボックスの選択肢供給と共用するため分離設計まで保留。会話履歴は 1 セッションが閾値（目安 200 メッセージ）を超えた時点で `(session_id, sequence)` インデックスを用いた逆方向キーセットを導入する。

### 検証

- Frontend: `usePagination`（offset 算出・resetKey 復帰・クランプ）、`MemoryList`（limit/offset 送信・ページ送り）、`HitlPage`/`TaskAgentListPage`/`ExecutionLogPage` の既存ページング回帰を Vitest で確認。全体 505 passed、`tsc -b` clean。
- Backend: `tests/test_memory_review_web.py` に `limit/offset/total` と全件（limit 省略）の後方互換を追加。`uv run pytest tests/` 1299 passed。
## Agent 一時会話（履歴を残さない会話）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-23 |
| カテゴリ | Web UI・AI エージェント・プライバシー |
| 決定内容 | 会話本体・実行ログを残さない一時会話セッションを提供する。一覧に表示せず、長期メモリ抽出・横断検索・日次サマリー・通知の対象外とし、LLM 呼び出しログも書き込まない。終了時削除に加え、最終更新から 24 時間の TTL で日次クリーンアップが回収する。 |

### 操作シナリオ契約
|------|------|
| 決定日 | 2026-10-23 |
| カテゴリ | Web UI・AI エージェント・プライバシー |
| 決定内容 | 会話本体・実行ログを残さない一時会話セッションを提供する。一覧に表示せず、長期メモリ抽出・横断検索・日次サマリー・通知の対象外とし、LLM 呼び出しログも書き込まない。終了時削除に加え、最終更新から 24 時間の TTL で日次クリーンアップが回収する。 |

### 操作シナリオ契約

| 段階 | 入力と正本 | 識別子 | 永続化 | 読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 作成 | Agent 選択＋一時指定（UI トグル／`?ephemeral=1`） | `agent_id` | `agent_sessions.is_ephemeral=1` | 会話画面 | 作成失敗は通常エラー表示 | なし |
| 会話 | 送信テキスト・添付（既存検証） | `session_id`／`run_id` | messages／runs／events（通常どおり） | ワーカー・SSE | 実行失敗は通常表示 | LLM 呼び出し自体（副作用ツールは許可方針） |
| 実行ログ抑制 | run の session の ephemeral 判定 | ContextVar | `llm_call_logs` へ書かない（cascade がないため） | なし | 抑制漏れはログ残存（表示・抽出には出ない） | なし |
| 終了 | 終了ボタン＋確認モーダル | `session_id` | セッション行削除（FK cascade）＋下書き掃除 | 一覧（再取得） | 削除失敗は通常エラー表示 | セッション削除 |
| TTL 回収 | 日次 `--cleanup-execution-logs` | `updated_at` | 更新 24h 超の ephemeral を削除 | なし | 実行ログ削除済み分は巻き戻さない | セッション削除 |

### 理由

- `source` 列の DB CHECK 制約を変更せずに済むよう、真偽値列 `is_ephemeral`（スキーマ v80）を追加する方式を選んだ。新 `source` 値はテーブル再構築が必要になる。
- 会話行の削除は FK cascade で完結するが、`llm_call_logs` には agent run への cascade がないため、書き込み時抑制（ContextVar をワーカーが設定）が必須。読み取り側フィルタだけでは孤立ログが残る。
- 通知・メモリ抽出・横断検索・日次サマリーは読み取り側で除外する。HITL 承認済みの副作用（カレンダー登録等）は残る仕様とし、UI ドキュメントに明記する。
- 初回ターンの LLM タイトル生成は一時会話では行わない（内容を別モデルに送らない）。初回送信時のローカルな見出し付け（入力文先頭の切り出し）は残す。
- 一時会話は一覧 API から除外するため、選択維持・ディープリンク解決はクライアント側で ephemeral ID 集合を保持して行う（サーバー再取得で弾かれないようにする）。
- フォレンジック耐性は要件外。一覧・メモリ・コンテキストに出ないことまでを保証範囲とする。

## Agent 新規会話ショートカットと空会話の日次削除

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-10-23 |
| カテゴリ | Web UI・AI エージェント・運用 |
| 決定内容 | Agent 固有の `/agents/new/:agentId` は既存方式どおり空の Web chat session を即時作成して通常の `session_id` URL へ置換遷移する。遅延作成は導入せず、`cleanup_execution_logs_daily` と同じ処理で、前日以前の既定タイトル・メッセージなし chat session を削除する。 |

### 理由と操作契約

- Shortcut URL は入力・添付・スキル・キューなど既存の session 前提をそのまま使えるため、初回送信時の原子的 session/run 作成へ広く変更しない。
- 日次 cleanup の正本は既存 `--cleanup-execution-logs`。対象は `session_id` で識別し、`source='chat'`、タイトル `新しい会話`、JST 当日より前の作成日時、message/run が 0 件のすべてを DELETE 直前に再検証する。
- DB 操作は transaction 内で行い、条件を満たさなくなった行は削除しない。生成メディアが異常に紐付く場合も、行削除 commit 後にのみファイルを unlink する。失敗時は削除対象を変更せず例外を実行ログへ残す。


## エージェント会話の文書添付（PDF/DOCX等・共通抽出の再利用）

| 項目 | 内容 |
|------|------|
| 決定日 | 2026-12-15 |
| カテゴリ | AI エージェント・Web UI・文書抽出 |
| 決定内容 | AgentsPage の添付を画像に加えて TXT/MD/PDF/DOCX に広げる。文書は Notebook と共通の `documentFiles` 上限・受け入れ形式と `documents.extraction.extract_document` で API 受信境界で検証・抽出し、抽出テキストとメタ情報のみを `attachments_json` に保存して全プロバイダ（local を含む）のプロンプトへ注入する。画像は従来どおり inline base64 の multimodal image block とする。 |

### 設計

- `POST /api/v1/agent-sessions/{id}/runs` は `attachments` を受け付け、旧クライアントの `images` も互換 alias として合算する。1メッセージ合計5件・合計40MB、画像は8MBまで、文書は共通抽出の上限（TXT/MD 2MB、PDF/DOCX 20MB、抽出本文5MB、PDF 500ページ、DOCX zip guard）をそのまま適用する。リクエスト本文も base64 換算 + メタデータ余裕分で ASGI middleware が事前に413で止める。
- 文書の抽出テキストはプロンプト保護のため1件10万文字で末尾を省略し、1メッセージ合計20万文字を超える場合は `text_too_large` 422 とする。添付は `{kind: "document", name, mime_type, format, size, text}` に正規化する。`text` はサーバー内のメッセージ保存・runtime 専用とし、セッション詳細 API の応答からは除外する。抽出エラー（`ocr_required` / `encrypted_pdf` / `unsupported_type` / `invalid_file` 等）はコード付き 422 とし、メッセージも Run も作成しない。
- `_build_user_message` は現在ターンと履歴の両方で文書テキストを `[添付ファイル: name]` 付きで text に連結する。履歴側の文書テキストは新しいターンを優先して合計10万文字に制限する。画像がある場合は非 `local` プロバイダのみ content block 化し、`local` では画像だけを警告付きで落として文書テキストを残す。
- フロントエンドは `frontend/src/utils/documentFiles.ts` に受け入れ拡張子・accept 属性・サイズ上限・拡張子からの MIME 補完を束ね、Notebook の資料アップロード（`SourcesTab`）とエージェント添付（`useAgentChat`）で共有する。下書き・送信キューの `attachments` JSON 形状は従来を維持し、文書はファイル名チップで表示する。localStorage 容量を超える添付は下書き保存をスキップし、送信待ちキューは現行タブのメモリ内で継続する。

### トレードオフ

- 元の PDF/DOCX バイト列は会話履歴に保存せず、抽出テキストのみ保存する。元ファイルの再ダウンロードはできないが、DB 肥大化を避け、後続ターンごとの再抽出も不要になる。
- 送信は既存 Run 契約を維持するため base64 JSON であり、multipart より約33%ペイロードが増える。抽出は Run 受信時に同期実行する。
- スキャン（画像のみ）PDF の OCR は未対応で、`ocr_required` として拒否する。
