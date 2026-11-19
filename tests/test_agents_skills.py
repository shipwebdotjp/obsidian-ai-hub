"""Unit tests for Agent Skills capability (agents/skills.py)."""

import json
import os
import shutil
import stat

import pytest

from obsidian_ai_hub.agents import skills as skills_module
from obsidian_ai_hub.agents.skills import (
    SkillInfo,
    SkillIndex,
    discover_skills,
    _load_skill_impl,
    _read_skill_resource_impl,
    _read_skill_script_output_impl,
    _run_skill_script_impl,
    _prune_skill_runs,
)
from obsidian_ai_hub.agents import registry


def test_skills_root_priority_and_frontmatter_validation(tmp_path):
    primary_root = tmp_path / "primary_skills"
    secondary_root = tmp_path / "secondary_skills"
    primary_root.mkdir()
    secondary_root.mkdir()

    # Skill A in primary
    skill_a_p = primary_root / "skill_a"
    skill_a_p.mkdir()
    (skill_a_p / "SKILL.md").write_text(
        "---\nname: skill_a\ndescription: Primary Skill A\n---\nPrimary Body A",
        encoding="utf-8",
    )

    # Skill A in secondary (same name -> secondary wins)
    skill_a_s = secondary_root / "skill_a"
    skill_a_s.mkdir()
    (skill_a_s / "SKILL.md").write_text(
        "---\nname: skill_a\ndescription: Secondary Skill A\n---\nSecondary Body A",
        encoding="utf-8",
    )

    # Skill B only in primary
    skill_b_p = primary_root / "skill_b"
    skill_b_p.mkdir()
    (skill_b_p / "SKILL.md").write_text(
        "---\nname: skill_b\ndescription: Primary Skill B\n---\nPrimary Body B",
        encoding="utf-8",
    )

    # Skill Invalid (missing frontmatter name)
    skill_inv = secondary_root / "skill_inv"
    skill_inv.mkdir()
    (skill_inv / "SKILL.md").write_text(
        "---\ndescription: Missing name\n---\nInvalid Body",
        encoding="utf-8",
    )

    index = discover_skills(primary_root=primary_root, secondary_root=secondary_root)

    assert "skill_a" in index.skills
    assert "skill_b" in index.skills
    assert "skill_inv" not in index.skills

    # Secondary wins for skill_a
    assert index.skills["skill_a"].description == "Secondary Skill A"
    assert index.skills["skill_b"].description == "Primary Skill B"


def test_invalid_skill_exclusion_and_symlink_escape(tmp_path):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()

    # Symlink escaping root
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "SKILL.md").write_text(
        "---\nname: escaped_skill\ndescription: Escaped\n---\nEscaped Body",
        encoding="utf-8",
    )

    symlink_skill = primary_root / "escaped_symlink"
    os.symlink(outside_dir, symlink_skill)

    index = discover_skills(primary_root=primary_root, secondary_root=tmp_path / "empty_sec")
    assert "escaped_skill" not in index.skills
    assert "escaped_symlink" not in index.skills


def test_per_turn_rescan_freeze(tmp_path):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()

    skill_1 = primary_root / "skill_1"
    skill_1.mkdir()
    (skill_1 / "SKILL.md").write_text(
        "---\nname: skill_1\ndescription: Skill 1\n---\nBody 1", encoding="utf-8"
    )

    # Initial scan (freeze for turn 1)
    index_turn_1 = discover_skills(primary_root=primary_root, secondary_root=tmp_path / "sec")
    assert "skill_1" in index_turn_1.skills
    assert "skill_2" not in index_turn_1.skills

    # Add skill_2 mid-run
    skill_2 = primary_root / "skill_2"
    skill_2.mkdir()
    (skill_2 / "SKILL.md").write_text(
        "---\nname: skill_2\ndescription: Skill 2\n---\nBody 2", encoding="utf-8"
    )

    # turn 1 index remains frozen
    assert "skill_2" not in index_turn_1.skills

    # Next turn scan reflects skill_2
    index_turn_2 = discover_skills(primary_root=primary_root, secondary_root=tmp_path / "sec")
    assert "skill_2" in index_turn_2.skills


