"""
Tests for autodev provider router.
"""
import json
import pytest
from pathlib import Path
from autodev.db import DB
from autodev.models import OutcomeStatus
from autodev.router import (
    Router, Tier, RoutingDecision,
    score_complexity, complexity_to_tier,
    get_tier_from_model_string,
    TIER_MODELS, TIER_DISPLAY,
)


class TestComplexityScoring:
    def test_easy_task(self):
        score = score_complexity("Fix typo in README", "Rename a variable")
        assert score < 0

    def test_hard_task(self):
        score = score_complexity(
            "Build RISC-V emulator with QEMU bridge",
            "Implement opcode decoder and assembler for riscv64 architecture",
        )
        assert score > 3

    def test_medium_task(self):
        score = score_complexity("Add test for parser", "")
        assert -3 <= score <= 3

    def test_hard_language_bump(self):
        score_no_lang = score_complexity("Implement VM", "", language="python")
        score_rust = score_complexity("Implement VM", "", language="rust")
        assert score_rust > score_no_lang

    def test_well_scoped_easier(self):
        score_vague = score_complexity("Implement feature", "")
        score_scoped = score_complexity("Implement feature", "acceptance criteria: tests pass\ndo not modify existing files")
        assert score_scoped < score_vague


class TestComplexityToTier:
    def test_easy_uses_ollama(self):
        assert complexity_to_tier(-5) == Tier.OLLAMA
        assert complexity_to_tier(0) == Tier.OLLAMA

    def test_medium_uses_zai(self):
        assert complexity_to_tier(3) == Tier.ZAI

    def test_hard_uses_gemini(self):
        assert complexity_to_tier(6) == Tier.GEMINI

    def test_very_hard_uses_claude(self):
        assert complexity_to_tier(10) == Tier.CLAUDE


class TestRouter:
    @pytest.fixture
    def db(self, tmp_path):
        return DB(tmp_path / "test.db")

    @pytest.fixture
    def router(self, db):
        return Router(db)

    def test_easy_task_routes_to_ollama(self, router):
        decision = router.route(
            project="test", task_title="Fix typo", language="python"
        )
        assert decision.tier == Tier.OLLAMA
        assert "ollama" in decision.model_string

    def test_hard_task_routes_higher(self, router):
        decision = router.route(
            project="test",
            task_title="Build RISC-V emulator with QEMU bridge",
            task_description="Implement opcode decoder and assembler",
            language="rust",
        )
        assert decision.tier >= Tier.ZAI

    def test_escalation_on_retry(self, router):
        # First attempt at ollama
        d1 = router.route(project="test", task_title="Do something", attempt_number=1)
        # Second attempt should escalate
        d2 = router.route(
            project="test", task_title="Do something",
            attempt_number=2, previous_tier=d1.tier,
        )
        assert d2.tier > d1.tier
        assert d2.escalated_from == d1.tier

    def test_escalation_caps_at_max(self, router):
        decision = router.route(
            project="test", task_title="Do something",
            attempt_number=5, previous_tier=Tier.ZAI,
            max_tier=Tier.ZAI,
        )
        assert decision.tier == Tier.ZAI

    def test_max_tier_ollama_only(self, router):
        decision = router.route(
            project="test",
            task_title="Build QEMU hypervisor emulator",
            max_tier=Tier.OLLAMA,
        )
        assert decision.tier == Tier.OLLAMA

    def test_circuit_breaker(self, router):
        # Record 4 failures for ollama
        for _ in range(4):
            router.record_outcome(Tier.OLLAMA, success=False)

        # Now ollama should be skipped even for easy tasks
        decision = router.route(
            project="test", task_title="Fix typo", language="python"
        )
        assert decision.tier > Tier.OLLAMA

    def test_circuit_breaker_resets_on_success(self, router):
        # Record failures then success
        for _ in range(4):
            router.record_outcome(Tier.OLLAMA, success=False)
        router.record_outcome(Tier.OLLAMA, success=True)

        # Ollama should be available again
        decision = router.route(
            project="test", task_title="Fix typo", language="python"
        )
        assert decision.tier == Tier.OLLAMA

    def test_routing_decision_display(self, router):
        decision = router.route(project="test", task_title="Test")
        assert decision.display  # not empty
        assert decision.reason  # not empty

    def test_record_outcome_persists(self, router, db):
        router.record_outcome(Tier.OLLAMA, success=False)
        router.record_outcome(Tier.OLLAMA, success=False)
        cb_data = json.loads(db.get_meta("circuit_breaker", "{}"))
        assert cb_data["ollama"]["consecutive_failures"] == 2


class TestGetTierFromModel:
    def test_ollama_models(self):
        assert get_tier_from_model_string("ollama/qwen3.5-27b") == Tier.OLLAMA
        assert get_tier_from_model_string("qwen3.5-tools") == Tier.OLLAMA

    def test_zai_models(self):
        assert get_tier_from_model_string("zai/glm-5.1") == Tier.ZAI
        assert get_tier_from_model_string("glm-5") == Tier.ZAI

    def test_gemini_models(self):
        assert get_tier_from_model_string("google/gemini-2.5-pro") == Tier.GEMINI
        assert get_tier_from_model_string("gemini-flash") == Tier.GEMINI

    def test_claude_models(self):
        assert get_tier_from_model_string("anthropic/claude-sonnet-4") == Tier.CLAUDE
        assert get_tier_from_model_string("claude-opus") == Tier.CLAUDE

    def test_unknown_defaults_ollama(self):
        assert get_tier_from_model_string("unknown-model") == Tier.OLLAMA
