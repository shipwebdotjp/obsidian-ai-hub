---
sidebar_position: 1
title: ワークフローの概要
---

# ワークフロー（グラフ実行）

ワークフローは、人間が Web UI で設計する **Node / Edge グラフ** です。
制御とデータフローは決定的に実行され、Agent Node の LLM 出力は JSON Schema で検証されて
型付きで後続 Node へ渡されます。

自由文をその場で LLM が解釈する [Task Agent](../features/task-agent.md) とは異なり、
ワークフローは「あらかじめ人間が設計した定型フロー」を繰り返し実行する用途に向いています。

## 向いている用途

仕様で想定されている代表例は次のとおりです。

1. 機能追加の計画 → レビュー → 改稿 → 実行。Planner が計画し、Reviewer の判定で改稿ループを回し、承認後に実行します。
2. 文脈付きリサーチ。Vault / 活動 / 既存テーマを読み取り、テーマを整えてからリサーチを実行し、結果を保存します。
3. 定型タスクの承認付き自動化。人間が設計した Capability グラフを手動実行します。

## 入口

| 操作 | 場所 |
| --- | --- |
| 一覧・新規作成・テンプレートから作成 | [`/workflows`](/reference/web-ui-map) |
| AI による下書き生成（Workflow Designer） | `/workflows`（**AIで下書きを作成**） |
| ユーザーテンプレートの利用・編集・削除・import / export | `/workflows`（ユーザーテンプレート領域） |
| Revision 履歴・最近の Run・改名・削除 | `/workflows/:workflowId` |
| 公開 Revision の Template 保存・JSON / YAML export | `/workflows/:workflowId` |
| 定義の確認・実行 | `/workflows/:workflowId`（**開く** からエディタへ） |
| グラフエディタ | `/workflows/revisions/:revisionId/edit` |
| Run 詳細 | `/workflows/runs/:runId` |

API は `/api/v1/workflows/...` 配下で、他の API と同じ Bearer トークン認証を要求します。
Workflow 詳細の **公開中の Revision** カードは定義の確認と実行の入口です。**開く** を押すと
エディタが開き、定義の確認と Run の作成はエディタで行います。

CLI から import・検証・公開・実行する場合は `--workflow-import` / `--workflow-validate` /
`--workflow-publish` / `--workflow-run` を使います。詳細は [CLI リファレンス](../reference/cli.md)
を参照してください。

## 基本の流れ

```mermaid
flowchart LR
    A[Workflow を作成] --> B[draft Revision を編集]
    B --> C[検証]
    C -->|OK| D[公開 published]
    D --> E[Run 作成]
    E --> F{plan_required / Agent を含む?}
    F -->|はい| F2{承認スキップ有効?}
    F -->|いいえ| H[自動実行]
    F2 -->|いいえ| G[waiting_approval で承認待ち]
    F2 -->|はい| H
    G -->|承認| H
    H --> I[完了 / 未完了 / 失敗]
```

1. Workflow を作成すると、空の `draft` Revision が 1 つ作られます。
2. エディタで Node と Edge を組み、`inputs_schema` を定義します。
3. **検証** に合格したら **公開** します。公開した Revision は不変になります。
4. 公開中の Revision をエディタで開き、**実行入力** を入れて **実行** します。`plan_required` の
   Capability か Agent Node を含む場合は `waiting_approval` になり、Run 詳細で **承認** するまで
   実行されません。**承認なしで実行する** を有効にした Workflow は承認なしで実行されます。
5. Run 詳細で進捗・Node 状態・出力・Event を確認します。

## Workflow の改名・削除

Workflow 詳細（`/workflows/:workflowId`）から本体を管理できます。

- **改名・説明・承認設定の変更**: ヘッダーの **編集** で名前・説明・**承認なしで実行する**
  を変更し **保存** します。名前は空にできません。
- **削除**: ヘッダーの **Workflow を削除** で確認後、Workflow 定義と実行履歴をまとめて削除します。
  次の場合は削除できません（先に解消してください）。
  - 終端していない Run（承認待ち・HITL 待ち・要確認待ち・停止要求中など）が残っている。
  - Scheduler Job（定期・one-shot）の対象になっている。ジョブ側で対象を変更または削除してください。

削除は取り消せません。実行履歴と、Run が生成した画像などのメディアも一緒に消えるため、
残したい場合は削除しないでください。
個別の Revision（下書き・旧版）だけを消す場合は、Revision 行の **削除** を使います
（公開済み Revision は削除できません）。旧版は **旧版を表示** を押すと一覧に現れます。

## 関連ページ

- [用語と状態](concepts.md)
- [エディタの使い方](editor.md)
- [Node リファレンス](nodes.md)
- [データの受け渡し](data-flow.md)
- [Run・承認・復旧](runs.md)
- [テンプレート](templates.md)
- [制約とトラブルシューティング](limits.md)
