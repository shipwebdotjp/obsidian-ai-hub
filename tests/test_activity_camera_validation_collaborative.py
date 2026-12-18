from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from obsidian_ai_hub.activity.camera_validation.collaborative_prototype import (
    build_candidate_cards,
    category_names,
    generate_collaborative_prototype,
    load_category_options,
    render_prototype_html,
)


def _entry(
    frame_id: str,
    *,
    status: str,
    category: str | None,
    summary: str,
    person: str | None,
    in_use: list[str] | None = None,
    pc_state: str = "active_input",
    screen_distance: float | None = 2.0,
    candidate: dict | None = None,
    unknowns: list[str] | None = None,
) -> dict:
    return {
        "frame_id": frame_id,
        "captured_at": f"{frame_id}:00+09:00",
        "pc": {
            "state_at_frame": pc_state,
            "app_name_at_frame": "Code",
            "state_seconds": {"active_input": 120.0, "idle_afk": 30.0},
            "top_foreground": [{"label": "Code", "seconds": 120.0}],
        },
        "screen": {
            "occurred_at": f"{frame_id}:00+09:00",
            "distance_minutes": screen_distance,
            "category": category,
            "summary": summary,
        }
        if category is not None
        else None,
        "current_candidate": candidate,
        "camera": {
            "observed_at": f"{frame_id}:00+09:00",
            "scope": "single_frame",
            "person_present": person,
            "in_use_objects": in_use or [],
            "object_use": {
                "smartphone": "placed_only",
                "tablet": "in_use" if "tablet" in (in_use or []) else "placed_only",
                "tableware": "placed_only",
                "book_paper": "placed_only",
            },
            "head_direction_diagnostic": "hand",
        },
        "shadow_recommendation": {
            "status": status,
            "text": "placeholder",
            "unknowns": unknowns
            if unknowns is not None
            else ["単発フレームの観測であり、この時刻以外の区間全体の在席・離席は確定しない"],
        },
        "comparison": {"change_type": "no_change", "reference_presence": "present"},
    }


def _shadow_report() -> dict:
    candidate = {
        "match": "contains",
        "category": "開発",
        "start_at": "2026-12-17T23:02:00+09:00",
        "end_at": "2026-12-17T23:30:00+09:00",
        "summary": "開発作業",
        "title": "開発",
    }
    return {
        "run_label": "phase1",
        "date": "2026-12-17",
        "entries": [
            _entry(
                "2026-12-17T23:02",
                status="present_with_in_use",
                category="開発",
                summary="開発作業。YouTubeの作業用BGMを流している。",
                person="present",
                in_use=["tablet"],
                candidate=candidate,
            ),
            _entry(
                "2026-12-17T21:12",
                status="likely_away",
                category="事務・記録",
                summary="Gmailを確認している。",
                person="absent",
                pc_state="idle_afk",
                candidate={
                    **candidate,
                    "category": "事務・記録",
                    "start_at": "2026-12-17T21:02:00+09:00",
                    "end_at": "2026-12-17T21:17:00+09:00",
                },
            ),
            _entry(
                "2026-12-17T20:32",
                status="unknown_conflict",
                category="事務・記録",
                summary="通知を確認している。",
                person="absent",
                pc_state="active_input",
                candidate=None,
                screen_distance=8.0,
            ),
        ],
    }


