# エージェント応答の音声読み上げ（TTS）仕様

Status: Accepted（v1 実装済み、2026-10-31 に OpenAI 互換プロバイダを追加）。決定の記録は [ADR](adr/local-tts-architecture.md)。
関連: [不可逆変更の設計・実装品質ガイド](../development-quality-playbook.md)、[画像生成ロードマップ](../image-generation/roadmap.md)

## 1. 目的と非目的

### 目的

- エージェント会話のアシスタントメッセージを、**メッセージ単位のボタン**から音声合成で再生する。
- 「読むのが面倒なとき」に1クリックで聴ける状態を、Web UI で提供する。
- 音声合成の接続先を運用者が選べるようにする。既定はローカルの MLX、任意で OpenAI 互換プロバイダを使う。
- 将来の iPhone・通知経路への拡張に耐える入口にする（認証は既存 Bearer に一本化し、内部は「テキスト → 読み上げ用テキスト → 音声」に分離する）。

### 非目的（v1 で作らないもの）

- 再生位置の記憶・レジューム・シーク・スクラブバー
- 音声入力（STT）、音声による割り込み発話、多話者会話
- Web UI から TTS の接続先・API キーを編集する機能（接続先は YAML、キーは ENV の運用者設定）
- 複数プロバイダの同時利用・メッセージ単位のプロバイダ選択
- 感情・スタイル制御のチューニング、声のクローン作成 UI
- 生成音声のギャラリー閲覧、共有、`generated_media` への登録
- 自動読み上げ（新着メッセージを勝手に喋る）、通知音としての配信（Phase 2）

## 2. 決定の要約

| 決定 | 内容 |
| --- | --- |
| 経路 | ブラウザ → Web アプリ（BFF）→ 設定された TTS プロバイダ。ブラウザから TTS サーバーへ直結しない |
| プロバイダ | `mlx_audio`（既定、ローカル常駐）または `openai_compatible`（OpenAI 互換 API）。`tts.provider` で選ぶ |
| エンジン | `mlx_audio` のときは `mlx-audio` を常駐プロセスとして動かす。既定は Kokoro-82M、Irodori-TTS は設定で切替 |
| ストリーミング | する。文（セグメント）単位で鳴り始める |
| 再生単位 | メッセージ単位のボタン。**常に頭から**（途中停止しても次は頭から） |
| 速度 | **再生時**の `playbackRate`。生成は常に 1.0x（キャッシュを速度ごとに分裂させない） |
| キャッシュ | 専用領域。`generated_media` に混ぜない。**完成品のみ**を書き込み、途中停止では残さない |
| 読み上げ対象 | 全文。Markdown を「読み上げ用テキスト」に正規化してから合成する |
| 失敗時 | 事前ヘルスチェックをしない。押下後、最初のチャンクまでのタイムアウトで初めて失敗が分かる。自動リトライはしない |
| 起動形態 | `mlx_audio` を選ぶ場合のみ LaunchAgent で常駐させる（任意）。`openai_compatible` では不要 |

### この決定の根拠（要約）

- **BFF にする理由**: iPhone と通知に広げる前提では、認証境界を1つに保ち、正規化とキャッシュをサーバー側に集約したい。ブラウザ直結はポートと CORS とトークンの管理を二重にする。
- **速度を再生側にする理由**: `speed` は生成パラメータなので、生成時に掛けるとキャッシュキーが速度ごとに分裂し、再生中の変更もできなくなる。
- **途中再開を捨てる理由**: 部分音声の再利用と位置同期が必要になり、ストリーミングとの整合が難しくなる。得られる体験に対して複雑さが見合わない。
- **キャッシュを分ける理由**: `generated_media` は画廊表示と削除ポリシー（親連動削除）を持ち、TTS の中間生成物を混ぜると一覧と保持方針が濁る。
- **プロバイダを設定可能にする理由**: Mac の起動状態への依存を外したい運用と、外部の音声品質を使いたい運用の両方を、同じ BFF・キャッシュ・再生 UI で満たす。接続先を Web UI に出すと認証境界と設定の正本が増えるため、運用者設定に留める。
- **外部送信を既定にしない理由**: 既存利用者の本文が黙って外部へ出ないよう、`provider` がない設定は `mlx_audio` と解釈する。外部送信は `openai_compatible` を明示した場合だけ行う。

