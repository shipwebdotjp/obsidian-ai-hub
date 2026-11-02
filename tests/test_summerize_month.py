import json
from datetime import datetime
from unittest.mock import patch
import pytest

from obsidian_ai_hub import memory
from obsidian_ai_hub import summerize_month
from obsidian_ai_hub.summary import store


def _insert_weekly_record(
    period_key: str = "2024-W40",
    period_start: str = "2024-09-30",
    period_end: str = "2024-10-06",
) -> None:
    conn = memory.get_db_connection()
    try:
        store.upsert_summary(
            {
                "period_type": "week",
                "period_key": period_key,
                "period_start": period_start,
                "period_end": period_end,
                "generated_at": "2024-10-01T22:00:00",
                "summary": f"Week {period_key}",
                "keywords": [],
                "mood": None,
                "sleep_raw": None,
                "sleep_hours": None,
                "topics": [],
                "projects": [],
                "people": [],
                "items": [],
            },
            conn=conn,
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def mock_config(tmp_path):
    activity_path = tmp_path / "activity"
    daily_path = tmp_path / "daily"
    template_path = tmp_path / "template" / "daily.md"
    monthly_template_path = tmp_path / "template" / "monthly.md"

    activity_path.mkdir(parents=True, exist_ok=True)
    daily_path.mkdir(parents=True, exist_ok=True)
    monthly_template_path.parent.mkdir(parents=True, exist_ok=True)
    monthly_template_path.write_text("Default Monthly Template")

    with (
        patch("obsidian_ai_hub.utils.config.ACTIVITY_PATH", activity_path),
        patch("obsidian_ai_hub.utils.config.DAILY_PATH", daily_path),
        patch("obsidian_ai_hub.utils.config.TEMPLATE_PATH", template_path),
        patch(
            "obsidian_ai_hub.utils.config.MONTHLY_TEMPLATE_PATH", monthly_template_path
        ),
    ):
        yield


def test_load_weekly_records(mock_config, test_memory_db_path):
    conn = memory.get_db_connection()
    try:
        for rec in [
            {
                "period_key": "2024-W40",
                "period_start": "2024-09-30",
                "period_end": "2024-10-06",
            },
            {
                "period_key": "2024-W41",
                "period_start": "2024-10-07",
                "period_end": "2024-10-13",
            },
            {
                "period_key": "2024-W44",
                "period_start": "2024-10-28",
                "period_end": "2024-11-03",
            },
            {
                "period_key": "2024-W45",
                "period_start": "2024-11-04",
                "period_end": "2024-11-10",
            },
        ]:
            store.upsert_summary(
                {
                    "period_type": "week",
                    "period_key": rec["period_key"],
                    "period_start": rec["period_start"],
                    "period_end": rec["period_end"],
                    "generated_at": "2024-10-01T22:00:00",
                    "summary": f"Week {rec['period_key']}",
                    "keywords": [],
                    "mood": None,
                    "sleep_raw": None,
                    "sleep_hours": None,
                    "topics": [],
                    "projects": [],
                    "people": [],
                    "items": [],
                },
                conn=conn,
            )
        conn.commit()
    finally:
        conn.close()

    # Test for October
    oct_dt = datetime(2024, 10, 1)
    loaded = summerize_month.load_weekly_records(oct_dt)
    assert len(loaded) == 3
    assert loaded[0]["period_key"] == "2024-W44"
    assert loaded[1]["period_key"] == "2024-W41"
    assert loaded[2]["period_key"] == "2024-W40"


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month(mock_llm, mock_render, mock_config, test_memory_db_path):
    mock_render.return_value = "Rendered Prompt"
    mock_llm.return_value = json.dumps(
        {
            "summary": "Monthly summary test",
            "keywords": [" Python ", "Python", "Obsidian"],
            "topics": ["LLM・AI活用"],
            "highlights": ["Highlight 1"],
            "progress": ["Progress 1"],
            "changes": ["Change 1"],
            "learnings": ["Learning 1"],
            "reflections": ["Reflection 1"],
            "patterns": ["Pattern 1"],
            "gratitude": ["Gratitude 1"],
            "people": [{"name": "Person 1", "note": "Note 1"}],
        }
    )

    target_date = datetime(2024, 10, 1)

    conn = memory.get_db_connection()
    try:
        for rec in [
            {
                "period_key": "2024-W40",
                "period_start": "2024-09-30",
                "period_end": "2024-10-06",
            },
            {
                "period_key": "2024-W41",
                "period_start": "2024-10-07",
                "period_end": "2024-10-13",
            },
        ]:
            store.upsert_summary(
                {
                    "period_type": "week",
                    "period_key": rec["period_key"],
                    "period_start": rec["period_start"],
                    "period_end": rec["period_end"],
                    "generated_at": "2024-10-01T22:00:00",
                    "summary": f"Week {rec['period_key']}",
                    "keywords": [],
                    "mood": None,
                    "sleep_raw": None,
                    "sleep_hours": None,
                    "topics": [],
                    "projects": [],
                    "people": [],
                    "items": [],
                },
                conn=conn,
            )
        conn.commit()
    finally:
        conn.close()

    summerize_month.summarize_month(target_date)

    assert mock_llm.call_args.kwargs["max_tokens"] == (
        summerize_month.MONTH_SUMMARY_MAX_TOKENS
    )

    # Check SQLite output
    conn = memory.get_db_connection()
    try:
        row = store.get_summary_by_period("month", "2024-10", conn=conn)
        assert row is not None
        assert row["summary"] == "Monthly summary test"
        assert row["keywords"] == ["Python", "Obsidian"]
        assert row["mood"] is None
        assert row["sleep_hours"] is None
        assert len(row["items"]) == 7
        item_kinds = {i["kind"] for i in row["items"]}
        assert item_kinds == set(store.MONTH_ITEM_KINDS)
    finally:
        conn.close()


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month_rejects_non_object_json(
    mock_llm, mock_render, mock_config, test_memory_db_path
):
    """Non-object JSON never reaches the summaries table."""
    mock_render.return_value = "Rendered Prompt"
    mock_llm.return_value = '["not", "an", "object"]'
    _insert_weekly_record()

    with pytest.raises(ValueError, match="summary is missing or empty"):
        summerize_month.summarize_month(datetime(2024, 10, 1))

    conn = memory.get_db_connection()
    try:
        assert store.get_summary_by_period("month", "2024-10", conn=conn) is None
    finally:
        conn.close()


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month_rejects_empty_summary(
    mock_llm, mock_render, mock_config, test_memory_db_path
):
    """A whitespace-only summary is regenerated and then not persisted."""
    mock_render.return_value = "Rendered Prompt"
    mock_llm.return_value = json.dumps({"summary": "   "})
    _insert_weekly_record()

    with pytest.raises(ValueError, match="summary is missing or empty"):
        summerize_month.summarize_month(datetime(2024, 10, 1))

    assert mock_llm.call_count == summerize_month.MONTH_SUMMARY_MAX_ATTEMPTS

    conn = memory.get_db_connection()
    try:
        assert store.get_summary_by_period("month", "2024-10", conn=conn) is None
    finally:
        conn.close()


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month_regenerates_when_summary_is_missing(
    mock_llm, mock_render, mock_config, test_memory_db_path
):
    """A missing summary triggers one bounded regeneration and then succeeds."""
    mock_render.return_value = "Rendered Prompt"
    mock_llm.side_effect = [
        json.dumps({"keywords": ["Python"]}),
        json.dumps({"summary": "  Recovered monthly summary  "}),
    ]
    _insert_weekly_record()

    summerize_month.summarize_month(datetime(2024, 10, 1))

    assert mock_llm.call_count == 2

    conn = memory.get_db_connection()
    try:
        row = store.get_summary_by_period("month", "2024-10", conn=conn)
        assert row is not None
        assert row["summary"] == "Recovered monthly summary"
    finally:
        conn.close()


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month_normalizes_summary_whitespace(
    mock_llm, mock_render, mock_config, test_memory_db_path
):
    """A valid summary is trimmed before it is persisted."""
    mock_render.return_value = "Rendered Prompt"
    mock_llm.return_value = json.dumps({"summary": "  Monthly summary  "})
    _insert_weekly_record()

    summerize_month.summarize_month(datetime(2024, 10, 1))

    conn = memory.get_db_connection()
    try:
        row = store.get_summary_by_period("month", "2024-10", conn=conn)
        assert row is not None
        assert row["summary"] == "Monthly summary"
    finally:
        conn.close()


@patch("obsidian_ai_hub.summerize_month.prompt.render_prompt")
@patch("obsidian_ai_hub.utils.llm_client.generate_llm_response")
def test_summarize_month_requires_weekly_input(
    mock_llm, mock_render, mock_config, test_memory_db_path
):
    """Zero weekly records is an explicit input error; no LLM call or record."""
    mock_render.return_value = "Rendered Prompt"

    with pytest.raises(ValueError, match="no weekly records"):
        summerize_month.summarize_month(datetime(2024, 10, 1))

    mock_llm.assert_not_called()

    conn = memory.get_db_connection()
    try:
        assert store.get_summary_by_period("month", "2024-10", conn=conn) is None
    finally:
        conn.close()

