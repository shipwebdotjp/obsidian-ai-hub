import json
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity.pilot_analysis import (
    Interval,
    Sample,
    Session,
    activity_time_breakdown,
    analyze,
    attach_screen_summaries,
    build_baseline_sessions,
    build_daily_breakdown,
    build_hourly_states,
    build_intervals,
    build_sessions,
    classify_activity_label,
    classify_state,
    compare_with_planner,
    cross_check_short_switches_with_baseline,
    find_short_switches,
    format_duration,
    format_percent,
    is_screen_inferable_entry,
    load_planner_entries,
    load_samples,
    planner_time_gap_metrics,
    render_markdown,
    session_length_stats,
    top_apps,
    transition_analysis,
)

JST = ZoneInfo("Asia/Tokyo")


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 6, hour, minute, second, tzinfo=JST)


def _sample(
    moment: datetime,
    *,
    app_name: str = "Code",
    window_title: str = "file.py",
    idle_seconds: float = 1.0,
    is_locked: bool = False,
) -> Sample:
    return Sample(
        sampled_at=moment,
        app_name=app_name,
        window_title=window_title,
        idle_seconds=idle_seconds,
        is_locked=is_locked,
    )


def _interval(
    start: datetime,
    end: datetime,
    *,
    state: str = "active_input",
    app_name: str = "Code",
    window_title: str = "file.py",
) -> Interval:
    return Interval(
        start=start,
        end=end,
        state=state,
        app_name=app_name,
        window_title=window_title,
    )


def test_classify_state_uses_idle_and_passive_heuristics():
    moment = _at(10, 0)
    assert classify_state(_sample(moment, idle_seconds=5)) == "active_input"
    assert classify_state(_sample(moment, idle_seconds=120)) == "idle_afk"
    assert (
        classify_state(
            _sample(
                moment,
                app_name="Safari",
                window_title="YouTube - video",
                idle_seconds=120,
            )
        )
        == "passive_engaged"
    )
    assert (
        classify_state(_sample(moment, app_name="zoom.us", idle_seconds=120))
        == "passive_engaged"
    )
    assert (
        classify_state(_sample(moment, idle_seconds=1, is_locked=True)) == "away"
    )
    missing_idle = Sample(sampled_at=moment, app_name="Code", idle_seconds=None)
    assert classify_state(missing_idle) == "unknown"
    missing_app = Sample(sampled_at=moment, app_name=None, idle_seconds=1)
    assert classify_state(missing_app) == "unknown"
    blank_app = Sample(sampled_at=moment, app_name="  ", idle_seconds=1)
    assert classify_state(blank_app) == "unknown"
    assert (
        classify_state(_sample(moment, app_name="loginwindow", idle_seconds=1))
        == "away"
    )


def test_build_intervals_caps_long_gaps():
    samples = [
        _sample(_at(10, 0)),
        _sample(_at(10, 0, 10)),
        _sample(_at(10, 5)),
    ]
    intervals = build_intervals(
        samples, max_gap_seconds=120, tail_seconds=0
    )
    assert len(intervals) == 2
    assert intervals[0].duration_seconds == 10
    assert intervals[1].start == _at(10, 0, 10)
    assert intervals[1].end == _at(10, 2, 10)
    assert intervals[1].gap_truncated is True


def test_build_sessions_merges_and_breaks_down_states():
    intervals = [
        _interval(_at(10, 0), _at(10, 10), window_title="file"),
        _interval(_at(10, 12), _at(10, 20), window_title="file"),
        _interval(
            _at(10, 20),
            _at(10, 25),
            state="idle_afk",
            window_title="file",
        ),
        _interval(_at(10, 26), _at(10, 30), window_title="file"),
    ]

    sessions = build_sessions(intervals, gap_seconds=600, min_engaged_seconds=60)

    assert len(sessions) == 1
    session = sessions[0]
    assert session.start == _at(10, 0)
    assert session.end == _at(10, 30)
    assert session.active_seconds == 22 * 60
    assert session.idle_seconds == 5 * 60
    assert session.unknown_seconds == 3 * 60
    assert session.engaged_seconds == 22 * 60
    assert session.window_title == "file"
    assert session.sample_count == 3


