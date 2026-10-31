# エージェント応答の音声読み上げ（TTS）仕様

Status: Accepted（v1 実装済み）。決定の記録は [ADR](adr/local-tts-architecture.md)。
関連: [不可逆変更の設計・実装品質ガイド](../development-quality-playbook.md)、[画像生成ロードマップ](../image-generation/roadmap.md)

## 1. 目的と非目的

### 目的

- エージェント会話のアシスタントメッセージを、**メッセージ単位のボタン**からローカル音声合成で再生する。
- 「読むのが面倒なとき」に1クリックで聴ける状態を、Mac 上の Web UI で提供する。
- 将来の iPhone・通知経路への拡張に耐える入口にする（認証は既存 Bearer に一本化し、内部は「テキスト → 読み上げ用テキスト → 音声」に分離する）。

### 非目的（v1 で作らないもの）

- 再生位置の記憶・レジューム・シーク・スクラブバー
- 音声入力（STT）、音声による割り込み発話、多話者会話
- クラウド TTS（OpenAI / Gemini 等）— ローカル実行を前提とする
- 感情・スタイル制御のチューニング、声のクローン作成 UI
- 生成音声のギャラリー閲覧、共有、`generated_media` への登録
- 自動読み上げ（新着メッセージを勝手に喋る）、通知音としての配信（Phase 2）

## 2. 決定の要約

| 決定 | 内容 |
| --- | --- |
| 経路 | ブラウザ → Web アプリ（BFF）→ ローカル TTS サーバー。ブラウザから TTS サーバーへ直結しない |
| エンジン | `mlx-audio` を常駐プロセスとして動かす。既定は Kokoro-82M、Irodori-TTS は設定で切替 |
| ストリーミング | する。文（セグメント）単位で鳴り始める |
| 再生単位 | メッセージ単位のボタン。**常に頭から**（途中停止しても次は頭から） |
| 速度 | **再生時**の `playbackRate`。生成は常に 1.0x（キャッシュを速度ごとに分裂させない） |
| キャッシュ | 専用領域。`generated_media` に混ぜない。**完成品のみ**を書き込み、途中停止では残さない |
| 読み上げ対象 | 全文。Markdown を「読み上げ用テキスト」に正規化してから合成する |
| 失敗時 | 事前ヘルスチェックをしない。押下後、最初のチャンクまでのタイムアウトで初めて失敗が分かる |
| 起動形態 | 常駐（LaunchAgent 4本目）。都度起動しない |

### この決定の根拠（要約）

- **BFF にする理由**: iPhone と通知に広げる前提では、認証境界を1つに保ち、正規化とキャッシュをサーバー側に集約したい。ブラウザ直結はポートと CORS とトークンの管理を二重にする。
- **速度を再生側にする理由**: `speed` は生成パラメータなので、生成時に掛けるとキャッシュキーが速度ごとに分裂し、再生中の変更もできなくなる。
- **途中再開を捨てる理由**: 部分音声の再利用と位置同期が必要になり、ストリーミングとの整合が難しくなる。得られる体験に対して複雑さが見合わない。
- **キャッシュを分ける理由**: `generated_media` は画廊表示と削除ポリシー（親連動削除）を持ち、TTS の中間生成物を混ぜると一覧と保持方針が濁る。

## 3. 構成

```
ブラウザ (AgentMessageList)
  │  POST /api/v1/agent-sessions/{session_id}/messages/{message_id}/speech
  │  Authorization: Bearer <token>            （fetch + ReadableStream、<audio src> は使わない）
  ▼
Web アプリ (FastAPI, port 8765)
  │  ・message の所在と role を DB で検証
  │  ・Markdown → 読み上げ用テキスト（正規化 v1）
  │  ・キャッシュ照会 / 書込み（完成時のみ）
  ▼
mlx_audio.server (port 8768, 127.0.0.1 のみ)
  │  POST /v1/audio/speech  {model, input, voice, lang_code, stream: true}
  ▼
Kokoro-82M（既定） / Irodori-TTS（stream 非対応）
```

