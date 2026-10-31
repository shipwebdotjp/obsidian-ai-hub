# エージェント応答の読み上げをローカル TTS + BFF 構成にする

## Status

Accepted（2026-10-30、2026-10-31 に「設定可能な TTS プロバイダ」へ amendment）。仕様は [../specification.md](../specification.md)。

## Context

エージェントの応答を音声で聴きたいという要求があり、次の前提が決まっていた。

- 実行環境は Apple Silicon の Mac（32 GB）。`mlx-audio` が uv tool の別 venv（python3.11）に入っており、アプリ本体は python3.12 で torch を pin している。
- 将来的に iPhone と通知経路にも広げたい。
- 応答本文は個人情報を含み、外部送信は避けたい。

選択肢として、ブラウザ内蔵の音声合成（Web Speech API）、クラウド TTS（OpenAI / Gemini）、ローカル TTS（mlx-audio）を比較した。品質とプライバシーと日本語対応の読み分けからローカル TTS を選び、その上で「誰が音声を配るか」を決める必要があった。

## Decision

1. **エンジンはローカルの `mlx_audio.server` を常駐させる**
   - アプリとは別プロセス・別 venv。アプリ側に `mlx` を持ち込まず、依存衝突と Metal/GIL の影響を避ける。
   - `127.0.0.1:8768` のみで待ち受け、**認証を持たせない**（アプリの外に認証境界を増やさないため、loopback 固定を必須とする）。
   - LaunchAgent `jp.shipweb.obsidian-ai-hub.tts` として常駐。モデルはプロセス内でキャッシュされ、初回押下の遅さは起動後のウォームアップで吸収する。

2. **ブラウザは TTS サーバーへ直結せず、Web アプリを経由する（BFF）**
   - 既存の Bearer 認証・設定・ログにそのまま乗る。
   - 正規化とキャッシュをサーバー側に集約でき、通知・iPhone からの再利用点が1つになる。
   - `<audio src>` は Bearer を付けられないため、どのみち `fetch` が必要になる。中継しても実装上の不利が小さい。

3. **音声は `generated_media` に混ぜず、専用キャッシュに置く**
   - `generated_media` は画廊表示と親連動削除の対象であり、TTS の中間生成物を混ぜると一覧と保持方針が濁る。
   - キーは `sha256(norm_version|engine|voice|1.0|正規化テキスト)`。完成品のみを原子的に書き込み、途中停止・切断では何も残さない。
   - パス検証は `media/store.py` の containment 検査を共通関数へ切り出して共有する（コピーしない）。

4. **速度は再生時に掛け、再開はしない**
   - 生成は常に 1.0x。`playbackRate` で 1.0〜2.0 を切り替えるため、キャッシュは1本で済む。
   - 途中停止したメッセージは次回も先頭から。部分音声の再利用と位置同期を持ち込まない。

## Operation-scenario contract

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 要求 | `session_id` + `message_id`。本文の正本は `agent_messages.content` | `message_id` | なし | 応答 | 未知 ID・セッション不一致は 404、role 不正は 400 | なし |
| 正規化 | DB の Markdown | `NORM_VERSION` + テキスト | なし | 合成 | 読み上げ対象が残らない場合は 409 | なし |
| 照会 | キャッシュキー | sha256 | 既存ファイル | 応答 | 破損は miss 扱い | なし |
| 合成 | 正規化テキスト + サーバー設定 | — | 一時ファイル | 応答 | 初回チャンクの失敗は 502 / タイムアウトは 504 | なし |
| 確定 | 完成した音声 | キャッシュキー | `<cache_dir>/<xx>/<key>.mp3` | 次回の照会 | 途中終了では削除し、キャッシュに残さない | アプリ外ファイル書込み |
| 上限超過 | 総バイト数 | mtime | 古い順に削除 | — | 削除失敗はログのみ | アプリ外ファイル削除 |

## Amendment（2026-10-31）: 設定可能な TTS プロバイダ

### Context

ローカル専用の決定は、Mac の起動状態に読み上げが依存し、Irodori-TTS のように
`stream=True` を持たないモデルでは鳴り始めが遅いという制約を残した。一方で、
OpenAI 互換の音声合成 API を運用者が用意できる環境では、接続先を設定するだけで
同じ BFF・キャッシュ・再生 UI を使いたいという要求がある。

### Decision

1. **「ローカル専用」を「設定可能な TTS プロバイダ」に更新する**
   - `tts.provider` は `mlx_audio`（既定）と `openai_compatible` を取る。
   - `tts.provider` がない既存設定は `mlx_audio` として解釈し、既存利用者の
     挙動を変えない。
   - **BFF 構成とサーバー側キャッシュは維持する。** ブラウザは引き続き
     Web アプリの Bearer 認証済みエンドポイントだけを呼ぶ。
   - Web UI から接続先を編集する機能は作らない。接続先・model・voice は
     YAML、`TTS_API_KEY` は ENV のみを正本とする運用者設定である。

