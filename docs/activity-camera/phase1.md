# Phase 1 実行手順（自然日の撮影とラベル付け）

[検証計画](plan.md) の Phase 1 を回すための手順。Phase 0 の実機ゲートが完了している前提。
データはすべて `logs/activity_camera_validation/<run-label>/`（git-ignored）に保存され、
本番 DB・Vault・プランナー・スケジューラには接続しない。

## 1. 自然日の撮影（2〜3日）

デスクにいる想定時間帯に、5分間隔で撮影する。日ごとに同じ `--run-label` へ追記する。

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation capture \
  --run-label phase1 \
  --camera "iPhone SE" \
  --interval-seconds 300 \
  --duration-seconds 28800 \
  --resume \
  --no-report
```

- `--duration-seconds 28800` は8時間。実際にデスクにいる時間に合わせて調整する。
- `--resume` を付けると既存のフレーム・スキップ記録に追記する（初日もそのまま実行してよい）。
  2日目以降も同じコマンドでOK。
- 画面ロック中・ロック状態を取得できない場合は撮影せずスキップし、`frames.jsonl` には
  書き込まない。件数は `metadata/capture_summary.json` の `skipped` に記録される。
- 離席中の空のデスクもそのまま写る。自然日の撮影で狙った曖昧ケース（食事しながら動画、
  手元のタブレット・スマホ等）が写らなかった場合は、同じ日に短時間の追加撮影を行ってよい。
  追加撮影も同じ `--run-label phase1 --resume` で撮影し、ラベル画面で該当ブロックの
  「区分」を `追加撮影 (targeted)` にする。
- `capture_summary.json` の `camera_quality.low_sharpness_frames` にピントの甘いフレームが
  記録される。判断への影響は Phase 2 の評価で確認する。

## 2. 1日の終わりにラベル付け

撮影したその日の終わりに、30分ブロック単位でラベルを付ける。

### 2-1. レビューページを生成

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation label-page \
  --run-label phase1 \
  --date 2026-12-18
```

生成された以下のファイルをブラウザで開く。

```text
logs/activity_camera_validation/phase1/labels/2026-12-18.review.html
```

- 30分ブロックごとに、その時間帯のカメラ画像と時刻が並ぶ。画像は「その時間に何をしていたか
  思い出す手がかり」として見る。正解は本人の記憶ベースで付ける（写真に写っている事実の
  確認ラベルは作らない）。
- 各ブロックで次を入力する。
  - **主な活動**: カテゴリ、`不明（unknown）`、`不在・離席（away）` のいずれか。
    覚えていない場合や判断できない場合は無理に埋めず `不明` を選ぶ。
  - **確信度**: はっきり覚えている（`clear`）／曖昧・覚えていない（`uncertain`）。
  - **区分**: 自然日（`natural`）／追加撮影（`targeted`）。
  - **併行していた活動**: 任意。複数選択できる。
  - **例外フレーム**: ブロックの主活動と違うことを短時間だけしたフレームがあれば、
    そのフレームにチェックを付けて活動カテゴリとメモを付ける。無理に全部付ける必要はない。
  - **メモ**: 任意。
- 入力内容はブラウザの localStorage に自動保存される。ページを閉じても同じブラウザで開き直せば
  続きから編集できる。
- 入力が終わったら **JSONをダウンロード** を押す。`labels-YYYY-MM-DD.json` が保存される。
- 既存のラベル JSON を編集したい場合は「JSONを読み込む」から読み込める。

### 2-2. ラベルを確定して取り込む

ダウンロードした JSON を検証して `labels/<date>.json` に保存する。

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation import-labels \
  --run-label phase1 \
  --date 2026-12-18 \
  --file ~/Downloads/labels-2026-12-18.json
```

- ブロックの欠落、フレームIDの不一致、カテゴリIDの不正などはエラーになり、保存されない。
- 主活動が未入力のブロックがあっても保存はできるが、集計では未完了として除外される。
- `predictions/` にモデル評価結果が存在する場合は、内容が異なるラベルで上書きできない
  （モデル評価後にラベルを上書きしないため）。修正が必要なら新しい版として扱う。
- 2〜3日分を同様に撮影・ラベル付けする。

## 3. ラベルの確認

```bash
uv run python - <<'PY'
import json
from pathlib import Path
from obsidian_ai_hub.activity.camera_validation.labels import label_progress
run = Path("logs/activity_camera_validation/phase1")
for path in sorted((run / "labels").glob("*.json")):
    doc = json.loads(path.read_text())
    print(path.name, label_progress(doc))
PY
```

全ブロックが入力済み（または意図した `不明`）であれば Phase 2 のモデル評価に進める。

## 後片付け

検証終了後、レポートを確認してから run ディレクトリを削除する。

```bash
rm -rf logs/activity_camera_validation/phase1
```

`frames` のカメラ画像と `metadata` の OCR・クリップボード文字列も含めて削除される。
Vault や iCloud には保存していない。リモートモデルを使う場合、評価対象フレームの
カメラ画像と画面テキストは OpenCode Go に送られる。ローカルの `ollama:d3:4b` は
loopback の Ollama にのみ送信する。
