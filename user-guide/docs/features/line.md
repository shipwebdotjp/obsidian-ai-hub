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

GUI では **人物管理 → LINE対応** タブで次の作業ができます。

- **候補を再検出**: AI Hub の人物名・別名と完全一致する LINE 送信者名の候補を作ります。曖昧一致や自動確定は行いません。
- **未確定**: 候補ごとに「確定」または「除外」を選びます。
- **まとめて確定**: 各行の左端にチェックを入れるか、ヘッダーのチェックで表示中をすべて選択し、「チェックしたものを確定」でまとめて確定できます。確定済みの対応は選択対象外です。
- **手動対応を追加**: AI Hub の人物 → LINE ルーム → そのルームの相手側送信者名、の順に選んで確定済みの対応を登録します。送信者名はそのルームの会話に実在するものだけ選べます。
- **確定済み / 除外済み**: 状態で絞り込み、「未確定に戻す」または「除外」ができます。

確定した対応だけが、人物候補・記憶の抽出対象になります。除外は削除ではありません。以後の抽出対象から外れますが、すでに作成済みの会話束・HITL 候補・メモリ候補・承認済みメモリは残ります。「未確定に戻す」で再確認できます。

CLI からも同じ操作ができます。

```bash
# 名前が完全一致する送信者の候補を作る
uv run -m obsidian_ai_hub.line.cli identities suggest

# 候補一覧
uv run -m obsidian_ai_hub.line.cli identities list --status unresolved

# 手動で追加して確定
uv run -m obsidian_ai_hub.line.cli identities add \
  --person-id peo_xxx --room-key <room_key> --sender "山田太郎" --confirm

# 確定・除外・再確認
uv run -m obsidian_ai_hub.line.cli identities confirm --identity-id lid_xxx
uv run -m obsidian_ai_hub.line.cli identities ignore --identity-id lid_xxx
uv run -m obsidian_ai_hub.line.cli identities reopen --identity-id lid_xxx
```

## 人物・部屋の棚卸し

対象人物または対象の LINE ルームを指定して、全期間の会話を 1 か月ずつの「会話束」に分けて処理します。会話束は**部屋×期間**単位で作られ、その部屋の確定人物全員で共有されます。

既定では**完了した月だけ**を処理します。進行中の月は、その月が終わるまで抽出対象になりません。進行中の月も今すぐ処理したい場合は `--include-current` を付けます。会話の検索は取り込み後すぐにできるため、当月の発言が検索できないわけではありません（メモリ・属性の候補だけが翌月以降になります）。

```bash
# 人物が関係する部屋の会話束を作る
uv run -m obsidian_ai_hub.line.cli bundles --person-id peo_xxx

# 部屋を直接指定して会話束を作る
uv run -m obsidian_ai_hub.line.cli bundles --room "list-name:グループ名"

# 属性・関係の候補を抽出（HITL の「LINE人物変更候補」に登録）
uv run -m obsidian_ai_hub.line.cli extract --person-id peo_xxx
uv run -m obsidian_ai_hub.line.cli extract --room "list-name:グループ名"

# 長期記憶の候補を抽出（メモリ画面の候補一覧に入る）
uv run -m obsidian_ai_hub.line.cli memory --person-id peo_xxx
uv run -m obsidian_ai_hub.line.cli memory --room "list-name:グループ名"

# まとめて実行（既定は完了月のみ・1か月単位）
uv run -m obsidian_ai_hub.line.cli inventory --person-id peo_xxx
uv run -m obsidian_ai_hub.line.cli inventory --room "list-name:グループ名"

# 確定人物がいる全部屋をまとめて実行
uv run -m obsidian_ai_hub.line.cli inventory --all-rooms

# 進行中の月も含める
uv run -m obsidian_ai_hub.line.cli inventory --person-id peo_xxx --include-current
```

