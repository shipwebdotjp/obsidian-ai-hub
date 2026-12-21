# 活動ログ区間化（段階6）仕様と操作シナリオ契約

状態: 実装済み（2026-12-19）。

- 決定記録: [ai_wiki/10-Decisions-Integrations.md](../../ai_wiki/10-Decisions-Integrations.md)
- 関連: [活動ログ改善プラン](plan.md)、[段階5A 本番接続](stage5-connection.md)（候補の
  入力源は本仕様に置き換え）、[段階5B カメラ観測](stage5-camera.md)

## 1. 目的

活動ログの正本を、15分ごとの点観測 `activity_logs` から区間ネイティブの
`activity_segments` へ置き換える。時間・割合・主ウィンドウは決定論的に
計算し、LLM は区間の意味付けだけを判断する。解釈は区間確定後・翌日
バッチで行い、本人への確認フィードバックは求めない。画面スクリーンショットの
取得範囲と保持ルールは [screenshot-retention.md](screenshot-retention.md) に分離する。

`activity_logs` テーブルと既存データは削除しない。ただしアプリの実行
経路は同テーブルを読み書きせず、互換ビューとフォールバックも持たない。
旧点ログは履歴として置き去りにする。

## 2. 構成

```text
観測層
  PC sampler（10秒・既存LaunchAgent拡張）
    前面窓＋表示中ウィンドウ上位5件、入力種別の単調カウンタ（回数のみ）、idle、ロック
  画面証拠collector（同プロセス内バックグラウンドワーカー）
    変化・アイドル復帰・900秒アンカーでフォーカスウィンドウのJPEG
    （失敗時はフォーカスディスプレイ）＋OCR＋マスク済みクリップボード
    画像は SCREENSHOT_PATH、証拠JSONL は logs/activity_evidence/
  カメラ常駐プロセス（既存LaunchAgent統合）
    ローカルVision在席検出（既定30秒・画像保存なし・logs/activity_camera/presence/）
    facts-v2 VLM（既存5分間隔・採用属性 person_present / object_use のみ）
        │ 読み取り専用の生データ
        ▼
時間層（activity/timeline.py）
  区間会計: 状態別秒数、アプリ/窓別秒数と%、主窓、表示中窓分布、入力密度、
  切り替え、短い脱線、在席・カメラ事実、観測欠落
  区間化: 1分ビン上のペナルティ付き最適分割（DP）。区間コストは
  前景コンテキストと状態の時間加重条件付きエントロピー＋区間ペナルティ
  （既定1200秒相当）。最小300秒・最大3600秒、離席が続く区間でエピソードを
  区切る。画面証拠・在席サンプルは境界にせず区間内の材料として保持し、
  観測がない狭い区間（既定300秒未満）は統合される。活動時間60秒未満の
  ブロックは記録しない。
  確定: `state='sealed'` の区間は凍結し、未確定サフィックスだけを再分割する。
  当日は最新観測から `seal_lag_seconds`（既定300秒）より前に終わった区間を
  sealed、末尾の進行中区間を provisional にする（過去日は全件 sealed）。
        ▼
解釈層（activity/interpretation.py・頻繁な増分バッチ＋夜間回収）
  確定済み（sealed）の未解釈区間だけを証拠パッケージにし、既定8区間までを
  1リクエストにまとめる（provisional は対象外）→ LLM →
  区間ごとに検証・保存 → activity_segments
```

新しい常駐プロセスは増やさない。画面証拠は既存 sampler 内の単一
ワーカー（最新トリガーへ合流・失敗してもサンプリングを止めない）で
処理し、在席検出と facts-v2 は既存カメラ常駐プロセスの単一ストリーム
から供給する（facts 取得中はストリームを一時停止し、デバイスを二重に
開かない）。

## 3. 区間レコード `activity_segments`

| グループ | 主な内容 |
| --- | --- |
| 識別・時間 | `segment_id`（開始時刻・主ラベル・証拠IDから決定的に生成）、`activity_date`、`start_at`、`end_at`、`duration_seconds`、`segmenter_version` |
| 決定論的集計 | `time_stats_json`（状態・アプリ・窓の秒数と%、主窓、表示中窓、入力集計、切り替え、在席カバレッジと競合、カメラ集計、unknown理由） |
| 証拠参照 | `evidence_json`（証拠ID、画面証拠の抜粋、カメラ事実、スクリーンショットパス） |
| 解釈結果 | `summary`、`category_id`、`keywords_json`、`project_id`、`status`、`confidence`、`unknown_reasons_json`、`parallel_activities_json` |
| 解釈状態 | `interpretation_status`（pending/done/failed）、試行回数、失敗理由、`evidence_hash`、プロンプト版、provider/model、`interpreted_at` |

- 解釈は `evidence_hash` 単位で冪等。同じ証拠の再構築では解釈を保持し、
  証拠が変わった区間だけ pending へ戻す。
- 解釈は `activity_interpretation.batch_size`（既定8、1〜20）区間を
  1回のLLMリクエストにまとめる。返却JSONは `{"segments": [...]}` で、
  入力と同じ `segment_id` の項目を区間ごとに検証・保存する。通信・パース
  失敗はバッチ全件をfailed、個別の欠落・不正項目はその区間だけfailedにし、
  同じバッチの正常な区間は保存する。証拠パッケージには代表的な画面証拠・
  カメラ事実（各最大8件、OCR抜粋300文字）だけを含め、画像パスは送らない。