## 3. 構成

```
ブラウザ (AgentMessageList)
  │  POST /api/v1/agent-sessions/{session_id}/messages/{message_id}/speech
  │  Authorization: Bearer <token>            （fetch + ReadableStream、<audio src> は使わない）
  ▼
Web アプリ (FastAPI, port 8765)
  │  ・message の所在と role を DB で検証
  │  ・Markdown → 読み上げ用テキスト（正規化 v1）
  │  ・provider / base_url / model / voice を解決し、キャッシュ識別子を作る
  │  ・キャッシュ照会 / 書込み（完成時のみ）
  ▼
provider = mlx_audio（既定）                         provider = openai_compatible
  │  POST {base_url}/v1/audio/speech                    │  POST {base_url}/audio/speech
  │  {model, input, voice, lang_code, stream: true}     │  {model, input, voice, response_format: mp3}
  │  認証なし                                           │  任意の Authorization: Bearer（TTS_API_KEY）
  ▼                                                     ▼
Kokoro-82M / Irodori-TTS                         OpenAI 互換 TTS サーバー
```

- `mlx_audio` の TTS サーバーは**認証を持たない**ため、`127.0.0.1` バインドを必須とし、tailnet・公開 URL・リバースプロキシの背後に置かない。
- `openai_compatible` では `base_url` を `/v1` まで指定し、アプリが `/audio/speech` を付与する。リモートは HTTPS、ローカルの認証なし互換サーバーは loopback HTTP を許可する。
- `openai_compatible` を選ぶと、正規化済みの本文が接続先へ送られる。API キーは ENV の `TTS_API_KEY` のみで設定する。
- アプリ側のプロセスに `mlx` を読み込まない（`mlx-audio` は uv tool の別 venv / python3.11、アプリは 3.12 で torch を pin している）。プロセス分離は依存衝突を避けるための選択でもある。

## 4. 操作シナリオ契約

不可逆操作は「**アプリ外ファイル書込み（キャッシュ）**」「**アプリ外ファイル削除（LRU）**」「**外部プロバイダへの本文送信**」「**LaunchAgent 登録（MLX 選択時のみ、システム状態の変更）**」である。

| 段階 | 正本・入力 | 機械可読な識別子 | 永続化 | 停止・失敗時 | 外部操作 |
| --- | --- | --- | --- | --- | --- |
| 要求・正規化 | ブラウザが `session_id` + `message_id` を送る。本文の正本は `agent_messages.content` | `message_id` (`amsg_*`)、`NORM_VERSION` + テキスト | なし（メモリ） | 未知 ID / session 不一致は 404、role が assistant でなければ 400、正規化結果が空なら 409。この段階では送信しない | なし |
| プロバイダ解決 | サーバー設定の provider・base URL・model・voice、ENV のキー | `EngineIdentity`（provider / endpoint / engine / model / voice / settings。秘密を含まない） | なし | 未知 provider・不正 URL（非 loopback HTTP、資格情報入り、不正 scheme）は 503。外部送信しない | なし |
| キャッシュ照会 | `sha256(norm_version\|provider\|endpoint\|engine\|model\|voice\|settings\|1.0\|text)` | キャッシュキー（hex） | 既存ファイル | 読めない/壊れている場合は削除して miss 扱い。**hit なら上流へ送らない** | なし |
| 合成 | 正規化テキスト + `EngineIdentity` | なし | 一時ファイル | 最初のセグメントの初回チャンクが締切（ストリーミングは `first_chunk_timeout`、非ストリーミングは `request_timeout`）を超えたら 504、接続不能・4xx/5xx・リダイレクトは 502。応答開始後の失敗は本文を正常終了する。自動リトライしない | `openai_compatible` では正規化済み本文を `POST {base_url}/audio/speech` へ送信 |
| 応答 | 上流チャンク | `X-TTS-Cache: hit\|miss` | なし | クライアント切断で上流もキャンセルし、一時ファイルを削除 | なし |
| 確定 | 完成した音声 | キャッシュキー | `<cache_dir>/<xx>/<hash>.mp3` | 完成前に落ちたら rename しない（部分ファイルは残さない） | **アプリ外ファイル書込み** |
| 上限超過 | キャッシュ総量 | mtime | 古い順に削除 | 削除失敗はログのみ（要求は成功させる） | **アプリ外ファイル削除** |

