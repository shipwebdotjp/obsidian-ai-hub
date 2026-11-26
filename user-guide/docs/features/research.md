---
sidebar_position: 2
title: リサーチ
---

# リサーチ

テーマを指定して調査を実行し、結果を Vault に保存する機能です。
テーマ候補の登録・提案も行えます。

## CLI で実行する

テーマは必須です。`--context` で背景や理由、`--output-style` で長さ（`short` / `medium` / `long`）を指定できます。値は具体的な文字数・見出し数・表の数の指示に変換されます。

| 値 | プロンプトに渡る指示 |
| --- | --- |
| `short` | 本文1,000〜1,600字、見出し2〜4個、表0〜1個 |
| `medium` | 本文2,000〜3,500字、見出し3〜5個、表1〜2個 |
| `long` | 本文10,000字目安（8,000〜12,000字）、見出し5〜8個、表2〜3個 |

```bash
uv run -m obsidian_ai_hub --research-agent --theme "Local-first AI tools" \
  --context "Compare options for personal knowledge management" \
  --output-style medium
```

調査モードは `--research-mode` で指定します（既定は `auto`）。

| モード | 内容 |
| --- | --- |
| `auto` | ルーターが自動選択 |
| `internal` | 内省 |
| `web` | Web 検索 |
| `deep` | ディープリサーチ（GPT Researcher） |
| `project` | コードベース調査。`--project-id` が必要。対象リポジトリを読み取り専用でコード調査し、その調査結果を GPT Researcher の最終調査に渡す二段階処理を行います |

`auto` は、テーマ候補の `theme` / `direction` / `why_now` と有効な Git プロジェクト候補（プロジェクト画面で `project_path` が有効なリポジトリとして設定されているもの）だけを元に判断します。承認コメント・活動・既存テーマ・Vault 検索結果などの収集コンテキストはモード判定に使いません。テーマが登録済みの Git プロジェクトに強く関連すると判断した場合、そのコードベースを読み取り専用で調査することがあります。その場合は自動で `project` が選ばれ、対象プロジェクトがテーマとジョブに保存されます。関連が弱い、または候補が複数ある場合は `internal` / `web` / `deep` のいずれかになります。コードベース調査が失敗した場合、他のモードへは切り替えず、そのジョブは失敗になります。

`project` モード（および `auto` で `project` が選ばれた場合）では、二段階で処理を行います。第1段階で Coding CLI が対象リポジトリを読み取り専用でコード調査し、その調査結果のみを唯一の追加コンテキストとして第2段階の GPT Researcher に渡し、最終レポートを作成します。
- `project` 経路では `--context`、活動ログ、Vault 検索結果、既存テーマなどの収集コンテキストは一切使用されません。
- GPT Researcher に渡される追加根拠は Coding CLI のコード調査結果のみです。
- 最終稿として保存・表示されるのは GPT Researcher のレポートのみで、生のコード調査結果は DB・Vault・レポート付録へ保存されません。
- Markdown の frontmatter には `source: coding-agent+gpt-researcher` が記録されます（DB のジョブ mode は互換性維持のため `project` のままです）。
- 第1段階（Coding CLI）または第2段階（GPT Researcher）のいずれかで失敗（例外または空出力）した場合、後続処理や Vault 保存・候補テーマ自動承認は行われず、ジョブは `failed` になります。再実行は第1段階から行われます。

非 `project` モードでは収集コンテキストをモード決定後に一度だけ収集し、最終レポート生成に渡します。`internal`・`web` は補足文（HITL から実行した場合は承認コメント）・直近の活動ログ（`research.context.max_notes` 件まで）・Vault 検索結果を含めます。`deep` は活動ログと Vault 検索結果をクエリから外し、補足文だけを GPT Researcher の調査クエリに渡します。Vault 検索結果は GPT Researcher の調査が終わった後の執筆時コンテキストにだけ追加します。GPT Researcher はクエリ全体を調査対象として扱うため、活動ログや Vault の長い抜粋を混ぜると、無関係な作業がサブトピック化したり、初回Web検索が「Vault」という語に引っ張られたりするためです。既存テーマの一覧は研究文脈には含めません。保存用タイトルは `theme` のみを元に生成します（`why_now`・承認コメント・収集コンテキスト・調査プロンプト本文は使いません）。レポートは `<title>_<job_id>.md` として Vault へ保存されます。

