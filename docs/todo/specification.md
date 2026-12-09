# ToDo（期限なしタスク）仕様

## 1. 目的と分類

期限のないタスクを Obsidian の1ページで管理し、AI Hub の Web フロントからも
直接チェック・追加・編集・削除・セクション移動ができるようにする。

役割分担は次の3区分を維持する。

| 区分 | 正本 | 使いどころ |
|---|---|---|
| 予定 | Apple Calendar | 日時が決まった実行事項 |
| リマインダー | Apple Reminders | 期限が決まった実行事項 |
| ToDo | Obsidian Markdown（config 指定、既定 `moc/ToDo.md`） | 期限がなく、まだ考える段階の事項 |

## 2. 正本の方針（確定）

- **Markdown を唯一の正本とする。DB にタスクを保存しない。**
- DB は将来必要になった場合でも、Markdown から再構築できる派生キャッシュに限る。
- API は毎回 Markdown を再読込し、書き込みは対象行の外科的編集で原子的に行う。
- 対象外の行（導入文、`メモ` セクション、リンク、サブ箇条書き）はバイト列のま
  ま保持し、再フォーマットしない。

DB 正本にしなかった理由は `ai_wiki/10-Decisions-Architecture.md` の
「ToDo の正本を Obsidian Markdown にする」に記録する。要点は、Obsidian での自由
編集・リンク付与・モバイル編集と二重管理の競合が、数十件規模のタスクに対して過剰
なコストになるためである。

## 3. 対象ファイルとセクション判定（確定）

対象ファイルは設定で変更できる（クライアントからは指定できない）。

```yaml
# config.yml
todo:
  vault_id: main          # 省略時は primary Vault
  path: moc/ToDo.md       # 省略時は moc/ToDo.md
```

- `utils/config.py` が `todo.vault_id` / `todo.path` を読み、検証する。既定値は
  `vault_id` 省略時 primary Vault、`path` 省略時 `moc/ToDo.md`。
- 検証（Vault Registry と同じ起動時検証に乗せる）: `todo` 節が辞書であること、
  `vault_id` が Registry に存在すること、`path` が Vault 相対の `.md` で絶対パス・
  `..` を含まないこと。不正な場合は起動時に失敗させる（黙って既定へ戻さない）。
- サービス層は設定解決済みの（vault_id, 相対パス）1組だけを対象とし、リクエスト
  からパス・Vault を受け取らない（下記6の認可境界に沿う）。GET 応答には表示用に
  設定中の相対パスを含める。
- テスト環境では既存のサンドボックス Vault Registry が使われるため、既定パスでも
  隔離される。テストからパスを差し替えたい場合は config モジュールの属性を
  monkeypatch する（サービスは import 時に値を束縛しない）。
- セクションは `## 見出し` で区切る。判定は見出し文字列の部分一致による（セクション
  名の完全一致や絵文字は固定しない）。

| 判定 | 条件 | 扱い |
|---|---|---|
| 完了セクション | 見出しに「完了」を含む | 完了済みタスクの置き場所（先頭のものを移動先にする） |
| 対象外セクション | 見出しに「メモ」を含む | タスクとして扱わない。本文はそのまま保持する |
| 未完了セクション | 上記以外 | 通常タスクの置き場所。ファイル順で先頭のものを「戻し先」にする |

- 「先頭セクション」は名前に依存せず、未完了セクションのうちファイル順で最初の
  ものを指す。セクションを追加・並べ替えた場合はその順序に従う。
- 完了セクションが無い状態で完了操作を行うと書き込まずにエラーにする（セクション
  の自動生成はしない）。未完了セクションが無い場合も同様。

## 4. タスク行の解釈

- タスク行: `- [ ] 本文` / `- [x] 本文`（既存の `*` 箇条書きも読む）。
- 空本文のチェック行（`- [ ]` のみ）はタスクとみなさず、通常操作では保持する。
  初回移行（8）でのみ除去する。
- アイテムブロック: タスク行に続く、空白で始まる行（インデントされたサブ項目等）は
  そのアイテムの一部として一緒に移動・削除する。