- 値の正本は DB の `content` であり、クライアントから本文を受け取らない（表示用文字列を識別子にしない）。
- キャッシュキーに `norm_version` を含める。正規化ルールを変えたときに古い音声がヒットし続けるのを防ぐ。
- キャッシュキーにプロバイダ境界（provider / endpoint / model / voice / provider 固有設定）を含める。同じ model / voice 名でも別事業者・別サーバーの音声を取り違えない。
- `TTS_API_KEY` はキー・ログ・エラー本文に含めない。キーを変えてもキャッシュは変わらない。
- 部分音声は永続化しない。途中停止・切断・タイムアウト・上流エラーのいずれでもキャッシュに残らない。
- 外部送信は自動リトライしない。TTS は従量課金されうるため、失敗時に裏で重複送信しない。

## 5. API

### 5.1 メッセージ音声（v1）

```
POST /api/v1/agent-sessions/{session_id}/messages/{message_id}/speech
Authorization: Bearer <token>
Content-Type: application/json

{}   # 本文はリクエストで受け取らない
```

- 応答: `200 audio/mpeg`（chunked）、`Cache-Control: no-store`、`X-TTS-Cache: hit|miss`、
  `X-TTS-Norm-Version: v1`、`X-TTS-Segment-Version: v1`
- 本文は**文単位のセグメントに分割**して合成し、順に連結して返す。キャッシュはセグメント単位で、
  `X-TTS-Cache: hit` は全セグメントがヒットしたときだけ。miss でも既存セグメントは再合成しない，
  上流エラーは最初のセグメントの最初のチャンクまでに 5xx へマップし、途中セグメントの失敗は
  そこで本文を打ち切る（クライアントは受信済みまで再生できる）。
- リクエストボディは空オブジェクトのみ。**engine / voice / speed はクライアントから指定できない**（設定の正本はサーバー側。指定を許すとキャッシュが分裂し、任意パラメータの入口になる）。
- エラー:

| 状況 | status | detail |
| --- | --- | --- |
| message が存在しない / session に属さない | 404 | `message not found` |
| role が `assistant` でない | 400 | `only assistant messages can be spoken` |
| 正規化結果が空 | 409 | `no speakable text` |
| 上流 TTS が接続不可・4xx/5xx・リダイレクト | 502 | `tts engine unavailable` |
| 初回チャンクがタイムアウト | 504 | `tts engine timed out` |
| TTS 機能が無効 | 503 | `tts is disabled` |
| provider が未知 / base_url が不正 | 503 | `tts provider is not configured` |

- `session_id` をパスに含めるのは、`message_id` 単独で他セッションの本文を引けないようにするため。実装は `agents.store.get_message()` の結果で `session_id` と `role` を照合する。
- `GET /api/v1/tts/status` は `enabled`・`provider`・`norm_version`・`segment_version`・`max_chars` を返す。
  `provider` は秘密でも接続先でもなく、設定名だけである。

### 5.2 テキスト音声

```
POST /api/v1/tts/speech   {"text": "..."}
Authorization: Bearer <token>
```

逐次再生・通知・将来の iPhone 経路のための入口。**メッセージに紐づかない合成専用**で、
本文を保存も参照もしない。メッセージの読み上げ（本文の正本はDB）とは入口を分けたままにする。

- 入力はプレーンテキスト。サーバーが正規化・セグメント分割・キャッシュキーを決める
  （クライアントは「今送ってよい候補」を決めるだけ）。同じセグメントはメッセージ再生と同じ
  キャッシュを共有する。