def test_build_candidate_cards_fields_confidence_and_choices():
    cards = build_candidate_cards(_shadow_report())
    by_id = {card["frame_id"]: card for card in cards}

    present = by_id["2026-12-17T23:02"]
    assert present["time_label"] == "23:02〜23:30"
    assert present["time_source"] == "current_candidate"
    assert present["primary_activity"]["category"] == "開発"
    assert present["confidence"] == "high"
    assert [item["label"] for item in present["concurrent_activities"]] == [
        "タブレット操作"
    ]
    assert present["background_info"]
    assert present["quick_choices"] == []

    away = by_id["2026-12-17T21:12"]
    assert away["primary_activity"]["category"] is None
    assert away["primary_activity"]["is_placeholder"] is True
    assert away["confidence"] == "low"
    actions = [choice["action"] for choice in away["quick_choices"]]
    assert actions.count("dismiss") == 1
    categories = [
        choice.get("category")
        for choice in away["quick_choices"]
        if choice["action"] == "set_category"
    ]
    assert set(categories) == {"入浴", "趣味・休憩", "その他"}

    conflict = by_id["2026-12-17T20:32"]
    assert conflict["primary_activity"]["category"] is None
    assert conflict["confidence"] == "low"
    # Conflict offers both accepting the screen candidate and away choices.
    assert any(
        choice["action"] == "accept_screen" and choice["category"] == "事務・記録"
        for choice in conflict["quick_choices"]
    )
    assert any(choice["action"] == "dismiss" for choice in conflict["quick_choices"])
    # Screen summary is 8 minutes away, but status is unknown/conflict -> low.
    assert conflict["evidence"]["screen"]["distance_minutes"] == 8.0


def test_build_candidate_cards_confidence_medium_when_unknowns_exist():
    report = _shadow_report()
    report["entries"][0]["shadow_recommendation"]["unknowns"].append("一部の手元の物は判別不能")
    cards = build_candidate_cards(report)
    assert cards[0]["confidence"] == "medium"


def test_candidate_cards_group_observations_in_same_candidate_block():
    report = _shadow_report()
    report["entries"].append(
        _entry(
            "2026-12-17T23:27",
            status="likely_away",
            category="その他",
            summary="システム設定を表示。",
            person="absent",
            pc_state="idle_afk",
            candidate=report["entries"][0]["current_candidate"],
        )
    )
    cards = build_candidate_cards(report)
    assert len(cards) == 3
    merged = next(card for card in cards if card["time_label"] == "23:02〜23:30")
    assert merged["frame_ids"] == [
        "2026-12-17T23:02",
        "2026-12-17T23:27",
    ]
    assert merged["status"] == "mixed_observations"
    assert merged["confidence"] == "low"
    assert len(merged["evidence"]["cameras"]) == 2
    assert len(merged["evidence"]["screens"]) == 2
    assert any(
        choice["action"] == "dismiss" for choice in merged["quick_choices"]
    )


def test_render_prototype_html_embeds_cards_without_reference_labels():
    cards = build_candidate_cards(_shadow_report())
    html = render_prototype_html(
        run_label="phase1", date="2026-12-17", cards=cards
    )
    match = re.search(
        r'<script id="bootstrap" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None
    embedded = json.loads(match.group(1).replace("<\\/", "</"))
    assert embedded["run_label"] == "phase1"
    assert len(embedded["cards"]) == 3
    assert embedded["cards"][0]["candidate_id"].startswith("proto_")
    assert "reference_presence" not in json.dumps(embedded)
    assert "localStorage" in html


def test_candidate_cards_presence_variants_are_not_mixed():
    report = _shadow_report()
    present_entry = report["entries"][0]
    second_present = json.loads(json.dumps(present_entry))
    second_present["frame_id"] = "2026-12-17T23:07"
    second_present["captured_at"] = "2026-12-17T23:07:00+09:00"
    second_present["shadow_recommendation"]["status"] = "present"
    second_present["camera"]["in_use_objects"] = []
    report["entries"].append(second_present)
    cards = build_candidate_cards(report)
    merged = next(card for card in cards if card["time_label"] == "23:02〜23:30")
    assert merged["status"] == "present_with_in_use"
    assert merged["confidence"] == "high"
    assert merged["quick_choices"] == []


def test_load_category_options_reads_active_user_categories(tmp_path):
    db_path = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE categories (category_id TEXT, name TEXT, archived INTEGER, sort_order INTEGER)"
    )
    conn.executemany(
        "INSERT INTO categories VALUES (?, ?, ?, ?)",
        [
            ("c01", "開発", 0, 10),
            ("c14", "奉仕", 0, 130),
            ("c15", "集会", 0, 140),
            ("c99", "旧カテゴリ", 1, 5),
        ],
    )
    conn.commit()
    conn.close()
    assert load_category_options(db_path) == ["開発", "奉仕", "集会"]
    assert load_category_options(tmp_path / "missing.sqlite3") == category_names()


