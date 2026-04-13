"""
Planner -- generates and manages roadmaps/tasks for projects.

Supports:
  1. Reading existing roadmap.yaml files (Geometry OS style)
  2. Reading ROADMAP.md files
  3. Wrapping roadmap_builder if installed
  4. Analyzing project structure for gaps
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    import yaml
    _YAML = True
except ImportError:
    _YAML = False

from .models import ProjectEntry, Task, TaskStatus

ROADMAP_BUILDER_PATH = Path.home() / "zion/projects/roadmap_builder"


def generate_roadmap(project: ProjectEntry, description: str = "") -> list[Task]:
    """Generate a task list for a project.

    Priority:
    1. Read roadmap.yaml from the project directory
    2. Read ROADMAP.md from the project directory
    3. Try roadmap_builder package
    4. Analyze project structure
    """
    project_path = Path(project.path) if project.path else Path.home() / "zion/projects" / project.name

    # 1. Try roadmap.yaml
    if project_path.exists():
        tasks = _read_roadmap_yaml(project_path)
        if tasks:
            return tasks

    # 2. Try ROADMAP.md
    if project_path.exists():
        tasks = _read_roadmap_md(project_path)
        if tasks:
            return tasks

    # 3. Try roadmap_builder if installed
    if ROADMAP_BUILDER_PATH.exists():
        tasks = _try_roadmap_builder(project, description)
        if tasks:
            return tasks

    # 4. Fallback: analyze project structure
    return _analyze_project(project_path, description or project.description)


def _read_roadmap_yaml(project_path: Path) -> list[Task] | None:
    """Read tasks from a roadmap.yaml file.

    Handles the Geometry OS format:
      phases:
        - id: phase-33
          status: planned
          deliverables:
            - name: ...
              tasks:
                - id: p33.d1.t1
                  title: ...
                  status: todo
    """
    yaml_path = project_path / "roadmap.yaml"
    if not yaml_path.exists() or not _YAML:
        return None

    try:
        data = yaml.safe_load(yaml_path.read_text())
        if not isinstance(data, dict):
            return None
    except Exception:
        return None

    tasks: list[Task] = []

    phases = data.get("phases", [])
    for phase in phases:
        if not isinstance(phase, dict):
            continue

        # Only read incomplete phases
        phase_status = phase.get("status", "")
        if phase_status in ("complete",):
            continue

        phase_id = phase.get("id", "?")
        phase_title = phase.get("title", f"Phase {phase_id}")

        for deliverable in phase.get("deliverables", []):
            if not isinstance(deliverable, dict):
                continue

            deliv_status = deliverable.get("status", "")
            if deliv_status == "done":
                continue

            deliv_name = deliverable.get("name", "")

            # Check for nested tasks
            nested_tasks = deliverable.get("tasks", [])
            if nested_tasks:
                for nt in nested_tasks:
                    if not isinstance(nt, dict):
                        continue
                    if nt.get("status") == "done":
                        continue
                    tasks.append(_task_from_yaml(nt, phase_id, deliv_name))
            else:
                # Deliverable itself is the task
                tasks.append(Task(
                    id=deliverable.get("name", f"{phase_id}.{deliv_name}").replace(" ", "_")[:20],
                    title=f"[{phase_id}] {deliv_name}",
                    description=deliverable.get("description", ""),
                    status=TaskStatus.PENDING,
                    max_attempts=3,
                ))

    # Distinguish "file parsed but all complete" from "no file"
    if not tasks:
        has_incomplete_phase = any(
            isinstance(p, dict) and p.get("status") not in ("complete",)
            for p in phases
        )
        return [] if (phases and not has_incomplete_phase) else None
    return tasks


def _task_from_yaml(nt: dict, phase_id: str, deliv_name: str) -> Task:
    """Convert a YAML task node to a Task."""
    task_id = nt.get("id", f"{phase_id}.task")
    title = nt.get("title", "")
    desc = nt.get("description", "")

    # Include acceptance criteria in description
    criteria = nt.get("acceptance_criteria", [])
    if isinstance(criteria, list) and criteria:
        desc += "\n\nAcceptance criteria:\n"
        for c in criteria:
            if isinstance(c, str):
                desc += f"- {c}\n"
            elif isinstance(c, dict):
                desc += f"- {c.get('check', c.get('description', str(c)))}\n"

    # Include scope info
    scope_files = nt.get("scope_files", [])
    scope_lines = nt.get("scope_lines")
    if scope_files:
        desc += f"\nScope files: {', '.join(scope_files)}"
    if scope_lines:
        desc += f"\nEstimated: ~{scope_lines} lines"

    return Task(
        id=task_id,
        title=f"[{phase_id}] {title}",
        description=desc.strip(),
        status=TaskStatus.PENDING,
        max_attempts=3,
    )


def _read_roadmap_md(project_path: Path) -> list[Task] | None:
    """Read tasks from ROADMAP.md using markdown parsing.

    Looks for checkbox patterns like:
      - [ ] Task description
      * [ ] Task description
    """
    md_path = project_path / "ROADMAP.md"
    if not md_path.exists():
        return None

    try:
        text = md_path.read_text()
    except Exception:
        return None

    tasks: list[Task] = []
    current_section = ""

    for line in text.split("\n"):
        line = line.rstrip()

        # Track sections (strip leading whitespace for indented markdown)
        stripped = line.lstrip()
        if stripped.startswith("## "):
            current_section = stripped[3:].strip()
        elif stripped.startswith("# "):
            current_section = stripped[2:].strip()

        # Find unchecked tasks
        m = re.match(r"^[\s]*[-*]\s*\[\s*\]\s*(.+)$", line)
        if m:
            title = m.group(1).strip()
            prefix = f"[{current_section}] " if current_section else ""
            tasks.append(Task(
                title=f"{prefix}{title}",
                description=title,
                status=TaskStatus.PENDING,
            ))

    return tasks if tasks else None


def _try_roadmap_builder(project: ProjectEntry, description: str) -> list[Task] | None:
    """Try to use roadmap_builder to generate tasks."""
    try:
        import sys
        sys.path.insert(0, str(ROADMAP_BUILDER_PATH))
        return None  # Not yet implemented
    except ImportError:
        return None


def _analyze_project(project_path: Path, description: str) -> list[Task]:
    """Analyze a project directory and generate tasks from what's missing."""
    tasks: list[Task] = []

    if not project_path.exists():
        tasks.append(Task(title="Initialize project structure", description="Create directory layout and initial files"))
        tasks.append(Task(title="Set up build system", description="Configure build tool (setup.py, Cargo.toml, etc.)"))
        tasks.append(Task(title="Write core module", description="Implement main functionality"))
        tasks.append(Task(title="Add tests", description="Write test suite"))
        tasks.append(Task(title="Write README", description="Document usage and architecture"))
        return tasks

    # Detect language
    has_cargo = (project_path / "Cargo.toml").exists()
    has_py = bool(list(project_path.rglob("*.py")))
    has_go = (project_path / "go.mod").exists()

    # Check what's missing
    has_tests = (
        bool(list(project_path.rglob("test_*"))) or
        bool(list(project_path.rglob("*_test.*"))) or
        bool(list(project_path.rglob("tests/**/*.rs"))) or
        (has_cargo and (project_path / "tests").exists())
    )
    has_readme = (project_path / "README.md").exists()

    if not has_tests:
        tasks.append(Task(
            title="Add test suite",
            description=f"No test files found in {project_path.name}.",
            status=TaskStatus.PENDING,
        ))

    if not has_readme:
        tasks.append(Task(
            title="Write README.md",
            description="No README found. Document purpose, usage, architecture.",
            status=TaskStatus.PENDING,
        ))

    if not tasks:
        tasks.append(Task(
            title="Review and improve codebase",
            description="No obvious gaps found. Review code quality and add improvements.",
            status=TaskStatus.PENDING,
        ))

    return tasks


