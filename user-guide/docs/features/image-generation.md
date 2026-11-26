---
sidebar_position: 4
title: 画像生成
---

# 画像生成

`image_generate` は、テキストプロンプトから画像を生成して保存するツールです。
`image_edit` は既存の画像を編集します。どちらも AIエージェントの会話、Task Agent、
ワークフローの Capability Node から利用でき、生成した画像は実行画面にインライン表示されます。
このページではこれらのツールと、生成物を一覧するメディア画面（`/media`）を説明します。

## 有効にする

- AIエージェント: エージェント編集の **利用可能ツール選択** で **画像生成** / **画像編集** を選びます。
- Task Agent: Capability 一覧に自動で追加され、既定で有効です。既定の承認ポリシーは
  `plan_required`（計画承認が必要）です。**Task Capability設定** 画面で `enabled` と承認ポリシーを
  変更できます。
- ワークフロー: Capability Node として選択できます。既定の承認ポリシーは `plan_required` です。
- API キーは、既定の接続先（OpenAI）では `OPENAI_API_KEY` を使用します。接続先を
  変更した場合は `IMAGE_GENERATION_API_KEY` を使用します（[接続先を変更する](#接続先を変更する)）。

## 保存先の設定

画像は `config/config.yml` の `image_generation.output_dir` に保存されます。既定は
Vault の外（`~/.config/obsidian-ai-hub/media`）です。Vault のサブフォルダを指定すると、
Obsidian からも画像を閲覧できます（Vault が重くなる場合は外のままにしてください）。

```yaml
image_generation:
  output_dir: /path/to/your/obsidian-ai-hub/media
  # 相対 source_path（画像編集の入力）を解決する基準。既定は Vault。
  # input_dir: /path/to/your/input-images
  # 接続先。未設定なら OpenAI API。詳細は「接続先を変更する」を参照。
  # base_url: http://127.0.0.1:57189
  model: gpt-image-2.5-sunburst
  default_size: 1024x1024
  default_quality: low
  max_count: 4
  max_input_bytes: 8388608
  # AIエージェント / Task Agent からの呼び出しでは quality を llm_quality に固定する
  lock_llm_quality: true
  llm_quality: low
  timeout_seconds: 180
```

`.env` で上書きできます。

- `IMAGE_GENERATION_OUTPUT_DIR`: 保存先ディレクトリ
- `IMAGE_GENERATION_INPUT_DIR`: 画像編集の相対パス入力の基準ディレクトリ
- `IMAGE_GENERATION_BASE_URL`: 接続先（OpenAI 互換 API）
- `IMAGE_GENERATION_MODEL`: 使用する画像モデル
- `IMAGE_GENERATION_DEFAULT_SIZE` / `IMAGE_GENERATION_DEFAULT_QUALITY`
- `IMAGE_GENERATION_MAX_COUNT` / `IMAGE_GENERATION_MAX_INPUT_BYTES`
- `IMAGE_GENERATION_LOCK_LLM_QUALITY` / `IMAGE_GENERATION_LLM_QUALITY`

`IMAGE_GENERATION_API_KEY` は `.env` にだけ置きます（YAML には書きません）。

## 接続先を変更する

既定では OpenAI の Images API（`https://api.openai.com/v1`）へ接続します。
`image_generation.base_url` に OpenAI 互換のエンドポイントを指定すると、
ローカルサーバーやプロキシへ切り替えられます。

```yaml
image_generation:
  # パスを省略すると /v1 が補われる（下の /v1 付きと同じ）
  base_url: http://127.0.0.1:57189
  model: gpt-image-2.5-sunburst
```

- パスを書かない場合（`http://127.0.0.1:57189`）は `/v1` が補われ、
  `http://127.0.0.1:57189/v1` として扱われます。`/v1` まで書いても同じです。
  それ以外のパス（`https://example.com/openai` など）はそのまま使われます。
- アプリは `base_url` の後ろに `/images/generations`（画像編集は `/images/edits`）を付けます。
  接続先がそのパスを提供している必要があります。
- `base_url` を指定した場合の API キーは `IMAGE_GENERATION_API_KEY`（`.env`）です。
  未設定ならダミーキーを送るため、認証のないローカルサーバーはそのまま使えます。
  既定の OpenAI 接続には `OPENAI_API_KEY` を使い、`OPENAI_API_KEY` が
  カスタム接続先へ送られることはありません。
- リモートの接続先は HTTPS が必須です。ループバック（`127.0.0.1` / `localhost` / `::1`）
  に限り HTTP を使えます。資格情報入りの URL やクエリ・フラグメント付きの URL は
  実行時に拒否されます。

```bash
# .env（認証が必要なカスタム接続先を使う場合のみ）
IMAGE_GENERATION_API_KEY=...
```

## ツールの入力

| 入力 | 既定 | 説明 |
| --- | --- | --- |
| `prompt` | 必須 | 生成したい画像の説明。被写体・画風・構図・雰囲気を具体的に書きます。 |
| `size` | `1024x1024` | 出力サイズ。`1024x1024`（最小） / `1536x1024`（横） / `1024x1536`（縦） / `auto`。 |
| `quality` | `low` | 描画品質。`low` / `medium` / `high` / `auto`。 |
| `output_format` | `png` | `png` / `jpeg` / `webp`。 |
| `count` | `1` | 生成枚数（1〜`max_count`）。 |
| `background` | 未指定 | `opaque` / `transparent` / `auto`（モデルが対応する場合）。 |

既定は低品質・最小サイズです。品質やサイズを上げるとコストと生成時間が増えます。
表の既定値は `image_generation.default_size` / `default_quality` の設定で変わります。

:::note[モデル名と最小サイズ]
OpenAI 側には `gpt-image-2.5` というエイリアスは存在せず、`gpt-image-2.5-sunburst` /
`gpt-image-2.5-flare` などのバリアント名が必要です。環境に合わせて
`image_generation.model` を設定してください。また `512x512` は最小ピクセル数を下回るため
受け付けられず、指定できる最小サイズは `1024x1024` です。
:::

## LLM による品質の上書きを制限する

AIエージェントや Task Agent の会話では、LLM がツールの引数を決めるため、指定しないと
`quality: high` を選びがちです。`image_generation.lock_llm_quality: true`（既定）のとき、
LLM 主導の呼び出しでは `quality` を無視し、`image_generation.llm_quality`（既定 `low`）
に固定します。

- 対象: AIエージェントの会話、Task Agent（実行時に LLM が入力を生成するため）。
- 対象外: ワークフローの Capability Node（人間が明示した入力を使うため）。
- LLM に選ばせたい場合は `lock_llm_quality: false` にします。

## 画像を編集する（`image_edit`）

既存の画像をプロンプトで編集・加工するツールです。生成と同じく Agent / Task /
ワークフローから利用でき、既定の承認ポリシーは `plan_required` です。

入力画像は次のいずれか1つで指定します。

| 入力モード | 使い方 | 説明 |
| --- | --- | --- |
| `use_current_attachment` | 会話 | そのターンでユーザーが添付した画像を編集します。複数添付した場合は最初の画像を使います。 |
| `source_path` | Task / ワークフロー | サーバーが読める画像パス。相対パスは `input_dir`（既定 Vault）基準、絶対パスは許可ルート（Vault / 出力先 / `input_dir`）内に限ります。 |
| `source_media_id` | すべて | 生成済み・アップロード済み・取り込み済みの `media_id` を指定します。 |

- 共通の任意入力: `mask_media_id` / `mask_path`（編集する領域を指定するマスク画像）、
  `size`、`quality`、`output_format`、`input_fidelity`、`background`、`count`。
- マスクは PNG で、入力画像と同じ寸法である必要があります。
- 取り込んだ入力画像もメディアとして保存され、`media_id` で再利用できます。同じ内容の画像は
  重複して保存されません（内容ハッシュで判定）。編集に失敗した場合も入力画像は残ります。
- 生成物には由来（どの `media_id` を編集したか）が記録されます。

## 結果の表示とダウンロード

ツールは画像そのものではなく、`media_id` を含む参照を返します。

- エージェントの「ツール呼び出し」、Task Agent の Action 履歴 / 実行Event、ワークフローの
  Node 出力に、画像と **ダウンロード** ボタンが表示されます。
- 画像は認証付きの `GET /api/v1/media/{media_id}` で配信されます。ブラウザは
  トークン付きで取得し、オブジェクト URL として表示します。ダウンロードには
  `GET /api/v1/media/{media_id}/download` を使います。
- ワークフローでは `image_generate` / `image_edit` の出力は receipt として扱われ、
  後続 Node の入力や条件 Edge から参照できません（[データフロー](../workflow/data-flow.md)）。

### 応答本文への画像埋め込み

アシスタントの応答本文に `![説明](/api/v1/media/{media_id})` と書かれている場合、
その場に画像がインライン表示されます（認証付きで取得するため、Markdown を
そのままコピーしてもブラウザ単体では表示されません）。`/api/v1/media/{media_id}/download`
の形でも同じように表示されます。

- 本文に埋め込んだ画像と同じものは、ツール結果の画像カードには重複表示されません。
- 生成物以外の画像（外部 URL）は通常の画像として表示されます。`data:` などの
  安全でない形式は表示されず、代替テキストになります。

### 画像の拡大表示

画像カードの画像をクリック（またはキーボード操作）すると、拡大表示の
モーダルが開きます。モーダル内でも **ダウンロード** とファイル名を確認できます。
Escape キー、背景のクリック、画像自体のクリックのいずれでも閉じられます。メディア画面の一覧では
カードのクリックが詳細を開く操作になるため、拡大表示は詳細から開きます。

生成物と取り込んだ画像の一覧・検索・詳細表示・削除は、**メディア** 画面（`/media`）で
行います（[メディア](media.md)）。

## 削除とライフサイクル

生成物は親（会話 / Task / Workflow 実行）の削除に連動して削除されます。

- 会話: セッションを削除すると、そのセッションで生成した画像の行とファイルが削除されます。
- Task: 終端タスクの既存パージ（既定30日）に連動して削除されます。
- ワークフロー: 実行（Run）を削除すると、その Run が生成した画像が削除されます。
- 対象は生成物（`source='generated'`）のみです。会話の添付やパス取込などの入力は
  共有・再利用され得るため残ります。
- 手動削除はメディア画面の詳細の「削除」、または `DELETE /api/v1/media/{media_id}` で行います。
  削除は取り消せません。
- 定期予定の記録が参照している画像は削除できません（409）。
- 長く残したい成果物は `output_dir` を Vault のサブフォルダに設定して生成するか、
  手動でコピーしてください。Vault へ自動でコピーする機能はありません。孤児ファイルの
  自動回収も行いません。

## 実行ログ

`image_generate` / `image_edit` の呼び出しは実行ログ画面の「ログ」（`/execution-logs/logs`）に
`image.generate` / `image.edit` として記録されます（[実行ログ](../operations.md#実行ログを見る)）。

- 引数にはプロンプト、モデル、サイズ、品質、形式、枚数、`source_media_id` などが残ります。
  絶対パスは記録されません。
- 結果には生成した `media_id` の配列と件数が残ります。画像データは保存されません。
- プロンプトはメディアの情報にも残ります。実行ログは30日で削除されます。

## 安全と再実行

- 保存パスはサーバーが生成し、保存先ルートの外へは書き込めません（絶対パス・`..`・
  シンボリックリンクによる脱出を拒否）。
- 画像編集の `source_path` / `mask_path` は許可ルート（Vault / 出力先 / `input_dir`）内の
  通常ファイルだけを読みます。入力は PNG / JPEG / WebP に限り、寸法・サイズ上限を検証します。
- ファイルを書き込んだ後に DB 記録に失敗した場合は、書き込んだファイルを削除して
  中途半端な状態を残しません。
- 1回の呼び出しは新しい `media_id` を1つ以上作ります。同じプロンプトの再実行は
  既存の画像を上書きせず、別の画像として保存されます。

## 次に読む

- [メディア](media.md)
- [AIエージェント](agents.md)
- [Task Agent](task-agent.md)
- [ワークフロー](../workflow/index.md)