def test_build_sessions_splits_on_window_title_change():
    intervals = [
        _interval(_at(10, 0), _at(10, 10), window_title="file1"),
        _interval(_at(10, 10), _at(10, 20), window_title="file2"),
    ]

    sessions = build_sessions(intervals, gap_seconds=300, min_engaged_seconds=60)

    assert [session.window_title for session in sessions] == ["file1", "file2"]


def test_build_sessions_counts_unknown_state_as_unknown():
    intervals = [
        _interval(_at(10, 0), _at(10, 5)),
        _interval(_at(10, 5), _at(10, 10), state="unknown"),
        _interval(_at(10, 10), _at(10, 15)),
    ]

    sessions = build_sessions(intervals, gap_seconds=300, min_engaged_seconds=60)

    assert len(sessions) == 1
    assert sessions[0].active_seconds == 10 * 60
    assert sessions[0].unknown_seconds == 5 * 60


def test_build_sessions_splits_on_app_change():
    intervals = [
        _interval(_at(10, 0), _at(10, 10), app_name="Code"),
        _interval(_at(10, 11), _at(10, 20), app_name="Safari"),
    ]
    sessions = build_sessions(intervals, gap_seconds=300, min_engaged_seconds=60)
    assert [session.app_name for session in sessions] == ["Code", "Safari"]


def test_build_sessions_requires_minimum_engaged_time():
    intervals = [_interval(_at(10, 0), _at(10, 0, 30))]
    assert build_sessions(intervals, min_engaged_seconds=60) == []


def test_build_baseline_sessions_merges_by_category():
    rows = [
        {
            "occurred_at": _at(10, 0).isoformat(),
            "category_id": "c1",
            "category": "開発",
            "app_name": "Code",
            "window_title": "a.py",
        },
        {
            "occurred_at": _at(10, 15).isoformat(),
            "category_id": "c1",
            "category": "開発",
            "app_name": "Code",
            "window_title": "b.py",
        },
        {
            "occurred_at": _at(10, 50).isoformat(),
            "category_id": "c1",
            "category": "開発",
            "app_name": "Code",
            "window_title": "c.py",
        },
        {
            "occurred_at": _at(11, 0).isoformat(),
            "category_id": "c2",
            "category": "調査",
            "app_name": "Safari",
            "window_title": "docs",
        },
    ]

    sessions = build_baseline_sessions(rows, gap_minutes=30, tail_minutes=15)

    assert len(sessions) == 3
    assert sessions[0].start == _at(10, 0)
    assert sessions[0].end == _at(10, 30)
    assert sessions[1].start == _at(10, 50)
    assert sessions[1].end == _at(11, 5)
    assert sessions[2].category == "調査"


def _entry(start: datetime, end: datetime) -> dict:
    return {"start_at_dt": start, "end_at_dt": end}


def test_compare_with_planner_reports_pilot_vs_baseline():
    pilot_session = Session(
        start=_at(10, 2),
        end=_at(10, 28),
        app_name="Code",
        window_title="file.py",
        active_seconds=26 * 60,
    )
    pilot_interval = _interval(_at(10, 2), _at(10, 28))
    baseline_session = Session(
        start=_at(10, 0),
        end=_at(10, 45),
        app_name="Code",
        window_title="a.py",
        active_seconds=45 * 60,
        category="開発",
    )
    entries = [_entry(_at(10, 0), _at(10, 30))]

    result = compare_with_planner(
        [pilot_session],
        [pilot_interval],
        [baseline_session],
        entries,
    )

    assert result["pilot"]["coverage_mean"] == 26 / 30
    assert result["baseline"]["coverage_mean"] == 1.0
    assert result["pilot"]["start_error_median_minutes"] == 2
    assert result["pilot"]["end_error_median_minutes"] == 2
    assert result["baseline"]["start_error_median_minutes"] == 0
    assert result["baseline"]["end_error_median_minutes"] == 15


