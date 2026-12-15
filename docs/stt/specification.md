# エージェント短音声入力（Composer 直接送信）

## 目的

エージェント会話の入力欄（composer）から、録音した音声をその場で文字起こしし、
**確認操作を挟まずにそのまま送信** する。OS 標準の音声入力は「文字起こしを入力欄へ
入れるだけ」であり、選択中の画像・Vault 参照・スキルと組み合わせた送信ができない。
本機能はその組み合わせをエージェント側で完結させる。

現行版は「停止 → 一括文字起こし → ブラウザが Run を送る」2段階である。
録音中の逐次文字起こしと、テキストのみのときのサーバー直Run は未実装で、
[ストリーミング音声I/O ロードマップ](../voice/roadmap.md) を正とする。

## 全体フロー

```
[mic タップ] → getUserMedia → MediaRecorder 録音
    → [停止] → Blob を multipart で POST
        POST /api/v1/agent-sessions/{session_id}/audio-transcriptions
            → 形式・サイズ・長さ・デコード検証
            → 一時ファイルへ保存（サーバー生成名）
            → ffprobe で長さ確認
            → ffmpeg で 16kHz mono PCM にデコードし、発話区間だけを切り出す
              （発話が無ければ provider を呼ばず 422）
            → provider で文字起こし（local_whisper / openai_compatible）
            → 一時ファイル削除
        ← {"text": "..."} のみ
    → composer の現在値（下書き・画像・Vault 参照・スキル）と結合
    → startAgentRun（既存の POST .../runs）
    → 既存 SSE / 送信キュー / キャンセル
```

- 文字起こし段階では Run・メッセージ・メディア・音声を永続化しない。
- 保存されるのは、送信が成立したときの `agent_messages.content`（結合済みテキスト）だけ。

## API

### `GET /api/v1/stt/status`

Bearer 認証必須。秘密情報を含まない。

```json
{
  "enabled": true,
  "provider": "local_whisper",
  "max_upload_bytes": 26214400,
  "max_duration_seconds": 300
}
```

`enabled=false` のとき composer はマイクを表示しない。取得に失敗した場合も
マイクを出さず、通常の入力・送信はそのまま使える。

### `POST /api/v1/stt/warmup`

Bearer 認証必須。マイクを開いた時点でフロントが投げる（応答は待たない）。

- ローカルの文字起こしモデルを読み込むだけで、音声は送らない。何も永続化しない。
- `openai_compatible` では何もしない（ロードするものがない）。
- 応答: `200 {"ready": true}`。STT 無効・設定不正は 503、ロード失敗は 502。
  失敗しても録音は続行し、実際の文字起こしリクエストでエラーを報告する。
- 目的: 既定の `local_whisper` は15分未使用でモデルを解放するため、久しぶりの音声入力では
  停止後に数秒のロード待ちが発生する。マイク押下時に読み込みを始め、発話中に隠す。

### 逐次文字起こし（P2）

録音中に PCM を送り、無音区間で区切って文字起こしを進める。停止時は末尾（tail）だけを処理する。
音声も文字起こしも保存しない（メモリのみ、TTL 60秒）。

```
POST   /api/v1/stt/streams                        {"session_id": "asess_..."}
POST   /api/v1/stt/streams/{stream_id}/chunks     application/octet-stream（16kHz mono s16le）
POST   /api/v1/stt/streams/{stream_id}/finish
DELETE /api/v1/stt/streams/{stream_id}
```

| 項目 | 内容 |
| --- | --- |
| create | 201 `{stream_id, expires_at, sample_rate}`。セッション不存在は 404、同時4本を超えると 429 |
| chunks | 200 `{text, revision}`。累積テキストと単調増加の revision。未知 404 / 期限切れ 410 / 上限超過 413（ストリームは破棄） / 1リクエスト1MB超 413 |
| finish | 200 `{text, revision, final}`。tail を処理してストリームを破棄。本文が無ければ 422 |
| delete | 204（存在しなくても 204） |

- **VAD**: 20ms フレームの RMS が 250 以上を発話とし、350ms の無音で区切る。区間が6秒を超えたら強制分割。
  1区間だけ文字起こしし、直前までの確定テキストを `prompt` として渡す（接続先のモデルが
  `prompt` 非対応なら送らない。後述）。
  停止時の tail に発話が無ければ provider を呼ばず、確定済みテキストをそのまま返す。
- **tail 失敗**: `final=false` と確定済みテキストを返し、ストリームは破棄する。クライアントは送信せず、一括経路へ戻る。
- **期限・上限**: 最終操作から60秒、同時4ストリーム、録音は `stt.max_duration_seconds` まで。
  期限切れは 410 で、クライアントは録音ファイルの一括送信へフォールバックする。
