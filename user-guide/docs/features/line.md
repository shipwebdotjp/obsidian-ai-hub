---
title: LINE会話
---

# LINE会話

LINE のトークをエクスポートして取り込み、過去の会話を検索したり、人物属性・関係・長期記憶の候補を作ったりできます。取り込み元は [line-bridge](https://github.com/) が保存する SQLite（`line.db`）です。

## 取り込み

```bash
# line-bridge の最新エクスポートを取り込む
uv run -m obsidian_ai_hub.line.cli sync

# 取り込み状況
uv run -m obsidian_ai_hub.line.cli stats
uv run -m obsidian_ai_hub.line.cli rooms
```

- 取り込みは部屋単位です。エクスポートのハッシュが変わっていない部屋はスキップします。
- メッセージは本文・送信者・日時・種別（テキスト / 画像 / 動画 / スタンプ / ファイル / リンクなど）を保存します。
- **送信取り消し・削除の判定**: 新しいエクスポートが実際に含む範囲（`first_ts`〜`last_ts`）の中で消えた発言だけを削除済みにします。範囲が狭くなっただけの古い発言は削除扱いにしません。削除済みは可逆で、再び現れれば戻ります。
- 取得元は `config/config.yml` の `line.bridge_db_path` で指定します。

## 人物との対応

LINE の表示名は人物の識別子ではありません。対応は自動確定せず、候補を確認して確定します。

```bash
# 名前が完全一致する送信者の候補を作る
uv run -m obsidian_ai_hub.line.cli identities suggest

# 候補一覧
uv run -m obsidian_ai_hub.line.cli identities list --status unresolved

# 手動で追加して確定
uv run -m obsidian_ai_hub.line.cli identities add \
  --person-id peo_xxx --room-key <room_key> --sender "山田太郎" --confirm
```

確定した対応だけが、人物候補・記憶の抽出対象になります。

## 人物の棚卸し

対象人物を指定して、全期間の会話を 6 か月ずつの「会話束」に分けて処理します。

```bash
# 会話束を作る
uv run -m obsidian_ai_hub.line.cli bundles --person-id peo_xxx

# 属性・関係の候補を抽出（HITL の「LINE人物変更候補」に登録）
uv run -m obsidian_ai_hub.line.cli extract --person-id peo_xxx

# 長期記憶の候補を抽出（メモリ画面の候補一覧に入る）
uv run -m obsidian_ai_hub.line.cli memory --person-id peo_xxx

# まとめて実行
uv run -m obsidian_ai_hub.line.cli inventory --person-id peo_xxx
```

- 会話束は内容ハッシュで管理します。会話が変わっていなければ再処理しません。
- 属性・関係の候補は、通常の人物変更候補と同じく **適用 / 見送り** で承認します。承認された関係には `line://<room>/<message_key>` の根拠が付きます。属性の根拠は承認時の引用として HITL に残り、人物DBには保存しません。
- 長期記憶の候補はメモリ画面で承認します。保存先スコープは主張の種類で決まります。
  - 本人の性質・好み・約束 → `user`（本人の発言の根拠が必要）
  - 他者からの評価・依頼 → `user`（発言者名を含む帰属付きの主張）
  - 他者自身の性質・状況 → `person`
- `user` スコープの記憶は Copilot の `approved.md` に投影されますが、LINE の逐語引用は投影されません（`line://` の出所だけ残ります）。

## 会話の検索

```bash
uv run -m obsidian_ai_hub.line.cli search --query "シフト" --since 2026-11-01
uv run -m obsidian_ai_hub.line.cli search --person-id peo_xxx --limit 5
uv run -m obsidian_ai_hub.line.cli search --context <message_ref> --before 5 --after 5
```

エージェントには `line_search` と `line_message_context` の2つの読み取り専用ツールとして公開されます。どちらも全 room を対象にでき、削除済みの発言は既定で除外します。返る発言は当時の記録であり、現在の状態を保証するものではありません。

## 定期実行

`jobs/jobs.local.yml` に取り込みジョブを追加すると、line-bridge の日次エクスポート後に自動で追従できます。

```yaml
- id: line_sync
  enabled: true
  schedule:
    type: daily
    hour: 4
    minute: 30
  command: 'uv --directory /path/to/obsidian-ai-hub run -m obsidian_ai_hub.line.cli sync'
```

棚卸しと候補レビューは量が大きいため、最初は人物を指定して手動で実行することを推奨します。
