---
sidebar_position: 4
title: 予定・目標・バックアップ
---

# 予定・目標・バックアップ

## 今日の予定をノートへ書き出す

Apple カレンダー / リマインダーの予定・タスクを、今日のノートへ書き出します。

```bash
uv run -m obsidian_ai_hub --write-today-schedule
```

## 今日の予定を LINE へ通知する

今日の予定を LINE へ通知します。月曜日は前週の週次サマリも 2 通目のメッセージとして送ります。

```bash
uv run -m obsidian_ai_hub --notify-today-schedule
```

LINE 連携には `LINE_MESSAGING_TOKEN`、`LINE_TARGET_ID` などが必要です。

## AI プランナー提案を生成する

直近 7 日分のデイリーノートから、未完了で引用できる行を用件として拾い、カレンダー予定や
リマインダーの提案を生成します。根拠になる用件がない日は 0 件で正常終了し、通知も出ません。
提案は保存され、1 件以上あるときだけ LINE へ通知されます。**自動で Apple カレンダー / リマインダーへ書き込まれることはありません。**
人間が **プランナー** 画面で登録・却下します。

```bash
uv run -m obsidian_ai_hub --generate-planner-proposals
```

保存や通知を行わず、生成される提案と棄却理由だけを確認する場合は `--planner-dry-run` を使います。

```bash
uv run -m obsidian_ai_hub --planner-dry-run
```

終了した定期予定を時間ログへ記録する処理は、通常は job runner が毎分実行します。手動で実行する場合は
`--materialize-planner-recurring` を使います。

```bash
uv run -m obsidian_ai_hub --materialize-planner-recurring
```

詳細は [プランナー](../features/planner.md) を参照してください。

## バックアップ

`config/config.yml` の `backup.sync_folders` に指定したフォルダを rsync でバックアップします。

```bash
uv run -m obsidian_ai_hub --backup
```

バックアップは設定された対象（source → destination）ごとに実行されます。ある対象の rsync が失敗しても後続の対象は実行され、全体の実行結果は失敗として記録されます。失敗した対象がある場合、コマンドは非ゼロ終了します。

実行ログ画面ではバックアップ実行ごとに対象の完了数（例: `4/5 対象完了`）を確認できます。詳細では、完了した対象と「失敗・完全性未確認」の対象が分けて表示され、失敗した対象には rsync の診断メッセージが表示されます。事前検証（設定や rsync 実行ファイルの確認）で停止した場合や、この機能より前の実行ログには、対象別の結果は表示されません。

各ペアには任意で `excludes` を指定できます（固定の `--exclude=.DS_Store` の直後に、列挙順でそのまま渡されます）。

```yaml
backup:
  sync_folders:
    - source: /path/to/your/obsidian/Default
      destination: /path/to/your/backup/Obsidian/Default
    - source: /path/to/your/obsidian/Inbox
      destination: /path/to/your/backup/Obsidian/Inbox
      excludes:
        - node_modules/
        - "*.tmp"
```

### rsync の実行ファイルを指定する

macOS 同梱の `/usr/bin/rsync` は openrsync であり、`--delete` の削除走査中に assertion で abort することがあります。Homebrew の GNU rsync を導入し、実行ファイルを絶対パスで指定してください。

```bash
brew install rsync
brew --prefix rsync
```

`brew --prefix rsync` の出力に `/bin/rsync` を付けた絶対パスを `backup.rsync_executable` に設定します。

```yaml
backup:
  rsync_executable: /opt/homebrew/opt/rsync/bin/rsync
  sync_folders:
    - source: /path/to/your/obsidian/Default
      destination: /path/to/your/backup/Obsidian/Default
```

バックアップ開始時に、指定した実行ファイルへ `--version` を 1 度だけ実行します。起動できない場合や、設定値が空・不正な場合は、宛先ディレクトリを作成する前に停止します。出力が openrsync の場合は警告をログに残しますが、指定どおり実行を継続します（自動での再試行は行いません）。未設定の場合は従来どおり `rsync` を使用するため、openrsync の失敗が再発し得ます。

## 古いレコードのクリーンアップ

次のコマンドは 30 日より古いレコードを削除します。実行ログクリーンアップはあわせて、前日以前に作成されメッセージがない「新しい会話」の Web chat セッションと、最終更新から 24 時間経過した一時会話セッションも削除します。

```bash
uv run -m obsidian_ai_hub --cleanup-line-webhooks
uv run -m obsidian_ai_hub --cleanup-execution-logs
```

## 次に読む

- [ワークフロー（グラフ実行）](../workflow/index.md)
- [ジョブ管理](../features/jobs.md)
