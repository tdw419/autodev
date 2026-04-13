"""
Tests for autodev DB.
"""
import tempfile
import pytest
from pathlib import Path
from autodev.db import DB
from autodev.models import (
    ProjectEntry, ProjectStatus, Task, TaskStatus,
    OutcomeStatus, AuditReport, AuditFinding, Severity,
)


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "test.db")


class TestDB:
    def test_save_load_project(self, db):
        p = ProjectEntry(name="test_proj", path="/tmp/test", status=ProjectStatus.ACTIVE)
        p.tasks = [Task(title="task1"), Task(title="task2", status=TaskStatus.DONE)]
        db.save_project(p)

        loaded = db.load_project("test_proj")
        assert loaded is not None
        assert loaded.name == "test_proj"
        assert loaded.status == ProjectStatus.ACTIVE
        assert len(loaded.tasks) == 2

    def test_load_missing(self, db):
        assert db.load_project("nonexistent") is None

    def test_list_projects(self, db):
        db.save_project(ProjectEntry(name="a", priority=3, status=ProjectStatus.ACTIVE))
        db.save_project(ProjectEntry(name="b", priority=1, status=ProjectStatus.PROPOSED))

        all_projects = db.list_projects()
        assert len(all_projects) == 2

        active = db.list_projects(status=ProjectStatus.ACTIVE)
        assert len(active) == 1
        assert active[0].name == "a"

    def test_delete_project(self, db):
        db.save_project(ProjectEntry(name="deleteme"))
        assert db.delete_project("deleteme")
        assert db.load_project("deleteme") is None
        assert not db.delete_project("nonexistent")

    def test_log_outcome(self, db):
        oid = db.log_outcome(
            project="test",
            task_id="t1",
            status=OutcomeStatus.SUCCESS,
            exit_code=0,
            tests_before=(5, 5),
            tests_after=(6, 6),
        )
        assert oid > 0

        outcomes = db.get_outcomes("test")
        assert len(outcomes) == 1
        assert outcomes[0]["status"] == "success"

    def test_get_outcomes_by_task(self, db):
        db.log_outcome(project="p", task_id="t1", status=OutcomeStatus.SUCCESS)
        db.log_outcome(project="p", task_id="t2", status=OutcomeStatus.FAILURE)

        t1 = db.get_outcomes("p", task_id="t1")
        assert len(t1) == 1
        assert t1[0]["status"] == "success"

    def test_effectiveness(self, db):
        db.log_outcome(project="p", task_id="t1", status=OutcomeStatus.SUCCESS)
        db.log_outcome(project="p", task_id="t2", status=OutcomeStatus.SUCCESS)
        db.log_outcome(project="p", task_id="t3", status=OutcomeStatus.FAILURE)

        eff = db.get_effectiveness("p")
        assert eff["total"] == 3
        assert eff["completed"] == 2
        assert eff["failed"] == 1
        assert eff["completion_rate"] == pytest.approx(0.667, abs=0.01)

    def test_effectiveness_empty(self, db):
        eff = db.get_effectiveness("nonexistent")
        assert eff["total"] == 0
        assert eff["score"] == 0.0

    def test_audit_save_load(self, db):
        report = AuditReport(
            project="test",
            findings=[AuditFinding(severity=Severity.SEVERE, metric="complexity")],
            loc_total=100,
        )
        db.save_audit(report)
        loaded = db.get_latest_audit("test")
        assert loaded is not None
        assert loaded.project == "test"
        assert len(loaded.findings) == 1
        assert not loaded.is_clean

    def test_meta(self, db):
        db.set_meta("key1", "value1")
        assert db.get_meta("key1") == "value1"
        assert db.get_meta("missing", "default") == "default"
        db.set_meta("key1", "updated")
        assert db.get_meta("key1") == "updated"
