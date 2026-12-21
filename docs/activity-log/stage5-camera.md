# 段階5B カメラ観測の常設化仕様

状態: 実装済み（2026-12-18）。5AのPC時間層＋画面要約の接続に、
任意のデスクカメラ観測（取得・ローカル/明示リモート事実抽出・画像保存）を加える。

## 1. 目的と役割

- デスクカメラ画像から、活動カテゴリではなく限定された事実だけを抽出する。
  - 採用属性: `person_present`、`object_use`（`in_use` / `placed_only` / `not_visible` / `unknown`）
  - `head_direction` など診断用属性は保存・候補根拠に使わない
- 抽出した事実は時刻付きの単発観測として候補ブロックの根拠・並行活動表示に混ぜる。
  1枚のフレームから区間全体の在席・離席・食事を断定しない。競合時は5Aと同じく
  `unknown` / `unknown_conflict` として扱う。
- カメラが無効・未設定・エラー・ロック中のときは、5AのPC時間層＋画面要約だけで
  候補生成を継続する（カメラは差し替え可能な追加ソース）。

## 2. 設定（`config/config.yml`）

```yaml
activity_camera:
  enabled: false                 # カメラ取得全体のON/OFF（既定OFF）
  interval_seconds: 300          # 取得間隔（既定5分）
  warmup_frames: 2               # 初回の暗いフレーム回避
  device:
    name: "HD Pro Webcam C920"   # 正規化部分一致。空なら index 必須
    index: null                  # 指定時は index を優先
  inference:
    enabled: true
    provider: ollama             # ollama | opencode_go | none
    model: d3:4b                 # opencode_go では例: jev-1.14
    base_url: http://127.0.0.1:11434  # ollama は loopback のみ許可
    allow_external: false        # 外部送信の明示許可（既定false）
    prompt_version: facts-v2
    timeout_seconds: 180
    max_attempts: 2              # 初回＋再試行最大1回
  storage:
    facts_dir: logs/activity_camera   # 構造化事実JSONL（画像は保存しない）
```

設定の解決規則:

- `enabled: false` はカメラデバイスを開かない・画像も事実も作らない。
- `device.index` が指定されればそれを使う。なければ `device.name` の正規化部分一致で選ぶ。
  - 見つからない・複数一致・権限不足は**別カメラへフォールバックせず**、その回をスキップして
    エラーログを残す。
- 取得間隔は既定300秒。ローカル `d3:4b` の実測は約70秒/フレームなので5分間隔なら余裕がある。
- `provider: opencode_go` は `allow_external: true` のときだけ使用する。`false` のままなら
  画像を送信せず、設定エラーとして記録する。
- 設定変更はプロセス再起動（`make restart-activity-camera`）で反映する。実行中の取得設定を
  途中で切り替えない。
- 不正な設定はカメラ取得を無効化してフェイルクローズする。プランナー候補生成は設定に依存せず継続する。

## 3. 取得と保存

### 画像

既存のスクリーンショットと同じ保存ルート・日付フォルダに置く。

```text
<SCREENSHOT_PATH>/YYYY/MM/DD/
  YYYY-MM-DD_HH-MM-SS_win.jpg           # 画面スクリーンショット（JPEG）
  camera_YYYY-MM-DD_HH-MM-SS.jpg        # カメラ画像（新規）
```

- 保存先は既存の `SCREENSHOT_PATH`（既定: Vault の `screenshots/`）をそのまま使う。
- 画像は一時ファイル経由で原子配置し、失敗時に部分ファイルを残さない。
- 画面ロック中は取得しない（カメラを開かない）。ロック・離席は Activity pilot の
  時間層に既に記録されているため、その時間は `camera_unused` / `unknown` として扱う。
- 画面スクリーンショットはフォーカスウィンドウのJPEG保存（失敗時はフォーカスディスプレイ）
  と保持ルールを [screenshot-retention.md](screenshot-retention.md) に従う。カメラ画像は
  事実抽出後もローカルに残し、同じ保持ルールの対象外とする。
- カメラ画像の保持期限・自動清掃は今回の5Bに含めない。事実JSONLの保持期限も設けず、
  不要時に本人が手動で削除する。

### 構造化事実

画像はローカル保存のみ、構造化した事実と来歴だけを JSONL に保存する。

```text
logs/activity_camera/YYYY-MM-DD.jsonl
```

1 フレーム 1 行の例:

```json
{
  "frame_id": "2026-12-18T14:00:00+09:00",
  "captured_at": "2026-12-18T14:00:00+09:00",
  "image_path": "screenshots/2026/12/18/camera_2026-12-18_14-00-00.jpg",
  "status": "done",
  "facts": {
    "person_present": "present",
    "object_use": {
      "smartphone": "placed_only",
      "tablet": "in_use",
      "tableware": "placed_only",
      "book_paper": "not_visible"
    }
  },
  "provenance": {
    "provider": "ollama",
    "model": "d3:4b",
    "prompt_version": "facts-v2",
    "attempt": 1,
    "latency_seconds": 71.2,
    "usage": {},
    "list_cost_usd": null
  },
  "error": null
}
```

- `status`: `done` / `failed` / `capture_skipped` / `inference_skipped`。
- 失敗・形式不正・allowlist外IDは推測で補正せず `failed` として理由を残す。
  一時的な通信失敗と形式不正は同一フレームで最大2回試行（初回＋再試行1回）。
- 生レスポンス全文は保存しない（必要最小限の検証エラー・usage・費用のみ）。
- 外部プロバイダー利用時は画像のパス・ユーザー名などを送らず、正規化・EXIF除去済みの
  カメラ画像1枚だけを送る。画面テキスト、OCR、クリップボードは送らない。
