"""
Tests for autodev quality gate.
"""
import pytest
from pathlib import Path
from autodev.quality import audit_project, _count_rust_loc, _count_python_loc


class TestQualityGate:
    def test_audit_python_project(self, tmp_path):
        (tmp_path / "main.py").write_text("def hello():\n    return 'hi'\n")
        (tmp_path / "test_main.py").write_text("def test_hello():\n    assert True\n")
        report = audit_project(tmp_path)
        assert report.project == tmp_path.name
        assert report.loc_code > 0
        assert report.loc_test > 0

    def test_audit_empty_project(self, tmp_path):
        report = audit_project(tmp_path)
        assert report.is_clean
        assert report.loc_total == 0

    def test_audit_rust_project(self, tmp_path):
        # Simulate a Rust project
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'test'\nversion = '0.1.0'\n")
        src = tmp_path / "src"
        src.mkdir()
        (src / "main.rs").write_text("fn main() {\n    println!(\"hello\");\n}\n")
        report = audit_project(tmp_path, "test_rust")
        assert report.project == "test_rust"
        # Should have run Rust-specific checks (or at least not crashed)

    def test_audit_no_tests_finding(self, tmp_path):
        (tmp_path / "big_module.py").write_text("\n".join(["x = 1"] * 200))
        report = audit_project(tmp_path)
        # Should flag lack of tests
        test_findings = [f for f in report.findings if f.metric == "test_ratio"]
        assert len(test_findings) >= 1
        assert test_findings[0].severity.value == "moderate"

    def test_count_rust_loc(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "main.rs").write_text("fn main() {}\nfn helper() {}\n")
        tests = tmp_path / "tests"
        tests.mkdir()
        (tests / "integration.rs").write_text("#[test]\nfn test_it() {}\n")
        code, test, total = _count_rust_loc(tmp_path)
        assert code >= 2
        assert test >= 1
        assert total == code + test

    def test_count_python_loc(self, tmp_path):
        (tmp_path / "app.py").write_text("def run():\n    pass\n")
        (tmp_path / "test_app.py").write_text("def test_run():\n    pass\n")
        code, test, total = _count_python_loc(tmp_path)
        assert code >= 1
        assert test >= 1
