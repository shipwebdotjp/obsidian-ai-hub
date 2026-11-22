from __future__ import annotations

from obsidian_ai_hub.database import get_db_connection


def test_planner_schema_is_v86():
    conn = get_db_connection()
    try:
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        assert version >= 86
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "planner_time_entries" in tables
        assert "planner_record_state" in tables
        assert "planner_time_templates" in tables
        assert "planner_time_plans" in tables
        entry_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'planner_time_entries'"
        ).fetchone()[0]
        assert "'deleted'" in entry_sql
        assert "'plan'" in entry_sql
        plan_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'planner_time_plans'"
        ).fetchone()[0]
        assert "'expired'" in plan_sql
    finally:
        conn.close()