- 5Aの観測アダプタは `activity_camera.storage.facts_dir`（`ACTIVITY_CAMERA_FACTS_DIR`）を
  読み取り専用で読み、`status=done` の行だけを採用属性に限定して使う。検証用だった
  `ACTIVITY_CAMERA_RUN_DIR`（旧検証フォルダ形式）は廃止した。

## 4. プロバイダー境界

| provider | 送信先 | 既定 | 条件 |
|---|---|---|---|
| `none` | 送信しない（画像保存のみ、事実なし） | - | - |
| `ollama` | `127.0.0.1` の Ollama のみ | 既定 | `base_url` は loopback 必須 |
| `opencode_go` | OpenCode Go の System One API | 明示時のみ | `allow_external: true` と `OPENCODE_API_KEY` が必要 |

- 既定はローカル `ollama`。`opencode_go` を指定しただけでは送信せず、`allow_external: true` が
  ない場合は送信しない。
- リモートは応答が速い（Phase 0 で約1.3〜1.4秒/フレーム）が、画像を外部送信するため
  明示的なオプトインとし、モデル別の保持条件を確認する。事実抽出の精度評価はローカル中心に
  行っており、リモート facts-v2 は未比較であることを明記する。
- 外部プロバイダー利用時の1日あたりの独自上限・費用上限は設けない（明示有効化とモデル側
  制御に委ねる）。
- `facts_dir` の事実は5Aの観測アダプタから読み取り専用で読み、候補生成の根拠に使う。
  カメラが無効な期間の画像・欠落フレームは推定補完しない。

## 5. 実行方式

- 既存の Activity pilot sampler と同じく、任意インストールの専用常駐プロセス
  `obsidian_ai_hub.activity.camera_sampler` を追加する
  （`make install-activity-camera` で plist を書き込み LaunchAgent へ登録、
  `make restart-activity-camera` でコード・設定変更を反映、
  `make reload-activity-camera` で plist 再読み込み、
  `make status-activity-camera`、`make logs-activity-camera`）。既定の `install-all`
  には含めず、`activity_camera.enabled: true` を設定した人だけが有効化する。
- LaunchAgent は `jp.shipweb.obsidian-ai-hub.activity-camera-sampler`。
- 1 周期:
  1. 設定確認（無効なら何もしない）
  2. デバイス選択・画面ロック確認（ロックならスキップ）
  3. 画像取得と `camera_*.jpg` 保存
  4. `inference.enabled` なら facts-v2 抽出（失敗は記録して次周期へ）
  5. JSONL へ1行追記
- 画像取得と推論が同じ周期で直列でも、既定5分間隔・ローカル約70秒なら収まる。
  推論が `timeout_seconds` を超えた場合はそのフレームを `failed` とし、次周期を優先する。
  プロセスが落ちた場合は LaunchAgent が再起動し、未処理の画像は補完せず欠落として扱う。
- 候補生成・プランナーUIはカメラプロセスの状態に依存しない。カメラがない・停止している
  期間も、既存の5A候補生成はそのまま動く。
- 実装ファイル: `activity/camera_sampler.py`（常駐・取得・抽出）、
  `activity/camera_store.py`（日別JSONL）、`activity/camera.py`（カメラ選択・取得・ロック確認）、
  `activity/camera_facts.py`（facts-v2スキーマ）、`activity/camera_systemone.py`
  （ローカル/外部プロバイダー呼び出し）、`activity/observations.py`（読み取りアダプタ）、
  `utils/config.py`（設定解析）。検証専用だった `activity/camera_validation/` は削除した。

## 6. 操作シナリオ契約

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
|---|---|---|---|---|---|---|
| カメラ取得 | 設定の device/interval、AVFoundation カメラ | `frame_id`（撮影時刻ISO） | `SCREENSHOT_PATH/YYYY/MM/DD/camera_*.jpg` | 事実抽出、本人によるローカル確認 | ロック中・デバイスなし・複数一致・権限なし・取得失敗は撮影せず `capture_skipped` を記録。部分ファイルを残さない | ローカル画像1枚 |
| 事実抽出（ローカル） | 画像 + facts-v2プロンプト、loopback Ollama | `frame_id` | `facts_dir/YYYY-MM-DD.jsonl` の `done`/`failed` 行 | 5A候補生成、ローカル確認 | タイムアウト・不正JSON・allowlist外は最大2回で `failed` 記録。推測補正しない。設定不正は送信せず `inference_skipped` | なし（ローカル送信のみ） |
| 事実抽出（外部） | 同上 + `provider=opencode_go` + `allow_external=true` | `frame_id`、provider/model | 同上（usage/費用/エラー） | 5A候補生成、ローカル確認 | 設定未許可・実行時ガード・キーなし・通信/形式失敗は送信しないか `failed` 記録。生レスポンスは保存しない | カメラ画像1枚を外部送信 |
| 候補生成への利用 | `facts_dir` JSONL（読み取り専用） | 既存 `candidate_id`、`frame_id` | なし（5Aの候補生成と同じ） | プランナー候補UI | `status=done` 以外・事実なし・欠落は `camera_unused`/`unknown`。画像は読まない | なし |

## 7. 今回の対象外

- カメラ画像の自動保持期限・清掃ジョブ（画面スクリーンショットは
  [screenshot-retention.md](screenshot-retention.md) の保持ルール、カメラ画像は対象外）。
- 事実JSONLの自動保持期限。
- 外部プロバイダー利用時の独自の日次件数・費用上限。
- ロック中の撮影（初期案どおりスキップ）。
- `activity_logs`・プランナーDB・既存APIの変更（5Aから継続）。