- `--all-rooms` は、確定人物が1人以上いる全部屋を対象にします。`--person-id` / `--room` とは併用できません。
- `--months` で会話束の期間幅を変更できます（既定は 1）。以前の 6 か月単位に戻す場合は `--months 6` を指定します。
- `--months` を指定すると、その期間幅のバンドルだけを処理します。別の幅で作られた未処理バンドルは拾いません。
- `--since` / `--until` で期間を限定できます。`--since 2026-06-01` なら6月以降、`--until 2026-05-31` なら5月までが対象です。
- 6 か月単位から 1 か月単位に切り替えると、同じ期間が月単位で作り直されるため、初回だけ再抽出が発生します。
- 会話束は部屋×期間と、その時点の確定人物集合のハッシュで管理します。会話も確定人物も変わっていなければ再処理しません。
- 共有グループでも、同じ部屋・同じ期間の抽出は1回だけです。別の確定人物を棚卸ししても、処理済みの会話束は LLM に再投入されません。
- 新しい人物を確定すると、その部屋の会話束は一度だけ再抽出対象になります。
- 1回の会話束あたり、属性・関係の候補はそれぞれ最大15件、長期記憶の候補は最大10件を目安に抽出します。
- 属性・関係の候補は、通常の人物変更候補と同じく **適用 / 見送り** で承認します。承認された関係には `line://<room>/<message_key>` の根拠が付きます。属性の根拠は承認時の引用として HITL に残り、人物DBには保存しません。
- 長期記憶の候補はメモリ画面で承認します。保存先スコープは主張の種類で決まります。
  - 本人の性質・好み・約束 → `user`（本人の発言の根拠が必要）
  - 他者からの評価・依頼 → `user`（発言者名を含む帰属付きの主張）
  - 他者自身の性質・状況 → `person`
- `user` スコープの記憶は Copilot の `approved.md` に投影されますが、LINE の逐語引用は投影されません（`line://` の出所だけ残ります）。

### 期間を区切ってバンドル幅を切り替える

既存のバンドルを残したまま、途中から期間幅を変えて続きを処理できます。

```bash
# 1〜5月は1か月バンドルで候補・記憶を完了する
uv run -m obsidian_ai_hub.line.cli inventory --all-rooms --months 1 --until 2026-05-31

# 6月以降は3か月バンドルで処理する
uv run -m obsidian_ai_hub.line.cli inventory --all-rooms --months 3 --since 2026-06-01
```

- 1つ目のコマンドは、すでに候補抽出が終わっているバンドルをLLMに再投入せず、残りの候補と記憶を処理します。
- 2つ目のコマンドは6〜8月、9〜11月、12〜2月…の3か月バンドルを作ります。進行中の期間は完了後に処理されます。
- `--months` が処理対象の幅を絞るため、1つ目の1か月バンドルと2つ目の3か月バンドルが混ざって再処理されることはありません。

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

- id: line_inventory_monthly
  enabled: true
  schedule:
    type: monthly
    day: 1
    hour: 5
    minute: 0
  command: 'uv --directory /path/to/obsidian-ai-hub run -m obsidian_ai_hub.line.cli inventory --all-rooms'
```

line-bridge の `daily` 自体の失敗も監視できます。`line_export_retry` が一時的な失敗を同じ時間帯の35分後に1回だけ再実行し、`line_export_watchdog` が「再実行しても失敗」「権限などの要対処エラー」「48時間成功なし」のときだけ通知します。`daily.sh` は `--scheduled` 付きで動き、在席・音声再生・動画や会議・ロック中は実行を見送ります（見送りは失敗ではないので通知しません）。

```yaml
- id: line_export_retry
  enabled: true
  schedule:
    type: daily
    minute: 20
    hour: 13,18
  command: bash /path/to/line-bridge/bin/daily-if-needed.sh

- id: line_export_watchdog
  enabled: true
  schedule:
    type: hourly
    minute: 10
  command: 'uv --directory /path/to/obsidian-ai-hub run -m obsidian_ai_hub.line.export_watchdog'
```

棚卸しと候補レビューは量が大きいため、最初は人物または部屋を指定して手動で実行することを推奨します。定期実行する場合は `inventory --all-rooms` で、確定人物がいる全部屋をまとめて処理できます。既定では完了した月だけを処理するため、毎月 1 回実行すれば前月分が追加されます。期間幅を変更している場合は、ジョブのコマンドにも `--months` と `--since` を指定してください。
