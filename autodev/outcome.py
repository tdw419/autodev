"""
Outcome parsing -- extract structured data from an agent run.

Adapted from AIPM's outcome.py. Cleaner, fewer deps.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .models import OutcomeStatus


@dataclass
class FileChange:
    path: str
    action: str  # "added", "modified", "deleted"
    lines_added: int = 0
    lines_removed: int = 0


@dataclass
class TestResult:
    passing: int = 0
    total: int = 0
    failing_tests: list[str] = field(default_factory=list)
    error_snippets: list[str] = field(default_factory=list)


@dataclass
class Outcome:
    """Everything we learned from one agent run."""
    status: OutcomeStatus = OutcomeStatus.ERROR
    exit_code: int = -1
    raw_output: str = ""
    file_changes: list[FileChange] = field(default_factory=list)
    tests_before: TestResult = field(default_factory=TestResult)
    tests_after: TestResult = field(default_factory=TestResult)
    errors: list[str] = field(default_factory=list)
    strategy: str = ""
    attempt_number: int = 1
    duration_s: float = 0

    @property
    def test_delta(self) -> int:
        return self.tests_after.passing - self.tests_before.passing

    @property
    def summary(self) -> str:
        parts = []
        if self.status == OutcomeStatus.SUCCESS:
            delta = self.test_delta
            parts.append(f"SUCCESS (+{delta} tests)" if delta > 0 else "SUCCESS (tests stable)")
        elif self.status == OutcomeStatus.PARTIAL:
            parts.append("PARTIAL (tests regressed)")
        elif self.status == OutcomeStatus.NO_CHANGE:
            parts.append("NO CHANGE")
        else:
            parts.append(f"FAILED (exit {self.exit_code})")

        parts.append(f"tests: {self.tests_before.passing} -> {self.tests_after.passing}")
        if self.file_changes:
            parts.append(f"files: {len(self.file_changes)} changed")
        if self.errors:
            parts.append(f"errors: {len(self.errors)}")
        return " | ".join(parts)

    def to_feedback(self) -> str:
        """Generate feedback context for the next retry."""
        lines = [f"## Attempt #{self.attempt_number}: {self.status.value}", ""]

        delta = self.test_delta
        if delta > 0:
            lines.append(f"Tests improved by {delta}.")
        elif delta < 0:
            lines.append(f"Tests REGRESSED by {abs(delta)}.")
        else:
            lines.append("Tests unchanged.")

        if self.tests_after.failing_tests:
            lines.extend(["", "Still-failing tests:"])
            for t in self.tests_after.failing_tests[:10]:
                lines.append(f"  - {t}")

        if self.errors:
            lines.extend(["", "Errors:"])
            for e in self.errors[:5]:
                lines.append(f"  - {e}")

        if self.file_changes:
            lines.extend(["", "Files changed:"])
            for fc in self.file_changes:
                lines.append(f"  - [{fc.action}] {fc.path}")

        return "\n".join(lines)


def parse_outcome(
    raw_output: str,
    exit_code: int,
    file_changes: dict[str, str],
    tests_before: tuple[int, int],
    tests_after: tuple[int, int],
    attempt_number: int = 1,
    duration_s: float = 0,
) -> Outcome:
    """Parse an agent run into a structured outcome."""
    outcome = Outcome(
        exit_code=exit_code,
        raw_output=raw_output[-4000:],
        attempt_number=attempt_number,
        duration_s=duration_s,
    )

    # File changes
    outcome.file_changes = [
        FileChange(path=p, action=a) for p, a in file_changes.items()
    ]
    has_files = len(file_changes) > 0

    # Tests
    outcome.tests_before = TestResult(passing=tests_before[0], total=tests_before[1])
    outcome.tests_after = TestResult(
        passing=tests_after[0],
        total=tests_after[1],
        failing_tests=_extract_failing_tests(raw_output),
        error_snippets=_extract_error_snippets(raw_output),
    )

    # Errors
    outcome.errors = _extract_errors(raw_output)
    outcome.strategy = _detect_strategy(raw_output, file_changes)

    # Status determination
    code_changed = has_files
    if exit_code == -1:
        outcome.status = OutcomeStatus.ERROR
    elif not code_changed and not has_files:
        outcome.status = OutcomeStatus.NO_CHANGE
    elif tests_after[0] < tests_before[0]:
        outcome.status = OutcomeStatus.PARTIAL
    elif exit_code == 0 and code_changed:
        outcome.status = OutcomeStatus.SUCCESS
    else:
        outcome.status = OutcomeStatus.FAILURE

    return outcome


# ── Extractors ────────────────────────────────────────────────────────

def _extract_failing_tests(output: str) -> list[str]:
    tests: list[str] = []
    patterns = [
        r'^FAIL\t(\S+)',
        r'FAIL:\s*(\S+)',
        r'(FAILED|ERROR)\s+\[.*?\]\s+(\S+)',
        r'AssertionError.*?in\s+(test_\w+)',
        r'--- FAIL: (\S+)',
    ]
    for pat in patterns:
        for m in re.finditer(pat, output, re.MULTILINE):
            name = m.group(m.lastindex or 0).strip()
            if name and name not in tests and name != "FAIL":
                tests.append(name)
    return tests[:20]


def _extract_error_snippets(output: str) -> list[str]:
    snippets: list[str] = []
    patterns = [
        r'(Error: .+?)(?:\n|$)',
        r'(FAILED .+?)(?:\n|$)',
        r'(\w+Error: .+?)(?:\n|$)',
        r'(fatal error: .+?)(?:\n|$)',
    ]
    for pat in patterns:
        for m in re.finditer(pat, output, re.IGNORECASE):
            s = m.group(1).strip()[:200]
            if s not in snippets:
                snippets.append(s)
    return snippets[:10]


def _extract_errors(output: str) -> list[str]:
    errors: list[str] = []
    build_errors = re.findall(r'(?:# |build )(\S+): (?:error|undefined|cannot)', output)
    if build_errors:
        errors.append(f"Build errors in: {', '.join(set(build_errors[:5]))}")
    comp = re.findall(r'(\S+:\d+:\d+: .*(?:error|undefined))', output)
    errors.extend(e[:200] for e in comp[:3])
    generic = re.findall(r'^(Error: .+)$', output, re.MULTILINE)
    errors.extend(g for g in generic[:3] if g not in errors)
    return errors[:10]


def _detect_strategy(output: str, file_changes: dict[str, str]) -> str:
    if not file_changes:
        return "no-action"
    strategies = []
    added = sum(1 for v in file_changes.values() if v == "added")
    modified = sum(1 for v in file_changes.values() if v == "modified")
    if added:
        strategies.append(f"created {added} file(s)")
    if modified:
        strategies.append(f"modified {modified} file(s)")
    lower = output.lower()
    if "refactor" in lower:
        strategies.append("refactored")
    if "test" in lower and added:
        strategies.append("added tests")
    return ", ".join(strategies) if strategies else "unknown"