def test_compare_with_planner_clips_to_pilot_window():
    pilot_session = Session(
        start=_at(10, 0),
        end=_at(10, 10),
        app_name="Code",
        window_title="file.py",
        active_seconds=10 * 60,
    )
    pilot_interval = _interval(_at(10, 0), _at(10, 10))
    entries = [_entry(_at(9, 0), _at(11, 0))]

    result = compare_with_planner(
        [pilot_session],
        [pilot_interval],
        [],
        entries,
        window=(_at(10, 0), _at(10, 10)),
    )

    assert result["pilot"]["entry_count"] == 1
    assert result["pilot"]["coverage_mean"] == 1.0


def test_compare_with_planner_skips_short_window_overlap():
    entries = [_entry(_at(10, 0), _at(10, 30))]

    result = compare_with_planner(
        [],
        [],
        [],
        entries,
        window=(_at(10, 0), _at(10, 2)),
    )

    assert result["pilot"]["entry_count"] == 0
    assert result["pilot"]["coverage_mean"] is None


def test_compare_with_planner_flags_improved_entry():
    pilot_session = Session(
        start=_at(11, 0),
        end=_at(11, 20),
        app_name="Code",
        window_title="file.py",
        active_seconds=20 * 60,
    )
    pilot_interval = _interval(_at(11, 0), _at(11, 20))
    entries = [_entry(_at(11, 0), _at(11, 20))]

    result = compare_with_planner(
        [pilot_session],
        [pilot_interval],
        [],
        entries,
    )

    assert result["pilot"]["coverage_mean"] == 1.0
    assert result["baseline"]["coverage_mean"] == 0.0
    assert result["improved_entries"] == 1


def test_build_daily_breakdown_reports_span_and_unknown():
    samples = [_sample(_at(10, 0)), _sample(_at(10, 10))]
    intervals = [
        _interval(_at(10, 0), _at(10, 5)),
        _interval(_at(10, 5), _at(10, 10), state="idle_afk"),
    ]
    sessions = build_sessions(intervals)

    daily = build_daily_breakdown(samples, intervals, sessions)

    assert daily[0]["span_seconds"] == 10 * 60
    assert daily[0]["active_seconds"] == 5 * 60
    assert daily[0]["idle_seconds"] == 5 * 60
    assert daily[0]["unknown_seconds"] == 0