- TTS サーバーは**認証を持たない**ため、`127.0.0.1` バインドを必須とし、tailnet・公開 URL・リバースプロキシの背後に置かない。
- アプリ側のプロセスに `mlx` を読み込まない（`mlx-audio` は uv tool の別 venv / python3.11、アプリは 3.12 で torch を pin している）。プロセス分離は依存衝突を避けるための選択でもある。

## 4. 操作シナリオ契約

不可逆操作は「**アプリ外ファイル書込み（キャッシュ）**」と「**LaunchAgent 登録（システム状態の変更）**」の2つ。

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 再生要求 | ブラウザが `session_id` + `message_id` を送る。本文の正本は `agent_messages.content` | `message_id` (`amsg_*`) | なし | web の TTS service | 未知 ID / session 不一致は 404、role が assistant でなければ 400 | なし |
| 正規化 | DB の `content`（Markdown） | 正規化テキスト + `norm_version` | なし（メモリ） | 合成 | 正規化結果が空なら 409。上限超過は打ち切り注記を付けて続行 | なし |
| キャッシュ照会 | `sha256(norm_version\|engine\|voice\|1.0\|text)` | キャッシュキー（hex） | 既存ファイル | 応答 | 読めない/壊れている場合は削除して miss 扱い | なし |
| 合成 | 正規化テキスト + サーバー設定（engine / voice） | なし | 一時ファイル | 応答ストリーム | 初回チャンクが `first_chunk_timeout` を超えたら 504、上流 5xx は 502 | なし |
| 応答 | 上流チャンク | `X-TTS-Cache: hit\|miss` | なし | ブラウザ | クライアント切断で上流もキャンセルし、一時ファイルを削除 | なし |
| キャッシュ確定 | 完成した音声 | キャッシュキー | `<cache_dir>/<xx>/<hash>.mp3` | 次回の照会 | 完成前に落ちたら rename しない（部分ファイルは残さない） | **アプリ外ファイル書込み** |
| 上限超過 | キャッシュ総量 | mtime | 古い順に削除 | — | 削除失敗はログのみ（要求は成功させる） | **アプリ外ファイル削除** |

- 値の正本は DB の `content` であり、クライアントから本文を受け取らない（表示用文字列を識別子にしない）。
- キャッシュキーに `norm_version` を含める。正規化ルールを変えたときに古い音声がヒットし続けるのを防ぐ。
- 部分音声は永続化しない。途中停止・切断・タイムアウトのいずれでもキャッシュに残らない。

## 5. API

### 5.1 メッセージ音声（v1）

```
POST /api/v1/agent-sessions/{session_id}/messages/{message_id}/speech
Authorization: Bearer <token>
Content-Type: application/json

{}   # 本文はリクエストで受け取らない
```

- 応答: `200 audio/mpeg`（chunked）、`Cache-Control: no-store`、`X-TTS-Cache: hit|miss`、`X-TTS-Norm-Version: v1`
- リクエストボディは空オブジェクトのみ。**engine / voice / speed はクライアントから指定できない**（設定の正本はサーバー側。指定を許すとキャッシュが分裂し、任意パラメータの入口になる）。
- エラー:

| 状況 | status | detail |
| --- | --- | --- |
| message が存在しない / session に属さない | 404 | `message not found` |
| role が `assistant` でない | 400 | `only assistant messages can be spoken` |
| 正規化結果が空 | 409 | `no speakable text` |
| 上流 TTS が接続不可・5xx | 502 | `tts engine unavailable` |
| 初回チャンクがタイムアウト | 504 | `tts engine timed out` |
| TTS 機能が無効 | 503 | `tts is disabled` |

