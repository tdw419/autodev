"""
Tests for autodev CLI.
"""
import pytest
from autodev.cli import main


class TestCLI:
    def test_no_args(self):
        # Should print help and return 0
        assert main([]) == 0

    def test_add_project(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        reg_path = tmp_path / "projects.yaml"
        assert main(["add-project", "test_proj", "-d", "A test project", "--registry", str(reg_path)]) == 0

    def test_list_empty(self, tmp_path, monkeypatch):
        reg_path = tmp_path / "projects.yaml"
        assert main(["list", "--registry", str(reg_path)]) == 0

    def test_status_empty(self, tmp_path, monkeypatch):
        reg_path = tmp_path / "projects.yaml"
        db_path = tmp_path / "test.db"
        assert main(["status", "--db", str(db_path), "--registry", str(reg_path)]) == 0

    def test_add_and_list(self, tmp_path, monkeypatch):
        reg_path = tmp_path / "projects.yaml"
        main(["add-project", "p1", "--approve", "--registry", str(reg_path)])
        assert main(["list", "--registry", str(reg_path)]) == 0

    def test_remove_project(self, tmp_path, monkeypatch):
        reg_path = tmp_path / "projects.yaml"
        main(["add-project", "remove_me", "--registry", str(reg_path)])
        assert main(["remove-project", "remove_me", "--registry", str(reg_path)]) == 0
        assert main(["remove-project", "nonexistent", "--registry", str(reg_path)]) == 1

    def test_approve(self, tmp_path, monkeypatch):
        reg_path = tmp_path / "projects.yaml"
        main(["add-project", "pending_proj", "--registry", str(reg_path)])
        assert main(["approve", "pending_proj", "--registry", str(reg_path)]) == 0

    def test_audit_path_not_found(self):
        assert main(["audit", "/nonexistent/path"]) == 1

    def test_audit_real_project(self, tmp_path):
        # Create a minimal project
        (tmp_path / "main.py").write_text("print('hello')")
        assert main(["audit", str(tmp_path)]) == 0
