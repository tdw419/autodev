"""
Tests for autodev registry.
"""
import tempfile
import pytest
from pathlib import Path
from autodev.registry import Registry
from autodev.models import ProjectEntry, ProjectStatus


@pytest.fixture
def registry(tmp_path):
    return Registry(tmp_path / "projects.yaml")


class TestRegistry:
    def test_empty_registry(self, registry):
        assert registry.get_active() is None
        assert registry.next_due() is None
        assert registry.list_backlog() == []

    def test_add_and_list(self, registry):
        registry.add_project(ProjectEntry(name="proj_a", priority=2, status=ProjectStatus.APPROVED))
        registry.add_project(ProjectEntry(name="proj_b", priority=1, status=ProjectStatus.APPROVED))

        backlog = registry.list_backlog()
        assert len(backlog) == 2

    def test_next_due_picks_highest_priority(self, registry):
        registry.add_project(ProjectEntry(name="low", priority=5, status=ProjectStatus.APPROVED))
        registry.add_project(ProjectEntry(name="high", priority=1, status=ProjectStatus.APPROVED))

        next_p = registry.next_due()
        assert next_p is not None
        assert next_p.name == "high"

    def test_set_active(self, registry):
        registry.add_project(ProjectEntry(name="active_one", status=ProjectStatus.APPROVED))
        registry.set_active("active_one")

        active = registry.get_active()
        assert active is not None
        assert active.name == "active_one"
        assert active.status == ProjectStatus.ACTIVE

    def test_mark_complete(self, registry):
        registry.add_project(ProjectEntry(name="done_proj", status=ProjectStatus.ACTIVE))
        registry.set_active("done_proj")
        registry.mark_complete("done_proj")

        assert registry.get_active() is None
        assert "done_proj" in registry.list_completed()
        assert len(registry.list_backlog()) == 0

    def test_update_project(self, registry):
        registry.add_project(ProjectEntry(name="update_me", priority=5))
        p = registry.list_backlog()[0]
        p.priority = 1
        registry.update_project(p)

        updated = registry.list_backlog()[0]
        assert updated.priority == 1

    def test_remove_project(self, registry):
        registry.add_project(ProjectEntry(name="remove_me"))
        assert registry.remove_project("remove_me")
        assert not registry.remove_project("nonexistent")
        assert len(registry.list_backlog()) == 0

    def test_next_due_skips_proposed(self, registry):
        registry.add_project(ProjectEntry(name="proposed", status=ProjectStatus.PROPOSED))
        assert registry.next_due() is None

    def test_active_takes_precedence(self, registry):
        registry.add_project(ProjectEntry(name="active", priority=5, status=ProjectStatus.ACTIVE))
        registry.add_project(ProjectEntry(name="higher", priority=1, status=ProjectStatus.APPROVED))

        # Even though "higher" has better priority, active comes first
        # But active isn't set in the yaml, so the approved one wins
        # Actually, next_due checks "active" status first, so active wins
        next_p = registry.next_due()
        assert next_p.name == "active"
