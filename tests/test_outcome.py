"""
Tests for autodev outcome parsing.
"""
import pytest
from autodev.outcome import parse_outcome, Outcome, OutcomeStatus, FileChange


class TestOutcomeParsing:
    def test_success_with_tests(self):
        outcome = parse_outcome(
            raw_output="All good",
            exit_code=0,
            file_changes={"src/main.py": "modified"},
            tests_before=(5, 5),
            tests_after=(6, 6),
        )
        assert outcome.status == OutcomeStatus.SUCCESS
        assert outcome.test_delta == 1
        assert len(outcome.file_changes) == 1

    def test_no_change(self):
        outcome = parse_outcome(
            raw_output="nothing happened",
            exit_code=0,
            file_changes={},
            tests_before=(5, 5),
            tests_after=(5, 5),
        )
        assert outcome.status == OutcomeStatus.NO_CHANGE

    def test_partial_regression(self):
        outcome = parse_outcome(
            raw_output="something broke",
            exit_code=0,
            file_changes={"src/main.py": "modified"},
            tests_before=(5, 5),
            tests_after=(3, 5),
        )
        assert outcome.status == OutcomeStatus.PARTIAL
        assert outcome.test_delta == -2

    def test_error_exit(self):
        outcome = parse_outcome(
            raw_output="",
            exit_code=-1,
            file_changes={},
            tests_before=(0, 0),
            tests_after=(0, 0),
        )
        assert outcome.status == OutcomeStatus.ERROR

    def test_failing_tests_extracted(self):
        output = """
        FAIL    test_main
        FAIL: test_other
        FAILED [100%] test_third
        """
        outcome = parse_outcome(
            raw_output=output,
            exit_code=1,
            file_changes={},
            tests_before=(0, 3),
            tests_after=(0, 3),
        )
        assert len(outcome.tests_after.failing_tests) >= 2

    def test_errors_extracted(self):
        output = "Error: something went wrong\nbuild src/main: error undefined"
        outcome = parse_outcome(
            raw_output=output,
            exit_code=1,
            file_changes={},
            tests_before=(0, 0),
            tests_after=(0, 0),
        )
        assert len(outcome.errors) > 0

    def test_strategy_detection(self):
        outcome = parse_outcome(
            raw_output="refactored the module",
            exit_code=0,
            file_changes={"src/a.py": "added", "src/b.py": "modified"},
            tests_before=(5, 5),
            tests_after=(5, 5),
        )
        assert "created" in outcome.strategy or "modified" in outcome.strategy

    def test_summary(self):
        outcome = parse_outcome(
            raw_output="ok",
            exit_code=0,
            file_changes={"f.py": "modified"},
            tests_before=(5, 5),
            tests_after=(7, 7),
        )
        assert "SUCCESS" in outcome.summary
        assert "+2 tests" in outcome.summary

    def test_feedback_context(self):
        outcome = parse_outcome(
            raw_output="fail",
            exit_code=1,
            file_changes={"f.py": "modified"},
            tests_before=(5, 5),
            tests_after=(3, 5),
            attempt_number=3,
        )
        feedback = outcome.to_feedback()
        assert "Attempt #3" in feedback
        assert "REGRESSED" in feedback