- 応答は `audio/mpeg`（chunked）。ヘッダは 5.1 と同じ。1回の応答に複数セグメントを含めてもよい。
- 空文字・空白のみは 400 `text must not be empty`。正規化後に読める本文が無い場合は 409
  `no speakable text`。生の文字数が `tts.max_chars` を超える場合は 413 `text exceeds the limit`。
- 文字数上限・provider 設定・エンジンエラーの扱いは 5.1 と同じ。自動リトライはしない。

P3（文単位の逐次再生）のクライアントは、文が揃った候補をこの入口へ送り、返ってきた音声を
既存プレイヤーへ順に追記する。計画は [ストリーミング音声I/O ロードマップ](../voice/roadmap.md) /
[ADR](../voice/adr/progressive-voice-io.md) を正とする。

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
- 正規化結果の**1行が1セグメント**（`split_segments()`）。1セグメントは最大 `MAX_SEGMENT_CHARS`（200字）で、
  文境界で分割し、長すぎる文は読点・空白・200字の順で強制分割する。
- セグメント境界の契約は `SEGMENT_VERSION` としてキャッシュキーに含める。分割規則を変えたら上げる。
- 正規化後に本文が空なら 409。コードブロックや表だけの応答は「省略します」の注記しか残らないため、同じく 409 とする（注記だけを読み上げても意味がない）。
- 文字数上限（既定 12,000 字）を超えた場合は先頭で打ち切り、「（以下省略）」を末尾に付ける。押下してから失敗させるより、聴ける部分を返す。
- 正規化ルールはバージョン `v1` としてキャッシュキーに含める。ルール変更時は `v2` に上げる。

## 7. 音声合成

### 7.1 プロバイダ解決と事前検証

- `tts.provider` は `mlx_audio`（既定）または `openai_compatible`。未設定は `mlx_audio` として扱う。
- `base_url` は http(s) のみ。**非 loopback の HTTP**、**資格情報を含む URL**、不正な URL、未知プロバイダは外部送信前に棄却し、API では 503 を返す。
- リダイレクトは追従しない。接続先は設定された URL が直接応答することを前提とする。
- API キーは `TTS_API_KEY`（ENV のみ）から読み、`openai_compatible` のときだけ `Authorization: Bearer <key>` を付ける。未設定ならヘッダを送らない（ローカルの認証なし互換サーバー向け）。

### 7.2 `mlx_audio`（既定）

| 項目 | 値 |
| --- | --- |
| 上流 | `{base_url}/v1/audio/speech`（既定 `http://127.0.0.1:8768`） |
| `stream` | `true`（`streaming_interval` は上流既定 2.0 秒） |
| `speed` | 常に `1.0` |
| `response_format` | `mp3` |
| Kokoro | `model`: `mlx-community/Kokoro-82M-bf16`、`lang_code`: `j`、`voice`: 設定値 |
| Irodori | `model`: `Aratako/Irodori-TTS-v4.1-Small`、`ref_audio` / `ref_text`: 設定値 |

- **`lang_code` と `voice` は必ず明示する**。上流の既定は `lang_code="a"`（米語）・`voice="af_heart"`（英語音声）で、指定しないと日本語テキストを英語音声で読む。
- Kokoro の日本語 voice pack は `jf_alpha` / `jf_gongitsune` / `jf_nezumi` / `jf_tebukuro` / `jm_kumo`。既定は `jf_alpha`（`tts.kokoro_voice` で変更できる）。
- **Irodori-TTS は `stream=True` で `NotImplementedError` を投げる**（mlx-audio 0.5.9 時点）。Irodori を選んだ場合は「全文生成 → 一括返却」に落とす。この差は engine ごとの capability として service 内部で吸収し、API の形は変えない（再生UXのうち「途中停止」はどちらでも効くが、鳴り始めは遅くなる）。
- 上流のモデルはプロセス内でキャッシュされ、複数モデルを同時にウォーム保持できる。起動直後の初回押下はモデルロード分だけ遅い。LaunchAgent 起動後に `POST /v1/models` で既定モデルを温めておく（任意・失敗しても要求は通す）。ウォームアップは MLX 選択時だけ行い、外部プロバイダには送らない。

