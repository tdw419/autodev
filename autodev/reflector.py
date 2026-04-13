"""
Reflector -- self-improvement engine.

Analyzes outcomes across the loop's history and generates
insights about what's working and what isn't.

From geo-forge v3's reflector, simplified for single-project use.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .db import DB
from .models import EffectivenessScore


@dataclass
class Pattern:
    """A detected pattern in loop behavior."""
    pattern_type: str      # "stuck", "retry_loop", "low_success", "improving", "degrading"
    description: str
    confidence: float
    data: dict[str, Any]


class Reflector:
    """Analyzes outcomes and generates improvement insights."""

    def __init__(self, db: DB) -> None:
        self.db = db

    def compute_effectiveness(self, project: str) -> EffectivenessScore:
        """Compute effectiveness score for a project."""
        stats = self.db.get_effectiveness(project)
        return EffectivenessScore(
            completed=stats.get("completed", 0),
            failed=stats.get("failed", 0),
            avg_turns=stats.get("avg_attempts", 1.0),
            avg_retries=0.0,  # TODO: track retries
        )

    def detect_patterns(self, project: str) -> list[Pattern]:
        """Detect behavioral patterns from recent outcomes."""
        patterns: list[Pattern] = []
        outcomes = self.db.get_outcomes(project, limit=20)

        if not outcomes:
            return patterns

        # Pattern: stuck (same task failing repeatedly)
        task_failures: dict[str, int] = {}
        for o in outcomes:
            if o.get("status") in ("failure", "error", "no_change"):
                tid = o.get("task_id", "?")
                task_failures[tid] = task_failures.get(tid, 0) + 1

        for tid, count in task_failures.items():
            if count >= 3:
                patterns.append(Pattern(
                    pattern_type="stuck",
                    description=f"Task {tid} has failed {count} times",
                    confidence=min(count / 5.0, 1.0),
                    data={"task_id": tid, "fail_count": count},
                ))

        # Pattern: low overall success rate
        total = len(outcomes)
        successes = sum(1 for o in outcomes if o.get("status") == "success")
        rate = successes / total if total > 0 else 0
        if rate < 0.3 and total >= 5:
            patterns.append(Pattern(
                pattern_type="low_success",
                description=f"Success rate is {rate:.0%} over {total} attempts",
                confidence=1.0 - rate,
                data={"success_rate": rate, "total": total},
            ))

        # Pattern: improving (recent outcomes better than older ones)
        if total >= 6:
            first_half = outcomes[len(outcomes)//2:]
            second_half = outcomes[:len(outcomes)//2]
            early_rate = sum(1 for o in first_half if o.get("status") == "success") / len(first_half)
            late_rate = sum(1 for o in second_half if o.get("status") == "success") / len(second_half)
            if late_rate > early_rate + 0.2:
                patterns.append(Pattern(
                    pattern_type="improving",
                    description=f"Success rate trending up: {early_rate:.0%} -> {late_rate:.0%}",
                    confidence=late_rate - early_rate,
                    data={"early_rate": early_rate, "late_rate": late_rate},
                ))
            elif early_rate > late_rate + 0.2:
                patterns.append(Pattern(
                    pattern_type="degrading",
                    description=f"Success rate trending down: {early_rate:.0%} -> {late_rate:.0%}",
                    confidence=early_rate - late_rate,
                    data={"early_rate": early_rate, "late_rate": late_rate},
                ))

        # Pattern: no_change loop
        no_change_count = sum(1 for o in outcomes if o.get("status") == "no_change")
        if no_change_count >= 3:
            patterns.append(Pattern(
                pattern_type="no_change_loop",
                description=f"Agent produced no changes {no_change_count} times",
                confidence=min(no_change_count / 5.0, 1.0),
                data={"no_change_count": no_change_count},
            ))

        return patterns

    def generate_suggestions(self, project: str) -> list[str]:
        """Generate actionable suggestions based on detected patterns."""
        patterns = self.detect_patterns(project)
        suggestions: list[str] = []

        for p in patterns:
            if p.pattern_type == "stuck":
                suggestions.append(
                    f"Task {p.data['task_id']} is stuck ({p.data['fail_count']} failures). "
                    "Consider decomposing into smaller tasks or skipping."
                )
            elif p.pattern_type == "low_success":
                suggestions.append(
                    f"Overall success rate is low ({p.confidence:.0%}). "
                    "Model may be too weak for these tasks. Consider upgrading."
                )
            elif p.pattern_type == "no_change_loop":
                suggestions.append(
                    "Agent keeps producing no changes. Prompt may be too vague "
                    "or task may already be done. Verify task list."
                )
            elif p.pattern_type == "degrading":
                suggestions.append(
                    "Performance degrading over time. Recent code changes may be "
                    "making things worse. Consider reverting recent work."
                )

        return suggestions

    def run(self, project: str) -> dict[str, Any]:
        """Full reflector cycle: measure, detect, suggest."""
        effectiveness = self.compute_effectiveness(project)
        patterns = self.detect_patterns(project)
        suggestions = self.generate_suggestions(project)

        return {
            "project": project,
            "effectiveness": effectiveness.to_dict(),
            "effectiveness_score": round(effectiveness.score, 3),
            "patterns": [
                {"type": p.pattern_type, "desc": p.description, "confidence": round(p.confidence, 2)}
                for p in patterns
            ],
            "suggestions": suggestions,
        }
