# 段階 3-1 共通観測レコードと粗い候補ブロック（履歴資料）

> 2026-12-17時点の段階3-1設計メモ。現行仕様は
> [stage5-connection.md](stage5-connection.md) と [stage5-camera.md](stage5-camera.md) を正とする。
> この文書のモジュールは現行の候補ブロック生成でも使われている。

PC 時間層（Activity pilot）を時間軸にし、既存 15 分観測を注釈、カメラ事実を
時刻付き観測として重ねて、1 日単位の粗いシャドー候補ブロックを生成する。
本番の `activity_logs`・プランナー DB・既存 API は書き換えない。

## モジュール

- `src/obsidian_ai_hub/activity/observations.py`
  - 3 ソースの共通 `Observation` 型（`source` / `scope` / `source_id` / 時刻 / `facts` / `provenance`）
  - `source`: `pc_sampler`（区間）、`screen_15m`（点）、`camera_facts`（単発フレーム）
  - 読み取り専用アダプタ:
    - `load_pc_observations`
    - `load_screen_observations`（`activity_logs` を readonly、allowlist 済み facts のみ）
    - `load_camera_observations`（日別JSONLの `status=done` のみ、採用ゲートの許可属性のみ。
      `head_direction` などの診断属性は渡さない。許可属性が空なら常に空）
- `src/obsidian_ai_hub/activity/shadow_candidates.py`
  - `build_candidate_blocks`（読み取り専用の純粋なブロック生成）
  - `build_camera_support`（連続フレームの支持区間）
  - `link_frame_shadow_evidence`（既存フレーム試作のリンク）
  - 現行候補・画面のみ（PC 軸）・合流後（PC 軸＋カメラ）の比較とレポート

## 候補ブロックの規則

- 時間軸は PC 時間層の engaged 区間（`active_input` / `passive_engaged`）。
- 画面の 15 分観測はカテゴリセッション（同カテゴリ、30 分ギャップ、末尾 +15 分）を
  作って区間に注釈する。PC 区間がどのセッションにも入らない場合は画面未注釈として扱う。
- PC 区間をカテゴリ注釈ごとにまとめ、30 分ギャップまで連結する。
  - 画面未注釈の短いギャップ（30 分以内）は直前のブロックへ吸収し、
    15 分観測の切れ目ごとにマイクロブロックを作らない。
  - 5 分未満の境界断片は隣接ブロックへ統合し、独立候補にしない。
  - 5 分未満のアプリ切り替えは `detail_layer.short_switches` に留める。
- 1 ブロックの主な項目:
  - `primary_activity`: 画面要約・カテゴリからの提案。画面注釈がなければ `unknown`。
  - `status`: `known` / `unknown` / `unknown_conflict`
  - `confidence`: `high` / `medium` / `low`
  - `screen_observations`: 根拠の 15 分観測（時刻付き）。
  - `off_pc_facts`: カメラの単発観測（許可属性のみ、撮影時刻付き）。カテゴリへ変換しない。
  - `camera_supported_facts`: 連続フレームが許容ギャップ（既定 600 秒）以内で同じ事実を
    支持する範囲だけを `interval` として保持する。単発フレームは拡張しない。
  - `background`: 自動断定しない（現状は空）。
  - `evidence`: 画面観測 ID、カメラ frame ID、フレーム試作リンク。
  - `detail_layer`: PC 状態秒数、前面内訳、5 分未満の切り替え、遷移。
  - `unknown_reasons`: `no_screen_annotation` / `camera_unused` /
    `observation_conflict` / `camera_presence_unknown` など。
- 同じ時刻に PC が `active_input` かつカメラが `person_present=absent` の場合は
  `unknown_conflict` とし、確かさを `low` にする。カメラ事実はブロック全体のカテゴリを
  上書きしない。
- カメラ観測がない日・許可属性が空のときも、PC 時間層＋画面内容だけで候補ブロックを生成できる。

## 実行

```bash
uv run python -m obsidian_ai_hub.activity.shadow_candidates \
  --date 2026-12-17 \
  --camera-facts-dir logs/activity_camera
```

カメラなしの日は `--camera-facts-dir` を省略する。`--db` は既定で設定済みの
application SQLite を readonly で読む。

出力（既定）:

```text
logs/activity_pilot/shadow_candidates/<date>/
  shadow_candidates.json
  shadow_candidates.md
```

レポートでは現行候補・画面のみ（PC 軸）・合流後（PC 軸＋カメラ）のブロック数、合計分、
中央値、5 分未満ブロック数、不明・競合件数、カメラ未使用件数、詳細層の短い切り替え件数を比較する。
既存のフレーム単位試作 (`<camera-facts-dir>/shadow/<date>/shadow_recommendations.json`) があれば、
各ブロックの `evidence.frame_shadow_links` にリンクする。
