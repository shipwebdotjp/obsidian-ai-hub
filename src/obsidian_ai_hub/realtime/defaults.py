from __future__ import annotations

SPEECH_EAGERNESS_OPTIONS = ("low", "medium", "high")
SPEECH_PACE_OPTIONS = ("slow", "normal", "fast")
BACKCHANNEL_POLICY_OPTIONS = ("none", "moderate", "frequent", "very_frequent")
IDLE_TIMEOUT_MIN = 5
IDLE_TIMEOUT_MAX = 60

DEFAULT_ASSISTANT_NAME = ""
DEFAULT_USER_NAME = ""
DEFAULT_TONE = "簡潔で自然に話す。親しみやすく落ち着いた口調。"
DEFAULT_SPEECH_PACE = "normal"
DEFAULT_BACKCHANNEL_POLICY = "moderate"
DEFAULT_INTERRUPTION_POLICY = "ユーザーが話し始めたら発話を止め、最後まで聞いてから応答する。"
DEFAULT_PATIENCE = "質問や回答のあとはユーザーの番として、沈黙だけで追いかけない。"
DEFAULT_IN_PROGRESS_SPEECH = "バックエンドでの処理中は、短く確認してから待つ。"
DEFAULT_EXTRA = ""

# Voice API names documented for GPT-Live; custom/authorized voices remain valid.
SUPPORTED_VOICES = (
    "harema", "shida", "yomna", "nader", "pearl", "quartz", "ripple", "halo",
    "vesper", "aabha", "willow", "stone", "gleam", "meridian", "bossa", "tempo",
    "beacon", "delta", "cinder", "calandria", "compas", "hornero", "luciernaga",
    "destello", "senda", "lino", "nuri", "juni", "flitz", "brise", "sillage",
    "nira", "noeul", "sandeul", "bailin", "tanyang", "yaz", "orkun",
)
