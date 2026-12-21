---
sidebar_position: 2
title: LLM プロバイダ
---

# LLM プロバイダ

用途ごとに、`config/config.yml` の `llm.<name>` でプロバイダ・モデル・プロンプトを設定します。
プロバイダの資格情報は `.env` に置きます。

## プロバイダ

| `provider` | 資格情報 | 内容 |
| --- | --- | --- |
| `openai` | `OPENAI_API_KEY` | OpenAI API |
| `gemini` | `GEMINI_API_KEY` | Gemini API |
| `ollama` | なし | ローカルで動く Ollama |
| `local` | なし | `LOCAL_MODEL_DIR` のモデルファイルを llama-cpp で動かす |
| `opencode_go` | `OPENCODE_API_KEY` | OpenCode Go（OpenAI 互換 / Anthropic 互換） |

## 設定例

```yaml
llm:
  make_today_target:
    provider: ollama
    model: glm-4.7:cloud
    prompt_path: /path/to/your/config/prompts/make_today_target.md
  review_draft:
    provider: ollama
    model: glm-4.7:cloud
    prompt_path: /path/to/your/config/prompts/review_draft.md
  coach_checkin:
    provider: ollama
    model: glm-4.7:cloud
    prompt_path: /path/to/your/config/prompts/coach_weekly_checkin.md
  agent:
    provider: openai
    model: gpt-4o
  inbox_audio_correction:
    provider: ollama
    model: gpt-oss:120b-cloud
  inbox_web_summary:
    provider: openai
    model: gpt-5.4
    prompt_path: /path/to/your/config/prompts/inbox_web_summary.md
  inbox_classification:
    provider: openai
    model: gpt-5.4
    prompt_path: /path/to/your/config/prompts/inbox_classification.md
```

`review_draft` を省略した場合は `make_today_target` のプロバイダ・モデルが使われます。
`coach_checkin` を省略した場合は `review_draft` のプロバイダ・モデルが使われます。
週次レビュー下書きでの Coach Goal / Focus の参照上限数は、`config.yml` の `review_draft.max_goals`（既定 5、最新順）と `review_draft.max_focuses_per_goal`（既定 3、最新順）で調整します。

## 用途別のキー

| キー | 用途 |
| --- | --- |
| `make_today_target` | 朝の焦点（今日の目標）と、日次・週次・月次の要約 |
| `review_draft` | 週次レビューの下書き |
| `coach_checkin` | 週次のチェックイン質問 |
| `agent` | Agent の既定プロバイダ・モデル。`AGENT_PROVIDER` / `AGENT_MODEL` で上書きできる |
| `agent_title_generation` | Agent 会話のタイトル生成 |
| `planner` | AI プランナー提案（既定は `opencode_go` / `gpt-5.6-luna`） |
| `workflow_designer` | AI によるワークフロー設計。`provider` と `model` の明示が必要 |
| `inbox_audio_correction` | Inbox 音声の文字起こし補正 |
| `inbox_web_summary` | Web クリップの要約 |
| `inbox_classification` | Inbox の分類 |
| `inbox_youtube_chunk_summary` | 長い YouTube 文字起こしの分割要約（プロンプトのみ） |
| `line_inbox_scan` | LINE の未読候補抽出 |
| `research.*` | リサーチのルーター・検索・タイトル・本文生成（下記） |

プロンプトだけを差し替えるキーもあります（`summarize_day` / `summarize_week` / `summarize_month`、`activity_segment_interpretation`、`inbox_transcript_correction`、`inbox_youtube_chunk_summary`）。これらはプロンプトのパスだけを設定し、プロバイダとモデルは関連する用途のキーを使います。

## リトライ

プロバイダの 5xx、429（レート制限）、接続タイムアウト、接続失敗は自動で再試行されます。
試行は最大 4 回で、待機時間は 1 秒から始まり、指数バックオフとジッターを加えて最大 30 秒です。
認証エラーや不正なリクエストなど、再試行しても成功しないエラーはすぐに失敗します。
上限まで失敗した場合、そのコールは失敗として記録されます。失敗した LLM コールには HTTP ステータス・リクエスト ID・試行回数・応答本文の要約が `[llm-diagnostics]` として残り、実行ログ → ログの LLM 詳細で確認できます。

## 出力トークンの上限

用途ごとの出力トークン上限はコード側で決まっており、`config.yml` の共通キーでは変更できません。
上限に達すると `finish_reason=length` として warning ログに記録され、応答が途中で切れることがあります。
Agent は Agent 設定の「最大トークン数 (max_tokens / max_output_tokens)」で上限を指定できます。

## システムメンテナンス診断用の設定

```yaml
system_maintenance:
  provider: openai
  model: gpt-5.6-terra
  prompt_path: /path/to/your/config/prompts/system_maintenance_diagnosis.md
```

対象プロジェクト ID や収集期間も同じ `system_maintenance` で設定します。
詳細は [システムメンテナンス診断](../features/system-maintenance.md#設定) を参照してください。

## リサーチ用の設定

```yaml
llm:
  research:
    router:
      provider: openai
      model: gpt-5.4
      prompt_path: /path/to/your/config/prompts/research_router.md
    query_generation:
      provider: openai
      model: gpt-5.4
    title_generation:
      provider: openai
      model: gpt-5.4
    internal:
      provider: openai
      model: gpt-5.4
    web:
      provider: openai
      model: gpt-5.4
    deep:
      prompt_path: /path/to/your/config/prompts/research_deep.md
    theme_generation:
      provider: openai
      model: gpt-5.4
```

プロバイダ / モデルの選択は `config/config.yml` のみで行い、資格情報（`OPENAI_API_KEY`、
`TAVILY_API_KEY`、`OPENCODE_API_KEY` など）は `.env` に置きます。
ディープリサーチの LLM と MCP サーバーは `research.deep` で設定します
（[リサーチ](../features/research.md#設定)）。

## OpenCode Go を使う

`opencode_go` プロバイダを使うには `.env` の `OPENCODE_API_KEY` を設定します。
モデル ID の接頭辞に応じて、OpenAI 互換 / Anthropic 互換のクライアントへ自動的に振り分けられます。

- OpenAI 互換（`ChatOpenAI`）: `gpt-`、`glm-`、`kimi-`、`deepseek-`、`mimo-`、`grok-`
- Anthropic 互換（`ChatAnthropic`）: `minimax-`、`qwen3.7-`、`qwen3.6-`

`kimi-k3.1-pro` は temperature に `1` のみ受け付けます。このモデルでは指定値や既定値に
かかわらず常に `1` を送信し、指定値が `1` 以外の場合は provider・モデル名・指定値・
適用値を warning ログに記録します。

```yaml
llm:
  make_today_target:
    provider: opencode_go
    model: deepseek-v3
```

OpenCode Go の既定セッション識別子は `llm.opencode_go.session_id` で指定できます。会話のセッション ID がない場合、この値が `x-opencode-session` ヘッダーで送られます（既定は `obsidian-ai-hub`）。`OPENCODE_SESSION_ID` が上書きします。

```yaml
llm:
  opencode_go:
    session_id: obsidian-ai-hub
```

## メモリ抽出・生成のプロバイダ

`memory.extractor` / `memory.renderer` で指定します。詳細は [長期メモリ](../features/memory.md#設定) を参照してください。

## プロンプトのカスタマイズ

同梱プロンプトを直接編集せず、コピー先を `prompt_path` に向けます。

```bash
cp config/prompts/make_today_target.md ~/Documents/custom-make_today_target.md
```

## 次に読む

- [設定の構成](configuration.md)
- [コーディング設定](coding.md)