- 書き換える行と新規行だけ `- [ ]` / `- [x]` 形式に正規化する。未変更行の箇条書き
  記号（`*` 等）は書き換えない。

## 5. 操作シナリオ契約

操作は Vault ファイルへの外部書込みを伴い、削除は不可逆であるため、
`docs/development-quality-playbook.md` に従う。

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
|---|---|---|---|---|---|---|
| 表示 | Markdown（moc/ToDo.md） | `file_revision`（全体SHA-256）, `section_ordinal`, `item_id`（`section_ordinal:item_ordinal`） | なし | /todo 画面 | ファイル不存在は 404 | なし |
| 追加 | 未完了/完了セクション指定＋本文，`file_revision` | セクション序数 | セクション末尾へ1行追加 | /todo 画面（応答で再表示） | revision 不一致は 409（無書込み） | Vault への1行追加 |
| チェック（完了） | 対象アイテム＋`file_revision`＋`expected_text` | `item_id` | 元行を削除し完了セクション末尾へ `[x]` で移動 | /todo・Obsidian | revision/本文不一致は 409、完了セクションなしは 422（無書込み） | 行の移動（原文保持） |
| チェックを戻す | 完了セクションのアイテム | `item_id` | 先頭セクション末尾へ `[ ]` で移動 | /todo・Obsidian | 同上 | 行の移動 |
| 本文編集 | 対象アイテム＋新本文 | `item_id` | その行の本文だけ置換（チェック状態保持） | /todo・Obsidian | 不一致は 409（無書込み） | 行の上書き |
| セクション移動 | 対象アイテム＋移動先セクション序数 | `item_id`, 移動先序数 | 移動先末尾へ移動。完了セクションへは `[x]`、未完了へは `[ ]` に正規化 | /todo・Obsidian | 不一致は 409（無書込み） | 行の移動 |
| 削除 | 対象アイテム＋`file_revision`＋`expected_text` | `item_id` | その行（ブロックごと）を削除 | /todo・Obsidian | 不一致は 409（無書込み）。フロントは確認ダイアログ必須 | 行の削除（復元不可） |
| 再実行 | 同一リクエストの再送 | `file_revision` が旧値 | revision が変わっているため 409 で停止 | フロントは再取得して表示 | 二重適用しない | なし |

識別子に関する規則:

- 見出し文字列や本文は表示用ラベルであり、識別子にしない。識別子は序数ペア
  （`section_ordinal:item_ordinal`）とし、本文は楽観的競合検出用にだけ照合する。
- `file_revision` は読み取り時点のファイル全体の SHA-256。書き込み直前に再読込し
  て照合する。Obsidian 側で編集中だった場合は 409 となり、フロントは自動再試行
  せず再取得してユーザーに提示する。
- サーバー内の read-modify-write はプロセス内ロックで直列化する。

## 6. 認可境界

- 対象は config で解決した Vault の1ファイルのみ。パス・Vault はクライアントから
  受け取らない。設定変更はローカル管理者の操作であり、信頼境界は config.yml 本体
  と同一である。
- 書き込みは既存の `write_vault_file(actor="human")` を再利用する
  （`src/obsidian_ai_hub/web/services/vault.py`）。これは人間の Web 操作であり、
  汎用 AI 書込みの拒否規則には触れない。AI ツール公開は14の計画に従い、直接書込
  みツールを登録しない。

## 7. API

| メソッド | パス | 内容 |
|---|---|---|
| GET | `/api/v1/todo` | セクション（完了/未完了の別、件数）とアイテム、`file_revision` を返す |
| POST | `/api/v1/todo/items` | セクション末尾へ追加 |
| PATCH | `/api/v1/todo/items/{item_id}` | 本文編集 |
| POST | `/api/v1/todo/items/{item_id}/toggle` | チェック切替（完了⇔先頭セクションへ移動） |
| POST | `/api/v1/todo/items/{item_id}/move` | 別セクション末尾へ移動 |
| POST | `/api/v1/todo/items/{item_id}/delete` | 削除（`file_revision` と `expected_text` を body で受ける。DELETE の body は中継に消されることがあるため POST とする） |