### 7.3 `openai_compatible`

| 項目 | 値 |
| --- | --- |
| 上流 | `{base_url}/audio/speech`（`base_url` は `/v1` までを含める） |
| payload | `model`・`input`・`voice`・`response_format: "mp3"` のみ |
| 認証 | `TTS_API_KEY` があれば `Authorization: Bearer <key>` |
| レスポンス | MP3 バイト列をそのまま中継する |

- MLX 独自の `lang_code`・`speed`・`stream`・`ref_audio`・`ref_text` は送らない。`/v1/models` のウォームアップも送らない。
- タイムアウト・4xx/5xx・リダイレクト・切断ではキャッシュを確定しない。自動リトライもしない。
- エラー応答・ログには API キー、`Authorization` ヘッダ、リクエスト本文、上流のエラー本文を含めない（上流が本文を反射してもログへ流さない）。

### 7.4 非ストリーミングエンジンのタイムアウト（2026-11-01 修正済み）

- **Irodori は `stream=False`**（mlx-audio 0.5.9 時点）のため、最初のバイトは
  「1セグメントの生成が完了した後」に届く。したがって `first_chunk_timeout_seconds`（既定10秒）は
  Irodori では実質「生成の締切」になる。
- 実測（`scripts/tts_latency_probe.py`、Irodori-TTS-v4.1-Small-fp16、M4 Pro / MPS）:

  | セグメント長 | TTFB = 総生成時間 |
  | --- | --- |
  | 20字 | 5.4秒 |
  | 50字 | 7.7秒 |
  | 100字 | **12.5秒** |

  約90字を超えるセグメントは 10秒を超え、エンジンが `TtsEngineTimeout` を投げる。
- メッセージ再生では、最初のセグメントを送った後に HTTP 200 が確定している。途中のセグメントで
  タイムアウトすると応答本文が例外で中断され、Safari はこれを **`TypeError: Load failed`** として
  表示する（Chrome では別のネットワークエラー）。サーバーログには
  `TtsEngineTimeout: speech engine produced no audio within 10s` が残る。
- Kokoro はストリーミングで最初のチャンクが早いため、同じ本文でも発生しない。
- **修正内容**:
  1. 非ストリーミングエンジン（Irodori / `openai_compatible`）は、最初のバイトの締切に
     `request_timeout_seconds`（既定120秒）を使う。ストリーミングエンジン（Kokoro）は
     従来どおり `first_chunk_timeout_seconds`（既定10秒）を使う。
  2. 応答開始後にセグメントのタイムアウト・エンジンエラーが起きた場合は、本文を例外で切らず
     **正常終了**にして、受信済みの音声を再生させる。失敗したセグメントはキャッシュしない。
     最初のセグメントで起きた場合だけ、従来どおり 502 / 504 を返す。
- **残るUX上の注意**: Irodori は依然として最初の音が出るまで長い（100字で12.5秒）。P3の
  セグメント先読みと短い文で緩和する。`scripts/tts_latency_probe.py` で再計測できる。

## 8. キャッシュ

| 項目 | 内容 |
| --- | --- |
| 置き場 | `tts.cache_dir`（既定 `~/.config/obsidian-ai-hub/tts-cache`）。テスト時は `TEST_WORKSPACE` 配下 |
| キー | `sha256(f"{norm_version}|{segment_version}|{provider}|{endpoint}|{engine}|{model}|{voice}|{provider設定}|1.0|{セグメント本文}")`（API キーは含めない） |
| 単位 | **1セグメント（正規化済みの1文）**。逐次再生とメッセージ再生が同じエントリを共有する |
| パス | `<cache_dir>/<hash 先頭2文字>/<hash>.mp3` |
| 書込み | 同ディレクトリの一時ファイルに書き、完成時に `os.replace`。完成しなければ何も残らない |
| 読出し | ヒット時は mtime を更新（LRU の基準）してからストリーム返却 |
| 上限 | `tts.cache_max_bytes`（既定 1 GiB = 1073741824）。超過時は mtime の古い順に 90% まで削除 |
| パス検証 | `media/store.py` の containment 検証（絶対パス・`..`・NUL・symlink 脱出の拒否）を**共通関数に切り出して再利用する**。コピーしない |
| DB | **スキーマ変更なし。**索引テーブルは作らない（ファイル名と mtime で足りる） |

