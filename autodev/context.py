"""
Context compiler -- assembles the right context for AI decisions.

For "what's next" decisions, "how to fix this" decisions, and
"generate a new project" decisions. Uses the same ideas as
prompt_generator but tailored for the autodev loop.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .db import DB
from .models import ProjectEntry, AuditReport


def compile_task_context(
    project: ProjectEntry,
    task_index: int,
    db: DB,
    previous_outcomes: list[dict] | None = None,
) -> str:
    """Compile context for executing a specific task.

    Includes: project structure, recent git history, previous outcomes,
    and any audit findings.
    """
    parts: list[str] = []

    # Project header
    parts.append(f"# Project: {project.name}")
    parts.append(f"Path: {project.path}")
    parts.append(f"Language: {project.language or 'unknown'}")
    parts.append(f"Progress: {project.progress_pct}% ({len([t for t in project.tasks if t.status.value == 'done'])}/{len(project.tasks)} tasks)")
    parts.append("")

    # Task details
    if task_index < len(project.tasks):
        task = project.tasks[task_index]
        parts.append(f"## Current Task: {task.title}")
        parts.append(task.description)
        parts.append(f"Attempt: {task.attempt_count + 1}/{task.max_attempts}")
        parts.append("")

    # Project structure (top-level files)
    project_path = Path(project.path) if project.path else None
    if project_path and project_path.exists():
        parts.append("## Project Structure")
        structure = _get_structure(project_path)
        parts.append(structure)
        parts.append("")

        # Recent git log
        parts.append("## Recent Changes")
        git_log = _get_recent_git(project_path, n=5)
        parts.append(git_log)
        parts.append("")

    # Previous outcomes for this task
    if previous_outcomes:
        parts.append("## Previous Attempts")
        for o in previous_outcomes[-3:]:
            parts.append(f"- Attempt #{o.get('attempt_number', '?')}: {o.get('status', '?')}")
            errors = o.get("errors", "[]")
            if isinstance(errors, str):
                try:
                    import json
                    errors = json.loads(errors)
                except Exception:
                    errors = []
            for e in (errors or [])[:3]:
                parts.append(f"  Error: {e}")
        parts.append("")

    # Latest audit findings
    audit = db.get_latest_audit(project.name)
    if audit and audit.findings:
        parts.append("## Audit Findings")
        for f in audit.findings:
            if f.severity.value in ("severe", "moderate"):
                parts.append(f"- [{f.severity.value.upper()}] {f.metric}: {f.value}")
                if f.suggestion:
                    parts.append(f"  Suggestion: {f.suggestion}")
        parts.append("")

    # Effectiveness stats
    eff = db.get_effectiveness(project.name)
    if eff.get("total", 0) > 0:
        parts.append("## Project Stats")
        parts.append(f"Tasks completed: {eff['completed']}/{eff['total']} ({eff.get('completion_rate', 0):.0%})")
        parts.append(f"Avg attempts per task: {eff.get('avg_attempts', 1):.1f}")
        parts.append("")

    return "\n".join(parts)


def compile_next_project_context(
    db: DB,
    completed_projects: list[str],
    research_query: str = "",
) -> str:
    """Compile context for deciding what project to build next.

    Includes: completed projects, current backlog, research library topics.
    """
    parts: list[str] = []

    parts.append("# What should we build next?")
    parts.append("")

    # Completed projects
    parts.append("## Already Built")
    for name in completed_projects:
        parts.append(f"- {name}")
    parts.append("")

    # Current backlog
    from .registry import Registry
    registry = Registry()
    backlog = registry.list_backlog()
    if backlog:
        parts.append("## Backlog")
        for p in backlog:
            parts.append(f"- [{p.status.value}] {p.name}: {p.description}")
        parts.append("")

    # Recent outcomes across all projects
    parts.append("## Recent Activity")
    for proj in completed_projects[-5:]:
        eff = db.get_effectiveness(proj)
        if eff.get("total", 0) > 0:
            parts.append(f"- {proj}: {eff['completed']}/{eff['total']} tasks, {eff.get('completion_rate', 0):.0%} success")
    parts.append("")

    if research_query:
        parts.append(f"## Research Focus")
        parts.append(research_query)
        parts.append("")

    return "\n".join(parts)


def _get_structure(path: Path, max_depth: int = 2) -> str:
    """Get a tree-like view of the project structure."""
    lines: list[str] = []
    try:
        result = subprocess.run(
            ["find", str(path), "-maxdepth", str(max_depth),
             "-not", "-path", "*/node_modules/*",
             "-not", "-path", "*/.git/*",
             "-not", "-path", "*/__pycache__/*",
             "-not", "-path", "*/target/*",
             "-not", "-path", "*/.venv/*",
             "-type", "f"],
            capture_output=True, text=True, timeout=10,
        )
        files = result.stdout.strip().split("\n")
        # Show max 30 files
        for f in files[:30]:
            rel = Path(f).relative_to(path)
            lines.append(f"  {rel}")
        if len(files) > 30:
            lines.append(f"  ... and {len(files) - 30} more files")
    except Exception:
        lines.append("  (could not read structure)")
    return "\n".join(lines)


def _get_recent_git(path: Path, n: int = 5) -> str:
    """Get recent git commits."""
    try:
        result = subprocess.run(
            ["git", "log", f"-{n}", "--oneline", "--no-decorate"],
            cwd=str(path),
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout.strip() or "(no git history)"
    except Exception:
        return "(no git repo)"
