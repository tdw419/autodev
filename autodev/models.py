"""
Data models for AutoDev.

Plain dataclasses. No ORM, no Pydantic, no external deps.
Serialization is JSON via stdlib.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


# ── Enums ─────────────────────────────────────────────────────────────

class ProjectStatus(str, Enum):
    PROPOSED = "proposed"       # AI suggested, not yet approved
    APPROVED = "approved"       # human approved, ready to build
    ACTIVE = "active"           # currently being built
    AUDITING = "auditing"       # running quality audit
    FIXING = "fixing"           # fixing audit findings
    COMPLETE = "complete"       # done, audit passed
    BLOCKED = "blocked"         # stuck, needs human intervention
    PAUSED = "paused"           # human paused it


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class OutcomeStatus(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"
    NO_CHANGE = "no_change"
    TIMEOUT = "timeout"
    ERROR = "error"


class Severity(str, Enum):
    CLEAN = "clean"
    LOW = "low"
    MODERATE = "moderate"
    SEVERE = "severe"


# ── Core models ───────────────────────────────────────────────────────

@dataclass
class Task:
    """A single unit of work within a project."""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    title: str = ""
    description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    attempt_count: int = 0
    max_attempts: int = 3
    files_changed: list[str] = field(default_factory=list)
    outcome: str = ""          # last outcome summary
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Task:
        d = dict(d)  # copy to avoid mutating shared data
        if "status" in d and isinstance(d["status"], str):
            d["status"] = TaskStatus(d["status"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class AuditFinding:
    """A single finding from overengineered audit."""
    severity: Severity = Severity.LOW
    file: str = ""
    function: str = ""
    metric: str = ""
    value: str = ""
    threshold: str = ""
    suggestion: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> AuditFinding:
        d = dict(d)  # copy to avoid mutating shared data
        if "severity" in d and isinstance(d["severity"], str):
            d["severity"] = Severity(d["severity"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class AuditReport:
    """Full audit report for a project."""
    project: str = ""
    timestamp: float = field(default_factory=time.time)
    findings: list[AuditFinding] = field(default_factory=list)
    loc_total: int = 0
    loc_code: int = 0
    loc_test: int = 0

    @property
    def is_clean(self) -> bool:
        return not any(f.severity == Severity.SEVERE for f in self.findings)

    @property
    def severe_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.SEVERE)

    @property
    def moderate_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.MODERATE)

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "timestamp": self.timestamp,
            "findings": [f.to_dict() for f in self.findings],
            "loc_total": self.loc_total,
            "loc_code": self.loc_code,
            "loc_test": self.loc_test,
            "is_clean": self.is_clean,
        }


@dataclass
class ProjectEntry:
    """A project in the backlog."""
    name: str = ""
    path: str = ""
    description: str = ""
    status: ProjectStatus = ProjectStatus.PROPOSED
    priority: int = 5            # 1 = highest, 10 = lowest
    language: str = ""
    test_command: str = ""
    build_command: str = ""
    skills: list[str] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    audit_history: list[dict] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    completed_at: float | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["tasks"] = [t.to_dict() for t in self.tasks]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> ProjectEntry:
        d = dict(d)  # copy to avoid mutating shared data
        if "status" in d and isinstance(d["status"], str):
            d["status"] = ProjectStatus(d["status"])
        tasks_data = d.get("tasks", [])
        entry = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__ and k != "tasks"})
        entry.tasks = [Task.from_dict(t) if isinstance(t, dict) else t for t in tasks_data]
        return entry

    @property
    def next_task(self) -> Task | None:
        """Get the next pending task."""
        for t in self.tasks:
            if t.status == TaskStatus.PENDING:
                return t
        return None

    @property
    def progress_pct(self) -> float:
        """Completion percentage."""
        if not self.tasks:
            return 0.0
        done = sum(1 for t in self.tasks if t.status == TaskStatus.DONE)
        return round(done / len(self.tasks) * 100, 1)

    @property
    def is_complete(self) -> bool:
        return all(t.status in (TaskStatus.DONE, TaskStatus.SKIPPED) for t in self.tasks)


@dataclass
class EffectivenessScore:
    """How well the loop is performing. From geo-forge."""
    completed: int = 0
    failed: int = 0
    avg_turns: float = 1.0
    avg_retries: float = 0.0

    @property
    def score(self) -> float:
        """Composite effectiveness. Higher is better. Range 0.0-~1.0."""
        total = self.completed + self.failed
        if total == 0:
            return 0.0
        completion_rate = self.completed / total
        turn_efficiency = 1.0 / max(self.avg_turns, 1.0)
        retry_factor = 1.0 / (1.0 + self.avg_retries)
        return completion_rate * turn_efficiency * retry_factor

    def to_dict(self) -> dict:
        return asdict(self)
