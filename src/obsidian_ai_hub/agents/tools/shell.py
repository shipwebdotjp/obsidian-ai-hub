"""Shell execution agent tool."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess

from langchain_core.tools import tool

from obsidian_ai_hub.utils.config import BASE_DIR

from .schemas import RunShellInput

logger = logging.getLogger(__name__)

@tool(args_schema=RunShellInput)
def run_shell(command: str) -> str:
    """シェルコマンドを実行し、終了コード、標準出力、標準エラー、タイムアウト有無を構造化JSONで返します。"""
    timeout_seconds = 600
    max_output_chars = 20000

    env = os.environ.copy()
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=BASE_DIR,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
            is_timeout = False
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            is_timeout = True
            exit_code = -1
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                stdout, stderr = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    stdout, stderr = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    logger.warning(
                        "run_shell: child %s still holds pipes after kill; abandoning output",
                        proc.pid,
                    )
                    stdout, stderr = "", ""

        stdout = stdout or ""
        stderr = stderr or ""

        if len(stdout) > max_output_chars:
            stdout = stdout[:max_output_chars] + "\n...(truncated)"
        if len(stderr) > max_output_chars:
            stderr = stderr[:max_output_chars] + "\n...(truncated)"

        return json.dumps(
            {
                "exit_code": exit_code,
                "stdout": stdout,
                "stderr": stderr,
                "timeout": is_timeout,
            },
            ensure_ascii=False,
        )
    except Exception:
        logger.exception("run_shell failed")
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        raise
