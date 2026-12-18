# 段階 2-2 追加シーン撮影手順

[Activity Log 改善の方向性プラン](../activity-log/plan.md) の段階 2-2 を回すための
ガイド付き撮影ツール。人間が画面の指示どおりの状態を作り、「撮影」ボタンを押す。
正解（期待する事実）は撮影前にシナリオ定義へ固定されているため、撮影後のラベル付けは
必要ない。データは `logs/activity_camera_validation/<run-label>/`（git-ignored）にのみ保存する。

## 使用カメラ

2026-12-18 以降の追加検証・デスク撮影では **HD Pro Webcam C920** を使う。
iPhone SE の Continuity Camera は接続時のチャイム音が気になるため見送った。
Phase 1 の自然日フレーム（iPhone SE）と追加シーン（C920）はカメラが異なるため、
集計・比較の際はカメラ差を明記する。

## 起動

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation targeted-capture \
  --run-label phase2_targeted
```

既定のカメラは `HD Pro Webcam`（HD Pro Webcam C920）。別のカメラを使う場合は
`--camera` か `--camera-index` を指定する。

- ループバック（`127.0.0.1`）でローカル Web UI を起動し、既定でブラウザを開く。
  開かない場合は `--no-open` を付ける。表示された URL を手動で開いてもよい。
- 別の run にしたい場合は `--run-label` を変える。途中再開は `--resume`。
- 1シーンあたりの撮影枚数は `--frames-per-scene`（既定 2）。全 6 シーンで計 12 枚。
- `Ctrl+C` で停止する。撮影のたびに状態が保存されるため、途中で止めても `--resume` で続けられる。

## シーンと期待する事実

PC画面は同じまま（例: ブラウザかエディタを開いたまま）にし、机の上の物も指示されたもの
以外は動かさない。

| # | シーン | 指示の概要 | 人物 | 向き | 使用中 | 置いてあるだけ |
|---|---|---|---|---|---|---|
| 1 | PC操作（物は置いてあるだけ） | PC画面を見てキーボード/マウス操作。物は触らない | 在席 | PC方向 | なし | スマホ・タブレット・食器・書籍/紙 |
| 2 | 離席 | 椅子から離れてカメラ外へ。PC画面と物はそのまま | 不在 | 判別不能 | なし | スマホ・タブレット・食器・書籍/紙 |
| 3 | スマホを使っている | スマホを手に取り画面を見て操作 | 在席 | 手元方向 | スマホ | タブレット・食器・書籍/紙 |
| 4 | タブレットを使っている | タブレットを手に取り画面を見て操作 | 在席 | 手元方向 | タブレット | スマホ・食器・書籍/紙 |
| 5 | 飲食している | マグカップを持ち上げて飲む／食べ物を食べる | 在席 | 手元方向 | 食器 | スマホ・タブレット・書籍/紙 |
| 6 | 書籍・紙を見ている／書いている | メモパッドやノートを手に取って見る／書く | 在席 | 手元方向 | 書籍/紙 | スマホ・タブレット・食器 |

`object_use` の値は `in_use` / `placed_only` / `not_visible` / `unknown`。
この追加シーンは「写っているか」ではなく「使っているか、置いてあるだけか」を
分けて評価するためのもの。

## 保存されるもの

```text
logs/activity_camera_validation/phase2_targeted/
  frames/<date>/<frame_id>.jpg
  metadata/frames.jsonl          # 既存 capture と同じ形式 + source=targeted と期待事実
  metadata/skips.jsonl           # ロック中・撮影失敗の記録
  metadata/targeted_capture.json # シーンごとの進捗と期待事実
```

各フレームには `source="targeted"`、`scenario_id`、`scenario_title`、`capture_index`、
`expected_facts`（`person_present`、`head_direction`、`object_use`）を記録する。
自然日（Phase 1）のフレームとは run を分けて集計する。

## 撮影後の評価

撮影した追加シーンは `facts-v2`（使用中／置いてあるだけ）で抽出し、撮影前に固定した
`expected_facts` と比較する。

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation extract-facts \
  --run-label phase2_targeted \
  --models ollama:d3:4b

uv run python -m obsidian_ai_hub.activity.camera_validation targeted-facts-report \
  --run-label phase2_targeted
```

`logs/activity_camera_validation/phase2_targeted/targeted_facts_report.md` が出力される。
人物・向きの一致に加え、`object_use` ごとに `in_use` 検出・見逃し、`placed_only` の正解、
`placed_only→in_use` の誤検出、フレーム別の期待→予測を確認する。

## 注意

- 画面ロック中・画面取得不可・カメラ取得失敗のフレームは進捗に数えず、`skips.jsonl` に理由を記録する。
- 撮影時の画面スクリーンショットは OCR 後に削除され、カメラ画像とメタデータだけが残る。
- 既定ではカメラ画像を外部に送らない。ローカル `ollama:d3:4b` などで検証する。
