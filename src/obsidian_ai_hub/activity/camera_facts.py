"""Adopted facts-v2 schema and provider request inputs for camera observations.

Only the typed questions, answer normalization, and request construction shared
with production camera sampling live here. Validation-only label/report code is
intentionally omitted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from obsidian_ai_hub.activity.camera_systemone import (
    build_image_asset,
    encode_image_base64,
)

FACT_PROMPT_VERSION = "facts-v2"
OBJECT_USE_VALUES = ("in_use", "placed_only", "not_visible", "unknown")
PRESENCE_VALUES = ("present", "absent", "unknown")
MODEL_HAND_OBJECTS = ("smartphone", "tablet", "tableware", "book_paper")
FACT_QUESTIONS_NOTE = (
    "画像だけを見て、写っている事実だけを答えてください。"
    "活動カテゴリ、意図、注意の所在、人物の名前、具体的な行為名"
    "（例: 髭脱毛、漫画を読む）は推測しないでください。"
    "判断できない場合は unknown を選んでください。"
)


def _base_fact_questions() -> dict[str, Any]:
    return {
        "person_present": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 画像内に人の姿（顔・上半身・体の一部）が写っているかを選んでください。"
            ),
            "criteria": {
                "present": "人の姿（顔・上半身・体の一部）が画像内にはっきり写っている",
                "absent": "画像内に人の姿が写っていない（空のデスク・部屋など）",
                "unknown": "暗さ・ぶれ・画角などで人の有無を判断できない",
            },
        },
        "head_direction": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 人の顔・視線の向きを選んでください。写っていない・判別できない場合は unknown です。"
            ),
            "criteria": {
                "pc": "顔・視線がPC画面の方向を向いている",
                "hand": "顔・視線が手元・机の方向を向いている",
                "other": "その他の方向を向いている",
                "unknown": "判別できない、または人・顔が写っていない",
            },
        },
        "observed_action": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + " 画像から見える一般的な動作を1つ選んでください（診断用で、活動カテゴリではありません）。"
            ),
            "criteria": {
                "none": "目立つ手元の操作は見えない",
                "holding_device": "端末（スマホ・タブレット等）を手に持っている",
                "eating": "食事・飲食の動作をしている",
                "operating_computer": "PCの操作（キーボード・マウス等）をしている",
                "other": "その他のはっきり見える動作がある",
                "unknown": "判別できない",
            },
        },
        "image_quality": {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE + " 画像の品質・画角を選んでください。"
            ),
            "criteria": {
                "good": "判定に使える画質（明るさ・ピント・画角がおおむね良好）",
                "low_sharpness": "ピントが甘い・ぶれている",
                "dark": "暗くて見えにくい",
                "out_of_frame": "人物・手元が画角外で写っていない",
                "unknown": "画質を判断できない",
            },
        },
        "primary_evidence": {
            "type": "choice",
            "instructions": FACT_QUESTIONS_NOTE + " 判断の主な根拠を選んでください。",
            "criteria": {
                "person_and_hands": "人（顔・体）と手元の両方が写っている",
                "person_only": "人（顔・体）は写っているが手元は明確でない",
                "hands_or_objects_only": "手や物は写っているが人物全体は明確でない",
                "empty_scene": "人のいないデスク・部屋が写っている",
                "unclear": "画像が暗い・ぶれ・画角外などで判別しづらい",
            },
        },
    }


def _build_fact_questions_v2() -> dict[str, Any]:
    questions = _base_fact_questions()
    object_definitions = {
        "smartphone": (
            "スマートフォン",
            "人がスマートフォンを手に持って画面を見る・操作している",
            "スマートフォンが画像内（机の上など）に写っているが、手に持って操作していない",
        ),
        "tablet": (
            "タブレット",
            "人がタブレットを手に持って画面を見る・操作している",
            "タブレットが画像内（机の上など）に写っているが、手に持って操作していない",
        ),
        "tableware": (
            "食器・飲み物容器・食べ物",
            "人がマグカップ・食器・食べ物を手に持って飲む・食べるなど、飲食に使っている",
            "マグカップ・水筒・食器・食べ物などが置いてあるだけで、手に取って飲食していない",
        ),
        "book_paper": (
            "書籍・紙の資料",
            "人がメモパッド・ノート・本・紙を手に取って読む・書く・めくるなどしている",
            "メモパッド・ノート・本・紙が置いてあるだけで、手に取って見たり書いたりしていない",
        ),
    }
    for obj, (label, in_use, placed_only) in object_definitions.items():
        questions[f"use_{obj}"] = {
            "type": "choice",
            "instructions": (
                FACT_QUESTIONS_NOTE
                + f" {label}について、画像内で使っているのか、置いてあるだけか、"
                "写っていないかを選んでください。"
            ),
            "criteria": {
                "in_use": in_use,
                "placed_only": placed_only,
                "not_visible": f"{label}が画像内に写っていない",
                "unknown": (
                    f"{label}の使用状態・有無を判断できない"
                    "（暗さ・ぶれ・画角外・体や物に隠れているなど）"
                ),
            },
        }
    return questions


def build_fact_questions(
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    """Return System One typed questions limited to observable camera facts."""
    if prompt_version != FACT_PROMPT_VERSION:
        raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")
    return _build_fact_questions_v2()


def _choice(answers: dict[str, Any], question_id: str) -> str | None:
    answer = answers.get(question_id) if isinstance(answers, dict) else None
    if not isinstance(answer, dict):
        return None
    choice = answer.get("choice")
    return choice if isinstance(choice, str) else None


def normalize_fact_answers(
    answers: dict[str, Any],
    prompt_version: str = FACT_PROMPT_VERSION,
) -> dict[str, Any]:
    """Convert typed System One answers to the structured fact record."""
    if prompt_version != FACT_PROMPT_VERSION:
        raise ValueError(f"Unsupported prompt_version: {prompt_version!r}")
    base = {
        "person_present": _choice(answers, "person_present"),
        "head_direction": _choice(answers, "head_direction"),
        "observed_action": _choice(answers, "observed_action"),
        "image_quality": _choice(answers, "image_quality"),
        "primary_evidence": _choice(answers, "primary_evidence"),
    }
    object_use = {
        obj: _choice(answers, f"use_{obj}") for obj in MODEL_HAND_OBJECTS
    }
    for obj, state in object_use.items():
        if state is not None and state not in OBJECT_USE_VALUES:
            raise ValueError(f"Invalid object_use state for {obj}: {state!r}")
    return {
        **base,
        "object_use": object_use,
        "in_use_objects": [
            obj for obj in MODEL_HAND_OBJECTS if object_use.get(obj) == "in_use"
        ],
        "placed_only_objects": [
            obj
            for obj in MODEL_HAND_OBJECTS
            if object_use.get(obj) == "placed_only"
        ],
    }


def build_fact_call_inputs(
    entry: dict[str, Any],
    *,
    provider: str,
    prepared_image_path: Path,
) -> dict[str, Any]:
    """Build the provider-specific request inputs for one camera frame."""
    text_context: dict[str, Any] = {
        "captured_at": entry.get("captured_at"),
        "camera_note": "添付された画像は、デスク周りを写したカメラ画像です。",
    }
    if provider == "ollama":
        return {
            "state": text_context,
            "images": [encode_image_base64(prepared_image_path)],
        }
    reference, asset = build_image_asset(prepared_image_path)
    return {
        "state": [text_context, reference],
        "assets": {reference: asset},
    }