2. **外部送信を明示的な運用選択にする**
   - `openai_compatible` を選ぶと、正規化済みのメッセージ本文が接続先へ送られる。
   - `TTS_API_KEY` は YAML に対応させない。ローカルの認証なし互換サーバーでは
     未設定を許可する。
   - 非 loopback の HTTP、資格情報を含む URL、未知プロバイダは外部送信前に
     設定エラー（503）として拒否する。リダイレクトは追従しない。
   - 従量課金されうるため自動リトライしない。タイムアウト・4xx/5xx・切断では
     キャッシュを確定しない。

3. **キャッシュ識別子にプロバイダ境界を含める**
   - `provider`・接続先・model・voice・音声に影響する追加設定をキーに含める。
     同じ model / voice 名でも別事業者・別サーバーの音声を取り違えない。
   - API キーはキーにもログにも含めない。キーを変えてもキャッシュは変わらない。

4. **MLX の運用を任意化する**
   - `make install-tts` / `make setup-tts` / `make restart-tts` は MLX 選択時だけ
     必要とする。`make install-all` と通常の `make restart` はアプリ本体の
     常駐サービス（job_runner・hitl-worker・Web）に絞る。

### Operation-scenario contract

| 段階 | 正本・入力 | 停止時 | 外部操作 |
| --- | --- | --- | --- |
| 要求・正規化 | DB の assistant message | 不正な message / 空本文なら送信しない | なし |
| プロバイダ解決 | サーバー設定の provider・base URL・model・voice、ENV のキー | 未知 provider・不正 URL なら送信しない | なし |
| キャッシュ照会 | provider を含む音声識別子 | hit なら上流へ送らない | なし |
| 合成 | OpenAI 互換の `POST {base_url}/audio/speech` | タイムアウト・4xx/5xx・切断ではキャッシュを残さない | 正規化済み本文の送信 |
| 確定 | 完成 MP3 | 中断時は一時ファイルを削除 | ローカルキャッシュ書込み |

## Consequences

- `mlx_audio` を選ぶ限り、音声は端末外に出ない。コストは従量ゼロで、代わりに Mac が起動している必要がある。
- `openai_compatible` を選ぶと、本文が接続先へ送られる。ローカル実行のプライバシーは
  運用者の設定判断になる。
- エンジンが停止していても Web は動く。読み上げボタンを押したときにだけエラーになる（事前ヘルスチェックはしない）。
- キャッシュは「最後まで聴いた応答」だけが当たる。長い応答を毎回途中で止める使い方ではヒット率が下がる。
- Irodori-TTS は `stream=True` 未実装のため、選ぶと全文生成→一括返却に落ちる。API の形は変えない。
- 正規化ルールを変えたら `NORM_VERSION` を上げる必要がある。上げ忘れると古い音声が新しい本文にヒットする。

## Amendment（2026-10-31）: iPhone Safari は全文バッファ再生へフォールバック

### Context

再生方式は `fetch` したmp3を MediaSource Extensions（`audio/mpeg`）へ逐次 `appendBuffer` する前提だった。
しかし iPhone Safari は `MediaSource` を公開せず、iOS 17.1 以降も `ManagedMediaSource` だけを持つ
（リモートソース向けで、ローカルmp3の逐次追加には向かない）。実機では再生ボタンが
「このブラウザは音声のストリーミング再生に対応していません」で失敗した。

### Decision

1. **再生トランスポートを実行時に選ぶ**
   - `MediaSource.isTypeSupported("audio/mpeg")` が真なら、これまでどおり MSE で逐次再生する。
   - そうでなければ（iPhone Safari）、応答全体をメモリにバッファし、`Blob` の URL を
     `<audio>` に渡して再生する。`playbackRate`・停止・1メッセージ排他の契約は変えない。
2. **失敗を「非対応」で終わらせない**
   - フォールバックは自動で選ぶ。設定やUIの分岐は増やさない。
   - 鳴り始めは全体取得後になる。自動再生がブラウザに拒否された場合は、既存の
     `NotAllowedError` 扱い（案内 + 手動再生）に合流する。

### Consequences

- iPhone でも再生ボタンが動く。長い応答では最初の音が遅れる（MSE 端末より遅い）。
- メモリに1メッセージ分のmp3（上限は `tts.max_chars` 由来）を保持する。停止・終了で解放する。
- 逐次TTS（[ロードマップ](../../voice/roadmap.md) P3）では、iPhone だけ「文が揃ってから」ではなく
  「全体取得後」に鳴り始める。必要なら将来 ManagedMediaSource か、トークン付き `<audio src>` を検討する。
