# Phase 0 実行手順（実機ゲート）

[検証計画](plan.md) の Phase 0 を回すための手順。Phase 0 のコードは
`src/obsidian_ai_hub/activity/camera_validation/` にあり、本番の
`activity_logs`・プランナー・スケジューラ・Vault には接続しない。

## 必要なもの

- `ffmpeg`（AVFoundation で Continuity Camera を取得）
- `OPENCODE_API_KEY`（OpenCode Go のキー。`.env` に設定済み。リモート2モデルを使う場合に必要）
- ローカルの `ollama:d3:4b` を使う場合: Ollama 0.40.9 以降で `d3:4b` が取得済みであること
  （`ollama list` に `d3:4b` が出る）。`OLLAMA_BASE_URL` 未設定時は
  `http://127.0.0.1:11434` に接続する。ローカルモデルは外部に画像を送らない。
- macOS のカメラ権限: `capture` を実行するターミナル／プロセスにカメラ権限を与える。
  - `list-cameras` は権限なしでも動く。`capture` が 30 秒でタイムアウトする場合は、
    システム設定 › プライバシーとセキュリティ › カメラ で実行元（ターミナル、Orca 等）を許可して再実行する。
  - 初回はカメラ許可のダイアログが出ることがある。
- macOS の画面収録権限（既存のスクリーンショット取得と同じ）。
- デスクに置いた iPhone SE 2 が Continuity Camera として見えること。

## 手順

すべてリポジトリ直下で実行する。

### 1. カメラ一覧と対象の確認

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation list-cameras
```

`iPhone SE` を含むカメラの `[index]` と名前を確認する。名前が複数マッチする場合は
`--camera-index <index>` を明示する。

### 2. 試し撮り（1時間・5分間隔）

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation capture \
  --run-label gate0 \
  --camera "iPhone SE" \
  --interval-seconds 300 \
  --duration-seconds 3600
```

- 画面ロック中は撮影せずスキップする。スキップした区間は `frames.jsonl` に書き込まれず、
  `capture_summary.json` の `skipped.count` / `skipped.by_reason` に件数だけ記録される
  （ロック状態を取得できない場合も fail-closed でスキップ）。Mac 自体はスリープさせない。
- カメラの初回フレームが暗い場合は `--warmup-frames 2` を付けて再実行する
  （別の `--run-label` を使う。既存 run に追記はしない）。
- 取得先は `logs/activity_camera_validation/<run-label>/`（git-ignored）。
  - `frames/<date>/<frame_id>.jpg`: カメラ画像
  - `metadata/frames.jsonl`: 画面情報（アプリ・タイトル・OCR・クリップボード）と計測値
  - `metadata/capture_summary.json`: 取得件数、スキップ件数、時刻差、画質、ピント（シャープネス）の集計
  - 画面スクリーンショットは OCR 後に削除される
- 完了時に `gate0.md` の雛形が作られる。`capture_summary.json` の
  `pairing_skew_seconds.median/max` が2秒以内か、`camera_quality` が極端に暗くないか、
  低シャープネス（`camera_quality.low_sharpness_frames`）のフレームがないかを見る。

### 3. モデル確認（2フレームを System One で判定）

`gate0` の先頭1〜2フレームを、画面テキスト＋カメラ画像の両方（`both`）で
`jev-1.14`（OpenCode Go）、`gpt-6-luna-decision`（OpenCode Go）、
`ollama:d3:4b`（ローカル Ollama）の3モデルに送る。`--models` を省略した場合も
この3モデルが対象になる。

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation model-check \
  --run-label gate0 \
  --models jev-1.14,gpt-6-luna-decision,ollama:d3:4b \
  --max-frames 2 \
  --condition both
```

- モデル指定は、接頭辞なしが OpenCode Go、`ollama:<model>` がローカル Ollama。
- OpenCode Go は System One 決定 API の chat completion ではない。画像は 1568px 以内に
  縮小・EXIF 除去した JPEG として `assets` に base64 で入れ、
  `TypeSafe-Danger-Zone-Images: true` ヘッダーを付ける。
- Ollama は `http://127.0.0.1:11434/v1/systemone` に、同じ正規化済み JPEG を
  トップレベルの `images`（base64）として送る。リモート送信は行わない。
  モデル初回ロードで時間がかかる場合は `--timeout-seconds 180` などを付ける。
  `list_cost_usd` はリモート API の費用がないため `null` になる。
- 結果は `model_check.jsonl` と `model_check_summary.json` に保存され、`gate0.md` に反映される。
- 応答の型（choice の allowlist 外など）は失敗として記録し、推測で補正しない。
- Phase 0 のカテゴリ候補は技術確認用に既定カテゴリの有効なものを使う。本番 DB は開かない。
- 参考: 公開情報では `jev-1.14` は入力 $0.042/1M tokens・ZDR、`gpt-6-luna-decision` は
  入力 $0.10/1M tokens（272K tokens 以下）・30日保持（ZDR ではない）。
  実際の応答の `usage.opencode.list_cost` を `model_check.jsonl` に記録する。
- リモート2モデルを実行すると、選択したフレームのカメラ画像と画面テキストが外部に送られる。
  内容を確認してから実行する。ローカルのみで確認する場合は
  `--models ollama:d3:4b` を指定する。

### 4. ゲートレポートの確認

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation report --run-label gate0
```

`logs/activity_camera_validation/gate0/gate0.md` を開き、次を確認して判断メモを書く。

- 画角に机の表面と手元（スマホ・タブレット・食事）が入っているか（画像を目視）
- 向き・ピント・明るさ（低シャープネスとして記録されたフレームも確認）
- 画面とカメラの取得時刻差が目標2秒以内か
- ロック中がスキップされ、スキップ件数が集計されているか
- 各モデル（リモート・ローカル）が画像入力と型付き回答を返し、応答時間・費用が許容範囲か

合格したら、続行するモデルとロック中の扱いを `gate0.md` に記録する。

## 後片付け

検証データを削除する場合は、内容を確認してから run ディレクトリごと削除する
（`frames` 内のカメラ画像と `metadata` の OCR・クリップボード文字列も消える）。

```bash
rm -rf logs/activity_camera_validation/gate0
```

検証の途中で作った run も同様に削除する。Vault や iCloud には保存していない。