def test_load_skill_happy_path_and_char_limit(tmp_path):
    skill_dir = tmp_path / "demo_skill"
    skill_dir.mkdir()
    big_body = "A" * 25_000
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: demo\ndescription: Demo Skill\n---\n{big_body}", encoding="utf-8"
    )

    index = SkillIndex({
        "demo": SkillInfo("demo", "Demo Skill", skill_dir, skill_dir / "SKILL.md")
    })

    first = json.loads(_load_skill_impl("demo", index))
    assert first["total_chars"] == 25_000
    assert len(first["content"]) == skills_module.MAX_BODY_CHARS
    assert first["truncated"] is True
    assert first["next_offset"] == skills_module.MAX_BODY_CHARS

    second = json.loads(_load_skill_impl("demo", index, offset=first["next_offset"]))
    assert second["content"] == "A" * (25_000 - skills_module.MAX_BODY_CHARS)
    assert second["truncated"] is False
    assert second["next_offset"] is None
    assert first["content"] + second["content"] == big_body


def test_read_skill_resource_happy_path_binary_and_security_rejections(tmp_path):
    skill_dir = tmp_path / "res_skill"
    skill_dir.mkdir()

    # Valid text resource
    (skill_dir / "notes.txt").write_text("Hello text resource", encoding="utf-8")

    # Binary resource
    (skill_dir / "data.bin").write_bytes(b"\x00\x01\x02\x03\xff")

    # File outside skill dir for traversal test
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("secret data", encoding="utf-8")

    # Scripts directory file
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "helper.py").write_text("print('hi')", encoding="utf-8")

    index = SkillIndex({
        "res_skill": SkillInfo("res_skill", "Res Skill", skill_dir, skill_dir / "SKILL.md")
    })

    # 1. Happy path
    res = json.loads(_read_skill_resource_impl("res_skill", "notes.txt", index))
    assert res["content"] == "Hello text resource"
    assert res["total_chars"] == len("Hello text resource")
    assert res["next_offset"] is None

    # 2. Binary rejection
    res_bin = _read_skill_resource_impl("res_skill", "data.bin", index)
    assert "Binary files are not supported" in res_bin

    # 3. Reading SKILL.md rejection
    res_md = _read_skill_resource_impl("res_skill", "SKILL.md", index)
    assert "Reading SKILL.md via read_skill_resource is not allowed" in res_md

    # 4. Reading under scripts/ rejection
    res_script = _read_skill_resource_impl("res_skill", "scripts/helper.py", index)
    assert "Reading files under scripts/ is not allowed" in res_script

    # 5. Path traversal rejection
    res_trav = _read_skill_resource_impl("res_skill", "../secret.txt", index)
    assert "Path traversal" in res_trav or "escapes skill directory" in res_trav


def test_read_skill_resource_pagination_resumes_and_clamps(tmp_path):
    skill_dir = tmp_path / "page_skill"
    skill_dir.mkdir()
    content = "".join(f"{i:05d}" for i in range(1_000))
    (skill_dir / "runbook.md").write_text(content, encoding="utf-8")

    index = SkillIndex({
        "page_skill": SkillInfo("page_skill", "Page Skill", skill_dir, skill_dir / "SKILL.md")
    })

    # Explicit limit pages through the file without gaps or overlap.
    first = json.loads(
        _read_skill_resource_impl("page_skill", "runbook.md", index, limit=4_000)
    )
    assert first["offset"] == 0
    assert first["limit"] == 4_000
    assert first["content"] == content[:4_000]
    assert first["truncated"] is True
    assert first["next_offset"] == 4_000

    rest = json.loads(
        _read_skill_resource_impl(
            "page_skill", "runbook.md", index, offset=first["next_offset"], limit=4_000
        )
    )
    assert rest["content"] == content[4_000:]
    assert rest["truncated"] is False
    assert rest["next_offset"] is None

    # limit is capped so one call cannot return an unbounded page.
    capped = json.loads(
        _read_skill_resource_impl(
            "page_skill", "runbook.md", index, limit=skills_module.MAX_PAGE_CHARS * 10
        )
    )
    assert len(capped["content"]) <= skills_module.MAX_PAGE_CHARS

    # Reading past the end reports the real length instead of silently returning "".
    past_end = json.loads(
        _read_skill_resource_impl(
            "page_skill",
            "runbook.md",
            index,
            offset=len(content) + 1,
        )
    )
    assert "beyond the end" in past_end["error"]
    assert str(len(content)) in past_end["error"]