- **未処理の音声**: `finish` まで残る。部分結果は表示専用で、確定テキストは `finish` の戻り値だけ。

### `POST /api/v1/agent-sessions/{session_id}/audio-transcriptions`

Bearer 認証必須。`multipart/form-data` の `audio` フィールドに録音を入れる。

| 項目 | 内容 |
| --- | --- |
| 許可 MIME | `audio/mp4` / `audio/webm` / `audio/mpeg` / `audio/wav`（`;codecs=...` は無視） |
| 最大サイズ | `stt.max_upload_bytes`（既定 25 MiB） |
| 最大長さ | `stt.max_duration_seconds`（既定 300 秒） |
| 応答 | `{"text": "..."}`。改行・前後空白は除去済み |
| セッション | 存在しない場合は 404 |

エラー:

| 状況 | ステータス |
| --- | --- |
| 未認証 | 401 |
| 未知セッション | 404 |
| 許可外 MIME・デコード不能・0 バイト | 400 |
| サイズ超過・長さ超過 | 413 |
| 音声が空（無音・認識不能） | 422 |
| STT 無効・ffprobe 不在・設定不正 | 503 |
| 上流失敗 | 502 |
| 上流タイムアウト | 504 |

## 幻覚（無音時の定型句）対策

Whisper は無音・環境ノイズ・BGM の区間に対して「ご視聴ありがとうございました」
「チャンネル登録お願いします」などの定型句を捏造する。次の4層で抑える。常時有効で、
追加設定は無い。

1. **VAD（前処理）** — 20ms フレームの RMS 250 以上を発話とする。
   - 一括: 最初と最後の発話フレームの前後 0.3 秒だけを provider に渡す。発話が
     1 フレームも無ければ provider を呼ばず 422（`SttEmptyTranscript`）。
   - 逐次: 区間は発話だけで切り、停止時の tail に発話が無ければ文字起こししない。
2. **推論パラメータ** — `condition_on_previous_text=False`（幻覚の連鎖を防ぐ）、
   `no_speech_threshold=0.6`、`logprob_threshold=-1.0`、
   `compression_ratio_threshold=2.4`、温度フォールバック。
3. **セグメント事後フィルタ** — `no_speech_prob` が高く `avg_logprob` が低い
   セグメントを落とす。
4. **既知フレーズ辞書** — YouTube 由来の定型句は、先頭・末尾・低信頼・高圧縮率の
   いずれかに該当するときだけ落とす。会話の途中で高信頼に出た同フレーズは残す。
   `openai_compatible` はセグメント情報が無いため、全文が定型句と完全一致した場合だけ空にする。

YouTube 取り込み（`youtube.whisper_model`）は同じ推論パラメータを使うが、話者が
実際に定型句を言う可能性があるため、フレーズ削除と VAD トリムは適用しない。
Inbox の音声取り込みは Web と同じローカル文字起こしヘルパーを使う。

## 設定

```yaml
stt:
  enabled: true
  provider: local_whisper     # local_whisper | openai_compatible
  model: medium
  language: ja
  local_device: mps           # mps | cpu
  idle_unload_seconds: 900
  max_upload_bytes: 26214400
  max_duration_seconds: 300
  request_timeout_seconds: 300
```

| 環境変数 | 内容 |
| --- | --- |
| `STT_ENABLED` / `STT_PROVIDER` / `STT_MODEL` / `STT_LANGUAGE` | YAML より優先 |
| `STT_LOCAL_DEVICE` / `STT_IDLE_UNLOAD_SECONDS` | ローカル Whisper |
| `STT_MAX_UPLOAD_BYTES` / `STT_MAX_DURATION_SECONDS` / `STT_REQUEST_TIMEOUT_SECONDS` | 上限 |
| `STT_BASE_URL` | `openai_compatible` の接続先（`/v1` まで） |
| `STT_API_KEY` | `.env` のみ。YAML には書かない |

### local_whisper

- Web LaunchAgent のプロセス内 singleton。初回リクエストでモデルを読み込む。
- モデルのロード・推論・idle 解放は同一ロックで保護する。推論中に解放しない。
- FastAPI lifespan の 60 秒間隔 reaper が `idle_unload_seconds` 経過後に解放する。
- `local_device` 既定は `mps`。MPS の失敗を CPU へ黙ってフォールバックしない
  （速度と結果が変わるため）。失敗は 502 として返す。
- Inbox の音声取り込み（`openai-whisper`）とはモデルを共有しない。

### openai_compatible

