"""
Project registry -- the backlog of work.

Backed by projects.yaml. Each entry is a project with status,
priority, and configuration. The orchestrator reads this to decide
what to work on next.

Layout:
    projects.yaml:
        active: geometry_os
        backlog:
            - name: glyphlang-vm
              description: "..."
              priority: 1
              status: approved
            - ...
        completed:
            - carry_forward
            - roadmap_builder
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml
    _YAML = True
except ImportError:
    _YAML = False

from .models import ProjectEntry, ProjectStatus

DEFAULT_REGISTRY = Path.home() / "zion/projects/autodev/projects.yaml"


class Registry:
    """Read/write the project backlog."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_REGISTRY
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict:
        if not self.path.exists():
            return {"active": None, "backlog": [], "completed": []}
        text = self.path.read_text().strip()
        if not text:
            return {"active": None, "backlog": [], "completed": []}
        if _YAML:
            try:
                data = yaml.safe_load(text)
                if isinstance(data, dict):
                    return data
            except yaml.YAMLError:
                pass
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
        return {"active": None, "backlog": [], "completed": []}

    def _save(self, data: dict) -> None:
        text = yaml.dump(data, default_flow_style=False, sort_keys=False) if _YAML else json.dumps(data, indent=2)
        self.path.write_text(text)

    # ── Public API ────────────────────────────────────────────────────

    def get_active(self) -> ProjectEntry | None:
        """Get the currently active project."""
        data = self._load()
        active_name = data.get("active")
        if not active_name:
            return None
        for entry in data.get("backlog", []):
            if isinstance(entry, dict) and entry.get("name") == active_name:
                return ProjectEntry.from_dict(entry)
        return None

    def next_due(self) -> ProjectEntry | None:
        """Get the next project to work on.

        Priority order:
        1. Currently active project (status=ACTIVE, regardless of YAML active key)
        2. Highest priority approved project
        3. Nothing (need to generate a new project)
        """
        data = self._load()
        backlog = data.get("backlog", [])

        # Active projects first (by status, not just YAML key)
        active_projects = []
        for entry in backlog:
            if isinstance(entry, dict):
                p = ProjectEntry.from_dict(entry)
                if p.status == ProjectStatus.ACTIVE:
                    active_projects.append(p)

        if active_projects:
            # If multiple active, use the YAML active key to disambiguate
            active_name = data.get("active")
            if active_name:
                for p in active_projects:
                    if p.name == active_name:
                        return p
            # Otherwise return first active
            return active_projects[0]

        # Next approved project by priority
        approved = []
        for entry in backlog:
            if isinstance(entry, dict):
                p = ProjectEntry.from_dict(entry)
                if p.status == ProjectStatus.APPROVED:
                    approved.append(p)

        approved.sort(key=lambda p: p.priority)
        return approved[0] if approved else None

    def set_active(self, name: str) -> None:
        """Mark a project as active."""
        data = self._load()
        data["active"] = name
        for entry in data.get("backlog", []):
            if isinstance(entry, dict) and entry.get("name") == name:
                entry["status"] = ProjectStatus.ACTIVE.value
        self._save(data)

    def mark_complete(self, name: str) -> None:
        """Move a project from backlog to completed."""
        data = self._load()
        backlog = data.get("backlog", [])
        completed = data.get("completed", [])

        new_backlog = []
        for entry in backlog:
            if isinstance(entry, dict) and entry.get("name") == name:
                import time
                entry["status"] = ProjectStatus.COMPLETE.value
                entry["completed_at"] = time.time()
                completed.append(entry)
            else:
                new_backlog.append(entry)

        data["backlog"] = new_backlog
        data["completed"] = completed

        if data.get("active") == name:
            data["active"] = None

        self._save(data)

    def add_project(self, project: ProjectEntry) -> None:
        """Add a project to the backlog."""
        data = self._load()
        backlog = data.get("backlog", [])
        backlog.append(project.to_dict())
        data["backlog"] = backlog
        self._save(data)

    def update_project(self, project: ProjectEntry) -> None:
        """Update an existing project in the backlog."""
        data = self._load()
        backlog = data.get("backlog", [])
        new_backlog = []
        for entry in backlog:
            if isinstance(entry, dict) and entry.get("name") == project.name:
                new_backlog.append(project.to_dict())
            else:
                new_backlog.append(entry)
        data["backlog"] = new_backlog
        self._save(data)

    def list_backlog(self) -> list[ProjectEntry]:
        """List all backlog projects."""
        data = self._load()
        return [
            ProjectEntry.from_dict(e)
            for e in data.get("backlog", [])
            if isinstance(e, dict)
        ]

    def list_completed(self) -> list[str]:
        """List completed project names."""
        data = self._load()
        return [
            e.get("name", "?") if isinstance(e, dict) else str(e)
            for e in data.get("completed", [])
        ]

    def remove_project(self, name: str) -> bool:
        """Remove a project from the backlog."""
        data = self._load()
        backlog = data.get("backlog", [])
        new_backlog = [
            e for e in backlog
            if not (isinstance(e, dict) and e.get("name") == name)
        ]
        removed = len(new_backlog) < len(backlog)
        data["backlog"] = new_backlog
        if data.get("active") == name:
            data["active"] = None
        if removed:
            self._save(data)
        return removed
