# 段階 3 シャドー推薦の試作手順

PC 時間層（Activity pilot）、既存の画面要約（`activity_logs`）、採用したカメラ事実
（`facts-v2`）を代表フレームで重ね、現行の活動候補から何が変わるかをローカルで確認する。
本番の `activity_logs`・プランナー DB・既存 API は書き換えない。出力は
`logs/activity_camera_validation/<run-label>/shadow/<date>/` にのみ保存する。

## 手順

1. 対象にする少数の代表フレームだけ `facts-v2` を抽出する（`phase1` は既存の iPhone SE 取得）。
   ```bash
   uv run python -m obsidian_ai_hub.activity.camera_validation extract-facts \
     --run-label phase1 \
     --models ollama:d3:4b \
     --prompt-version facts-v2 \
     --frame-id 2026-12-17T20:32 \
     --frame-id 2026-12-17T21:12
   ```

2. シャドー推薦を生成する（DB は readonly 接続で読むだけ）。
   ```bash
   uv run python -m obsidian_ai_hub.activity.camera_validation shadow-recommendations \
     --run-label phase1 \
     --date 2026-12-17
   ```

   `--frame-id` を省略すると、その日付で `facts-v2` 予測があるフレームを対象にする。
   `--pilot-dir` と `--db` で参照先を差し替えられる。

3. 出力を確認する:
   - `logs/activity_camera_validation/phase1/shadow/2026-12-17/shadow_recommendations.md`
   - `logs/activity_camera_validation/phase1/shadow/2026-12-17/shadow_recommendations.json`

## 出力の読み方

- `shadow_recommendation` は主活動を確定せず、`screen_facts`（画面要約）、`pc_facts`（撮影時刻の
  PC 状態と前後5分の状態）、`camera_facts`（撮影時刻の単発の `person_present` / `object_use`）を
  分けて保持する。
- カメラ観測は単発フレームとして扱い、その時刻以外の区間全体へ拡張しない。
  「離席の可能性」は撮影時点で在席が確認できない場合にだけ表現する。
- 撮影時点でカメラが不在でも、同じ時刻の PC 時間層が `active_input` の場合は
  「観測が競合」として状態を `unknown_conflict` にし、在席・離席を確定しない。
- 現行活動候補は撮影時刻を含むものだけを使い、含まない場合は「なし」とする
  （5分を超えて離れた候補は表示しない）。
- `comparison.change_type` は参照ラベル（Phase 1 の事実ラベル `person_present`）を使って、
  画面のみの推定からどう変わったかを分類する。推薦生成には参照ラベルを使わない。
  - `prevents_misassertion`: 画面のみは活動を断定していたが、カメラの不在・不明で弱めた
  - `useful_info_loss`: 画面のみでは在席が正しかったが、カメラ不明で不明にした
  - `new_misrecognition`: カメラの在席判定が参照ラベルと逆
  - `adds_off_pc_activity`: 在席確認に加えて、使用中の手元の物を追加した
  - `no_change`: 大きな変化なし
  - `unknown_reference`: 参照ラベルが不明で比較不能
- 代表フレーム少数での試作なので、結果は候補の形と表現を確認するためのもの。統計的な結論は出さない。
