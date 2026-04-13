"""
Tests for autodev models.
"""
import time
import tempfile
import pytest
from autodev.models import (
    Task, TaskStatus, ProjectEntry, ProjectStatus,
    AuditFinding, AuditReport, Severity, EffectivenessScore,
    OutcomeStatus,
)


class TestTask:
    def test_create_default(self):
        t = Task()
        assert t.status == TaskStatus.PENDING
        assert t.attempt_count == 0
        assert len(t.id) == 8

    def test_to_dict_roundtrip(self):
        t = Task(title="Write tests", description="Add unit tests", status=TaskStatus.DONE)
        d = t.to_dict()
        assert d["status"] == "done"
        t2 = Task.from_dict(d)
        assert t2.title == "Write tests"
        assert t2.status == TaskStatus.DONE

    def test_from_dict_ignores_unknown_keys(self):
        t = Task.from_dict({"title": "hi", "unknown_key": 123})
        assert t.title == "hi"


class TestProjectEntry:
    def test_next_task(self):
        p = ProjectEntry(name="test")
        p.tasks = [
            Task(title="first", status=TaskStatus.DONE),
            Task(title="second", status=TaskStatus.PENDING),
            Task(title="third", status=TaskStatus.PENDING),
        ]
        assert p.next_task.title == "second"

    def test_next_task_none(self):
        p = ProjectEntry(name="test")
        p.tasks = [Task(status=TaskStatus.DONE)]
        assert p.next_task is None

    def test_progress(self):
        p = ProjectEntry(name="test")
        p.tasks = [
            Task(status=TaskStatus.DONE),
            Task(status=TaskStatus.DONE),
            Task(status=TaskStatus.PENDING),
        ]
        assert p.progress_pct == 66.7

    def test_progress_empty(self):
        p = ProjectEntry(name="test")
        assert p.progress_pct == 0.0

    def test_is_complete(self):
        p = ProjectEntry(name="test")
        p.tasks = [
            Task(status=TaskStatus.DONE),
            Task(status=TaskStatus.SKIPPED),
        ]
        assert p.is_complete

    def test_is_complete_with_pending(self):
        p = ProjectEntry(name="test")
        p.tasks = [Task(status=TaskStatus.DONE), Task(status=TaskStatus.PENDING)]
        assert not p.is_complete

    def test_to_dict_roundtrip(self):
        p = ProjectEntry(
            name="myproj",
            path="/tmp/myproj",
            status=ProjectStatus.ACTIVE,
            tasks=[Task(title="task1"), Task(title="task2", status=TaskStatus.DONE)],
        )
        d = p.to_dict()
        assert d["status"] == "active"
        assert len(d["tasks"]) == 2

        p2 = ProjectEntry.from_dict(d)
        assert p2.name == "myproj"
        assert p2.status == ProjectStatus.ACTIVE
        assert len(p2.tasks) == 2
        assert p2.tasks[1].status == TaskStatus.DONE


class TestAuditReport:
    def test_clean(self):
        r = AuditReport(findings=[
            AuditFinding(severity=Severity.LOW),
            AuditFinding(severity=Severity.MODERATE),
        ])
        assert r.is_clean

    def test_not_clean(self):
        r = AuditReport(findings=[AuditFinding(severity=Severity.SEVERE)])
        assert not r.is_clean

    def test_counts(self):
        r = AuditReport(findings=[
            AuditFinding(severity=Severity.SEVERE),
            AuditFinding(severity=Severity.SEVERE),
            AuditFinding(severity=Severity.MODERATE),
            AuditFinding(severity=Severity.LOW),
        ])
        assert r.severe_count == 2
        assert r.moderate_count == 1


class TestEffectivenessScore:
    def test_perfect(self):
        e = EffectivenessScore(completed=10, failed=0, avg_turns=1.0, avg_retries=0.0)
        assert e.score == 1.0

    def test_zero(self):
        e = EffectivenessScore(completed=0, failed=5, avg_turns=1.0, avg_retries=0.0)
        assert e.score == 0.0

    def test_mixed(self):
        e = EffectivenessScore(completed=5, failed=5, avg_turns=2.0, avg_retries=1.0)
        # completion=0.5, turns=0.5, retry=0.5 -> 0.125
        assert abs(e.score - 0.125) < 0.01

    def test_empty(self):
        e = EffectivenessScore()
        assert e.score == 0.0