def generate_fix_tasks(findings: list[dict]) -> list[Task]:
    """Generate fix tasks from audit findings."""
    tasks: list[Task] = []
    for i, f in enumerate(findings):
        severity = f.get("severity", "low")
        file_path = f.get("file", "")
        suggestion = f.get("suggestion", "")
        metric = f.get("metric", "")

        title = f"Fix {metric}" if metric else f"Address finding #{i+1}"
        if file_path:
            title += f" in {file_path}"

        desc = f"[{severity.upper()}] {f.get('value', '')}"
        if suggestion:
            desc += f"\nSuggestion: {suggestion}"

        tasks.append(Task(
            title=title,
            description=desc,
            status=TaskStatus.PENDING,
        ))

    return tasks


def detect_language(project_path: Path) -> str:
    """Detect the primary language of a project."""
    if (project_path / "Cargo.toml").exists():
        return "rust"
    if (project_path / "go.mod").exists():
        return "go"
    if (project_path / "package.json").exists():
        return "javascript"
    if list(project_path.rglob("*.py")):
        return "python"
    if list(project_path.rglob("*.rs")):
        return "rust"
    return "unknown"


def detect_test_command(project_path: Path, language: str = "") -> str:
    """Detect the test command for a project."""
    if not language:
        language = detect_language(project_path)

    if language == "rust":
        return "cargo test 2>&1"
    elif language == "python":
        # Try pytest first, then unittest
        if (project_path / "pytest.ini").exists() or (project_path / "pyproject.toml").exists():
            return "python3 -m pytest 2>&1"
        return "python3 -m unittest discover 2>&1"
    elif language == "go":
        return "go test ./... 2>&1"
    elif language == "javascript":
        return "npm test 2>&1"
    return ""
