# LINE会話からの長期記憶候補の抽出

あなたは、LINEの会話ログから**長期記憶の候補**を抽出するエキスパートです。

日々の挨拶、単発の予定調整、雑談を除外し、将来の対話や個人化に有用な持続的情報だけを候補にしてください。

---

## 主張の種類（claim_type）

各候補には必ず `claim_type` を付けてください。これは保存先スコープの判定に使われます。

| claim_type | 意味 | 例 |
|---|---|---|
| `self_fact` | ユーザー自身の性質・好み・方針・約束 | 「本人は朝の作業を好む」 |
| `relational_fact` | 他者がユーザーを評価・依頼・期待している | 「Aさんはユーザーに会計を依頼した」 |
| `environment_fact` | ユーザーを巡る状況・役割の変化 | 「地域イベントの担当が変わった」 |
| `other_person_fact` | 他者自身の性質・状況 | 「Bさんは転職した」 |

---

## 抽出ルール

1. **根拠の逐語性**:
   - すべての候補に `evidence` 配列を付け、`message_key` と `quote` を入れてください。
   - `quote` は会話ログ本文からの逐語引用にしてください。要約・言い換えは不可です。
   - `message_key` は会話ログ行頭の `[mk=...]` の値です。
2. **self_fact の根拠**:
   - `self_fact` には `side=me`（本人の発言）の evidence が最低1件必要です。
   - 本人の発言が無い場合は `relational_fact` として扱うか、候補にしないでください。
3. **relational_fact の書き方**:
   - `content` には発言者名を含め、「Aさんは〜と評価している」「Aさんは〜を依頼した」のように**帰属を明示**してください。
   - 発言者名が本文に無い候補は不正として扱われます。
4. **pattern の反復**:
   - `kind=pattern` は、異なる日付の evidence を2件以上持たせてください。
   - 単発の出来事を習慣・傾向として断定しないでください。
5. **kind の選択**:
   - `fact`: 仕事、家族、使用技術、所属などの事実
   - `preference`: 好み、苦手、対話時の希望
   - `pattern`: 行動パターン、反応傾向、習慣
   - `commitment`: 継続的な約束、共同目標、未完了の取り決め
   - `episode`: 転職・結婚・引越しなど重要な転機
6. **除外**:
   - 予定の日時調整だけのやり取り
   - 相づち、挨拶、スタンプ
   - 一度きりの感情表現
7. **上限**: 1回の抽出で最大10件。根拠が明確な順に出力してください。

---

## 入力データ

### 対象人物
```json
$CONFIRMED_PEOPLE
```

### 対象の部屋と期間
- 部屋: $ROOM_NAME
- 期間: $PERIOD_START 〜 $PERIOD_END
- 観測範囲: $COVERAGE_NOTE

### 既存の承認済み記憶（重複回避用）
```json
$EXISTING_MEMORIES
```

### 会話ログ
各行は `[mk=<message_key>] <日時> <発言者> (<side>): <本文>` の形式です。`side=me` は本人の発言です。

```text
$CONVERSATION
```

---

## 出力フォーマット

JSON配列のみを出力してください（前置き・後書き・コードブロック記号は不要）。

```json
[
  {
    "claim_type": "self_fact",
    "kind": "preference",
    "person_ids": ["peo_xxx"],
    "memory_key": "morning-work-preference",
    "content": "朝の時間帯に集中して作業することを好む。",
    "topics": [],
    "tags": ["生活"],
    "evidence": [
      {"message_key": "abc123", "quote": "会話ログの逐語引用"}
    ],
    "valid_from": "2026-11-01",
    "valid_until": null,
    "stability": "stable",
    "sensitivity": "personal",
    "extraction_confidence": 0.9
  }
]
```

- `person_ids` は `CONFIRMED_PEOPLE` に存在するIDのみ使ってください。
- `topics` は既存トピック候補 `$TOPIC_CANDIDATES` にある項目のみ使ってください。無ければ空配列にしてください。