- `state='provisional'` の末尾区間はLLM解釈の対象にせず、プランナー画面で
  「進行中（未確定）」として主アプリ・主ラベルだけを表示する（候補確定不可）。
- `activity_interpretation.max_tokens`（既定16384、1024〜32768）を解釈リクエストの
  出力上限に使う。`activity_interpretation.seal_lag_seconds`（既定300、1〜3600秒）で
  当日区間を確定するまでのラグを調整する。
- 既存の定期ジョブは15分ごとに `activity log`（既定: 前日と当日）を実行し、
  昨日の末尾確定と当日の増分確定・未解釈確定区間の小バッチ解釈を回収する。
- LLM 出力はカテゴリID・プロジェクトIDの allowlist と enum で検証して
  から書き込む。検証失敗・タイムアウト時は failed として試行を数え、
  部分書き込みをしない。時間・割合・主窓は LLM に変更させない。
- プロンプトは `config/prompts/activity_segment_interpretation.md`。
  カメラ採用属性と同じ境界を守り、画像そのものは解釈 LLM へ渡さない。

## 4. 在席検出（ローカルVision）

- `VNDetectHumanRectanglesRequest`（上半身）を常駐ストリームの最新
  フレームで実行する。信頼度既定0.5、間隔既定30秒。
- ヒステリシス: 検出で即 present、直近60秒以内の検出では present を
  保持、60秒連続未検出で absent、それ以外は unknown。
- ロック中・ストリーム失敗・古いフレームは `capture_skipped` / `failed`
  として記録し、不在とみなさない。実測（M1 Pro・1920x1080画像158枚）では
  既存VLMラベル比で検出率87.8%・誤検出0件、1枚約13msだった。

## 5. 読み手

日次サマリー、ダッシュボード、プランナー活動候補、リサーチ検索、
day-context はすべて `activity_segments` を読む。候補生成は区間の
投影（最低5分・過去・確定記録と50%以上重ならないもの）で、旧
15分セッション化とフォールバックは削除した。カテゴリのリネーム・
旧名補完も区間テーブルへ追随する。

## 6. 操作シナリオ契約

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| カメラ在席・事実取得 | カメラデバイス、設定、既存facts-v2 | `frame_id`、presenceの`sampled_at` | 5分facts JSONL、presence JSONL、5分JPEG | 時間層・証拠収集 | ロック中・デバイス失敗・推論失敗はfailed/capture_skippedを記録し、absentとみなさない | ローカル画像・JSONL追記 |
| 画面証拠取得 | 変化トリガー、OCR、クリップボード（マスク済み） | `evidence_id`、`captured_at`、`capture_scope` | SCREENSHOT_PATHのウィンドウ/ディスプレイJPEG、evidence JSONL | 区間生成・解釈バッチ | 取得/OCR失敗は証拠なしとして記録し、推測テキストを作らない。ウィンドウ失敗はディスプレイへフォールバック | ローカル画像・テキスト保存（画面画像は [screenshot-retention.md](screenshot-retention.md) の保持ルールで間引く） |
| 区間生成 | 10秒sampler・presence・画面証拠・カメラfacts、既存sealed区間 | `segment_id`、`evidence_hash`、`state` | `activity_segments` にsealed/provisional行 | 解釈バッチ、プランナー表示 | 観測欠落はunknown/gapとして保持し、区間を捏造しない。既存sealedは再分割しない | ローカルDB追記 |
| 区間解釈バッチ | sealed区間の証拠パッケージ（複数区間まとめ）、カテゴリ・プロジェクト、設定済みLLM | `segment_id`、`evidence_hash` | 検証済み解釈フィールドを区間単位で原子的に更新 | サマリー、ダッシュボード、プランナー候補 | 通信・パース失敗はバッチ全件をfailed、欠落・検証失敗はその区間だけfailedとして試行を数え再試行する。provisionalは送信しない。不正な部分は書き込まない | 設定されたLLMプロバイダーへの外部送信 |
| 正本切替 | 既存`activity_logs`、新`activity_segments` | schema migration v103、`segment_id` | v103で新テーブルを作成。旧テーブルは変更・削除せず、実行経路から参照しない | 全ての読み手 | 作成失敗時はロールバック。旧テーブルはそのまま | なし（旧テーブルのDROPは行わない） |

## 7. 対象外

- スクリーンショットの取得範囲・保持ルールの詳細は
  [screenshot-retention.md](screenshot-retention.md) を正とする（旧記述の
  「画像の自動削除はしない」は画面スクリーンショットについて置き換え）
- カメラ画像・カメラ事実JSONL・証拠JSONLの自動保持期限・清掃・専用削除機能
- `activity_logs` の物理削除・新正本へのデータ移行
- 旧15分ログを入力とする互換ビュー、フォールバック、比較レポートの正本利用
- 本人確認フィードバックの収集・精度学習ループ
- 新しいLaunchAgentの追加