- `session_id` をパスに含めるのは、`message_id` 単独で他セッションの本文を引けないようにするため。実装は `agents.store.get_message()` の結果で `session_id` と `role` を照合する。

### 5.2 テキスト音声（Phase 2・予約）

```
POST /api/v1/tts/speech   {"text": "..."}
```

通知・iPhone から使う入口。v1 では実装しないが、**内部 service をこの形で切れるようにしておく**（`synthesize(text) -> chunks` と `message_id → text` を分離する）。ここを分けないと、通知対応時に入口を作り直すことになる。

## 6. 読み上げ用テキストの正規化（v1）

サーバー側で行う。フロントは Markdown をそのまま送らない。

| 対象 | 変換 |
| --- | --- |
| 見出し `#`〜`######` | 記号を除去し、前後に句点を補う |
| 強調 `**` `*` `_` `~~` | 記号のみ除去（内容は読む） |
| インラインコード `` `x` `` | 記号のみ除去（内容は読む） |
| コードフェンス ``` | 「（コードを省略します）」に置換 |
| 表（GFM） | 「（表を省略します）」に置換 |
| リンク `[t](url)` | リンクテキストのみ。URL は読まない |
| 裸の URL | 除去 |
| 画像 | alt があれば alt、なければ除去 |
| 箇条書き記号・番号 | 除去 |
| 絵文字 | 除去 |
| HTML タグ | 除去 |
| 連続する空白・改行 | 文境界で改行1つに正規化 |

- **文単位で改行を入れる**のが要点。Kokoro の `generate()` は `split_pattern=r"\n+"` でセグメント分割するため、文ごとに改行しておくと「文が揃った時点で鳴り始める」動作にそのまま一致する。
- 正規化後に本文が空なら 409。コードブロックや表だけの応答は「省略します」の注記しか残らないため、同じく 409 とする（注記だけを読み上げても意味がない）。
- 文字数上限（既定 12,000 字）を超えた場合は先頭で打ち切り、「（以下省略）」を末尾に付ける。押下してから失敗させるより、聴ける部分を返す。
- 正規化ルールはバージョン `v1` としてキャッシュキーに含める。ルール変更時は `v2` に上げる。

## 7. 音声合成

| 項目 | 値 |
| --- | --- |
| 上流 | `http://127.0.0.1:8768/v1/audio/speech` |
| `stream` | `true`（`streaming_interval` は上流既定 2.0 秒） |
| `speed` | 常に `1.0` |
| `response_format` | `mp3` |
| Kokoro | `model`: `mlx-community/Kokoro-82M-bf16`、`lang_code`: `j`、`voice`: 設定値 |
| Irodori | `model`: `Aratako/Irodori-TTS-v4.1-Small`、`ref_audio` / `ref_text`: 設定値 |

- **`lang_code` と `voice` は必ず明示する**。上流の既定は `lang_code="a"`（米語）・`voice="af_heart"`（英語音声）で、指定しないと日本語テキストを英語音声で読む。
- Kokoro の日本語 voice pack は `jf_alpha` / `jf_gongitsune` / `jf_nezumi` / `jf_tebukuro` / `jm_kumo`。既定は `jf_alpha`（`tts.kokoro_voice` で変更できる）。
- **Irodori-TTS は `stream=True` で `NotImplementedError` を投げる**（mlx-audio 0.5.9 時点）。Irodori を選んだ場合は「全文生成 → 一括返却」に落とす。この差は engine ごとの capability として service 内部で吸収し、API の形は変えない（再生UXのうち「途中停止」はどちらでも効くが、鳴り始めは遅くなる）。
- 上流のモデルはプロセス内でキャッシュされ、複数モデルを同時にウォーム保持できる。起動直後の初回押下はモデルロード分だけ遅い。LaunchAgent 起動後に `POST /v1/models` で既定モデルを温めておく（任意・失敗しても要求は通す）。

## 8. キャッシュ

