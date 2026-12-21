import subprocess

import pytest

from obsidian_ai_hub.news.source_marks import (
    SourceMarkSync,
    backfill_source_picks,
)


class FakeRunner:
    def __init__(
        self,
        *,
        returncode: int = 0,
        stdout: str = "",
        stderr: str = "",
        error: Exception | None = None,
    ) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.error = error
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        self.calls.append((argv, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(
            argv, self.returncode, self.stdout, self.stderr
        )


@pytest.fixture
def project(tmp_path):
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    script = tmp_path / "tools" / "picks.py"
    script.parent.mkdir()
    script.write_text("")
    return tmp_path


def test_mark_runs_the_source_cli(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark(
        "  3f2a1c9e-0000-0000-0000-000000000000  ", note="週次メモ"
    )

    assert result.status == "ok"
    argv, kwargs = runner.calls[0]
    assert argv == [
        str(project / ".venv/bin/python"),
        str(project / "tools/picks.py"),
        "--pick",
        "3f2a1c9e-0000-0000-0000-000000000000",
        "--note=週次メモ",
    ]
    assert kwargs["cwd"] == str(project)
    assert kwargs["timeout"] == 20.0


def test_mark_without_note_clears_the_source_note(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("a1", note=None)

    assert result.status == "ok"
    assert runner.calls[0][0][-3:] == ["--pick", "a1", "--note="]


def test_mark_keeps_memo_text_as_a_single_cli_argument(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("a1", note="- 比較\n2行目")

    assert result.status == "ok"
    assert runner.calls[0][0][-1] == "--note=- 比較\n2行目"


def test_unmark_uses_the_unpick_flag(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.unmark("a1")

    assert result.status == "ok"
    assert runner.calls[0][0][-2:] == ["--unpick", "a1"]
    assert not any(arg.startswith("--note") for arg in runner.calls[0][0])


def test_non_zero_exit_is_failed_without_raising(project):
    runner = FakeRunner(returncode=1, stderr="記事が見つかりません")
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("a1")

    assert result.status == "failed"
    assert result.detail == "exit 1"


def test_timeout_is_failed_without_raising(project):
    runner = FakeRunner(error=subprocess.TimeoutExpired(["python"], 20))
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("a1")

    assert result.status == "failed"
    assert result.detail == "timeout"


def test_os_error_is_failed_without_raising(project):
    runner = FakeRunner(error=OSError("no such file"))
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("a1")

    assert result.status == "failed"
    assert result.detail == "start error"


def test_unconfigured_project_is_skipped():
    runner = FakeRunner()
    sync = SourceMarkSync(None, run=runner)

    result = sync.mark("a1")

    assert result.status == "skipped"
    assert runner.calls == []


def test_incomplete_project_is_failed(tmp_path):
    runner = FakeRunner()
    sync = SourceMarkSync(tmp_path, run=runner)

    result = sync.mark("a1")

    assert result.status == "failed"
    assert result.detail == "source project is incomplete"
    assert runner.calls == []


def test_empty_article_id_is_failed(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark("  ")

    assert result.status == "failed"
    assert result.detail == "invalid article id"
    assert runner.calls == []


@pytest.mark.parametrize(
    "article_id",
    ["--unpick", "-x", "a1\nrm", "a b", "../../etc", "a" * 129],
)
def test_unsafe_article_id_is_rejected(project, article_id):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)

    result = sync.mark(article_id)

    assert result.status == "failed"
    assert result.detail == "invalid article id"
    assert runner.calls == []


def test_backfill_dry_run_plans_oldest_first_without_calling_cli(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)
    marks = {
        "b": {"marked_at": "2026-12-02T00:00:00+00:00", "note": "B"},
        "a": {"marked_at": "2026-12-01T00:00:00+00:00", "note": None},
    }

    result = backfill_source_picks(marks, sync=sync, apply=False)

    assert result["mode"] == "dry-run"
    assert result["total"] == 2
    assert [item["article_id"] for item in result["items"]] == ["a", "b"]
    assert [item["status"] for item in result["items"]] == [
        "planned",
        "planned",
    ]
    assert runner.calls == []


def test_backfill_apply_picks_each_mark_with_its_note(project):
    runner = FakeRunner()
    sync = SourceMarkSync(project, run=runner)
    marks = {
        "b": {"marked_at": "2026-12-02T00:00:00+00:00", "note": "B"},
        "a": {"marked_at": "2026-12-01T00:00:00+00:00", "note": None},
        "c": {"marked_at": "2026-12-03T00:00:00+00:00", "note": "C"},
    }

    result = backfill_source_picks(marks, sync=sync, apply=True)

    assert result["mode"] == "apply"
    assert result["ok"] == 3
    assert result["failed"] == 0
    assert result["skipped"] == 0
    assert [call[0][-3:] for call in runner.calls] == [
        ["--pick", "a", "--note="],
        ["--pick", "b", "--note=B"],
        ["--pick", "c", "--note=C"],
    ]


def test_backfill_apply_records_failures_and_continues(project):
    calls: list[list[str]] = []

    def runner(argv, **kwargs):
        calls.append(argv)
        article = argv[3]
        return subprocess.CompletedProcess(
            argv,
            1 if article == "a" else 0,
            "",
            "failed" if article == "a" else "",
        )

    sync = SourceMarkSync(project, run=runner)
    marks = {
        "a": {"marked_at": "2026-12-01T00:00:00+00:00", "note": None},
        "b": {"marked_at": "2026-12-02T00:00:00+00:00", "note": None},
    }

    result = backfill_source_picks(marks, sync=sync, apply=True)

    assert [item["status"] for item in result["items"]] == ["failed", "ok"]
    assert result["failed"] == 1
    assert result["ok"] == 1
    assert len(calls) == 2
