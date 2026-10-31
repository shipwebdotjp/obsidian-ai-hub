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
- 応答は JSON の `text` のみを契約とする。失敗本文はログに出さない。
- 非 loopback は HTTPS 必須。リダイレクトは追わない。資格情報入り URL・クエリ・
  フラグメントは設定不正（503）。鍵は `STT_API_KEY` のみ。
- 自動フォールバックしない。`provider` を明示した場合だけ音声が外部へ送られる。

## フロントエンド

- マイクは `GET /stt/status` が `enabled` のときだけ表示する。
- タップで録音開始、もう一度タップで停止して送信。録音中は経過時間と **破棄** を出す。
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
  - 添付画像・Vault 参照・選択中スキルはそのまま同梱する。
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
| 送信 | 結合テキスト + 選択中の添付・参照・スキル | `Idempotency-Key` | `agent_messages` / `agent_runs` | Agent Worker | 失敗時は下書きを復元 | SQLite 書込み・LLM 呼び出し |
| 取消 | 送信待ちバブル or 実行キャンセル | `queue_id` / `run_id` | 既存契約に従う | ワーカー | 実行済みの副作用は戻さない | 既存と同じ |

## 非目標

- 音声そのものの保存・再生・ライブラリ化。
- 文字起こし結果の専用 DB 行・履歴一覧。
- LLM による文字起こし補正。
- Apple Speech など OS 側 STT との連携。
- Inbox の音声メモ取り込みとのモデル共有。
