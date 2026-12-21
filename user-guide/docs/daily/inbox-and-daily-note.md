---
sidebar_position: 2
title: Inbox とデイリーノート
---

# Inbox とデイリーノート

## Inbox をデイリーノートへ取り込む

Obsidian の Inbox フォルダに保存したメモを、デイリーノートへ取り込みます。

```bash
uv run -m obsidian_ai_hub inbox merge
```

- 取り込んだ件数と失敗件数が結果として表示されます。
- 取り込みも失敗も 0 件だった場合は、実行ログへの記録を抑えつつ、ジョブ状態は更新されます。

### 取り込みの挙動

- Inbox ファイルの更新直後の競合を避けるため、`mtime` が直近 5 秒以内のファイルは次回実行へ回されます（待機はせず、1 回の stat チェックのみ）。
- iCloud でオフロードされているファイルはダウンロードし、最大 60 秒待ちます。
- 音声の文字起こし（Whisper）はその CLI プロセス内でのみロードし、終了時に解放されます。

### メモに付く背景行

`## 📝メモ` へ取り込まれるメモ（テキストも音声も同様）には、ファイルを作成した時刻を基準に、その直前の作業と次の予定をまとめた背景行が自動で付きます。取り込みが数分遅れても、基準になるのは取り込み時刻ではなくファイルの作成時刻です。

```markdown
- 14:32 [memo] やっぱり音声と画面情報の組み合わせって大事かも
  - <!-- aihub-context --> 背景(AI): 14:15〜14:30 設計資料を読む／予定 15:00〜16:00 打ち合わせ
```

- 背景は直前 60 分の活動ログ・確定済み時間ログと、次の 120 分以内の予定（プランナーの予定と、朝に書き出された当日の予定）から作ります。画面の生テキストやスクリーンショットは含まれません。
- 背景が見つからないメモには行を付けません。メモ本体は通常どおり取り込まれます。
- 背景行は機械が付けた情報です。AI 提案（プランナー）、長期メモリの候補抽出、日次サマリの材料には含まれません（自分で書いたメモ本文だけが対象です）。
- URL リンクや移動（location）のメモには背景行を付けません。
- 9 時前に作成したファイルは従来どおり前日のデイリーノートへ入りますが、背景は実際の作成時刻で引かれます。

文脈タイムラインは CLI でも確認できます。

```bash
uv run -m obsidian_ai_hub context day --date 2026-12-17
uv run -m obsidian_ai_hub context around --at 2026-12-17T14:32:00+09:00 --json
```

## 今日の目標（朝の焦点）を作る

朝に、その日の注意の置き場所についての提案を作り、デイリーノートの `## 🚩今日の目標` へ書き込みます。

```bash
uv run -m obsidian_ai_hub daily target
```

- 出力は、おすすめ焦点・理由・問い（必要なら軽い代替や休む選択肢）のAI提案です。従来のチェックボックス付き1文は出力しません。
- 生成には `llm.make_today_target` のプロバイダ・モデルが使われ、承認済みの長期メモリ、Coach、AI Vaultの理解、健康データ（内部判断のみ）、直近のLINE会話などを材料にします。
- 本人が先に `今日の目標` へ書いている日、材料が薄い日、同じ日の提案がすでにある日は生成・上書きしません。
- AI生成の提案はマーカーで区切られ、プランナー提案・日次インタビュー・日次サマリ・メモリ抽出の材料からは除外されます。
- 既存の `daily schedule-notify`（8:30のLINE通知）にも、この `今日の目標` がそのまま載ります。
- 毎朝自動で準備する場合は、ジョブに `daily target` を登録します（既定のサンプルは8:10）。

## Inbox を素早く処理する

ほぼリアルタイムに Inbox を処理したい場合は、ジョブで `merge_inbox` を `type: minutely` として登録します。
job runner は 60 秒ごとに起動するため、通常は保存から約 1 分以内に取り込まれます。
詳細は [ジョブ管理](../features/jobs.md) を参照してください。

## 画面キャプチャと活動ログ

macOS の画面キャプチャを Inbox に保存します。

```bash
uv run -m obsidian_ai_hub screenshot capture --display 2
```

`--display` はキャプチャするディスプレイ番号（既定 `1`）です。

最前面の LINE ウィンドウから未読候補を抽出します。

```bash
uv run -m obsidian_ai_hub line scan-inbox
```

観測ファイルから活動区間を更新し、確定した区間を解釈（要約・カテゴリ付け）します。既定では前日と当日の未確定分を処理します。

```bash
uv run -m obsidian_ai_hub activity log
```

## Vault の同期とインデックス

Vault を検索インデックス（`md-hybrid-search`）へ同期します。SQLite / Chroma のデータは既定で Vault の外に保存されます。

```bash
uv run -m obsidian_ai_hub sync vault
```

Vault は `config/config.yml` の `vaults` に登録したもので、`main` が唯一の primary です。
登録したすべての Vault が ID 順に同期されます。特定の Vault だけを対象にする場合は `--vault` を使います（繰り返し指定できます）。

```bash
uv run -m obsidian_ai_hub sync vault --vault main --vault blog
```

インデックスを完全に再構築します。`--vault` の扱いは `sync vault` と同じです。

```bash
uv run -m obsidian_ai_hub vault rebuild
```

設定した Open WebUI のナレッジベースへ Vault を同期します。

```bash
uv run -m obsidian_ai_hub sync knowledge
```

人物候補の未解決分や重複した `people` 行を、Vault の人物ノート（`aliases` メタデータ）に対応する正規レコードへ統合します。

```bash
uv run -m obsidian_ai_hub sync people
```

## Vault を検索する

インデックス化された Vault を検索します。

```bash
uv run -m obsidian_ai_hub vault search --query "project planning" \
  --k 5 --mode hybrid --json
```

- `--k` は結果件数（既定 `10`）。
- `--mode` は `similarity` / `keyword` / `hybrid`（既定）。
- `--json` は機械可読な JSON を出力します。
- `--vault` は検索対象の Vault を絞ります。未指定の場合は登録したすべての Vault を検索します。

Web UI の **Vault 検索**（`/vault-search`）からも同じ検索を実行できます。

## 次に読む

- [サマリ](summaries.md)
- [予定・目標・バックアップ](schedule-target-backup.md)