| 項目 | 内容 |
| --- | --- |
| 置き場 | `tts.cache_dir`（既定 `~/.config/obsidian-ai-hub/tts-cache`）。テスト時は `TEST_WORKSPACE` 配下 |
| キー | `sha256(f"{norm_version}|{engine}|{voice}|1.0|{正規化テキスト}")` |
| パス | `<cache_dir>/<hash 先頭2文字>/<hash>.mp3` |
| 書込み | 同ディレクトリの一時ファイルに書き、完成時に `os.replace`。完成しなければ何も残らない |
| 読出し | ヒット時は mtime を更新（LRU の基準）してからストリーム返却 |
| 上限 | `tts.cache_max_bytes`（既定 1 GiB = 1073741824）。超過時は mtime の古い順に 90% まで削除 |
| パス検証 | `media/store.py` の containment 検証（絶対パス・`..`・NUL・symlink 脱出の拒否）を**共通関数に切り出して再利用する**。コピーしない |
| DB | **スキーマ変更なし。**索引テーブルは作らない（ファイル名と mtime で足りる） |

`generated_media` は使わない。画廊・親連動削除・保持ポリシーの対象外に置く。

## 9. 再生（フロントエンド）

### 配置

- `AgentMessageList` のアシスタントメッセージで、`CopyMessageButton` の隣に `PlayMessageButton` を置く。
- ユーザーメッセージには出さない。

### 状態と規則

| 項目 | 規則 |
| --- | --- |
| 同時再生 | 常に1本。別メッセージの再生ボタンを押すと、前の取得を `AbortController` で中断してから開始 |
| 停止 | 再生中に押すと停止。取得も中断する |
| 画面遷移 | コンポーネントの unmount で停止・中断 |
| 開始位置 | 常に頭から（再開しない） |
| 接続中表示 | 最初のチャンクが届くまでスピナー。`first_chunk_timeout`（既定 10 秒）超過でエラー表示 |
| 進捗 | 出さない（シークできないバーは置かない） |
| 速度 | `playbackRate` を 1.0 / 1.25 / 1.5 / 1.75 / 2.0 で切替。`preservesPitch` は有効のまま。既定は 1.5、`localStorage` に保存（`agent-tts-playback-rate`） |
| 速度の置き場 | `/settings` のエージェント節に既定値のセレクト。再生中は再生ボタン横に現在速度の小さなチップを出し、押すと次の段階へ巡回 |
| エラー表示 | ボタン横に短い文言。再試行は同じボタンをもう一度押す（専用のリトライ UI は作らない） |

### 再生方式

- `<audio src>` は使えない（Bearer を付けられない）。`fetch` でトークン付きのストリームを取り、**MediaSource Extensions（`audio/mpeg`）** に順次 `appendBuffer` する。
- Safari / Chrome ともに MSE の `audio/mpeg` に対応する。mp3 はフレーム連結可能なので、セグメント単位で受けた音声をそのまま繋げられる。
- セグメント境界に微小なクリックが出る場合は、Web Audio API でセグメント単位にデコードしてスケジュール再生する方式へ切り替える（**未決**。実機で耳で判断する）。
- 共有の再生コントローラはモジュールレベルの単一インスタンスにする（メッセージ間の排他を props 経由にしない）。

## 10. 設定

`config/config.yml` に `tts:` 節を追加する（`config.py` で `TTS_*` として解決、`.env` の同名環境変数で上書き）。`config/config.example.yml` にも追記する。

```yaml
tts:
  enabled: true
  base_url: http://127.0.0.1:8768
  engine: kokoro            # kokoro | irodori
  kokoro_voice: jf_alpha
  irodori_ref_audio: null   # 参照音声のパス（irodori 使用時）
  irodori_ref_text: null
  cache_dir: ~/.config/obsidian-ai-hub/tts-cache
  cache_max_bytes: 2147483648
  first_chunk_timeout_seconds: 10
  request_timeout_seconds: 120
  max_chars: 12000
```

