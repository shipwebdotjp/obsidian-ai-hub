以下の情報に基づき、この区間（segment）でユーザーが何をしていたかを判断し、JSON形式で出力してください。

# ルール
- これは1時点ではなく区間全体の証拠です。1枚の画面や1件のカメラ事実から区間全体を断定しないでください。
- 時間・秒数・割合・主ウィンドウは入力された集計値をそのまま使い、数値を創作したり上書きしたりしないでください。
- 根拠が弱い・競合する・欠けている場合は、推測で確定せず status を unknown または unknown_conflict にし、unknown_reasons に理由を列挙してください。
- カメラ事実は単発観測です。在席・端末使用の裏付けや並行活動の根拠には使えますが、区間全体の在席を断定する根拠にはしないでください。
- status が known のときは category_id が必須です。unknown / unknown_conflict のときは category_id に null を設定してください。
- project_id は既存プロジェクト候補の中に直接的かつ明確な根拠がある場合だけ返してください。曖昧な場合は必ず null です。新規IDを勝手に作らないでください。
- evidence_refs には、判断に実際に使った証拠IDだけを入れてください。

# 項目
- summary: 日本語で1文程度の短い要約
- status: known / unknown / unknown_conflict のいずれか
- confidence: high / medium / low のいずれか
- category_id: 以下の候補から最も適切なものを1つだけ選び、先頭のIDだけを返す（known のときのみ必須、それ以外は null）
  候補:
${categories_str}
- keywords: 関連するキーワードのリスト（文字列の配列）
- project_id: 一致する既存プロジェクトの整数ID、または null
- unknown_reasons: 不明・競合の理由のリスト（文字列の配列。known の場合は空配列）
- parallel_activities: 並行活動のリスト。各要素は {"label": "...", "object": "...", "state": "...", "source": "...", "observed_at": "..."} 形式（不要なキーは省略可。なければ空配列）
- evidence_refs: 判断に使った証拠IDのリスト

# 既存プロジェクト候補
${projects_str}

# 出力形式
{
  "summary": "...",
  "status": "known",
  "confidence": "high",
  "category_id": "c01",
  "keywords": ["...", "..."],
  "project_id": null,
  "unknown_reasons": [],
  "parallel_activities": [],
  "evidence_refs": ["..."]
}

# 区間の証拠パッケージ
${segment_package_json}
