"""
Executor -- run an agent safely with keep-or-revert.

1. Snapshot git HEAD
2. Run the agent
3. If tests pass: keep the changes
4. If tests fail: revert to snapshot

Supports Python, Rust, Go, and any language with a test command.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .outcome import parse_outcome, Outcome
from .planner import detect_language, detect_test_command


@dataclass
class ExecResult:
    """Result of a safe execution."""
    outcome: Outcome
    commit_before: str
    commit_after: str
    reverted: bool = False

    @property
    def success(self) -> bool:
        return self.outcome.status.value == "success"


def _run_git(args: list[str], cwd: Path) -> str:
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git"] + args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout.strip()


def _get_head(cwd: Path) -> str:
    return _run_git(["rev-parse", "HEAD"], cwd)


def _get_test_counts(cwd: Path, test_command: str) -> tuple[int, int]:
    """Run tests and return (passing, total)."""
    if not test_command:
        return (0, 0)

    try:
        result = subprocess.run(
            test_command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=180,  # Rust builds can be slow
        )
        output = result.stdout + result.stderr

        # Cargo test: "test result: ok. 225 passed; 0 failed; 0 ignored"
        m = re.search(r"(\d+) passed.*?(\d+) failed", output)
        if m:
            passed = int(m.group(1))
            failed = int(m.group(2))
            return (passed, passed + failed)

        # pytest: "3 passed, 1 failed"
        m = re.search(r"(\d+) passed", output)
        passed = int(m.group(1)) if m else 0
        m2 = re.search(r"(\d+) failed", output)
        failed = int(m2.group(1)) if m2 else 0
        if passed or failed:
            return (passed, passed + failed)

        # Go: "ok  pkg/name  0.123s" / "FAIL  pkg/name"
        ok_count = output.count("\nok  ") + (1 if output.startswith("ok  ") else 0)
        fail_count = output.count("FAIL  ")
        if ok_count or fail_count:
            return (ok_count, ok_count + fail_count)

        return (0, 0)
    except subprocess.TimeoutExpired:
        return (0, 0)
    except Exception:
        return (0, 0)


def _get_changed_files(cwd: Path, commit_before: str) -> dict[str, str]:
    """Get files changed since commit_before."""
    output = _run_git(["diff", "--name-status", commit_before], cwd)
    changes = {}
    for line in output.strip().split("\n"):
        if not line.strip():
            continue
        parts = line.split("\t", 1)
        if len(parts) == 2:
            action_map = {"A": "added", "M": "modified", "D": "deleted", "R": "modified"}
            action = action_map.get(parts[0][:1], "modified")
            changes[parts[1]] = action
    return changes


async def execute_safe(
    project_path: Path,
    prompt: str,
    test_command: str = "",
    model: str = "",
    skills: list[str] | None = None,
    timeout_s: int = 600,
    auto_commit: bool = True,
    language: str = "",
) -> ExecResult:
    """Run an agent with keep-or-revert safety.

    1. Snapshot git state
    2. Run tests before
    3. Execute agent
    4. Run tests after
    5. If regressed: revert
    6. Return structured result
    """
    cwd = project_path

    # Auto-detect test command if not provided
    if not test_command:
        test_command = detect_test_command(cwd, language or detect_language(cwd))

    # Auto-detect language for skills
    if not language:
        language = detect_language(cwd)

    # Add language-specific skills if not already specified
    if skills is None:
        skills = []
    if language == "rust" and "rust-safe-edits" not in skills:
        skills.append("rust-safe-edits")

    # 1. Snapshot
    commit_before = _get_head(cwd)
    tests_before = _get_test_counts(cwd, test_command)

    # 2. Build agent command
    cmd = ["hermes", "chat", "-q", prompt, "-Q", "--yolo", "-t", "terminal,file"]
    if model:
        cmd.extend(["-m", model])
    if skills:
        cmd.extend(["-s", ",".join(skills)])

    # 3. Run agent
    start = time.time()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        raw_output = stdout.decode() + "\n" + stderr.decode()
        exit_code = proc.returncode or 0
    except asyncio.TimeoutError:
        raw_output = f"TIMEOUT after {timeout_s}s"
        exit_code = -1
    except Exception as e:
        raw_output = f"ERROR: {e}"
        exit_code = -1

    duration = time.time() - start

    # 4. Auto-commit if there are uncommitted changes
    if auto_commit and exit_code == 0:
        _run_git(["add", "-A"], cwd)
        _run_git(["commit", "-m", "autodev: agent changes", "--allow-empty"], cwd)

    # 5. Get new state
    commit_after = _get_head(cwd)
    tests_after = _get_test_counts(cwd, test_command)
    file_changes = _get_changed_files(cwd, commit_before)

    # 6. Parse outcome
    outcome = parse_outcome(
        raw_output=raw_output,
        exit_code=exit_code,
        file_changes=file_changes,
        tests_before=tests_before,
        tests_after=tests_after,
        duration_s=duration,
    )

    # 7. Revert if regressed
    reverted = False
    if outcome.status.value == "partial" or (exit_code != 0 and commit_after != commit_before):
        _run_git(["reset", "--hard", commit_before], cwd)
        reverted = True
        outcome.status = type(outcome.status).FAILURE

    return ExecResult(
        outcome=outcome,
        commit_before=commit_before,
        commit_after=commit_after if not reverted else commit_before,
        reverted=reverted,
    )