Vault 検索結果はファイル単位で重複を除き、見出し・パス・抜粋の Markdown に整形して渡します。生成済みの調査レポート（`research/` 配下）は、再実行時に自分の前回出力を引用しないよう除外します。レポート中の Vault 記録への参照は `[[ノート名]]` の Wikilink に変換されます。macOS のファイル名は NFD（結合文字）、LLM の出力は NFC（合成文字）になることがあり、そのままでは Obsidian のリンク解決に失敗するため、保存時に実ファイル名へ正規化します。

`deep`（および `project` の第2段階）の GPT Researcher には、クエリから役割を自動生成させず、固定の役割プロンプト（`llm.research.deep.role_prompt_path`、既定 `config/prompts/research_deep_role.md`）を使います。結論を先に述べ、留保は末尾の「限界・未確認」節にまとめ、日本語の短い文で書くための指示です。出典の形式は GPT Researcher の既定（文末のリンク付き引用と末尾の参考文献）のままです。

`project` の第2段階は、コード調査結果を根拠として扱うための指示を含む専用プロンプト（`llm.research.project.deep_prompt_path`、既定 `config/prompts/research_project_deep.md`）を使います。通常の `deep` は `llm.research.deep.prompt_path`（既定 `config/prompts/research_deep.md`）で、コード調査用の「区別」指示は含みません。

テーマを登録し、重複と判定されなければその場で調査を実行します。`--direction` で方向性を指定できます。調査が成功すると結果を Vault に保存し、テーマを承認済みにします。

```bash
uv run -m obsidian_ai_hub --add-research-theme --theme "Local-first AI tools" \
  --direction "Compare privacy and offline capabilities"
```

Task Agent に依頼し、直近の活動やノートを参考にテーマ候補を 1 件選んで HITL の候補として登録します。

```bash
uv run -m obsidian_ai_hub --suggest-research-theme
```

`--research-agent`、`--add-research-theme`、`--suggest-research-theme` は相互に排他的です。

## Web UI で実行する

**リサーチ** 画面（`/research`）では、ステータス・テーマ・direction で絞り込めます。**新規リサーチ** から実行します。

モーダルの **モード** 選択肢:

- **自動（router）**
- **内省 (internal)**
- **ウェブ検索 (web)**
- **ディープリサーチ (deep)**
- **コードベース調査 (project)**: **対象プロジェクト** を選びます。有効な Git リポジトリのみ選べます。

実行はバックグラウンドで進み、完了すると「調査・保存・承認が完了しました」と通知されます。
Web UI からのリサーチは調査・保存・承認まで自動で行います（画面に個別の承認操作はありません）。

## 一覧を見る

一覧では調査ジョブの状態を日本語バッジ（実行待ち / 実行中 / リサーチ済み / 失敗）で表示します。
ジョブがないテーマには未リサーチと表示します。
調査結果が空だったジョブは失敗になり、Vault に保存されません。テーマの承認も行われません。
リサーチ済みの行は入力したテーマの代わりに生成タイトルを見出しに表示し、元のテーマは副行に併記します。
リサーチ済みの行には調査モード（内省 / ウェブ検索 / ディープリサーチ / コードベース調査）のバッジも表示します。

## 結果を見る

詳細パネルには次が表示されます。

- テーマ・ステータス・種別・confidence
- **direction**、**why_now**
- 重複情報（重複先へのリンク）、関連テーマ
- 調査メタ情報のカード（状態・モード・生成タイトル・生成日時・source・output_style）
- 結果 Markdown の本文（先頭のメタ情報行は除いて表示します）

操作:

