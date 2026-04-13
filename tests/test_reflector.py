"""
Tests for autodev reflector.
"""
import pytest
from pathlib import Path
from autodev.db import DB
from autodev.models import OutcomeStatus
from autodev.reflector import Reflector


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "test.db")


@pytest.fixture
def reflector(db):
    return Reflector(db)


class TestReflector:
    def test_empty_project(self, reflector):
        result = reflector.run("empty")
        assert result["effectiveness_score"] == 0.0
        assert result["patterns"] == []
        assert result["suggestions"] == []

    def test_stuck_detection(self, reflector, db):
        # Log 4 failures for the same task
        for _ in range(4):
            db.log_outcome(
                project="stuck_proj",
                task_id="t1",
                status=OutcomeStatus.FAILURE,
            )
        # Log 1 success for another task
        db.log_outcome(
            project="stuck_proj",
            task_id="t2",
            status=OutcomeStatus.SUCCESS,
        )

        patterns = reflector.detect_patterns("stuck_proj")
        stuck = [p for p in patterns if p.pattern_type == "stuck"]
        assert len(stuck) >= 1
        assert stuck[0].data["task_id"] == "t1"

    def test_low_success_detection(self, reflector, db):
        for i in range(8):
            db.log_outcome(
                project="bad_proj",
                task_id=f"t{i}",
                status=OutcomeStatus.FAILURE,
            )
        for i in range(2):
            db.log_outcome(
                project="bad_proj",
                task_id=f"t_ok{i}",
                status=OutcomeStatus.SUCCESS,
            )

        patterns = reflector.detect_patterns("bad_proj")
        low = [p for p in patterns if p.pattern_type == "low_success"]
        assert len(low) >= 1

    def test_suggestions_generated(self, reflector, db):
        for _ in range(4):
            db.log_outcome(
                project="sug_proj",
                task_id="t1",
                status=OutcomeStatus.FAILURE,
            )

        suggestions = reflector.generate_suggestions("sug_proj")
        assert len(suggestions) > 0

    def test_effectiveness(self, reflector, db):
        db.log_outcome(project="eff", task_id="t1", status=OutcomeStatus.SUCCESS)
        db.log_outcome(project="eff", task_id="t2", status=OutcomeStatus.SUCCESS)

        eff = reflector.compute_effectiveness("eff")
        assert eff.completed == 2
        assert eff.failed == 0
        assert eff.score > 0

    def test_full_run(self, reflector, db):
        db.log_outcome(project="full", task_id="t1", status=OutcomeStatus.SUCCESS)
        result = reflector.run("full")
        assert "effectiveness" in result
        assert "patterns" in result
        assert "suggestions" in result
        assert result["project"] == "full"