- provider や endpoint を変えるとキーが変わり、以前の事業者・サーバーで作った音声を再利用しない。
- `TTS_API_KEY` を変えてもキーは変わらない（同じ声・同じ設定ならキャッシュを共有する）。
- provider を切り替えたとき、旧プロバイダのキャッシュは削除せず LRU の対象として残す（戻したときに再利用できる）。
- セグメント単位に移行する前の「メッセージ全文キー」のファイルは移行せず、LRU で自然に消える。
- メッセージ再生はセグメントごとに上流へ1リクエストする。`openai_compatible` では長文で
  リクエスト数が増えるが、既存セグメントはキャッシュで再利用される。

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
| 接続中表示 | 最初のチャンクが届くまでスピナー。ストリーミングエンジンは `first_chunk_timeout`（既定10秒）、非ストリーミングエンジンは `request_timeout`（既定120秒）超過でエラー表示 |
| 進捗 | 出さない（シークできないバーは置かない） |
| 速度 | `playbackRate` を 1.0 / 1.25 / 1.5 / 1.75 / 2.0 で切替。`preservesPitch` は有効のまま。既定は 1.5、`localStorage` に保存（`agent-tts-playback-rate`） |
| 速度の置き場 | `/settings` のエージェント節に既定値のセレクト。再生中は再生ボタン横に現在速度の小さなチップを出し、押すと次の段階へ巡回 |
| エラー表示 | ボタン横に短い文言。再試行は同じボタンをもう一度押す（専用のリトライ UI は作らない） |
| 自動読み上げ | 会話ヘッダーのセッション単位トグル、または音声入力由来のRunで、応答の文が揃うたびに逐次再生（下記） |

### 自動読み上げ（P0 / P3）

Run開始時に読み上げを決め、**文が揃うたびに逐次再生**する。Runの完了を待たない。
`done` 時のメッセージID指定BFFによる再生は、逐次再生を開始できなかった場合のフォールバックとして残す。

**逐次再生（P3）**

- Runの `text_append` をクライアントで文候補に切り、`POST /api/v1/tts/speech` へ順に送る。
  正規化・分割・キャッシュキーはサーバーが決め、メッセージ再生と同じセグメントキャッシュを使う。
- 文候補は `。！？!?` と改行で区切る。閉じていないコードフェンスは送らず、閉じたら捨てる
  （コードを読み上げない）。末尾の未完文は `done` で送る。
- 取得は最大2文を先読みし、**順序を保って**プレイヤーへ追記する。1文の失敗はその文だけ捨てる。
- 停止・新しい送信・会話切替・手動再生で、未開始と取得中の文をすべて取り消す。
- Runあたりの上限（クライアント: 12,000字 / 200文）を超えたら逐次再生を止める。
- 一度でも逐次再生を始めたRunでは、`done` 時の自動再生を抑止する（二重再生しない）。
- 再生中はストリーミング表示の近くに「読み上げを停止」を出す。`done` 後はメッセージの再生ボタンが
  停止ボタンとして機能する。
- iPhone Safari は `MediaSource` の代わりに `ManagedMediaSource` を管理モードで使う
  （`startstreaming` で再開、`endstreaming` で停止、再生位置の約15秒先まで）。

| 項目 | 規則 |
| --- | --- |
| 起動条件 | 選択中セッションの「応答を自動で読み上げる」トグルON、またはそのRunが音声入力由来。トグルは `localStorage`（`agent-auto-speak-sessions:v1`、セッションIDのmap・上限200件）に保存し、壊れた値・保存不能時はOFF |
| 音声起点 | クライアント内の送信スナップショットと送信キュー（`agent-send-queue:*:v1` の `voice_origin`）で保持する。DB列は持たない（`agent_runs.input_mode` 導入時に寄せる） |
| ガード | 同じ会話を表示中・タブが表示中・録音/文字起こし中でない・他メッセージを再生中でないときだけ試行。手動再生は従来どおり割り込む |
| 再試行 | 1メッセージにつき1回だけ。SSEの再購読・リロードで `done` が再送されても試さない |
| 失敗 | `409`（本文なし）と `503`（TTS無効）は無音でスキップ。`NotAllowedError` は「自動再生がブロックされた」と表示し、手動の再生ボタンへ誘導する（自動リトライしない） |
| 録音との関係 | 録音開始の直前に再生を停止する（スピーカー音をマイクへ回さない） |

