以下の区間（segments）のリストについて、各区間でユーザーが何をしていたかを判断し、JSON形式で出力してください。
複数の区間を1回にまとめて渡していますが、判断は区間ごとに独立して行い、必ず入力と同じ `segment_id` を返してください。

# ルール
- これは1時点ではなく各区間の証拠です。1枚の画面や1件のカメラ事実から区間全体を断定しないでください。
- 区間には複数のアプリ・画面証拠・短い切り替えが含まれます。要約は「だいたいこの時間は何をしていたか」が分かる粒度にし、主な活動と並行活動を区別してください。
- 時間・秒数・割合・主ウィンドウは入力された集計値をそのまま使い、数値を創作したり上書きしたりしないでください。
- 根拠が弱い・競合する・欠けている場合は、推測で確定せず status を unknown または unknown_conflict にし、unknown_reasons に理由を列挙してください。
- カメラ事実は単発観測です。在席・端末使用の裏付けや並行活動の根拠には使えますが、区間全体の在席を断定する根拠にはしないでください。
- status が known のときは category_id が必須です。unknown / unknown_conflict のときは category_id に null を設定してください。
- project_id は既存プロジェクト候補の中に直接的かつ明確な根拠がある場合だけ返してください。曖昧な場合は必ず null です。新規IDを勝手に作らないでください。
- evidence_refs には、判断に実際に使った証拠IDだけを入れてください。
- カテゴリ・プロジェクトの候補は全区間で共通です。

# カテゴリ候補
${categories_str}

# 既存プロジェクト候補
${projects_str}

# 出力形式
{
  "segments": [
    {
      "segment_id": "入力のsegment_id",
      "summary": "日本語で1文程度の短い要約",
      "status": "known",
      "confidence": "high",
      "category_id": "c01",
      "keywords": ["...", "..."],
      "project_id": null,
      "unknown_reasons": [],
      "parallel_activities": [],
      "evidence_refs": ["..."]
    }
  ]
}

# 入力区間
${segments_json}
