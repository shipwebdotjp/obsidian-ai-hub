from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from obsidian_ai_hub.activity.observations import (
    Observation,
    load_pc_observations,
    load_screen_observations,
)

JST = timezone(timedelta(hours=9))


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 17, hour, minute, second, tzinfo=JST)


def test_observation_serializes_interval_and_point_with_jst():
    interval = Observation(
        source="pc_sampler",
        scope="interval",
        source_id="pc:1",
        valid_from=_at(10, 0),
        valid_to=_at(10, 0, 10),
        facts={"state": "active_input"},
        provenance={"sampler": "activity_pilot"},
    )
    payload = interval.to_dict()
    assert payload["valid_from"] == "2026-12-17T10:00:00+09:00"
    assert payload["valid_to"] == "2026-12-17T10:00:10+09:00"
    assert payload["facts"] == {"state": "active_input"}
    point = Observation(
        source="screen_15m",
        scope="point",
        source_id="screen:1",
        observed_at=_at(10, 0),
        facts={"category": "開発"},
    )
    assert point.to_dict()["observed_at"] == "2026-12-17T10:00:00+09:00"
    with pytest.raises(ValueError):
        Observation(source="bad", scope="point", source_id="x", observed_at=_at(10, 0))
    with pytest.raises(ValueError):
        Observation(source="pc_sampler", scope="interval", source_id="x")


def test_load_pc_observations_reads_pilot_intervals(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = [
        {
            "sampled_at": _at(10, 0).isoformat(),
            "app_name": "Safari",
            "window_title": "Home / X",
            "idle_seconds": 1,
            "is_locked": False,
        },
        {
            "sampled_at": _at(10, 0, 10).isoformat(),
            "app_name": "Safari",
            "window_title": "Home / X",
            "idle_seconds": 1,
            "is_locked": False,
        },
        {
            "sampled_at": _at(10, 0, 20).isoformat(),
            "app_name": "Code",
            "window_title": "a.py",
            "idle_seconds": 1,
            "is_locked": False,
        },
    ]
    (pilot_dir / "2026-12-17.jsonl").write_text(
        "\n".join(json.dumps(item) for item in samples) + "\n"
    )
    observations = load_pc_observations(
        pilot_dir, date(2026, 12, 17), date(2026, 12, 17)
    )
    assert len(observations) == 2
    first = observations[0]
    assert first.source == "pc_sampler"
    assert first.scope == "interval"
    assert first.facts["state"] == "active_input"
    assert first.facts["label"] == "X"
    assert first.provenance["sampler"] == "activity_pilot"
    assert first.valid_from == _at(10, 0)
    assert first.valid_to == _at(10, 0, 10)


def test_load_screen_observations_readonly_and_allowlisted(tmp_path):
    db_path = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE activity_logs (
            activity_date TEXT, occurred_at TEXT, app_name TEXT,
            window_title TEXT, category TEXT, category_id TEXT,
            summary TEXT, keywords TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO activity_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "2026-12-17",
            _at(10, 0).isoformat(),
            "YouTube",
            "video",
            "インプット・読書",
            "c05",
            "動画を視聴",
            '["動画", "読書"]',
        ),
    )
    conn.commit()
    conn.close()
    before = db_path.read_bytes()
    observations = load_screen_observations(
        db_path, date(2026, 12, 17), date(2026, 12, 17)
    )
    assert db_path.read_bytes() == before
    assert len(observations) == 1
    obs = observations[0]
    assert obs.source == "screen_15m"
    assert obs.scope == "point"
    assert obs.observed_at == _at(10, 0)
    assert obs.facts["category"] == "インプット・読書"
    assert obs.facts["keywords"] == ["動画", "読書"]
    assert set(obs.facts) == {
        "category",
        "category_id",
        "summary",
        "keywords",
        "app_name",
        "window_title",
    }
    assert load_screen_observations(None, date(2026, 12, 17), date(2026, 12, 17)) == []
