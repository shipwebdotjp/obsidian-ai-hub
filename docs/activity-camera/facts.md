# カメラ事実ラベルと事実抽出の手順（段階 2-1 / F案）

[Activity Log 改善の方向性プラン](../activity-log/plan.md) の段階 2-1 を回すための手順。
活動カテゴリの正解ではなく、画像から読み取れる事実（在席、手元の端末、食事の手掛かり、
画質、診断用の向き・動作）だけを評価する。データはすべて
`logs/activity_camera_validation/<run-label>/`（git-ignored）に保存し、本番 DB・プランナー・
activity_logs には接続しない。

## 1. 既存フレームに事実ラベルを付ける

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation fact-label-page \
  --run-label phase1 \
  --date 2026-12-17
```

生成されるページをブラウザで開く。

```text
logs/activity_camera_validation/phase1/facts/2026-12-17.review.html
```

- 1 フレームずつ表示される。回答は記憶や推測ではなく、画像から読み取れる事実だけにする。
- 項目:
  - 人物: 在席 / 不在 / 判別不能
  - 身体・顔の向き: PC 方向 / 手元方向 / その他 / 判別不能
  - 手元の対象（複数選択、該当なし可）: スマホ / タブレット / 食器 / 書籍・紙 / その他 / 判別不能。
    手に持っているものだけでなく、机の上など画像内で確認できるものもチェックする。
    食器にはマグカップ・水筒など飲み物の容器も含め、書籍・紙にはメモパッドやノートも含める。
    PC周辺機器（キーボード・マイク・モニター・スピーカー等）や据え置き家電は「その他」に含めない。
    人物が不在のときは身体・顔の向きは「判別不能」。
    何も写っていないと確認できる場合だけ「該当なし」、判別できない場合は「判別不能」。
  - 画像品質: 良好 / ピント甘い / 暗い / 画角外 / 判別不能
  - メモ（任意）
- 自動の品質指標（低シャープネス・暗い等）は回答を誘導しないよう画面に表示しない。
- 入力の負担を減らすため、前のフレームの回答（人物・向き・手元の対象・画像品質）を
  引き継げる。既定では「次へ進むとき未回答なら前の回答を引き継ぐ」が有効。
  画面の「前の回答を引き継ぐ」ボタンで、現在のフレームへ明示的にコピーもできる（メモはコピーしない）。
- 入力はブラウザの localStorage に自動保存される。「JSONをダウンロード」で
  `facts-YYYY-MM-DD.json` を保存する。

取り込み:

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation import-facts \
  --run-label phase1 \
  --date 2026-12-17 \
  --file ~/Downloads/facts-2026-12-17.json
```

- フレームIDの欠落・順序不一致、allowlist 外の値、`判別不能` と他項目の併用はエラーになり保存されない。
- 既存の事実ラベルがある状態で `fact_predictions/` に予測結果が存在する場合は内容を変更できない
  （評価後のラベル上書き防止）。内容が同一の再取り込みだけは成功する。
- ローカル抽出をラベル入力より先に開始していても、ラベルファイルが未作成であれば初回取り込みは可能。
  その後の変更は予測結果があるとロックされる。

## 2. ローカルモデルで事実抽出する

既定ではローカル `ollama:d3:4b` のみを使う（loopback 限定、画像はローカル送信のみ）。
プロンプト版は既定で `facts-v2`。

- `facts-v1`: 物が「写っているか」（`hand_object_choices` / `hand_objects`）
- `facts-v2`: 物を「使っているか／置いてあるだけか」（`object_use`: `in_use` / `placed_only` /
  `not_visible` / `unknown`）

```bash
# 全フレーム（ローカル）
uv run python -m obsidian_ai_hub.activity.camera_validation extract-facts \
  --run-label phase1 \
  --models ollama:d3:4b

# 件数を絞る場合
uv run python -m obsidian_ai_hub.activity.camera_validation extract-facts \
  --run-label phase1 \
  --models ollama:d3:4b \
  --max-frames 5

# 旧プロンプト版の再現・比較
uv run python -m obsidian_ai_hub.activity.camera_validation extract-facts \
  --run-label phase1 \
  --models ollama:d3:4b \
  --prompt-version facts-v1
```

- 出力は `fact_predictions/<model>.jsonl` に追記する。モデル・プロンプト版・試行回数・生レスポンス・
  検証結果・構造化した事実・遅延・使用トークン・費用を記録する。
- 集計はプロンプト版ごとに行う。`facts-report` は既定で `facts-v2` を見るため、
  自然日（Phase 1）の `facts-v1` レポートを再生成する場合は `--prompt-version facts-v1` を付ける。
- 一時的な通信失敗と形式不正（JSON不正・allowlist外）は、同じキーに対して最大 2 回目まで試行する。
  成功した初回結果は上書きしない。再実行時は成功済みキーをスキップする。
- リモート候補（`jev-1.14`、`gpt-6-luna-decision`）で比較する場合は、
  `--allow-remote` を明示し、1 回の実行あたり最大 10 フレームに限定する。送信対象は予測レコードの
  `frame_id` で確認できる。画像を外部へ送る判断は本人の同意範囲で行う。

## 3. レポートを確認する

```bash
uv run python -m obsidian_ai_hub.activity.camera_validation facts-report \
  --run-label phase1 \
  --prompt-version facts-v1
```

`logs/activity_camera_validation/phase1/facts_report.md` が生成される。

- モデル別の試行数・失敗数・形式不正数・成功フレーム・平均応答・費用
- 属性ごとの一致率、「人間が確実な場面でモデルが不明を返した割合」、逆に「人間が不明でモデルが
  断定した件数」、両者断定時の不一致率
- 手元の対象ごとの誤検出（false positive）・見落とし（false negative）・件数
- 低シャープネス・暗い・低コントラストのフレーム層別
- 正例・負例が 3 件未満の属性は「結論付けない」として明記する

## 4. 評価後の後片付け（本人確認後）

評価完了後、レポートと事実ラベル・集計値・評価コードを残し、カメラ画像・生レスポンスを含む
検証データを削除する。削除前に件数を確認し、削除後の残存が 0 件であることを記録する。