- `POST {base_url}/audio/transcriptions` に multipart（`file` / `model` / `language`）を送る。
- 逐次経路では直前の確定テキストを `prompt` として送る。ただし `GET {base_url}/models` が
  モデルの対応オプションを公開していて、そこに `prompt` が無い場合は送らない
  （speech.cpp は非対応オプションを 400 で拒否する）。公開していない接続先は OpenAI 互換と
  みなし、従来どおり `prompt` を送る。判定結果はプロセス内で `(base_url, model)` ごとに保持する。
- 応答は JSON の `text` のみを契約とする。失敗本文はログに出さない。
- 非 loopback は HTTPS 必須。リダイレクトは追わない。資格情報入り URL・クエリ・
  フラグメントは設定不正（503）。鍵は `STT_API_KEY` のみ。
- 自動フォールバックしない。`provider` を明示した場合だけ音声が外部へ送られる。

## フロントエンド

- マイクは `GET /stt/status` が `enabled` のときだけ表示する。
- タップで録音開始、もう一度タップで停止して送信。録音中は経過時間と **破棄** を出す。
- 録音開始時に `POST /stt/warmup` を投げ、モデルのロードを発話と重ねる（結果は待たない）。
- 16kHz の `AudioContext` と AudioWorklet が使えるときは、250ms ごとの PCM を逐次送る。
  部分結果は入力欄の上に淡色で表示し、停止時は `finish` の確定テキストを送信する。
- PCM 経路が使えない（AudioWorklet 非対応、16kHz 非対応、チャンク失敗、期限切れ、tail 失敗）場合は、
  従来どおり `MediaRecorder` の録音ファイルを一括送信する。部分結果は表示専用で、送信の正本にしない。
- 最大録音時間はクライアント側でも自動停止する。`max_upload_bytes` を超える録音は
  送信せずにエラーにする。
- **録音中・文字起こし中は通常の送信を無効化** する。テキスト入力・画像・Vault 参照・
  スキル選択は維持する。
- 文字起こし中にマイクボタンを押すと `AbortController` で中断し、送信しない。
- 録音を開始したセッションと選択中セッションが一致しない結果は送信しない
  （切り替え時の取り違え防止）。セッション切替・アンマウントでも保留中の録音・
  文字起こしを破棄する。
- 文字起こし成功後、その時点の composer の値でスナップショットを作り、そのまま送信する。
  - 結合規則: `(下書き.trim + "\n" + 文字起こし.trim).trim()`。どちらかが空なら他方。
  - 添付ファイル・Vault 参照・選択中スキルはそのまま同梱する。
  - 送信が即時実行できない（実行中など）場合は既存の送信キューへ積む。
  - 冪等キーは録音停止時に生成し、リトライでも同じ Run を指す。
- 送信成功で composer を空にする。失敗時は結合済みテキストを下書きへ復元する。
- 誤変換の取り消しは専用 UI を作らず、既存の送信待ちバブルと **キャンセル** に任せる。

## 操作シナリオ契約

| 段階 | 入力と正本 | 識別子 | 永続化 | 読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 受信 | multipart の `audio` と `session_id` | `session_id`（存在確認のみ） | なし | 検証 | 未知セッションは 404 | なし |
| 形式・サイズ | 宣言 MIME とストリーム | — | なし | 一時化 | 許可外 MIME・0 バイト・上限超過は provider 前に停止 | なし |
| 一時化 | 検証済みストリーム | サーバー生成名 | 一時ファイル | ffprobe | `finally` で必ず削除 | 一時ファイル書込み・削除 |
| 長さ・デコード | 一時ファイル | — | なし | 文字起こし | 5 分超過・デコード不能は provider 前に停止 | なし |
| 文字起こし | 一時ファイル + サーバー設定 | — | なし | 応答 | 空・timeout・上流失敗ではテキストを返さない | remote 選択時のみ音声送信 |
| 逐次受信 | 16kHz PCM チャンク | `stream_id` | メモリのみ（TTL 60秒） | VAD / 文字起こし | 期限切れ・上限・チャンク失敗は破棄し、一括経路へ | remote 選択時のみ音声送信 |
| 送信 | 結合テキスト + 選択中の添付・参照・スキル | `Idempotency-Key` | `agent_messages` / `agent_runs` | Agent Worker | 失敗時は下書きを復元 | SQLite 書込み・LLM 呼び出し |
| 取消 | 送信待ちバブル or 実行キャンセル | `queue_id` / `run_id` | 既存契約に従う | ワーカー | 実行済みの副作用は戻さない | 既存と同じ |

## 非目標

- 音声そのものの保存・再生・ライブラリ化。
- 文字起こし結果の専用 DB 行・履歴一覧。
- LLM による文字起こし補正。
- Apple Speech など OS 側 STT との連携。
- Inbox の音声メモ取り込みとのモデル共有。