def test_run_skill_script_execution_argv_cwd_exit_code_timeout_and_limits(tmp_path):
    skill_dir = tmp_path / "script_skill"
    skill_dir.mkdir()
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()

    # 1. Echo script
    echo_script = scripts_dir / "echo.sh"
    echo_script.write_text(
        "#!/bin/bash\necho \"cwd: $(pwd)\"\necho \"args: $@\"\n", encoding="utf-8"
    )
    echo_script.chmod(echo_script.stat().st_mode | stat.S_IXUSR)

    # 2. Failing script
    fail_script = scripts_dir / "fail.sh"
    fail_script.write_text("#!/bin/bash\necho 'error happened' >&2\nexit 2\n", encoding="utf-8")
    fail_script.chmod(fail_script.stat().st_mode | stat.S_IXUSR)

    # 3. Non-executable script
    noexec_script = scripts_dir / "noexec.sh"
    noexec_script.write_text("#!/bin/bash\necho 'noexec'\n", encoding="utf-8")

    # 4. Script missing shebang
    noshebang_script = scripts_dir / "noshebang.sh"
    noshebang_script.write_text("echo 'noshebang'\n", encoding="utf-8")
    noshebang_script.chmod(noshebang_script.stat().st_mode | stat.S_IXUSR)

    index = SkillIndex({
        "script_skill": SkillInfo("script_skill", "Script Skill", skill_dir, skill_dir / "SKILL.md")
    })

    # Test 1: Echo script happy path (argv and cwd)
    res_raw = _run_skill_script_impl("script_skill", "echo.sh", ["hello", "world"], index)
    res = json.loads(res_raw)
    assert res["success"] is True
    assert res["exit_code"] == 0
    assert str(skill_dir) in res["stdout"]
    assert "hello world" in res["stdout"]

    # Test 2: Failing script
    res_fail_raw = _run_skill_script_impl("script_skill", "fail.sh", [], index)
    res_fail = json.loads(res_fail_raw)
    assert res_fail["success"] is False
    assert res_fail["exit_code"] == 2
    assert "error happened" in res_fail["stderr"]

    # Test 3: Non-executable script rejection
    res_noexec_raw = _run_skill_script_impl("script_skill", "noexec.sh", [], index)
    res_noexec = json.loads(res_noexec_raw)
    assert res_noexec["success"] is False
    assert "not executable" in res_noexec["stderr"]

    # Test 4: Missing shebang rejection
    res_noshebang_raw = _run_skill_script_impl("script_skill", "noshebang.sh", [], index)
    res_noshebang = json.loads(res_noshebang_raw)
    assert res_noshebang["success"] is False
    assert "valid shebang" in res_noshebang["stderr"]

    # Test 5: Too many args rejection (>20)
    too_many_args = [f"arg_{i}" for i in range(25)]
    res_args_raw = _run_skill_script_impl("script_skill", "echo.sh", too_many_args, index)
    res_args = json.loads(res_args_raw)
    assert res_args["success"] is False
    assert "Maximum of 20 arguments allowed" in res_args["stderr"]

    # Test 6: Path traversal rejection
    res_trav_raw = _run_skill_script_impl("script_skill", "../echo.sh", [], index)
    res_trav = json.loads(res_trav_raw)
    assert res_trav["success"] is False
    assert "Path traversal" in res_trav["stderr"] or "escapes" in res_trav["stderr"]