- いずれも Bearer 認証必須（既存 `require_bearer_token`）。
- 変更系の応答は新しい全体像（GET と同形）と新しい `file_revision`。
- エラー: 対象なし 404、revision/本文不一致 409、完了・未完了セクション不存在 422、
  空行・改行を含む本文 422。

## 8. 初回移行（確定）

実装完了後、運用で一度だけ実施する。

1. 実行前に現行ファイルを `~/.config/obsidian-ai-hub/backups/` へ退避し、件数を記録する。
2. 未完了セクション内の `[x]` 行を、出現順に完了セクション末尾へ寄せる。
3. 空のチェック行を除去する。
4. 移行前後のタスク総数（空行を除く）が一致すること、完了セクション内がすべて
   `[x]` であることを検証してから差し替える。検証に失敗したら書込みを中止する。

移行はコードの通常動作には含めず、隔離サンドボックス
（`make opcheck-start`）で検証してから本番ファイルに適用する。

## 9. フロントエンド（確定）

- 配置: 独立ページ `/todo`、ナビに「ToDo」をプランナー付近へ追加。
- セクションはアコーディオン表示。未完了セクションは開き、完了セクションは既定で
  閉じる（Markdown 側は通常の `##` 見出しのまま。`<details>` は入れない）。
- 各セクションに件数と追加フォーム（フロント全体の主要アクション色
  `bg-blue-600`）、各行にチェックボックス・編集・移動先セクション選択・削除を置く。
  削除（単体）は `bg-rose-800` とし、確認ダイアログを必須とする。
- 変更成功後は応答の最新状態で再描画する。409 の場合は再取得して競合を提示し、
  勝手に再送しない。
- ページ全体 `bg-slate-50`、カード `bg-white`、区切り `divide-y divide-slate-100`、
  角丸 `rounded`、操作要素に `cursor-pointer`（`frontend/AGENTS.md` に従う）。

## 10. モジュール構成

| 責務 | 配置 |
|---|---|
| 対象ファイルの config（`todo.vault_id` / `todo.path` と起動時検証） | `src/obsidian_ai_hub/utils/config.py`、`config/config.example.yml` |
| 純粋パース／行編集（セクション判定、ブロック移動、revision 計算） | `src/obsidian_ai_hub/todo/markdown.py` |
| read-modify-write、ロック、Vault 読書きの再利用 | `src/obsidian_ai_hub/web/services/todo.py` |
| HTTP 薄いルーター | `src/obsidian_ai_hub/web/routes/todo.py`（`web/api.py` へ登録） |
| 入出力スキーマ | `src/obsidian_ai_hub/web/schemas.py` の `Todo*` モデル |
| 画面 | `frontend/src/features/todo/TodoPage.tsx`、API クライアントは `frontend/src/api/client.ts`、ルートは `frontend/src/constants/routes.ts` |
| （将来）AI 読取・提案ツール | `agents/registry.py` への組み込み登録、`src/obsidian_ai_hub/todo/hitl.py`（14参照。初版には含めない） |

スキーママイグレーションは不要（DB テーブルを作らない）。

## 11. テスト方針

- パーサ単体: 完了/メモ判定、先頭セクションの動的解決、`-`/`*` 両対応、空行除外、
  インデントブロックの追随、対象外セクションの保全。
- バックエンド結合（縦断シナリオ）: 隔離 Vault 上のフィクスチャファイルに対し
  GET→追加→チェック（完了へ移動）→戻す（先頭へ移動）→編集→セクション移動→削除
  を通し、再読込結果が契約どおりであること。加えて revision 不一致・本文不一致・
  完了セクション不存在で無書込み停止すること。
- フロント単体: セクション描画、完了の既定閉じ、追加/チェック/削除確認の発呼、409
  時の再取得（ブラウザ E2E は追加しない。`AGENTS.md` の方針に従う）。
