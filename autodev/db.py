"""
SQLite storage for AutoDev.

All persistence goes through here. The rest of the code never writes SQL.
Three tables: projects, tasks, outcomes.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .models import (
    ProjectEntry, ProjectStatus, Task, TaskStatus,
    OutcomeStatus, AuditReport, AuditFinding, Severity,
)

DEFAULT_DB = Path.home() / "zion/projects/autodev/data/autodev.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER DEFAULT -1,
    files_changed TEXT DEFAULT '[]',
    tests_before TEXT DEFAULT '[0,0]',
    tests_after TEXT DEFAULT '[0,0]',
    errors TEXT DEFAULT '[]',
    strategy TEXT DEFAULT '',
    attempt_number INTEGER DEFAULT 1,
    duration_s REAL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    report TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class DB:
    """Thin wrapper over SQLite for AutoDev data."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    # ── Projects ──────────────────────────────────────────────────────

    def save_project(self, project: ProjectEntry) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO projects (name, data, updated_at) VALUES (?, ?, ?)",
                (project.name, json.dumps(project.to_dict()), time.time()),
            )

    def load_project(self, name: str) -> ProjectEntry | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT data FROM projects WHERE name = ?", (name,)
            ).fetchone()
        if row:
            return ProjectEntry.from_dict(json.loads(row[0]))
        return None

    def list_projects(self, status: ProjectStatus | None = None) -> list[ProjectEntry]:
        with self._conn() as conn:
            if status:
                rows = conn.execute(
                    "SELECT data FROM projects WHERE json_extract(data, '$.status') = ? ORDER BY updated_at DESC",
                    (status.value,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT data FROM projects ORDER BY updated_at DESC"
                ).fetchall()
        return [ProjectEntry.from_dict(json.loads(r[0])) for r in rows]

    def delete_project(self, name: str) -> bool:
        with self._conn() as conn:
            cursor = conn.execute("DELETE FROM projects WHERE name = ?", (name,))
            return cursor.rowcount > 0

    # ── Outcomes ──────────────────────────────────────────────────────

    def log_outcome(
        self,
        project: str,
        task_id: str,
        status: OutcomeStatus,
        exit_code: int = -1,
        files_changed: list[str] | None = None,
        tests_before: tuple[int, int] = (0, 0),
        tests_after: tuple[int, int] = (0, 0),
        errors: list[str] | None = None,
        strategy: str = "",
        attempt_number: int = 1,
        duration_s: float = 0,
    ) -> int:
        with self._conn() as conn:
            cursor = conn.execute(
                """INSERT INTO outcomes
                   (project, task_id, status, exit_code, files_changed,
                    tests_before, tests_after, errors, strategy,
                    attempt_number, duration_s, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project,
                    task_id,
                    status.value,
                    exit_code,
                    json.dumps(files_changed or []),
                    json.dumps(list(tests_before)),
                    json.dumps(list(tests_after)),
                    json.dumps(errors or []),
                    strategy,
                    attempt_number,
                    duration_s,
                    time.time(),
                ),
            )
            return cursor.lastrowid

    def get_outcomes(
        self, project: str, task_id: str | None = None, limit: int = 50
    ) -> list[dict]:
        with self._conn() as conn:
            if task_id:
                rows = conn.execute(
                    "SELECT * FROM outcomes WHERE project = ? AND task_id = ? ORDER BY created_at DESC LIMIT ?",
                    (project, task_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM outcomes WHERE project = ? ORDER BY created_at DESC LIMIT ?",
                    (project, limit),
                ).fetchall()
        cols = [d[0] for d in conn.execute("SELECT * FROM outcomes LIMIT 0").description]
        return [dict(zip(cols, r)) for r in rows]

    def get_effectiveness(self, project: str) -> dict:
        """Compute effectiveness stats for a project."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) as completed,
                    SUM(CASE WHEN status = 'failure' THEN 1 ELSE 0 END) as failed,
                    AVG(attempt_number) as avg_attempts,
                    AVG(duration_s) as avg_duration
                FROM outcomes WHERE project = ?""",
                (project,),
            ).fetchone()
        if not row or row[0] == 0:
            return {"total": 0, "completed": 0, "failed": 0, "score": 0.0}
        total, completed, failed, avg_attempts, avg_duration = row
        completion_rate = (completed or 0) / total
        return {
            "total": total,
            "completed": completed or 0,
            "failed": failed or 0,
            "completion_rate": round(completion_rate, 3),
            "avg_attempts": round(avg_attempts or 1, 2),
            "avg_duration_s": round(avg_duration or 0, 1),
            "score": round(completion_rate / max(avg_attempts or 1, 1), 3),
        }

    # ── Audits ────────────────────────────────────────────────────────

    def save_audit(self, report: AuditReport) -> int:
        with self._conn() as conn:
            cursor = conn.execute(
                "INSERT INTO audits (project, report, created_at) VALUES (?, ?, ?)",
                (report.project, json.dumps(report.to_dict()), time.time()),
            )
            return cursor.lastrowid

    def get_latest_audit(self, project: str) -> AuditReport | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT report FROM audits WHERE project = ? ORDER BY created_at DESC LIMIT 1",
                (project,),
            ).fetchone()
        if not row:
            return None
        data = json.loads(row[0])
        findings = [AuditFinding.from_dict(f) for f in data.get("findings", [])]
        return AuditReport(
            project=data["project"],
            timestamp=data["timestamp"],
            findings=findings,
            loc_total=data.get("loc_total", 0),
            loc_code=data.get("loc_code", 0),
            loc_test=data.get("loc_test", 0),
        )

    # ── Meta ──────────────────────────────────────────────────────────

    def get_meta(self, key: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (key, value),
            )