### 再生方式

- `<audio src>` は使えない（Bearer を付けられない）。`fetch` でトークン付きのストリームを取り、**MediaSource Extensions（`audio/mpeg`）** に順次 `appendBuffer` する。
- Chrome と macOS Safari は MSE の `audio/mpeg` に対応する。mp3 はフレーム連結可能なので、セグメント単位で受けた音声をそのまま繋げられる。
- **iPhone Safari は `MediaSource` を持たない**（`ManagedMediaSource` のみ、iOS 17.1 以降）。この場合は応答全体をメモリにバッファし、`Blob` の URL を `<audio>` に渡して再生する。鳴り始めは全体の取得後になるが、再生ボタンは失敗しない。
- **`appendBuffer` より前に `play()` の解決を待たない**。MSE ではデータを追加するまで `play()` の Promise が解決しないため、待つと追加処理が永久に止まり「再生中表示のまま無音」になる。`play()` は投げっぱなしにして却下だけ拾い、最初のチャンクを先に追加する。
- セグメント境界に微小なクリックが出る場合は、Web Audio API でセグメント単位にデコードしてスケジュール再生する方式へ切り替える（**未決**。実機で耳で判断する）。
- 共有の再生コントローラはモジュールレベルの単一インスタンスにする（メッセージ間の排他を props 経由にしない）。

## 10. 設定

`config/config.yml` に `tts:` 節を追加する（`config.py` で `TTS_*` として解決、`.env` の同名環境変数で上書き）。`config/config.example.yml` にも追記する。**接続先・model・voice は YAML、`TTS_API_KEY` は ENV のみ**を正本とし、Web UI には出さない。

### 10.1 既定（ローカル MLX）

`provider` を省略した既存設定はこの形として解釈される。

```yaml
tts:
  enabled: true
  provider: mlx_audio       # mlx_audio | openai_compatible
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

### 10.2 リモートの OpenAI 互換プロバイダ

リモートは **HTTPS** を必須とする。キーは `.env` の `TTS_API_KEY` にだけ置く。

```yaml
tts:
  enabled: true
  provider: openai_compatible
  base_url: https://tts.example.com/v1   # /v1 まで。アプリが /audio/speech を付ける
  model: gpt-4o-mini-tts
  voice: alloy
```

```bash
# .env（YAML には書かない）
TTS_API_KEY=...
```

### 10.3 ローカルの認証なし OpenAI 互換サーバー

loopback の HTTP は許可する。キーが不要なら `TTS_API_KEY` は未設定のままでよい。

```yaml
tts:
  enabled: true
  provider: openai_compatible
  base_url: http://127.0.0.1:8080/v1
  model: kokoro
  voice: jf_alpha
```

- 非 loopback の HTTP、`https://user:pass@host/...` のような資格情報入り URL は起動時ではなく**要求時に 503** で拒否する（設定ファイルの読み込み自体は止めない）。
- OpenAI 互換プロバイダでは `engine`・`kokoro_*`・`irodori_*` は使わない。

## 11. 運用