def test_generate_collaborative_prototype_uses_db_categories(tmp_path):
    run_dir = tmp_path / "phase1"
    shadow_dir = run_dir / "shadow" / "2026-12-17"
    shadow_dir.mkdir(parents=True)
    (shadow_dir / "shadow_recommendations.json").write_text(
        json.dumps(_shadow_report(), ensure_ascii=False)
    )
    db_path = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE categories (category_id TEXT, name TEXT, archived INTEGER, sort_order INTEGER)"
    )
    conn.execute(
        "INSERT INTO categories VALUES ('c14', '奉仕', 0, 130)"
    )
    conn.commit()
    conn.close()
    result = generate_collaborative_prototype(
        run_dir=run_dir, day="2026-12-17", db_path=db_path
    )
    html = Path(result["html_path"]).read_text(encoding="utf-8")
    match = re.search(
        r'<script id="bootstrap" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None
    embedded = json.loads(match.group(1).replace("<\\/", "</"))
    assert "奉仕" in embedded["categories"]
    saved = json.loads(Path(result["cards_path"]).read_text())
    assert "奉仕" in saved["categories"]


def test_generate_collaborative_prototype_writes_outputs(tmp_path):
    run_dir = tmp_path / "phase1"
    shadow_dir = run_dir / "shadow" / "2026-12-17"
    shadow_dir.mkdir(parents=True)
    shadow_path = shadow_dir / "shadow_recommendations.json"
    shadow_path.write_text(
        json.dumps(_shadow_report(), ensure_ascii=False, indent=2)
    )
    result = generate_collaborative_prototype(
        run_dir=run_dir, day="2026-12-17"
    )
    assert Path(result["cards_path"]) == (
        run_dir / "prototype" / "2026-12-17" / "candidate_cards.json"
    )
    assert Path(result["html_path"]) == (
        run_dir / "prototype" / "2026-12-17" / "collaborative_recording.html"
    )
    assert Path(result["html_path"]).exists()
    saved = json.loads(Path(result["cards_path"]).read_text())
    assert len(saved["cards"]) == 3
    assert saved["source_shadow"] == str(shadow_path)


def test_cli_collaborative_prototype(tmp_path):
    import obsidian_ai_hub.activity.camera_validation.cli as cli

    run_dir = tmp_path / "phase1"
    shadow_dir = run_dir / "shadow" / "2026-12-17"
    shadow_dir.mkdir(parents=True)
    (shadow_dir / "shadow_recommendations.json").write_text(
        json.dumps(_shadow_report(), ensure_ascii=False)
    )
    rc = cli.main(
        [
            "collaborative-prototype",
            "--output-root",
            str(tmp_path),
            "--run-label",
            "phase1",
            "--date",
            "2026-12-17",
        ]
    )
    assert rc == 0
    assert (
        run_dir
        / "prototype"
        / "2026-12-17"
        / "collaborative_recording.html"
    ).exists()

    assert (
        cli.main(
            [
                "collaborative-prototype",
                "--output-root",
                str(tmp_path),
                "--run-label",
                "phase1",
                "--date",
                "bad-date",
            ]
        )
        == 2
    )
    assert (
        cli.main(
            [
                "collaborative-prototype",
                "--output-root",
                str(tmp_path),
                "--run-label",
                "missing",
                "--date",
                "2026-12-17",
            ]
        )
        == 1
    )