def test_run_skill_script_python_runs_via_uv_with_argv_and_cwd(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("uv is required to verify Python skill script execution")

    skill_dir = tmp_path / "python_skill"
    skill_dir.mkdir()
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()

    # Plain Python without executable bit or shebang.
    plain_py = scripts_dir / "plain.py"
    plain_py.write_text(
        "import os, sys\n"
        "print('cwd:', os.getcwd())\n"
        "print('args:', ','.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )

    # PEP 723 metadata: uv resolves the interpreter in an isolated environment.
    pep723_py = scripts_dir / "pep723.py"
    pep723_py.write_text(
        "# /// script\n"
        "# requires-python = \">=3.9\"\n"
        "# ///\n"
        "import os, sys\n"
        "print('cwd:', os.getcwd())\n"
        "print('args:', ','.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )

    index = SkillIndex({
        "python_skill": SkillInfo(
            "python_skill", "Python Skill", skill_dir, skill_dir / "SKILL.md"
        )
    })

    for script_name in ("plain.py", "pep723.py"):
        res = json.loads(
            _run_skill_script_impl(
                "python_skill",
                script_name,
                ["hello", "--with=requests", "world"],
                index,
            )
        )
        assert res["success"] is True, res
        assert res["exit_code"] == 0
        assert f"cwd: {skill_dir}" in res["stdout"]
        assert "args: hello,--with=requests,world" in res["stdout"]


def test_run_skill_script_python_without_uv_fails_without_spawning(tmp_path, monkeypatch):
    skill_dir = tmp_path / "python_skill_no_uv"
    skill_dir.mkdir()
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "plain.py").write_text("print('should not run')\n", encoding="utf-8")

    index = SkillIndex({
        "python_skill_no_uv": SkillInfo(
            "python_skill_no_uv",
            "Python Skill",
            skill_dir,
            skill_dir / "SKILL.md",
        )
    })

    def _unexpected_run(*args, **kwargs):
        raise AssertionError("subprocess must not run when uv is unavailable")

    monkeypatch.setattr(skills_module, "_resolve_uv_executable", lambda: None)
    monkeypatch.setattr(skills_module.subprocess, "run", _unexpected_run)

    res = json.loads(
        _run_skill_script_impl("python_skill_no_uv", "plain.py", [], index)
    )
    assert res["success"] is False
    assert res["exit_code"] == -1
    assert "uv" in res["stderr"]
    assert res["stdout"] == ""


def test_run_skill_script_persists_truncated_output_for_paging(tmp_path, monkeypatch):
    run_root = tmp_path / "skill-runs"
    monkeypatch.setattr(
        "obsidian_ai_hub.utils.config.AGENT_SKILL_RUN_DIR", run_root
    )

    skill_dir = tmp_path / "loud_skill"
    skill_dir.mkdir()
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir()
    loud_script = scripts_dir / "loud.sh"
    loud_script.write_text(
        "#!/bin/bash\n"
        "i=1\n"
        "while [ $i -le 4000 ]; do echo \"line-$i\"; i=$((i+1)); done\n",
        encoding="utf-8",
    )
    loud_script.chmod(loud_script.stat().st_mode | stat.S_IXUSR)

    index = SkillIndex({
        "loud_skill": SkillInfo(
            "loud_skill", "Loud Skill", skill_dir, skill_dir / "SKILL.md"
        )
    })

    expected = "".join(f"line-{i}\n" for i in range(1, 4_001))
    res = json.loads(_run_skill_script_impl("loud_skill", "loud.sh", [], index))

    assert res["success"] is True
    assert res["truncated"] is True
    assert res["stdout_total_chars"] == len(expected)
    assert res["stdout"].startswith("line-1\n")
    assert res["stdout"].endswith("…(truncated)")
    assert res["stderr_output_id"] is None
    output_id = res["stdout_output_id"]
    assert output_id and output_id.endswith(":stdout")

    # The persisted file pages back to the exact, untruncated output.
    pages = []
    offset = 0
    while offset is not None:
        page = json.loads(
            _read_skill_script_output_impl(output_id, offset=offset, limit=15_000)
        )
        assert page["total_chars"] == len(expected)
        pages.append(page["content"])
        offset = page["next_offset"]
    assert "".join(pages) == expected

    # Persisted files are private and each run gets its own directory.
    run_dir = run_root / output_id.split(":")[0]
    assert run_dir.stat().st_mode & 0o777 == 0o700
    assert (run_dir / "stdout.txt").stat().st_mode & 0o777 == 0o600
    second_run = json.loads(_run_skill_script_impl("loud_skill", "loud.sh", [], index))
    assert second_run["stdout_output_id"] != output_id

    # No persistence when nothing was truncated.
    quiet_script = scripts_dir / "quiet.sh"
    quiet_script.write_text("#!/bin/bash\necho short\n", encoding="utf-8")
    quiet_script.chmod(quiet_script.stat().st_mode | stat.S_IXUSR)
    quiet = json.loads(
        _run_skill_script_impl("loud_skill", "quiet.sh", [], index)
    )
    assert quiet["stdout_output_id"] is None
    assert quiet["stdout_total_chars"] == len("short\n")


def test_read_skill_script_output_rejects_unknown_or_unsafe_ids(tmp_path, monkeypatch):
    run_root = tmp_path / "skill-runs"
    monkeypatch.setattr(
        "obsidian_ai_hub.utils.config.AGENT_SKILL_RUN_DIR", run_root
    )
    run_root.mkdir()
    (run_root / "run-1").mkdir()
    (run_root / "run-1" / "stdout.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")

    ok = json.loads(_read_skill_script_output_impl("run-1:stdout"))
    assert ok["content"] == "hello"

    assert "Invalid output_id" in _read_skill_script_output_impl("../run-1:stdout")
    assert "Invalid output_id" in _read_skill_script_output_impl("run-1:stdin")
    assert "Invalid output_id" in _read_skill_script_output_impl("run-1")
    assert "not found or has expired" in _read_skill_script_output_impl("missing:stdout")

    # A symlink pointing outside the run root is rejected.
    (run_root / "run-2").mkdir()
    (run_root / "run-2" / "stdout.txt").symlink_to(tmp_path / "outside.txt")
    assert "not found or has expired" in _read_skill_script_output_impl(
        "run-2:stdout"
    )


def test_prune_skill_runs_removes_old_and_excess_directories(tmp_path, monkeypatch):
    run_root = tmp_path / "skill-runs"
    run_root.mkdir()
    now = 1_000_000_000.0

    old_dir = run_root / "old"
    old_dir.mkdir()
    os.utime(old_dir, (now - 30 * 24 * 60 * 60, now - 30 * 24 * 60 * 60))
    fresh_dir = run_root / "fresh"
    fresh_dir.mkdir()

    _prune_skill_runs(run_root, now=now)
    assert not old_dir.exists()
    assert fresh_dir.exists()

    monkeypatch.setattr(skills_module, "MAX_SKILL_RUN_DIRS", 1)
    second = run_root / "second"
    second.mkdir()
    os.utime(fresh_dir, (now - 10, now - 10))
    os.utime(second, (now - 5, now - 5))
    _prune_skill_runs(run_root, now=now)
    assert not fresh_dir.exists()
    assert second.exists()


def test_registry_resolution_and_runtime_prompt_catalog(tmp_path, monkeypatch):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()
    demo_s = primary_root / "demo"
    demo_s.mkdir()
    (demo_s / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo Skill for System Prompt\n---\nDemo Body",
        encoding="utf-8",
    )

    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_PRIMARY_ROOT", primary_root)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_ROOT", tmp_path / "sec_empty")

    # 1. Check registry multi-tool expansion for tool_id "skills"
    tools = registry.resolve_tools(["skills"])
    tool_names = [t.name for t in tools]
    assert len(tools) == 4
    assert set(tool_names) == {
        "load_skill",
        "read_skill_resource",
        "run_skill_script",
        "read_skill_script_output",
    }

    # 2. Check runtime catalog block when skills enabled
    # We test generate_agent_stream system prompt generation indirectly by checking that system prompt block includes skills
    # Let's verify discover_skills summary format directly
    index = discover_skills(primary_root=primary_root, secondary_root=tmp_path / "sec_empty")
    summary = index.get_catalog_summary()
    assert len(summary) == 1
    assert summary[0]["name"] == "demo"
    assert summary[0]["description"] == "Demo Skill for System Prompt"


def test_skill_tools_accept_pagination_arguments(tmp_path):
    skill_dir = tmp_path / "paged"
    skill_dir.mkdir()
    body = ("line\n" * 6_000)[:25_000].rstrip("\n")
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: paged\ndescription: Paged Skill\n---\n{body}",
        encoding="utf-8",
    )

    index = SkillIndex({
        "paged": SkillInfo("paged", "Paged Skill", skill_dir, skill_dir / "SKILL.md")
    })
    tools = {t.name: t for t in skills_module.create_skill_tools(index)}

    first = json.loads(tools["load_skill"].invoke({"name": "paged"}))
    assert first["next_offset"] == skills_module.MAX_BODY_CHARS

    second = json.loads(
        tools["load_skill"].invoke(
            {"name": "paged", "offset": first["next_offset"], "limit": 1_000}
        )
    )
    assert second["offset"] == first["next_offset"]
    assert second["content"] == body[first["next_offset"]:first["next_offset"] + 1_000]