## 11. 運用

- LaunchAgent を1本追加する（`jp.shipweb.obsidian-ai-hub.tts.plist`、ログは `/tmp/obsidian_tts.log`）。`make install-all` / `make restart` の対象に含める。
- 実行コマンドは `~/.local/share/uv/tools/mlx-audio/bin/mlx_audio.server --host 127.0.0.1 --port 8768`。
- 初回セットアップは `make setup-tts`（`scripts/setup_tts_engine.sh`）。uv tool の venv に `mlx-audio[server]`、`misaki[ja]`、UniDic 辞書（約 530 MB）を入れる。ここを省くとサーバーは起動時または初回合成時に `ModuleNotFoundError` / `Failed initializing MeCab` で落ちる。
- `make status-tts` / `make errorlogs-tts` 相当を用意する（`tail -f` ではなく読み切りで確認できる形）。
- TTS が落ちていても Web アプリは起動し、押下時に 502 を返す。アプリの起動順序に依存させない。

## 12. テスト方針

- **バックエンド結合テスト**（`tests/test_tts_normalize.py` / `tests/test_tts_cache.py` / `tests/test_tts_api.py`。fake 上流）:
  1. assistant メッセージ → 正規化 → キャッシュ miss → 上流呼び出し → 完成 → キャッシュに1件だけ残る
  2. 同じメッセージの2回目 → 上流を呼ばず `X-TTS-Cache: hit`
  3. user メッセージ / 未知 message_id / 他セッションの message_id → 400・404、上流呼び出しなし
  4. コードブロックのみの本文 → 409、上流呼び出しなし
  5. 上流が初回チャンク前に無応答 → 504、キャッシュに何も残らない
  6. クライアント切断 → 上流キャンセル、キャッシュに何も残らない
  7. 正規化ルール版を変えるとキャッシュが miss になる
  8. 上限超過で古いファイルだけが消える
- **フロントエンド単体テスト**（`frontend/src/features/agents/messageSpeech.test.ts`）: 再生→停止、別メッセージへの切替で前が中断される、unmount で停止、エラー時に状態が戻る、速度の保存。文言は検証しない。
- **手動確認**: Mac の Safari と Chrome で、コードと表を含む長い応答を1件。鳴り始め・停止・速度変更・画面遷移。
- ブラウザ E2E は追加しない（既存方針）。

## 13. 実装順

1. 設定（`tts:` 節、`TTS_*`、テスト時の隔離パス）
2. 正規化（純関数、`norm_version`、単体テスト）
3. キャッシュ（キー、原子的書込み、LRU、containment 共通化）
4. 上流クライアント（fake 差し替え可能な境界、タイムアウト、切断伝播）
5. API（role/session 検証 → 正規化 → キャッシュ → 上流）と結合テスト
6. LaunchAgent（4本目）と Makefile
7. フロント（再生コントローラ → ボタン → 速度 → 設定画面）
8. `user-guide/docs/` の更新（読み上げの使い方・速度設定・キャッシュの場所）

## 14. 未決事項

- セグメント境界のクリックが耳で問題になるか（問題なら Web Audio の逐次デコードへ切り替える）
- キャッシュ上限 1 GiB が実運用に足りるか（長文を聴くほど1件あたり数 MB 増える）
- Irodori-TTS を比較対象として残すか（stream 非対応のため全文モードになる）
- 通知・iPhone からの利用（Phase 2。`tts/speech` のテキスト入口を足す）

## 15. ADR 候補

- ローカル TTS を mlx-audio 常駐 + BFF 経由にする（別 venv・別 Python で依存を分離し、認証を既存 Bearer に一本化する）
- 音声キャッシュを `generated_media` から分離する（画廊と削除ポリシーに混ぜない）
- 速度は再生時・キャッシュは完成品のみ・途中再開しない（ストリーミングとの整合を優先する）
