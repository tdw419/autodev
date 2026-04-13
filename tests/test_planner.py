"""
Tests for autodev planner.
"""
import tempfile
import pytest
from pathlib import Path
from autodev.models import ProjectEntry, ProjectStatus
from autodev.planner import (
    generate_roadmap, generate_fix_tasks, _analyze_project,
    _read_roadmap_yaml, _read_roadmap_md, detect_language, detect_test_command,
)


class TestPlanner:
    def test_generate_roadmap_new_project(self, tmp_path):
        p = ProjectEntry(name="new_thing", path=str(tmp_path / "new_thing"))
        tasks = generate_roadmap(p, "A new tool for doing things")
        assert len(tasks) > 0
        assert all(t.status.value == "pending" for t in tasks)

    def test_analyze_existing_project(self, tmp_path):
        src = tmp_path / "myproject"
        src.mkdir()
        (src / "main.py").write_text("print('hello')")
        (src / "README.md").write_text("# My Project")

        tasks = _analyze_project(src, "test project")
        titles = [t.title for t in tasks]
        assert any("test" in t.lower() for t in titles)

    def test_generate_fix_tasks(self):
        findings = [
            {"severity": "severe", "metric": "complexity", "file": "main.py", "suggestion": "Simplify"},
            {"severity": "moderate", "metric": "duplication", "file": "utils.py"},
        ]
        tasks = generate_fix_tasks(findings)
        assert len(tasks) == 2
        assert "complexity" in tasks[0].title
        assert "SEVERE" in tasks[0].description


class TestRoadmapYaml:
    def test_read_roadmap_yaml(self, tmp_path):
        yaml_content = """
title: Test Project
phases:
  - id: phase-1
    title: Foundation
    status: complete
    deliverables:
      - name: Core module
        status: done
  - id: phase-2
    title: Extension
    status: in-progress
    deliverables:
      - name: Feature A
        status: done
      - name: Feature B
        status: todo
        description: Implement feature B
      - name: Feature C
        status: todo
        tasks:
          - id: p2.c.t1
            title: Write C module
            status: todo
            description: Create the C module
            acceptance_criteria:
              - "Module compiles"
              - "Tests pass"
"""
        (tmp_path / "roadmap.yaml").write_text(yaml_content)
        tasks = _read_roadmap_yaml(tmp_path)
        assert tasks is not None
        # Should have Feature B + nested task from Feature C
        assert len(tasks) >= 2
        titles = [t.title for t in tasks]
        assert any("Feature B" in t for t in titles)
        assert any("Write C module" in t for t in titles)

    def test_read_roadmap_yaml_complete(self, tmp_path):
        yaml_content = """
phases:
  - id: phase-1
    status: complete
    deliverables:
      - name: Done thing
        status: done
"""
        (tmp_path / "roadmap.yaml").write_text(yaml_content)
        tasks = _read_roadmap_yaml(tmp_path)
        assert tasks == []  # Empty list, not None, since file was parsed

    def test_read_roadmap_yaml_no_file(self, tmp_path):
        assert _read_roadmap_yaml(tmp_path) is None


class TestRoadmapMd:
    def test_read_roadmap_md(self, tmp_path):
        md = "# My Project\n\n## Phase 1: Foundation\n- [x] Done task\n- [ ] Pending task 1\n- [ ] Pending task 2\n\n## Phase 2: Extension\n* [ ] Another task\n"
        (tmp_path / "ROADMAP.md").write_text(md)
        tasks = _read_roadmap_md(tmp_path)
        assert tasks is not None
        assert len(tasks) == 3
        titles = [t.title for t in tasks]
        assert any("Pending task 1" in t for t in titles)
        assert any("Phase 2" in t for t in titles)

    def test_read_roadmap_md_no_file(self, tmp_path):
        assert _read_roadmap_md(tmp_path) is None

    def test_read_roadmap_md_all_done(self, tmp_path):
        md = "# Project\n- [x] Done\n- [x] Also done\n"
        (tmp_path / "ROADMAP.md").write_text(md)
        tasks = _read_roadmap_md(tmp_path)
        # Returns None (no actionable tasks, could also mean no file)
        assert tasks is None or tasks == []


class TestDetectLanguage:
    def test_rust(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'test'")
        assert detect_language(tmp_path) == "rust"

    def test_python(self, tmp_path):
        (tmp_path / "main.py").write_text("print('hello')")
        assert detect_language(tmp_path) == "python"

    def test_go(self, tmp_path):
        (tmp_path / "go.mod").write_text("module test")
        assert detect_language(tmp_path) == "go"

    def test_unknown(self, tmp_path):
        assert detect_language(tmp_path) == "unknown"


class TestDetectTestCommand:
    def test_rust(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text("[package]")
        assert "cargo test" in detect_test_command(tmp_path, "rust")

    def test_python(self, tmp_path):
        (tmp_path / "main.py").write_text("")
        cmd = detect_test_command(tmp_path, "python")
        assert "python3" in cmd or "pytest" in cmd

    def test_unknown(self):
        assert detect_test_command(Path("/tmp/nonexistent"), "cobol") == ""
