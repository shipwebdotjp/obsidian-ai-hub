from __future__ import annotations

from datetime import date

from obsidian_ai_hub.planner import recurring
from obsidian_ai_hub.utils import config as app_config


def _weekday_rule(monkeypatch, rule):
    monkeypatch.setattr(app_config, "REGULARLY_WEEKDAY_EVENTS", [rule])
    monkeypatch.setattr(app_config, "REGULARLY_DATE_EVENTS", [])
    return recurring.expand_recurring(date(2026, 11, 21), date(2026, 11, 21))


def test_explicit_id_drives_source_ref(monkeypatch):
    items = _weekday_rule(
        monkeypatch,
        [
            [1, 2, 3, 4, 5],
            ["土"],
            0,
            "定例",
            2,
            "09:00",
            "10:00",
            {"id": "weekly_meeting"},
        ],
    )
    assert len(items) == 1
    assert items[0]["rule_id"] == "weekly_meeting"
    assert items[0]["source_ref"] == "weekly_meeting:2026-11-21"
    assert items[0]["auto_record"] is True


def test_time_change_keeps_fallback_identity(monkeypatch):
    first = _weekday_rule(
        monkeypatch,
        [[1, 2, 3, 4, 5], ["土"], 0, "定例", 2, "09:00", "10:00"],
    )[0]
    second = _weekday_rule(
        monkeypatch,
        [[1, 2, 3, 4, 5], ["土"], 0, "定例", 2, "09:30", "10:30"],
    )[0]
    assert first["rule_id"] == second["rule_id"]
    assert first["start_time"] == "2026-11-21T09:00:00+09:00"
    assert second["start_time"] == "2026-11-21T09:30:00+09:00"


def test_title_change_creates_new_fallback_identity(monkeypatch):
    first = _weekday_rule(
        monkeypatch,
        [[1, 2, 3, 4, 5], ["土"], 0, "定例A", 2, "09:00", "10:00"],
    )[0]
    second = _weekday_rule(
        monkeypatch,
        [[1, 2, 3, 4, 5], ["土"], 0, "定例B", 2, "09:00", "10:00"],
    )[0]
    assert first["rule_id"] != second["rule_id"]


def test_duplicate_explicit_ids_disable_auto_record(monkeypatch):
    items = _weekday_rule(
        monkeypatch,
        [
            [1, 2, 3, 4, 5],
            ["土"],
            0,
            "定例A",
            2,
            "09:00",
            "10:00",
            {"id": "same"},
        ],
    )
    assert items[0]["auto_record"] is True

    # A second rule with the same explicit ID is only visible when it matches
    # the same date; expand both by replacing the rule list with two duplicates.
    monkeypatch.setattr(
        app_config,
        "REGULARLY_WEEKDAY_EVENTS",
        [
            [
                [1, 2, 3, 4, 5],
                ["土"],
                0,
                "定例A",
                2,
                "09:00",
                "10:00",
                {"id": "same"},
            ],
            [
                [1, 2, 3, 4, 5],
                ["土"],
                0,
                "定例B",
                2,
                "11:00",
                "12:00",
                {"id": "same"},
            ],
        ],
    )
    items = recurring.expand_recurring(date(2026, 11, 21), date(2026, 11, 21))
    assert len(items) == 2
    assert all(item["auto_record"] is False for item in items)


def test_invalid_explicit_id_falls_back_and_disables_auto_record(monkeypatch):
    items = _weekday_rule(
        monkeypatch,
        [
            [1, 2, 3, 4, 5],
            ["土"],
            0,
            "定例",
            2,
            "09:00",
            "10:00",
            {"id": "Invalid ID"},
        ],
    )
    assert items[0]["rule_id"].startswith("auto_")
    assert items[0]["auto_record"] is False


def test_identical_rules_are_deduplicated(monkeypatch):
    rule = [[1, 2, 3, 4, 5], ["土"], 0, "定例", 2, "09:00", "10:00"]
    monkeypatch.setattr(
        app_config, "REGULARLY_WEEKDAY_EVENTS", [rule, [*rule]]
    )
    monkeypatch.setattr(app_config, "REGULARLY_DATE_EVENTS", [])
    items = recurring.expand_recurring(date(2026, 11, 21), date(2026, 11, 21))
    assert len(items) == 1


def test_ambiguous_auto_rule_ids_disable_auto_record(monkeypatch):
    monkeypatch.setattr(
        app_config,
        "REGULARLY_WEEKDAY_EVENTS",
        [
            [[1, 2, 3, 4, 5], ["土"], 0, "定例", 2, "09:00", "10:00"],
            [[1, 2, 3, 4, 5], ["土"], 0, "定例", 2, "10:00", "11:00"],
        ],
    )
    monkeypatch.setattr(app_config, "REGULARLY_DATE_EVENTS", [])
    items = recurring.expand_recurring(date(2026, 11, 21), date(2026, 11, 21))
    assert len(items) == 2
    assert items[0]["rule_id"] == items[1]["rule_id"]
    assert all(item["auto_record"] is False for item in items)