- 手動確認: サンドボックス（`make opcheck-start`、ポート 8767）で実画面と
  Obsidian 側の見え方を確認し、検証データは除去する。

## 12. ユーザーガイド

- 利用者向けの新画面と操作を追加するため、`user-guide/docs/` に ToDo ページを追記
  する（`README.md` には詳細を書かない）。

## 13. スコープ外

- セクション内の並べ替え（ドラッグ等）
- 完了日時の記録、繰り返し、優先度
- Planner 提案生成への接続、Apple への昇格導線（14のツール公開とは別）
- DB キャッシュ（必要になった時点で別設計）

## 14. 将来計画: ToDo 管理の AI ツール公開

将来、AI エージェントから ToDo を参照・変更提案できるようにする。公開方式は
既存の Apple 連携の前例（`calendar_create_proposal` / `reminder_create_proposal`）に
従い、**直接書込みツールは作らない**。汎用 AI の `main` Vault 書込み拒否
（`agents/registry.py` の境界、`check_ai_write_access`）を迂回しないことが前提である。

### Phase T1: 読取ツール（先行）

- `agents/registry.py` の `_BUILTIN_TOOL_DEFINITIONS` へ `todo_list` を追加する
  （登録は `resolve_tools()` の単一入口経由のみ。handler を直接公開しない）。
- 応答は構造化ビュー（セクション別アイテムと `item_id` / 本文 / チェック状態、
  および提案連携用の `file_revision`）。ファイル全文は返さず、対象外セクション
  （メモ）の本文も含めない。
- actor は `agent` として読み取り、設定中 Vault の `ai_access` が `none` の場合は
  拒否する。対象ファイルは設定（3）で解決し、ツール引数で Vault・パスを指定させない。
- エージェントのツール選択画面には既存のカタログから自動で現れるため、画面側の
  追加作業はない。

### Phase T2: 書込み提案ツール（HITL 経由）

- 追加・完了/戻し・本文編集の提案ツール（例: `todo_add_proposal`、
  `todo_complete_proposal`、`todo_edit_proposal`）を登録する。各ツールは Vault へ
  書かず、`src/obsidian_ai_hub/todo/hitl.py` の登録関数（`calendar/hitl.py` と同型）
  で HITL Run を作るだけとする。
  - handler 名: `todo.apply_approved_change`
  - 表示種別: `ToDo変更`
  - Run ID は操作種別＋対象 item_id＋expected_text＋revision のハッシュから決定的に
    生成し、完了済み Run は再登録しても初期化しない（カレンダー前例と同じ）。
- 承認後の handler は再読込して対象行を再検証する。revision が変わっていても
  item_id（序数ペア）と expected_text が一致すれば適用し、本文が変わっていたり
  対象が消えていたりすれば書き込まずに失敗として理由を残す（承認時の文脈と
  現在状態のずれを黙って適用しない）。
- 実行主体は承認済み操作として `internal`（設定で固定した1ファイルのみ）で書き、
  汎用 AI 書込み拒否はそのまま維持する。
- Task Agent からも使えるようにする場合は、Capability の既定ポリシーで
  `plan_required` を既定とし、既存の書込み系ツールと同じ扱いに合わせる（実装時に
  manifest 側の既定を確認する）。
- 削除とセクション移動は Phase T2 には含めない。削除は不可逆性が高く、画面からの
  人間操作で足りるため、必要性が具体化した時点で別途判断する。

### Phase T2 の契約テスト

- 提案ツールはファイルを変更しないこと（HITL 登録のみ）。
- 承認で1回だけ適用され、再実行・再登録で二重適用されないこと。
- revision/本文ドリフト時は無書込みで失敗し、その理由が Run に残ること。
- `ai_access=none` の Vault では読取ツールも提案ツールも拒否されること。
- Internal な固定ワークフロー（将来 Planner 文脈等）から読む場合は、registry を
  経由せず read-only なサービス関数を直接 import してよい（registry 冒頭の既存方針）。
