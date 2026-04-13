"""
Provider escalation -- smart model routing for autodev.

Escalation tiers:
  Tier 0: ollama (local, free, fast, ~27b params)
  Tier 1: zai (cloud API, moderate, glm-5.1)
  Tier 2: gemini (OAuth, strong, gemini-2.5-pro)
  Tier 3: claude (OAuth, strongest, claude-sonnet-4)

Rules:
  - Start at the cheapest tier that can handle the task
  - On failure, escalate one tier
  - Track success rates per provider per project
  - Complexity scoring decides starting tier
  - Circuit breaker skips providers that are down

Model strings are passed to `hermes chat -m <model>`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from .db import DB


class Tier(IntEnum):
    """Escalation tiers. Lower = cheaper/slower. Higher = stronger/costlier."""
    OLLAMA = 0
    ZAI = 1
    GEMINI = 2
    CLAUDE = 3


# ── Default models per tier ───────────────────────────────────────────

TIER_MODELS: dict[Tier, dict[str, str]] = {
    Tier.OLLAMA: {
        "provider": "custom:ollama",
        "model": "qwen3.5-27b",
        "model_string": "ollama/qwen3.5-27b",  # passed to hermes -m
    },
    Tier.ZAI: {
        "provider": "zai",
        "model": "glm-5.1",
        "model_string": "zai/glm-5.1",
    },
    Tier.GEMINI: {
        "provider": "google",
        "model": "gemini-2.5-pro",
        "model_string": "google/gemini-2.5-pro",
    },
    Tier.CLAUDE: {
        "provider": "anthropic",
        "model": "claude-sonnet-4",
        "model_string": "anthropic/claude-sonnet-4",
    },
}

# Can override via env vars or config
TIER_DISPLAY = {
    Tier.OLLAMA: "ollama (local)",
    Tier.ZAI: "zai (cloud API)",
    Tier.GEMINI: "gemini (OAuth)",
    Tier.CLAUDE: "claude (OAuth)",
}


# ── Complexity scoring ────────────────────────────────────────────────

HARD_KEYWORDS = [
    "shader", "wgsl", "glsl", "vulkan", "cuda", "gpu",
    "compiler", "interpreter", "opcode", "bytecode", "vm", "virtual machine",
    "risc-v", "riscv", "assembler", "disassembler",
    "refactor", "architecture", "redesign", "rewrite",
    "multi-thread", "concurrent", "async runtime",
    "parser", "tokenizer", "lexer", "ast",
    "protocol", "serialization", "encryption",
    "physics", "collision", "raytracing",
    "integration test", "e2e", "benchmark",
    "performance optimization", "memory leak",
    "qemu", "hypervisor", "emulator", "serial",
]

EASY_KEYWORDS = [
    "typo", "rename", "documentation", "comment", "readme",
    "fix lint", "whitespace", "formatting", "unused import",
    "log message", "error message", "constant",
    "add test", "update test", "stub", "placeholder",
    "gitignore", "license", "config",
]

WELL_SCOPED_PATTERNS = [
    "acceptance criteria",
    "do not modify",
    "file to create",
    "file to modify",
]


def score_complexity(
    title: str,
    description: str,
    language: str = "",
) -> float:
    """Estimate task complexity. Range roughly -5 (easy) to +10 (hard).

    No model calls -- pure heuristic from keywords and structure.
    """
    text = (title + " " + description).lower()
    score = 0.0

    for kw in HARD_KEYWORDS:
        if kw in text:
            score += 1.5

    for kw in EASY_KEYWORDS:
        if kw in text:
            score -= 1.5

    for pattern in WELL_SCOPED_PATTERNS:
        if pattern in text:
            score -= 1.0

    # Hard languages get a bump
    hard_langs = {"rust", "go", "zig", "c", "cpp", "wgsl", "glsl"}
    if language.lower() in hard_langs:
        score += 0.5

    return score


def complexity_to_tier(score: float) -> Tier:
    """Map complexity score to a starting tier."""
    if score <= -2:
        return Tier.OLLAMA   # Easy tasks: local is fine
    elif score <= 2:
        return Tier.OLLAMA   # Medium-easy: try local first
    elif score <= 5:
        return Tier.ZAI      # Medium-hard: use cloud API
    elif score <= 8:
        return Tier.GEMINI   # Hard: use strong model
    else:
        return Tier.CLAUDE   # Very hard: use strongest


# ── Router ─────────────────────────────────────────────────────────────

@dataclass
class RoutingDecision:
    """Result of a routing decision."""
    tier: Tier
    provider: str
    model: str
    model_string: str      # passed to `hermes chat -m`
    reason: str
    complexity_score: float = 0.0
    escalated_from: Tier | None = None  # set when escalating

    @property
    def display(self) -> str:
        return f"{TIER_DISPLAY[self.tier]} / {self.model}"


class Router:
    """Decides which provider/model to use for a task.

    Combines three signals:
    1. Task complexity (heuristic, free)
    2. Outcome history (learns over time)
    3. Circuit breaker (skips dead providers)
    """

    def __init__(self, db: DB) -> None:
        self.db = db

    def route(
        self,
        project: str,
        task_title: str,
        task_description: str = "",
        language: str = "",
        attempt_number: int = 1,
        previous_tier: Tier | None = None,
        max_tier: Tier = Tier.CLAUDE,
    ) -> RoutingDecision:
        """Pick the best provider for this task.

        Args:
            project: project name
            task_title: task title (for complexity scoring)
            task_description: task description
            language: project language
            attempt_number: which attempt (1-indexed)
            previous_tier: if retrying, what tier was tried last
            max_tier: highest tier allowed
        """
        # 1. Score complexity
        complexity = score_complexity(task_title, task_description, language)

        # 2. If retrying, escalate from previous tier
        if previous_tier is not None and attempt_number > 1:
            next_tier = Tier(min(int(previous_tier) + 1, int(max_tier)))
            info = TIER_MODELS.get(next_tier, TIER_MODELS[Tier.OLLAMA])
            return RoutingDecision(
                tier=next_tier,
                provider=info["provider"],
                model=info["model"],
                model_string=info["model_string"],
                reason=f"Escalated from {TIER_DISPLAY[previous_tier]} (attempt #{attempt_number})",
                complexity_score=complexity,
                escalated_from=previous_tier,
            )

        # 3. New task: start at complexity-appropriate tier
        base_tier = complexity_to_tier(complexity)

        # 4. Check if history suggests a different starting tier
        history_tier = self._history_tier(project)
        if history_tier is not None and history_tier > base_tier:
            base_tier = history_tier
            reason_prefix = f"History suggests {TIER_DISPLAY[base_tier]}"
        else:
            reason_prefix = f"Complexity score {complexity:.1f}"

        # 5. Circuit breaker: skip tiers that are failing
        base_tier = self._circuit_break(base_tier, max_tier)

        # 6. Cap at max_tier
        base_tier = Tier(min(int(base_tier), int(max_tier)))

        info = TIER_MODELS.get(base_tier, TIER_MODELS[Tier.OLLAMA])
        return RoutingDecision(
            tier=base_tier,
            provider=info["provider"],
            model=info["model"],
            model_string=info["model_string"],
            reason=f"{reason_prefix} -> {TIER_DISPLAY[base_tier]} / {info['model']}",
            complexity_score=complexity,
        )

    def _history_tier(self, project: str) -> Tier | None:
        """Check outcome history for a project.

        If ollama has <30% success rate, suggest starting higher.
        """
        outcomes = self.db.get_outcomes(project, limit=20)
        if not outcomes:
            return None

        tier_success: dict[Tier, list[bool]] = {t: [] for t in Tier}
        for o in outcomes[-20:]:
            provider = o.get("strategy", "")  # We'll store tier in strategy field
            status = o.get("status", "")
            # Parse tier from strategy
            for t in Tier:
                if t.name.lower() in provider.lower():
                    tier_success[t].append(status == "success")
                    break

        # If ollama success rate is below 30%, bump to zai
        ollama_results = tier_success.get(Tier.OLLAMA, [])
        if len(ollama_results) >= 3:
            rate = sum(ollama_results) / len(ollama_results)
            if rate < 0.3:
                return Tier.ZAI

        return None

    def _circuit_break(self, start_tier: Tier, max_tier: Tier) -> Tier:
        """Skip tiers that are recently failing.

        If a tier has 3+ consecutive failures, skip it.
        """
        # Check recent meta for circuit break info
        cb_data = self.db.get_meta("circuit_breaker", "{}")
        try:
            cb = json.loads(cb_data)
        except json.JSONDecodeError:
            cb = {}

        now = time.time()
        tier = start_tier

        while tier <= max_tier:
            tier_key = tier.name.lower()
            tier_info = cb.get(tier_key, {})
            failures = tier_info.get("consecutive_failures", 0)
            last_fail = tier_info.get("last_failure", 0)

            # If 3+ consecutive failures and last failure was <30min ago, skip
            if failures >= 3 and (now - last_fail) < 1800:
                tier = Tier(min(int(tier) + 1, int(max_tier)))
                continue

            break

        return tier

    def record_outcome(self, tier: Tier, success: bool) -> None:
        """Record outcome for circuit breaker tracking."""
        cb_data = self.db.get_meta("circuit_breaker", "{}")
        try:
            cb = json.loads(cb_data)
        except json.JSONDecodeError:
            cb = {}

        tier_key = tier.name.lower()
        tier_info = cb.get(tier_key, {"consecutive_failures": 0, "last_failure": 0})

        if success:
            tier_info["consecutive_failures"] = 0
        else:
            tier_info["consecutive_failures"] = tier_info.get("consecutive_failures", 0) + 1
            tier_info["last_failure"] = time.time()

        cb[tier_key] = tier_info
        self.db.set_meta("circuit_breaker", json.dumps(cb))


def get_tier_from_model_string(model_string: str) -> Tier:
    """Figure out which tier a model string corresponds to."""
    lower = model_string.lower()
    if "ollama" in lower or "local" in lower or "qwen" in lower:
        return Tier.OLLAMA
    if "zai" in lower or "glm" in lower:
        return Tier.ZAI
    if "gemini" in lower or "google" in lower:
        return Tier.GEMINI
    if "claude" in lower or "anthropic" in lower:
        return Tier.CLAUDE
    return Tier.OLLAMA  # default