- **HITLで回答**: ステータスが候補かつ `origin` が自動提案で `hitl_run_id` がある場合のみ表示されます。
- **再実行**: 直近のジョブが失敗した場合のみ表示されます。
- **このレポートについて相談**: 直近のジョブがリサーチ済みで Vault 保存がある場合のみ表示されます。エージェント選択画面（`/agents/handoff`）へ移動し、選んだエージェントとの新しい会話を開始します。レポートは参照チップとして入り、自動送信はしません。

## テーマ候補の提案との関係

提案候補は **確認待ち** 画面で回答・承認します。
Task Agent 側のテーマ提案では、テーマ名ではなく Task ID を冪等キーとし、1 Task につき最大 1 件を登録します。

## 設定

```yaml
research:
  default_output_style: long
  context:
    lookback_days: 7
    max_notes: 3
  vectorsearch_dir: /path/to/your/vectorsearch
  vectorsearch_mcp_script: mcp_jw_publication_search.py
  deep:
    gpt_researcher:
      retriever: tavily,mcp
      fast_llm: openai:gpt-5.6-terra
      smart_llm: openai:gpt-5.6-sol
      strategic_llm: openai:gpt-5.4
      # GPT Researcher に渡す MCP サーバーの有効・無効。
      mcp:
        my_knowledge_search: true
        last30days: true
      # last30days MCP サーバーのバイナリ。空なら無効。
      last30days_mcp_bin: ""
```

ディープリサーチ（GPT Researcher）を使うには、`TAVILY_API_KEY` などの資格情報が必要です。

ディープリサーチの役割プロンプトは `llm.research.deep.role_prompt_path` で差し替えられます。未指定なら `config/prompts/research_deep_role.md` を使います。

```yaml
llm:
  research:
    deep:
      role_prompt_path: /path/to/your/config/prompts/research_deep_role.md
    project:
      deep_prompt_path: /path/to/your/config/prompts/research_project_deep.md
```

`retriever` に `mcp` を含めると、Web 検索に加えて `vectorsearch_dir` 配下の MCP サーバー
（`vectorsearch_mcp_script`、既定 `mcp_jw_publication_search.py`）によるローカル知識ベース検索を
併用します。相対パスは `vectorsearch_dir` を基準に解決されます。

`mcp.my_knowledge_search` / `mcp.last30days` で、GPT Researcher に渡す MCP サーバーを個別に無効化できます（既定はどちらも `true`）。`retriever` に `mcp` が含まれる場合だけ使われ、両方を `false` にすると `retriever` から `mcp` が自動的に外れます。`last30days` は `last30days_mcp_bin` が空のときは有効にしても登録されません。

`last30days_mcp_bin` に last30days の MCP サーバーバイナリ
（`last30days-pp-mcp`）の絶対パスを指定すると、ディープリサーチの MCP ソースとして
`last30days` サーバーも起動します。既定は空文字で無効です。

- 対象は GPT Researcher を使うディープリサーチとコードベース調査の最終段階のみです。
- バイナリは last30days-skill 側でビルドしたものを指定します。実行には Python 3.12+ が必要です。
- ブラウザ Cookie の利用許可（`LAST30DAYS_MCP_ALLOW_BROWSER_COOKIES`）はアプリが
  サーバー起動時に付与します。実際の Cookie 利用には last30days 側の同意設定も必要です。
- サーバーは `preflight`（読み取り専用の確認）も公開するため、LLM がこれを選ぶことがあります。
  調査結果の本文には影響しません。
- MCP のツール呼び出しは `strategic_llm` が行います。function tools を既定の
  reasoning 付きで受け付けないモデル（`gpt-5.6` 系など）では 400 エラーになり
  MCP 結果が 0 件になるため、`strategic_llm` には `openai:gpt-5.4` のような
  対応モデルを指定してください。

## 次に読む

- [ワークフロー](workflow/index.md) の「文脈付きリサーチ」テンプレート
- [設定](../settings/configuration.md)
