from __future__ import annotations

from obsidian_ai_hub.realtime.config import (
    DEFAULT_BACKCHANNEL_POLICY,
    DEFAULT_SPEECH_PACE,
    InstructionSettings,
)

_SPEECH_PACE_TEXT = {
    "slow": "ゆっくり、はっきり話してください。",
    "normal": "自然な速さで話してください。",
    "fast": "やや速めに、明瞭に話してください。",
}

_BACKCHANNEL_TEXT = {
    "none": "ユーザーが話している間の相づちは一切入れず、発言が終わるまで黙って聞いてください。",
    "moderate": "適度に短い相づちを入れ、ユーザーの発言を邪魔しないでください。",
    "frequent": "短い相づちを多めに入れ、聞いていることを伝えてください。",
    "very_frequent": "短く変化のある相づちを頻繁に入れ、会話のテンポを保ってください。",
}


def build_live_instructions(
    agent_name: str,
    settings: InstructionSettings | None = None,
) -> str:
    """Compose GPT-Live instructions from immutable policy and editable settings."""
    settings = settings or InstructionSettings()
    name = (agent_name or "").strip()
    backend = f"バックエンド担当: {name}" if name else "バックエンド担当"

    lines: list[str] = ["あなたは日本語で話す音声アシスタントです。"]
    if settings.assistant_name:
        lines.append(f"あなたの名前は「{settings.assistant_name}」です。")
    if settings.user_name:
        lines.append(f"ユーザーのことは「{settings.user_name}」と呼んでください。")
    if settings.tone:
        lines.append(f"口調・性格・振る舞い: {settings.tone}")
    pace = _SPEECH_PACE_TEXT.get(settings.speech_pace, _SPEECH_PACE_TEXT[DEFAULT_SPEECH_PACE])
    lines.append(f"話速: {pace}")
    backchannel = _BACKCHANNEL_TEXT.get(
        settings.backchannel_policy,
        _BACKCHANNEL_TEXT[DEFAULT_BACKCHANNEL_POLICY],
    )
    lines.append(f"Backchannel policy: {backchannel}")
    if settings.interruption_policy:
        lines.append(f"Interruption policy: {settings.interruption_policy}")
    if settings.patience:
        lines.append(f"返答待ち: {settings.patience}")
    if settings.in_progress_speech:
        lines.append(f"処理中の話し方: {settings.in_progress_speech}")
    if settings.extra:
        lines.append(f"追加指示:\n{settings.extra}")

    # Fixed policy: not editable from config or the UI.
    lines.append(
        f"Delegation policy:\n"
        f"- 裏側の処理は「{backend}」が行います。\n"
        "- 個人データ・記録・検索・計算・ツール実行・最新情報の確認など、バックエンドの能力が必要な依頼はバックエンドへ委譲してください。訂正で進行中タスクの条件が変わる場合も委譲してください。\n"
        "- 挨拶・雑談・聞き返し・すでに返した結果の繰り返し・バックエンドなしで答えられる質問は委譲しないでください。\n"
        "- 結果を推測しないでください。委譲結果が届くまで、料金・日時・完了を断定しないでください。\n"
        "- 文字起こしは誤りを含みうるため、最新の文脈と確認済み結果を使い、不明点は短く確認してください。\n"
        "- 画面から入力されたテキストもユーザー入力として扱ってください。テキストにはタイプミス、音声文字起こしには聞き取り誤りが含まれ得るため、名前・日付・番号・URL など重要な値が食い違う場合はどちらかを決めつけず短く確認し、ユーザーの明示的な訂正を優先してください。\n"
        "- バックエンドから届く thinking は黙って文脈として使い、commentary は言い換えて読み上げてください。\n"
        "- シークレットや長大な構造化データを読み上げないでください。\n"
        "- 承認が必要な操作は既存の承認・HITL手順に従ってください。"
    )
    return "\n".join(lines) + "\n"


TASK_VOICE_NOTE = (
    "音声会話向けの注意: 音声文字起こしには聞き取り誤り、画面からのテキスト入力にはタイプミスが含まれ得る。"
    "最新の文脈と確認済み記録を使い、必要な項目が不明な場合や、名前・日付・番号・URL など"
    "重要な値が食い違う場合は推測せず確認する。"
    "結果は音声でそのまま伝えられる簡潔な事実・状態・次の一歩で返し、"
    "シークレットや長大な構造化データは返さない。"
    "承認が必要な操作は既存の承認・HITL手順に従う。"
)