- `mlx_audio` を選ぶ場合だけ LaunchAgent を1本追加する（`jp.shipweb.obsidian-ai-hub.tts.plist`、ログは `/tmp/obsidian_tts.log`）。**`make install-all` と通常の `make restart` はアプリ本体（job_runner・hitl-worker・Web）に絞り、MLX LaunchAgent の自動登録・再起動には依存しない。**
- MLX の個別操作は `make install-tts` / `make setup-tts` / `make restart-tts` / `make status-tts` / `make logs-tts` / `make errorlogs-tts`。
- 実行コマンドは `~/.local/share/uv/tools/mlx-audio/bin/mlx_audio.server --host 127.0.0.1 --port 8768`。
- 初回セットアップは `make setup-tts`（`scripts/setup_tts_engine.sh`）。uv tool の venv に `mlx-audio[server]`、`misaki[ja]`、UniDic 辞書（約 530 MB）を入れる。ここを省くとサーバーは起動時または初回合成時に `ModuleNotFoundError` / `Failed initializing MeCab` で落ちる。
- `openai_compatible` では MLX の venv・LaunchAgent・`mlx_audio.server` は不要。接続先の可用性はアプリの起動順序に依存させない。
- TTS が落ちていても Web アプリは起動し、押下時に 502 を返す。設定不正は 503 として区別する。
- `TTS_API_KEY` は `.env` のみに置き、YAML・ログ・エラーレスポンスへ出さない。`/api/v1/tts/status` も provider 名だけを返す。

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
  9. OpenAI 互換エンジンが正しい URL・Bearer・標準 payload を一度だけ送る（結合シナリオ）
  10. 2 回目はキャッシュヒットとなり、外部呼出しを行わない
  11. MLX 選択時に既存の固有 payload と認証なしの挙動を維持する
  12. provider / endpoint の変更でキャッシュが分離され、API キーを変えても影響しない
  13. 不正 URL・未知 provider は 503 で外部送信しない。接続失敗・上流エラー・リダイレクト・切断ではキャッシュを確定しない
  14. エラー・ログ・レスポンスに API キーや上流エラー本文を含めない
- 外部プロバイダのテストは HTTP mock を使い、実サービスへ送らない。隔離環境での確認は `make opcheck-start` のローカル互換スタブで行い、作成した `__opcheck_` データとキャッシュを削除する。
- **フロントエンド単体テスト**（`frontend/src/features/agents/messageSpeech.test.ts`）: 再生→停止、別メッセージへの切替で前が中断される、unmount で停止、エラー時に状態が戻る、速度の保存。文言は検証しない。
- **手動確認**: Mac の Safari と Chrome で、コードと表を含む長い応答を1件。鳴り始め・停止・速度変更・画面遷移。
- ブラウザ E2E は追加しない（既存方針）。

## 13. 実装順

1. 設定（`tts:` 節、`TTS_*`、テスト時の隔離パス）
2. 正規化（純関数、`norm_version`、単体テスト）
3. キャッシュ（キー、原子的書込み、LRU、containment 共通化。provider / endpoint を含む識別子）
4. 上流クライアント（provider 解決・設定検証・fake 差し替え可能な境界、タイムアウト、切断伝播）
5. API（role/session 検証 → 正規化 → provider 解決 → キャッシュ → 上流）と結合テスト。設定不正は 503
6. LaunchAgent（MLX 選択時のみ）と Makefile（`install-all` / `restart` は本体のみ）
7. フロント（再生コントローラ → ボタン → 速度 → 設定画面）
8. `user-guide/docs/` の更新（読み上げの使い方・速度設定・キャッシュの場所）

## 14. 未決事項

- セグメント境界のクリックが耳で問題になるか（問題なら Web Audio の逐次デコードへ切り替える）
- キャッシュ上限 1 GiB が実運用に足りるか（長文を聴くほど1件あたり数 MB 増える）
- Irodori-TTS を比較対象として残すか（stream 非対応のため全文モードになる）
- 通知・iPhone からの利用（Phase 2。`tts/speech` のテキスト入口を足す）
- 外部プロバイダの従量コストをどう可視化するか（現状はアプリ側で課金・利用量を集計しない）

## 15. ADR 候補

- TTS を BFF 経由にし、プロバイダ（mlx-audio 常駐 / OpenAI 互換）を設定で選ぶ（別 venv・別 Python で依存を分離し、認証を既存 Bearer に一本化する）
- 音声キャッシュを `generated_media` から分離する（画廊と削除ポリシーに混ぜない）
- 速度は再生時・キャッシュは完成品のみ・途中再開しない（ストリーミングとの整合を優先する）