def test_load_samples_round_trip(tmp_path):
    path = tmp_path / "2026-12-06.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "sampled_at": _at(10, 0).isoformat(),
                        "app_name": "Code",
                        "window_title": "a.py",
                        "idle_seconds": 1,
                        "is_locked": False,
                    }
                ),
                "{not json",
                json.dumps(
                    {
                        "sampled_at": _at(10, 1).isoformat(),
                        "app_name": "Safari",
                        "window_title": "b",
                        "idle_seconds": 2,
                        "is_locked": False,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    samples = load_samples(tmp_path)

    assert len(samples) == 2
    assert samples[0].app_name == "Code"
    assert samples[1].app_name == "Safari"


def _make_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE planner_time_entries (
            entry_id TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            category_id TEXT,
            source TEXT NOT NULL,
            status TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE activity_logs (
            activity_date TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            app_name TEXT,
            window_title TEXT,
            category TEXT,
            category_id TEXT,
            summary TEXT
        )
        """
    )
    conn.commit()
    return conn


def test_load_planner_entries_filters_to_recorded_manual_and_recurring(tmp_path):
    db_path = tmp_path / "memory.sqlite3"
    conn = _make_db(db_path)
    rows = [
        ("e1", "2026-12-06", "manual", "recorded"),
        ("e2", "2026-12-06", "activity", "recorded"),
        ("e3", "2026-12-06", "manual", "skipped"),
        ("e4", "2026-12-06", "recurring", "recorded"),
    ]
    for entry_id, entry_date, source, status in rows:
        conn.execute(
            "INSERT INTO planner_time_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry_id,
                entry_date,
                _at(10, 0).isoformat(),
                _at(10, 30).isoformat(),
                "work",
                "開発",
                None,
                source,
                status,
            ),
        )
    conn.commit()
    conn.close()

    entries = load_planner_entries(db_path, date(2026, 12, 6), date(2026, 12, 6))

    assert {entry["entry_id"] for entry in entries} == {"e1", "e4"}


def test_analyze_builds_report_with_planner_comparison(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    for minute in range(10):
        samples.append(
            {
                "sampled_at": _at(10, minute).isoformat(),
                "app_name": "Code",
                "window_title": "file.py",
                "idle_seconds": 1,
                "is_locked": False,
            }
        )
    (pilot_dir / "2026-12-06.jsonl").write_text(
        "\n".join(json.dumps(item) for item in samples) + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "memory.sqlite3"
    conn = _make_db(db_path)
    conn.execute(
        "INSERT INTO planner_time_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "e1",
            "2026-12-06",
            _at(10, 0).isoformat(),
            _at(10, 9).isoformat(),
            "work",
            "開発",
            None,
            "manual",
            "recorded",
        ),
    )
    conn.commit()
    conn.close()

    report = analyze(
        pilot_dir=pilot_dir,
        db_path=db_path,
        start_date=date(2026, 12, 6),
        end_date=date(2026, 12, 6),
    )

    assert report["sample_count"] == 10
    assert report["session_count"] == 1
    assert report["planner_entry_count"] == 1
    assert report["comparison"]["pilot"]["coverage_mean"] == 1.0
    assert report["daily"][0]["date"] == "2026-12-06"


def test_analyze_separates_life_categories(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    for minute in range(60):
        samples.append(
            {
                "sampled_at": (
                    _at(10, 0) + timedelta(minutes=minute)
                ).isoformat(),
                "app_name": "Code",
                "window_title": "file.py",
                "idle_seconds": 1,
                "is_locked": False,
            }
        )
    (pilot_dir / "2026-12-06.jsonl").write_text(
        "\n".join(json.dumps(item) for item in samples) + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "memory.sqlite3"
    conn = _make_db(db_path)
    rows = [
        ("e1", "10:00", "10:30", "開発", "work"),
        ("e2", "10:30", "11:00", "食事", "meal"),
    ]
    for entry_id, start, end, category, title in rows:
        conn.execute(
            "INSERT INTO planner_time_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry_id,
                "2026-12-06",
                _at(*map(int, start.split(":"))).isoformat(),
                _at(*map(int, end.split(":"))).isoformat(),
                title,
                category,
                None,
                "manual",
                "recorded",
            ),
        )
    conn.commit()
    conn.close()

    report = analyze(
        pilot_dir=pilot_dir,
        db_path=db_path,
        start_date=date(2026, 12, 6),
        end_date=date(2026, 12, 6),
    )

    assert report["entry_counts"] == {"all": 2, "screen": 1, "life": 1}
    assert report["comparison"]["pilot"]["entry_count"] == 1
    assert report["comparison_life"]["pilot"]["entry_count"] == 1
    assert report["comparison_all"]["pilot"]["entry_count"] == 2


def test_is_screen_inferable_entry_normalizes_fallback_names():
    flags = {"by_id": {}, "by_name": {}}

    assert not is_screen_inferable_entry({"category": " 食事 "}, flags)
    assert not is_screen_inferable_entry({"category": "食事"}, flags)
    assert is_screen_inferable_entry({"category": "開発"}, flags)
    assert is_screen_inferable_entry({"category": None}, flags)


def test_load_planner_entries_without_category_id_column(tmp_path):
    db_path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE planner_time_entries (
            entry_id TEXT PRIMARY KEY,
            entry_date TEXT NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT,
            source TEXT NOT NULL,
            status TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO planner_time_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "e1",
            "2026-12-06",
            _at(10, 0).isoformat(),
            _at(10, 30).isoformat(),
            "work",
            "開発",
            "manual",
            "recorded",
        ),
    )
    conn.commit()
    conn.close()

    entries = load_planner_entries(db_path, date(2026, 12, 6), date(2026, 12, 6))

    assert len(entries) == 1
    assert entries[0]["category"] == "開発"
    assert entries[0]["category_id"] is None


def test_analyze_uses_category_activity_flags_as_source_of_truth(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    for minute in range(60):
        samples.append(
            {
                "sampled_at": (
                    _at(10, 0) + timedelta(minutes=minute)
                ).isoformat(),
                "app_name": "Code",
                "window_title": "file.py",
                "idle_seconds": 1,
                "is_locked": False,
            }
        )
    (pilot_dir / "2026-12-06.jsonl").write_text(
        "\n".join(json.dumps(item) for item in samples) + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "memory.sqlite3"
    conn = _make_db(db_path)
    conn.execute(
        """
        CREATE TABLE categories (
            category_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            activity_enabled INTEGER NOT NULL
        )
        """
    )
    conn.executemany(
        "INSERT INTO categories VALUES (?, ?, ?)",
        [("c1", "朝食", 0), ("c2", "開発2", 1), ("c3", "謎カテゴリ", 0)],
    )
    rows = [
        ("e1", "10:00", "10:20", "朝食", "c1"),
        ("e2", "10:20", "10:40", "開発2", "c2"),
        ("e3", "10:40", "11:00", "謎カテゴリ", "c3"),
    ]
    for entry_id, start, end, category, category_id in rows:
        conn.execute(
            "INSERT INTO planner_time_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                entry_id,
                "2026-12-06",
                _at(*map(int, start.split(":"))).isoformat(),
                _at(*map(int, end.split(":"))).isoformat(),
                category,
                category,
                category_id,
                "manual",
                "recorded",
            ),
        )
    conn.commit()
    conn.close()

    report = analyze(
        pilot_dir=pilot_dir,
        db_path=db_path,
        start_date=date(2026, 12, 6),
        end_date=date(2026, 12, 6),
    )

    assert report["entry_counts"] == {"all": 3, "screen": 1, "life": 2}
    assert report["comparison"]["pilot"]["entry_count"] == 1
    assert report["comparison_life"]["pilot"]["entry_count"] == 2


def test_top_apps_reports_missing_title_seconds():
    intervals = [
        _interval(
            _at(10, 0), _at(10, 10), app_name="Safari", window_title=None
        ),
        _interval(
            _at(10, 10), _at(10, 20), app_name="Safari", window_title="page"
        ),
        _interval(
            _at(10, 20), _at(10, 30), app_name="Code", window_title="file.py"
        ),
    ]

    apps = top_apps(intervals)

    assert apps[0]["app_name"] == "Safari"
    assert apps[0]["seconds"] == 20 * 60
    assert apps[0]["missing_title_seconds"] == 10 * 60


def test_session_length_stats():
    sessions = [
        Session(_at(0, 0), _at(0, 0) + timedelta(minutes=10), "Code", "a", active_seconds=10 * 60),
        Session(_at(1, 0), _at(1, 0) + timedelta(minutes=90), "Code", "b", active_seconds=90 * 60),
        Session(_at(2, 0), _at(2, 0) + timedelta(minutes=130), "Code", "c", active_seconds=130 * 60),
        Session(_at(3, 0), _at(3, 0) + timedelta(minutes=250), "Code", "d", active_seconds=250 * 60),
    ]

    stats = session_length_stats(sessions)

    assert stats["count"] == 4
    assert stats["median_seconds"] == 110 * 60
    assert stats["p90_seconds"] == 250 * 60
    assert stats["max_seconds"] == 250 * 60
    assert stats["over_60m"] == 3
    assert stats["over_120m"] == 2
    assert stats["over_240m"] == 1


def test_format_helpers():
    assert format_duration(0) == "0s"
    assert format_duration(3660) == "1h 01m"
    assert format_percent(0.5) == "50%"


def test_classify_activity_label_maps_browser_sites_and_falls_back():
    assert classify_activity_label("Safari", "Home / X") == "X"
    assert classify_activity_label("Google Chrome", "AI news - YouTube") == "YouTube"
    assert classify_activity_label("YouTube", "") == "YouTube"
    assert classify_activity_label("Safari", "Example Docs") == "Safari"
    assert classify_activity_label("Code", "main.py") == "Code"
    assert classify_activity_label(None, None) == "Unknown"


def test_activity_time_breakdown_keeps_states_separate():
    intervals = [
        _interval(_at(10, 0), _at(10, 10), app_name="Code", window_title="a.py"),
        _interval(
            _at(10, 10),
            _at(10, 15),
            state="passive_engaged",
            app_name="Safari",
            window_title="x.com",
        ),
        _interval(
            _at(10, 15),
            _at(10, 20),
            state="idle_afk",
            app_name="Safari",
            window_title="x.com",
        ),
        _interval(
            _at(10, 20),
            _at(10, 25),
            state="away",
            app_name="loginwindow",
            window_title=None,
        ),
    ]
    rows = {row["label"]: row for row in activity_time_breakdown(intervals)}
    assert rows["Code"]["active_seconds"] == 10 * 60
    assert rows["Code"]["passive_seconds"] == 0
    assert rows["X"]["passive_seconds"] == 5 * 60
    assert rows["X"]["idle_seconds"] == 5 * 60
    assert rows["X"]["active_seconds"] == 0
    assert rows["loginwindow"]["away_seconds"] == 5 * 60
    assert rows["X"]["total_seconds"] == 10 * 60


def test_build_hourly_states_splits_intervals_across_hours():
    intervals = [
        _interval(
            datetime(2026, 12, 6, 9, 59, tzinfo=JST),
            datetime(2026, 12, 6, 10, 4, tzinfo=JST),
            state="active_input",
        ),
        _interval(
            datetime(2026, 12, 6, 10, 4, tzinfo=JST),
            datetime(2026, 12, 6, 10, 14, tzinfo=JST),
            state="away",
        ),
    ]
    rows = {row["hour"]: row for row in build_hourly_states(intervals)}
    assert rows[9]["active_seconds"] == 60
    assert rows[10]["active_seconds"] == 4 * 60
    assert rows[10]["away_seconds"] == 10 * 60


def test_find_short_switches_and_transition_detour_candidates():
    intervals = [
        _interval(
            _at(10, 0), _at(10, 20), app_name="Code", window_title="a.py"
        ),
        _interval(
            _at(10, 20),
            _at(10, 22),
            app_name="Safari",
            window_title="Home / X",
        ),
        _interval(
            _at(10, 22), _at(10, 42), app_name="Code", window_title="a.py"
        ),
        _interval(
            _at(10, 42),
            _at(10, 50),
            state="passive_engaged",
            app_name="Google Chrome",
            window_title="Video - YouTube",
        ),
    ]
    switches = find_short_switches(intervals, max_seconds=300)
    assert len(switches) == 1
    item = switches[0]
    assert item["label"] == "X"
    assert item["previous_label"] == "Code"
    assert item["next_label"] == "Code"
    assert item["duration_seconds"] == 120
    assert item["start"] == _at(10, 20).isoformat(timespec="seconds")

    transitions = transition_analysis(intervals, switches)
    pairs = {(row["from"], row["to"]): row["count"] for row in transitions["top_transitions"]}
    assert pairs[("Code", "X")] == 1
    assert pairs[("X", "Code")] == 1
    assert pairs[("Code", "YouTube")] == 1
    triggers = {(row["from"], row["to"]): row["count"] for row in transitions["detour_trigger_candidates"]}
    assert triggers[("Code", "X")] == 1

    # A short switch hours after the previous run is not a detour trigger.
    far_apart = [
        _interval(
            _at(8, 0), _at(8, 20), app_name="Code", window_title="a.py"
        ),
        _interval(
            _at(12, 0),
            _at(12, 2),
            app_name="Safari",
            window_title="Home / X",
        ),
    ]
    far_switches = find_short_switches(far_apart, max_seconds=300)
    assert far_switches[0]["previous_gap_seconds"] > 1800
    far_transitions = transition_analysis(
        far_apart, far_switches, gap_seconds=1800
    )
    assert far_transitions["detour_trigger_candidates"] == []


def test_planner_time_gap_metrics_reports_undeclared_and_boundary_shift():
    intervals = [
        _interval(_at(10, 0), _at(10, 20)),
        _interval(_at(10, 20), _at(10, 40), app_name="Safari"),
    ]
    entries = [
        _entry(_at(10, 5), _at(10, 30)),
    ]
    metrics = planner_time_gap_metrics(
        intervals, entries, window=(_at(10, 0), _at(11, 0))
    )
    assert metrics["engaged_seconds"] == 40 * 60
    assert metrics["covered_seconds"] == 25 * 60
    assert metrics["undeclared_engaged_seconds"] == 15 * 60
    assert metrics["undeclared_ratio"] == 15 / 40
    assert metrics["entries_compared"] == 1
    assert metrics["entries_without_activity"] == 0
    assert metrics["boundary_start_signed_median_minutes"] == -5
    assert metrics["boundary_start_abs_median_minutes"] == 5
    assert metrics["boundary_end_signed_median_minutes"] == 10
    assert metrics["boundary_end_abs_median_minutes"] == 10


def test_cross_check_short_switches_and_attach_screen_summaries():
    intervals = [
        _interval(
            _at(10, 0),
            _at(10, 10),
            app_name="Safari",
            window_title="Home / X",
        ),
        _interval(
            _at(10, 10),
            _at(10, 20),
            app_name="Safari",
            window_title="Home / X",
        ),
    ]
    # Build a short switch manually because the sample intervals are long.
    short = [
        {
            "start": _at(10, 2).isoformat(timespec="seconds"),
            "end": _at(10, 4).isoformat(timespec="seconds"),
            "label": "X",
        }
    ]
    baseline_rows = [
        {
            "occurred_at": _at(10, 3).isoformat(timespec="seconds"),
            "app_name": "Safari",
            "window_title": "Home / X",
            "category": "趣味・休憩",
            "summary": "Xを閲覧",
        },
        {
            "occurred_at": _at(10, 30).isoformat(timespec="seconds"),
            "app_name": "Code",
            "window_title": "a.py",
            "category": "開発",
            "summary": "開発",
        },
    ]
    crosscheck = cross_check_short_switches_with_baseline(short, baseline_rows)
    assert crosscheck["summary"] == {
        "short_switches": 1,
        "sampled_inside": 1,
        "nearby_label_match": 1,
        "not_captured_nearby": 0,
    }
    overlays = attach_screen_summaries(intervals, baseline_rows)
    assert len(overlays) == 2
    assert overlays[0]["matched"] is True
    assert overlays[0]["state"] == "active_input"
    assert overlays[0]["summary"] == "Xを閲覧"
    assert overlays[1]["matched"] is False


def test_analyze_and_markdown_include_time_flow_sections(tmp_path):
    pilot_dir = tmp_path / "pilot"
    pilot_dir.mkdir()
    samples = []
    for minute in range(30):
        samples.append(
            {
                "sampled_at": (_at(10, 0) + timedelta(minutes=minute)).isoformat(),
                "app_name": "Safari" if 20 <= minute < 22 else "Code",
                "window_title": "Home / X" if 20 <= minute < 22 else "file.py",
                "idle_seconds": 1,
                "is_locked": False,
            }
        )
    (pilot_dir / "2026-12-06.jsonl").write_text(
        "\n".join(json.dumps(item) for item in samples) + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "memory.sqlite3"
    conn = _make_db(db_path)
    conn.execute(
        "INSERT INTO activity_logs VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "2026-12-06",
            _at(10, 20).isoformat(),
            "Safari",
            "Home / X",
            "趣味・休憩",
            None,
            "Xを閲覧",
        ),
    )
    conn.commit()
    conn.close()

    report = analyze(
        pilot_dir=pilot_dir,
        db_path=db_path,
        start_date=date(2026, 12, 6),
        end_date=date(2026, 12, 6),
    )

    assert report["short_switch_count"] >= 1
    assert any(item["label"] == "X" for item in report["short_switches"])
    assert report["transitions"]["transition_count"] >= 1
    assert report["planner_time_gaps"]["engaged_seconds"] > 0
    assert report["screen_summaries"]["matched"] == 1
    assert report["activity_breakdown"]
    markdown = render_markdown(report)
    assert "## 時間の流れ（アプリ・サイト別）" in markdown
    assert "## 短い切り替え・脱線" in markdown
    assert "## 未申告時間と境界ずれ" in markdown
    assert "## 15分観測（activity_logs）との突き合わせ" in markdown
