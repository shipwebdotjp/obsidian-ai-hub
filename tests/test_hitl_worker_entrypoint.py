"""Regression guard for the resident HITL worker's startup memory boundary.

The worker idles for long stretches, so the public ``python -m
obsidian_ai_hub hitl worker`` entrypoint must register its handlers without
importing heavy ML dependencies (torch / transformers / whisper).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

EXPECTED_HANDLERS = {
    "research.run_approved_suggestion",
    "memory.apply_maintenance_proposals",
    "memory.apply_interview_answers",
    "coach.apply_weekly_checkin",
    "daily_interview.apply_answers",
    "calendar.add_approved_event",
    "reminders.add_approved_reminder",
    "todo.apply_approved_change",
    "agents.ask_user",
    "coding.ask_user",
    "summary.apply_person_candidates",
    "line.apply_person_candidates",
    "tasks.resolve_target",
    "workflow.hitl_wait",
    "system_maintenance.create_coding_tasks",
}

_SCRIPT = textwrap.dedent(
    """
    import atexit
    import json
    import os
    import runpy
    import sys

    HEAVY = ("torch", "transformers", "whisper")


    def _report_loaded_modules():
        from obsidian_ai_hub.hitl.dispatcher import list_handler_names

        with open(os.environ["HITL_WORKER_REPORT"], "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "heavy": [name for name in HEAVY if name in sys.modules],
                    "handlers": list_handler_names(),
                },
                fh,
            )


    atexit.register(_report_loaded_modules)

    # Drain the resident loop as soon as it starts, with an in-memory DB, so the
    # subprocess neither stays resident nor opens the configured database.
    import sqlite3

    from obsidian_ai_hub.hitl import worker as worker_module

    _run_loop = worker_module.HitlWorker.run_loop


    def _drain_immediately(self, conn=None):
        self.draining = True
        return _run_loop(self, conn=sqlite3.connect(":memory:"))


    worker_module.HitlWorker.run_loop = _drain_immediately

    sys.argv = ["obsidian_ai_hub", "hitl", "worker"]
    runpy.run_module("obsidian_ai_hub", run_name="__main__")
    """
)


def test_hitl_worker_entrypoint_skips_heavy_ml_imports(tmp_path):
    report_path = tmp_path / "worker_report.json"
    env = dict(os.environ, HITL_WORKER_REPORT=str(report_path))

    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["heavy"] == []
    assert set(report["handlers"]) == EXPECTED_HANDLERS
