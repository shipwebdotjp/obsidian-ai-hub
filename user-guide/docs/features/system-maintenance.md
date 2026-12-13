---
sidebar_position: 14
title: システムメンテナンス診断
---

# システムメンテナンス診断

システムメンテナンス診断は CLI 実行ログ（`command_runs`）と LLM コール履歴
（`llm_call_logs`）から失敗を検出し、原因と対策を LLM で診断して HITL に提案する仕組みです。
承認した提案は対象プロジェクトのコーディングタスクとして起票されます。

日次ジョブ `system_maintenance` として登録できます。`jobs/jobs.local.sample.yml` では
毎日 7:00 の設定で無効になっています。`system_maintenance.project_id` を設定してから
有効化してください。手動でも実行できます。

```bash
uv run -m obsidian_ai_hub ops system-maintenance
```

## 処理の流れ

1. 直近 24 時間（既定）の失敗と、長時間 `running` のままの実行を収集します。
2. `コマンド + 例外型 + 正規化した例外メッセージ` などの fingerprint でまとめます。
   LLM コールの失敗が CLI 実行に紐づく場合は、その実行の根拠としてまとめます。
3. 未診断の fingerprint だけを LLM に渡し、原因・対策・重要度・実装指示を
   JSON で受け取ります。LLM に渡すのはメタデータと traceback のみで、
   プロンプト / レスポンス本文は渡しません。トークンや API キーなどは送信前に伏せ字にします。
4. 提案を HITL（表示種別 `システム保守`）に登録します。LINE 通知は best-effort です。
5. 承認された提案ごとに、対象プロジェクトへコーディングタスクを 1 件起票します。
   実行は通常のコーディングワーカーが行います。

診断対象は観測回数の多い順に `max_findings` 件までです。超えた分は次回の診断に回ります。
診断そのものは読み取りのみで、リポジトリを変更しません。変更は承認後の
コーディングタスクだけです。

なお、プロセス強制終了などで終了状態が記録されなかった実行は、スケジューラの
巡回時に `failed`（例外種別 `StaleRunning`、メッセージ `No terminal status
recorded`）へ回収されます（猶予は `stale_running_hours`）。回収時刻を基準に
1 回だけ診断対象になるため、同じ実行が繰り返し提案されることはありません。

## 設定

`config/config.yml` の設定例です。

```yaml
system_maintenance:
  provider: openai
  model: gpt-5.6-terra
  project_id: 1          # 起票先の登録済みプロジェクト ID（必須）
  window_hours: 24
  max_findings: 10
  stale_running_hours: 6
  resolve_missing_runs: 3
  max_traceback_chars: 4000
  # 省略時は config/prompts/system_maintenance_diagnosis.md
  prompt_path: /path/to/your/config/prompts/system_maintenance_diagnosis.md
```

- `project_id` は Web UI の **プロジェクト** で登録済みの ID を指定します。
  未設定・不正な場合は診断開始時にエラーで停止し、起票は行われません。
- `window_hours` は収集対象の期間、`max_findings` は 1 回に診断する最大件数です。
- `resolve_missing_runs` 回連続で観測されなかった fingerprint は `resolved` になります。
- `max_traceback_chars` は LLM に渡す traceback 1 件あたりの上限です。
- 環境変数（`SYSTEM_MAINTENANCE_PROJECT_ID` など）でも上書きできます。

## 提案のライフサイクル

同じ fingerprint を毎回提案しないよう、状態を `system_maintenance_findings`
テーブルに保持します。実行ログの 30 日クリーンアップとは独立しています。

| 状態 | 意味 |
| --- | --- |
| `open` | 未診断。次回の診断対象。 |
| `proposed` | HITL 提案中。 |
| `coding_created` | 承認済みでコーディングタスクを起票済み。 |
| `dismissed` | 見送り。 |
| `resolved` | 一定回数観測されず解消とみなした状態。再発時は `open` に戻る。 |

HITL の各提案には「コーディングタスクを起票」と「見送り」の選択肢があります。
見送ると `dismissed` になり、起票を選ぶと対象プロジェクトにコーディングタスクが作られます。

起票に失敗した場合（Web サーバー停止中など）は `open` に戻し、HITL 実行は
失敗理由を記録して終了します。次回の診断で再度提案されます。診断の開始時には、
HITL 実行が消失・失敗・キャンセルされたままの `proposed` と、コーディング実行 ID を
持たない `coding_created` も `open` に戻します。

コーディングセッションは fingerprint ごとの固定タイトルで再利用します。同じ障害の
承認をやり直しても、`Idempotency-Key`（fingerprint と最初に観測した日時）が同じ間は
同じコーディング実行に集約されます。障害が `resolved` になったあと再発した場合は、
最初に観測した日時が変わるため別の実行になります。

## 制約

- 起票されるコーディングタスクの実行には Web サーバー（実行ワーカー）が必要です。
  承認時点でワーカーが停止している場合は起票せず、失敗として記録します。
- 収集できるのは実行ログに記録された失敗だけです。`main.py` の実行ログを通らない
  外部コマンドや、記録を経由しない一部の LLM コール（コーディングオーケストレーター、
  エージェントのサブエージェント呼び出し）は対象外です。
- 実行ログの保持は 30 日です。長期の傾向分析はこの期間に限られます。
- 自動修正は行いません。対策の適用はコーディングタスクのレビューと完了確認を経ます。

## 関連

- [実行ログ](../operations.md#実行ログを見る)
- [HITL](hitl.md)
- [コーディング](coding.md)
- [ジョブ管理](jobs.md)
