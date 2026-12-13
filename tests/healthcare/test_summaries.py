import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from obsidian_ai_hub.healthcare import periods, summaries
from obsidian_ai_hub.healthcare.importer import import_export
from obsidian_ai_hub.healthcare.store import (
    get_health_summary,
    get_healthcare_db_connection,
    list_health_summaries,
)

FIXTURE_MONTH = "2026-08"


def _helpers():
    path = Path(__file__).parent / "helpers.py"
    spec = importlib.util.spec_from_file_location("hc_helpers_summaries", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def seeded(test_healthcare_db_path: Path, tmp_path: Path):
    helpers = _helpers()
    export_dir = helpers.write_mini_export(tmp_path)
    import_export(export_dir)
    return test_healthcare_db_path


def test_schema_v2_adds_health_summaries(seeded):
    conn = get_healthcare_db_connection()
    try:
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 2
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(health_summaries);").fetchall()
        }
        assert {
            "summary_id",
            "period_type",
            "period_key",
            "period_start",
            "period_end",
            "input_json",
            "narrative",
            "highlights_json",
            "flags_json",
        } <= columns
    finally:
        conn.close()


def test_build_month_input_aggregates_seeded_day(seeded):
    conn = get_healthcare_db_connection()
    try:
        start, end = periods.period_bounds("month", FIXTURE_MONTH)
        payload = summaries.build_month_input(conn, start, end)
    finally:
        conn.close()

    assert payload["period"]["days"] == 31
    by_key = {metric["key"]: metric for metric in payload["metrics"]}
    assert by_key["steps"]["days_with_data"] == 1
    assert by_key["steps"]["total"] == pytest.approx(120.0)
    assert by_key["steps"]["days_missing"] == 30
    assert by_key["heart_rate"]["mean"] == pytest.approx(72.0)
    assert payload["flags"]["days_in_period"] == 31
    # Raw records and device identity must never leak into the prompt input.
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "HKDevice" not in serialized
    assert "me_json" not in serialized


def test_generate_month_summary_persists(seeded, monkeypatch):
    monkeypatch.setattr(
        summaries.llm_client,
        "generate_llm_response",
        lambda **_: '{"narrative": "8月の振り返り", "highlights": ["歩数は1日分のみ"]}',
    )

    record = summaries.generate_period_summary("month", FIXTURE_MONTH)

    assert record["period_key"] == FIXTURE_MONTH
    assert record["narrative"] == "8月の振り返り"
    assert json.loads(record["highlights_json"]) == ["歩数は1日分のみ"]

    stored = get_health_summary("month", FIXTURE_MONTH)
    assert stored is not None
    assert stored["narrative"] == "8月の振り返り"
    assert json.loads(stored["input_json"])["period"]["start"] == "2026-08-01"

    # Regeneration replaces the row instead of adding a second one.
    summaries.generate_period_summary("month", FIXTURE_MONTH)
    assert len(list_health_summaries(limit=10)) == 1


def test_generate_rejects_unusable_model_output(seeded, monkeypatch):
    monkeypatch.setattr(
        summaries.llm_client,
        "generate_llm_response",
        lambda **_: "not json",
    )
    with pytest.raises(summaries.SummaryError):
        summaries.generate_period_summary("month", FIXTURE_MONTH)
    assert get_health_summary("month", FIXTURE_MONTH) is None


def test_quarter_waits_for_missing_months(seeded, monkeypatch):
    monkeypatch.setattr(
        summaries.llm_client,
        "generate_llm_response",
        lambda **_: '{"narrative": "n", "highlights": []}',
    )
    with pytest.raises(summaries.MissingChildSummary):
        summaries.generate_period_summary("quarter", "2026-Q3")


def test_ensure_summaries_generates_children_first(seeded, monkeypatch):
    monkeypatch.setattr(
        summaries.llm_client,
        "generate_llm_response",
        lambda **_: '{"narrative": "n", "highlights": ["h"]}',
    )

    # A year summary needs every quarter of that year, so the lookback must
    # cover the whole previous year (the default 12 months reaches back a year
    # from today, which is enough when the job runs in January).
    generated = summaries.ensure_summaries(
        as_of=date(2026, 12, 1), lookback_months=24
    )
    keys = [(item["period_type"], item["period_key"]) for item in generated]

    assert ("month", FIXTURE_MONTH) in keys
    assert ("quarter", "2026-Q3") in keys
    assert ("year", "2025") in keys
    # A parent is only generated after all of its children.
    assert keys.index(("month", FIXTURE_MONTH)) < keys.index(("quarter", "2026-Q3"))
    assert keys.index(("quarter", "2026-Q3")) < keys.index(("year", "2025"))

    # A second run has nothing left to do.
    assert summaries.ensure_summaries(as_of=date(2026, 12, 1), lookback_months=24) == []


def test_dry_run_does_not_call_the_model(seeded, monkeypatch):
    def _fail(**_):
        raise AssertionError("LLM must not be called in dry-run")

    monkeypatch.setattr(summaries.llm_client, "generate_llm_response", _fail)

    result = summaries.generate_period_summary("month", FIXTURE_MONTH, dry_run=True)
    assert "INPUT_JSON" not in result["prompt"]
    assert result["input"]["period"]["start"] == "2026-08-01"
    assert get_health_summary("month", FIXTURE_MONTH) is None


def test_provider_error_is_isolated_per_period(seeded, monkeypatch):
    calls = {"n": 0}

    def _flaky(**_):
        calls["n"] += 1
        if calls["n"] <= summaries.SUMMARY_ATTEMPTS:
            raise RuntimeError("provider down")
        return '{"narrative": "n", "highlights": []}'

    monkeypatch.setattr(summaries.llm_client, "generate_llm_response", _flaky)

    # The run still reports failure so the failed period is retried, but the
    # remaining periods are generated in the same pass.
    with pytest.raises(summaries.SummaryError):
        summaries.ensure_summaries(as_of=date(2026, 12, 1), lookback_months=3)

    assert get_health_summary("month", "2026-09") is None
    assert get_health_summary("month", "2026-10") is not None
    assert get_health_summary("month", "2026-11") is not None


def test_parent_input_keeps_metric_rollup(seeded, monkeypatch):
    monkeypatch.setattr(
        summaries.llm_client,
        "generate_llm_response",
        lambda **_: '{"narrative": "n", "highlights": []}',
    )
    summaries.ensure_summaries(as_of=date(2026, 12, 1), lookback_months=6)

    quarter = get_health_summary("quarter", "2026-Q3")
    assert quarter is not None
    payload = json.loads(quarter["input_json"])
    # Children carry narratives, and the parent keeps a quantitative rollup so
    # a year summary is not left with narrative only.
    assert len(payload["children"]) == 3
    steps = {metric["key"]: metric for metric in payload["metrics"]}["steps"]
    assert steps["total"] == pytest.approx(120.0)
    assert steps["days_with_data"] == 1


def test_truncated_json_retries_with_a_larger_budget(seeded, monkeypatch):
    budgets: list[int] = []

    def _truncate_once(**kwargs):
        budgets.append(kwargs["max_tokens"])
        if len(budgets) == 1:
            # A response cut mid-string, as when the model hits max_tokens.
            return '{"narrative": "unterminated'
        return '{"narrative": "ok", "highlights": []}'

    monkeypatch.setattr(summaries.llm_client, "generate_llm_response", _truncate_once)

    row = summaries.generate_period_summary("month", FIXTURE_MONTH)

    assert row["narrative"] == "ok"
    assert len(budgets) == 2
    assert budgets[1] > budgets[0]
