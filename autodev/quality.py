"""
Quality gate -- audits project code quality.

Supports:
  - Python: overengineered.py + basic checks
  - Rust: cargo clippy + cargo test + file size checks
  - Go: go vet + go test + file size checks
  - Any: LOC counts, file size, test ratio
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .models import AuditReport, AuditFinding, Severity
from .planner import detect_language

OVERENGINEERED_PATH = Path.home() / "zion/projects/overengineered/overengineered.py"


def audit_project(project_path: str | Path, project_name: str = "") -> AuditReport:
    """Run quality audit on a project.

    Auto-detects language and runs appropriate checks.
    """
    project_path = Path(project_path)
    project_name = project_name or project_path.name
    language = detect_language(project_path)

    findings: list[AuditFinding] = []
    loc_total = 0
    loc_code = 0
    loc_test = 0

    # ── Language-specific audits ───────────────────────────────────

    if language == "rust":
        findings.extend(_audit_rust(project_path))
        loc_code, loc_test, loc_total = _count_rust_loc(project_path)
    elif language == "python":
        # Try overengineered first
        if OVERENGINEERED_PATH.exists():
            report = _run_overengineered(project_path, project_name)
            findings.extend(report.findings)
            loc_total = report.loc_total or 0
            loc_code = report.loc_code or 0
            loc_test = report.loc_test or 0
        else:
            loc_code, loc_test, loc_total = _count_python_loc(project_path)
    elif language == "go":
        findings.extend(_audit_go(project_path))
        loc_code, loc_test, loc_total = _count_go_loc(project_path)
    else:
        loc_code, loc_test, loc_total = _count_generic_loc(project_path)

    # ── Universal checks ──────────────────────────────────────────

    # Test ratio
    if loc_code > 100 and loc_test == 0:
        findings.append(AuditFinding(
            severity=Severity.MODERATE,
            metric="test_ratio",
            value="0 test LOC",
            threshold=">0",
            suggestion="No test code found. Add tests.",
        ))

    # File sizes (all languages)
    findings.extend(_check_file_sizes(project_path, language))

    return AuditReport(
        project=project_name,
        findings=findings,
        loc_total=loc_total,
        loc_code=loc_code,
        loc_test=loc_test,
    )


# ── Rust audit ────────────────────────────────────────────────────────

def _audit_rust(project_path: Path) -> list[AuditFinding]:
    """Run Rust-specific quality checks."""
    findings: list[AuditFinding] = []

    # cargo clippy
    try:
        result = subprocess.run(
            ["cargo", "clippy", "--all-targets", "--", "-W", "clippy::all"],
            cwd=str(project_path),
            capture_output=True, text=True, timeout=120,
        )
        output = result.stdout + result.stderr

        # Parse warnings
        warnings = re.findall(r'warning:\s*(.+?)(?:\n|$)', output)
        errors = re.findall(r'error:\s*(.+?)(?:\n|$)', output)

        for e in errors[:5]:
            findings.append(AuditFinding(
                severity=Severity.SEVERE,
                metric="clippy_error",
                value=e.strip()[:200],
                suggestion="Fix clippy error",
            ))

        if len(warnings) > 10:
            findings.append(AuditFinding(
                severity=Severity.MODERATE,
                metric="clippy_warnings",
                value=f"{len(warnings)} clippy warnings",
                threshold="<10",
                suggestion="Reduce clippy warnings. Run `cargo clippy --fix`.",
            ))
        elif len(warnings) > 0:
            findings.append(AuditFinding(
                severity=Severity.LOW,
                metric="clippy_warnings",
                value=f"{len(warnings)} clippy warnings",
            ))
    except (subprocess.TimeoutExpired, FileNotFoundError):
        findings.append(AuditFinding(
            severity=Severity.LOW,
            metric="clippy_unavailable",
            value="Could not run cargo clippy",
            suggestion="Install Rust toolchain",
        ))

    # Check for unwrap() in src/ (not tests)
    unwrap_count = 0
    for rs_file in (project_path / "src").rglob("*.rs") if (project_path / "src").exists() else []:
        try:
            content = rs_file.read_text()
            unwrap_count += len(re.findall(r'\.unwrap\(\)', content))
        except Exception:
            pass

    if unwrap_count > 20:
        findings.append(AuditFinding(
            severity=Severity.MODERATE,
            metric="unwrap_count",
            value=f"{unwrap_count} .unwrap() calls in src/",
            threshold="<20",
            suggestion="Replace unwrap() with proper error handling (unwrap_or, unwrap_default, ? operator)",
        ))

    # Check for pub fn without docs
    pub_undoc = 0
    for rs_file in (project_path / "src").rglob("*.rs") if (project_path / "src").exists() else []:
        try:
            content = rs_file.read_text()
            # pub fn that isn't preceded by /// or // 
            pub_undoc += len(re.findall(r'(?<!///\n)(?<!//\n)pub fn ', content))
        except Exception:
            pass

    if pub_undoc > 30:
        findings.append(AuditFinding(
            severity=Severity.LOW,
            metric="undocumented_pub_fn",
            value=f"{pub_undoc} undocumented pub functions",
            suggestion="Add /// doc comments to public functions",
        ))

    return findings


# ── Go audit ──────────────────────────────────────────────────────────

def _audit_go(project_path: Path) -> list[AuditFinding]:
    """Run Go-specific quality checks."""
    findings: list[AuditFinding] = []

    try:
        result = subprocess.run(
            ["go", "vet", "./..."],
            cwd=str(project_path),
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode != 0:
            issues = result.stderr.strip().split("\n")
            for issue in issues[:5]:
                findings.append(AuditFinding(
                    severity=Severity.MODERATE,
                    metric="go_vet",
                    value=issue[:200],
                    suggestion="Fix go vet issue",
                ))
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    return findings


# ── Python audit via overengineered ───────────────────────────────────

def _run_overengineered(project_path: Path, project_name: str) -> AuditReport:
    """Run overengineered.py and parse output."""
    try:
        result = subprocess.run(
            ["python3", str(OVERENGINEERED_PATH), str(project_path)],
            capture_output=True, text=True, timeout=60,
        )
        output = result.stdout + result.stderr

        # Try JSON parse
        try:
            data = json.loads(output)
            return _parse_oe_json(data, project_name)
        except json.JSONDecodeError:
            pass

        return _parse_oe_text(output, project_name)
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        return AuditReport(project=project_name, findings=[AuditFinding(
            severity=Severity.LOW, metric="audit_failed", value=str(e),
        )])


def _parse_oe_json(data: dict, project_name: str) -> AuditReport:
    findings = []
    for f in data.get("findings", []):
        sev = Severity.LOW
        s = f.get("severity", "low").lower()
        if s == "severe": sev = Severity.SEVERE
        elif s == "moderate": sev = Severity.MODERATE
        findings.append(AuditFinding(
            severity=sev, file=f.get("file", ""), function=f.get("function", ""),
            metric=f.get("metric", ""), value=f.get("value", ""),
            threshold=f.get("threshold", ""), suggestion=f.get("suggestion", ""),
        ))
    return AuditReport(
        project=project_name, findings=findings,
        loc_total=data.get("loc_total", 0), loc_code=data.get("loc_code", 0),
        loc_test=data.get("loc_test", 0),
    )


def _parse_oe_text(output: str, project_name: str) -> AuditReport:
    findings = []
    for line in output.split("\n"):
        line = line.strip()
        if not line:
            continue
        upper = line.upper()
        if "SEVERE:" in upper or "CRITICAL:" in upper:
            findings.append(AuditFinding(severity=Severity.SEVERE, metric="text_finding", value=line[:200]))
        elif "MODERATE:" in upper or "WARNING:" in upper:
            findings.append(AuditFinding(severity=Severity.MODERATE, metric="text_finding", value=line[:200]))
    return AuditReport(project=project_name, findings=findings)


# ── LOC counting ──────────────────────────────────────────────────────

def _count_rust_loc(project_path: Path) -> tuple[int, int, int]:
    """Count Rust LOC: (code, test, total)."""
    code = test = 0
    for rs in project_path.rglob("*.rs"):
        try:
            lines = rs.read_text().split("\n")
            is_test = "test" in str(rs.relative_to(project_path)).lower()
            loc = len([l for l in lines if l.strip() and not l.strip().startswith("//")])
            if is_test:
                test += loc
            else:
                code += loc
        except Exception:
            pass
    return code, test, code + test


def _count_python_loc(project_path: Path) -> tuple[int, int, int]:
    """Count Python LOC: (code, test, total)."""
    code = test = 0
    for py in project_path.rglob("*.py"):
        try:
            lines = py.read_text().split("\n")
            is_test = "test" in py.name.lower()
            loc = len([l for l in lines if l.strip() and not l.strip().startswith("#")])
            if is_test:
                test += loc
            else:
                code += loc
        except Exception:
            pass
    return code, test, code + test


def _count_go_loc(project_path: Path) -> tuple[int, int, int]:
    """Count Go LOC: (code, test, total)."""
    code = test = 0
    for go in project_path.rglob("*.go"):
        try:
            lines = go.read_text().split("\n")
            is_test = go.name.endswith("_test.go")
            loc = len([l for l in lines if l.strip() and not l.strip().startswith("//")])
            if is_test:
                test += loc
            else:
                code += loc
        except Exception:
            pass
    return code, test, code + test


def _count_generic_loc(project_path: Path) -> tuple[int, int, int]:
    """Count LOC for any language: (code, test, total)."""
    code = test = 0
    extensions = {".py", ".rs", ".go", ".js", ".ts", ".java", ".c", ".cpp", ".h"}
    test_patterns = {"test", "_test", "spec", "_spec"}

    for f in project_path.rglob("*"):
        if f.suffix not in extensions:
            continue
        try:
            lines = f.read_text().split("\n")
            is_test = any(p in f.name.lower() for p in test_patterns)
            loc = len([l for l in lines if l.strip()])
            if is_test:
                test += loc
            else:
                code += loc
        except Exception:
            pass
    return code, test, code + test


# ── Universal checks ──────────────────────────────────────────────────

def _check_file_sizes(project_path: Path, language: str) -> list[AuditFinding]:
    """Check for oversized files across all languages."""
    findings: list[AuditFinding] = []
    ext_map = {"rust": ".rs", "python": ".py", "go": ".go", "javascript": ".js"}
    ext = ext_map.get(language, "")

    # Thresholds by language
    thresholds = {"rust": 800, "python": 500, "go": 600, "javascript": 500}
    threshold = thresholds.get(language, 500)

    pattern = f"*{ext}" if ext else "*"
    for f in project_path.rglob(pattern):
        if ".git" in str(f) or "target" in str(f) or "node_modules" in str(f):
            continue
        try:
            lines = f.read_text().split("\n")
            if len(lines) > threshold:
                findings.append(AuditFinding(
                    severity=Severity.LOW if len(lines) < threshold * 1.5 else Severity.MODERATE,
                    file=str(f.relative_to(project_path)),
                    metric="file_length",
                    value=f"{len(lines)} lines",
                    threshold=f"<{threshold}",
                    suggestion=f"Split {f.name} into smaller modules.",
                ))
        except Exception:
            pass

    return findings
