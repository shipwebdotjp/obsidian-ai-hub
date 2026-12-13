---
sidebar_position: 3
title: サーバーと Web UI
---

# サーバーと Web UI

## サーバーを起動する

```bash
make serve
# または
uv run -m obsidian_ai_hub ops serve
```

既定では `http://127.0.0.1:8765` で待ち受けます。ブラウザで開いてください。

:::warning[トークンは必須です]
`OBSIDIAN_AI_HUB_API_TOKEN` が空の場合、サーバーは起動に失敗します。
ループバック（`127.0.0.1`）にバインドしていても認証は免除されません。
:::

### オプション

| オプション | 既定 | 説明 |
| --- | --- | --- |
| `ops serve-host` | `OBSIDIAN_AI_HUB_HOST` または `127.0.0.1` | 待ち受けアドレス |
| `ops serve-port` | `OBSIDIAN_AI_HUB_PORT` または `8765` | 待ち受けポート |
| `--debug` | 無効 | `ops serve` と併用すると自動リロードと詳細ログを有効化 |

```bash
uv run -m obsidian_ai_hub ops serve --port 9000
uv run -m obsidian_ai_hub ops serve --debug
```

`ops serve-host` で外部に公開する場合は、リバースプロキシ等で TLS を終端し、
`OBSIDIAN_AI_HUB_API_TOKEN` を設定したうえで利用してください。この Mac の外から使う場合は、
`ops serve-host` を外部アドレスにせず、Tailscale Serve などのプライベートな経路でループバックへ
転送する構成にできます。

### フロントエンド開発

フロントエンドを修正する場合は、API サーバーとは別に Vite 開発サーバーを起動します。
API リクエストは `http://127.0.0.1:8765` へプロキシされます。

```bash
uv run -m obsidian_ai_hub ops serve --debug
```

```bash
cd frontend && npm run dev
```

ブラウザで `http://127.0.0.1:5173` を開いてください。

## トークンを入力する

初回アクセス時、トークンが未保存なら入力画面（TokenPrompt）が表示されます。
`.env` の `OBSIDIAN_AI_HUB_API_TOKEN` と同じ値を入力してください。
トークンはブラウザのローカルストレージに保存され、以降の API リクエストの
`Authorization: Bearer <token>` ヘッダーに付与されます。

- トークンを変更・削除するには、サイドバー最下部の **設定**（`/settings`）を開きます。
- トークンが失効すると、再度入力画面が表示されます。

## 接続の確認

認証不要のヘルスチェックがあります。

```bash
curl http://127.0.0.1:8765/health
# {"status":"ok","auth_required":true}
```

API はすべて `/api/v1/...` 配下にあり、Bearer トークンが必要です。

## ローカルで動く補助サービス

Web UI の一部の機能は別プロセスのローカルサービスを使います。いずれもループバックで待ち受けます。

| サービス | 既定の待ち受け | 用途 | 再起動 |
| --- | --- | --- | --- |
| 埋め込みサービス | `127.0.0.1:8770` | Vault 検索と長期記憶の意味検索 | `make restart-embedding` |
| 読み上げ（TTS） | `127.0.0.1:8768` | エージェント応答の読み上げ（`tts.provider: mlx_audio`） | `make restart-tts` |

- 埋め込みサービスのホストとポートは `config/config.yml` の `embedding.base_url` で変えられます。
- TTS は任意です。`make setup-tts`、`make install-tts`、`make enable-tts` で導入します。OpenAI 互換の
  リモート TTS を使う場合、このサービスは不要です。
- 音声入力（STT）のローカル Whisper は Web サーバーのプロセス内で動きます。別ポートは使いません。

## 画面構成

サイドバーから次の画面へ移動できます。サイドバーは用途別の区画に分かれ、
区画の間は横線で区切られます。並びの詳細は
[Web UI マップ](../reference/web-ui-map.md#サイドバーの並び) を参照してください。

### サイドバーの開閉

デスクトップ表示（幅 1024px 以上）でも、サイドメニュー右上のパネルアイコンから
サイドバーを閉じられます。閉じると左端に細いバーが残り、その先頭のアイコンから
いつでも開き直せます。開閉状態はブラウザに保存され、次回アクセス時にも
引き継がれます。スマートフォン幅では左上のメニューボタンで従来どおり
開閉します。

| 画面 | パス | 用途 |
| --- | --- | --- |
| メモリ | `/memories` | 長期メモリ候補のレビュー・承認 |
| NEWS / ニュース | `/news` | 直近ニュース記事の一覧 |
| NEWS / トレンド | `/trends` | キーワードの状態（新出・定番・上昇・再燃）と OSS の確認 |
| リサーチ | `/research` | リサーチの実行と結果確認 |
| AIエージェント | `/agents` | 汎用エージェントとの会話 |
| コーディング | `/coding` | OpenCode ACP によるコーディング会話 |
| 確認待ち | `/hitl` | 承認・回答待ちタスクの処理 |
| 通知 | `/notifications` | アプリ内通知の確認・既読化 |
| Vault 検索 | `/vault-search` | Vault の全文・意味・ハイブリッド検索 |
| サマリダッシュボード | `/summary-dashboard` | 日次・週次・月次サマリの閲覧・編集 |
| ヘルスケア | `/healthcare` | Apple Health データの可視化 |
| 定期記録 | `/recurring-events` | 定期記録シリーズの作成・確認 |
| 人物管理 | `/people` | 人物候補の解決・重複統合 |
| 関係エクスプローラー | `/people/relations` | 人物間の関係を横断表示・1 hopグラフ・全体図 |
| プロジェクト管理 | `/projects` | プロジェクトの追跡 |
| 長期目標コーチ | `/coach` | 長期目標・焦点・週次 Reflection の管理 |
| ジョブ管理 | `/jobs` | 定期・ワンショットジョブの管理 |
| タスクエージェント | `/task-agent` | 自由文依頼の計画・承認・実行 |
| ワークフロー | `/workflows` | Node / Edge グラフの設計と実行 |
| メディア | `/media` | 生成画像と取り込みメディアの一覧・閲覧・検索・削除 |
| 実行ログ | `/execution-logs/logs`, `/execution-logs/job-states` | CLI / LLM 実行ログ、ジョブ状態 |
| プランナー | `/planner` | AI 提案の確認と Apple への登録、時間ログ・活動候補・テンプレート・未来の予定 |
| 設定 | `/settings` | API トークン、Web Push / ntfy / LINE 通知、チャット入力の送信方法、読み上げ |

アプリのルート `/` と未定義のパスは `/memories` へリダイレクトされます。

ブラウザのタブタイトルは、画面名が定義されている画面では `Obsidian AI Hub <画面名>` の形式になります。

## チャット入力の送信キー

**設定** 画面で、メッセージ入力欄の Enter の挙動を選べます。

- **Enter で送信（Shift+Enter で改行）**
- **Enter で改行（Ctrl/Cmd+Enter で送信）**

スマートフォンなどのタッチ端末では誤送信防止のため上記の設定に関わらず Enter キーでは送信されず、送信ボタンで送信します。

## 次に読む

- [CLI の基本](../daily/cli-basics.md)
- [運用](../operations.md)
