"""
Orchestrator -- the main state machine.

This is the core of autodev. It implements:

    while True:
        project = pick_project()
        if not project: generate_new_project()
        task = next_task(project)
        result = execute(project, task)
        if result.success:
            if project.complete:
                audit = quality_check(project)
                if audit.clean:
                    mark_complete(project)
                else:
                    generate_fix_roadmap(audit)
        else:
            reflector.record_failure(result)

The loop never stops. When it finishes a project, it picks the next one.
When it runs out of projects, it generates new ones.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

from .db import DB
from .models import (
    ProjectEntry, ProjectStatus, Task, TaskStatus,
    OutcomeStatus, AuditReport, Severity,
)
from .registry import Registry
from .executor import execute_safe, ExecResult
from .outcome import Outcome
from .quality import audit_project
from .planner import generate_roadmap, generate_fix_tasks, detect_language, detect_test_command
from .reflector import Reflector
from .context import compile_task_context, compile_next_project_context
from .router import Router, Tier, get_tier_from_model_string


class Orchestrator:
    """The main autodev loop."""

    def __init__(
        self,
        db_path: str | None = None,
        registry_path: str | None = None,
        max_task_attempts: int = 3,
        audit_on_complete: bool = True,
        max_fix_rounds: int = 2,
        cycle_delay: float = 5.0,
        max_tier: Tier = Tier.CLAUDE,
    ) -> None:
        self.db = DB(db_path)
        self.registry = Registry(registry_path)
        self.reflector = Reflector(self.db)
        self.router = Router(self.db)
        self.max_task_attempts = max_task_attempts
        self.audit_on_complete = audit_on_complete
        self.max_fix_rounds = max_fix_rounds
        self.cycle_delay = cycle_delay
        self.max_tier = max_tier
        self.cycle_count = 0
        # Track which tier was used for each task (for escalation)
        self._task_tiers: dict[str, Tier] = {}

    # ── Main loop ─────────────────────────────────────────────────────

    def run(self, max_cycles: int = 0, project_filter: str | None = None) -> None:
        """Run the loop.

        Args:
            max_cycles: Max cycles to run (0 = unlimited)
            project_filter: Only work on this project name
        """
        print("AUTODEV: Starting autonomous development loop")
        print(f"  DB: {self.db.path}")
        print(f"  Registry: {self.registry.path}")
        print()

        while True:
            self.cycle_count += 1
            if max_cycles and self.cycle_count > max_cycles:
                print(f"AUTODEV: Reached cycle limit ({max_cycles})")
                break

            self._run_one_cycle(project_filter)

            if self.cycle_delay > 0:
                time.sleep(self.cycle_delay)

    def run_once(self, project_filter: str | None = None) -> bool:
        """Run a single cycle. Returns True if work was done."""
        self.cycle_count += 1
        return self._run_one_cycle(project_filter)

    def _run_one_cycle(self, project_filter: str | None = None) -> bool:
        """Execute one cycle of the loop.

        Returns True if productive work was done.
        """
        print(f"--- Cycle #{self.cycle_count} ---")

        # 1. Pick a project
        project = self._pick_project(project_filter)
        if not project:
            print("  No project to work on. Generating new project...")
            self._generate_new_project()
            return False

        print(f"  Project: {project.name} [{project.status.value}] ({project.progress_pct}%)")

        # 2. If project has no tasks, generate a roadmap
        if not project.tasks:
            print(f"  Generating roadmap for {project.name}...")
            project.tasks = generate_roadmap(project)
            self._save_project(project)
            print(f"  Created {len(project.tasks)} tasks")
            return True

        # 3. Get next task
        task = project.next_task
        if not task:
            # All tasks done -- check if we should audit
            if project.is_complete:
                return self._handle_project_complete(project)
            else:
                print(f"  No pending tasks but project not complete (failed tasks exist)")
                return self._handle_project_complete(project)

        print(f"  Task: {task.title} (attempt {task.attempt_count + 1})")

        # 4. Check if task is exhausted
        if task.attempt_count >= task.max_attempts:
            print(f"  Task exhausted ({task.attempt_count} attempts). Skipping.")
            task.status = TaskStatus.SKIPPED
            task.outcome = f"Skipped after {task.attempt_count} failed attempts"
            self._save_project(project)

            # Reflector insight
            insights = self.reflector.run(project.name)
            if insights["suggestions"]:
                print(f"  Reflector: {insights['suggestions'][0]}")
            return False

        # 5. Execute the task
        result = self._execute_task(project, task)

        # 6. Handle result
        if result.success:
            task.status = TaskStatus.DONE
            task.outcome = result.outcome.summary
            print(f"  DONE: {result.outcome.summary}")
        else:
            task.attempt_count += 1
            task.outcome = result.outcome.summary
            if task.attempt_count >= task.max_attempts:
                task.status = TaskStatus.FAILED
                print(f"  FAILED: {result.outcome.summary} (final attempt)")
            else:
                print(f"  FAILED: {result.outcome.summary} (will retry)")

        self._save_project(project)

        # 7. Log outcome to DB
        self.db.log_outcome(
            project=project.name,
            task_id=task.id,
            status=OutcomeStatus(result.outcome.status.value),
            exit_code=result.outcome.exit_code,
            files_changed=[fc.path for fc in result.outcome.file_changes],
            tests_before=(result.outcome.tests_before.passing, result.outcome.tests_before.total),
            tests_after=(result.outcome.tests_after.passing, result.outcome.tests_after.total),
            errors=result.outcome.errors,
            strategy=result.outcome.strategy,
            attempt_number=task.attempt_count,
            duration_s=result.outcome.duration_s,
        )

        # 8. Check project completion
        if project.is_complete:
            self._handle_project_complete(project)

        return result.success

    # ── Project management ────────────────────────────────────────────

    def _pick_project(self, project_filter: str | None = None) -> ProjectEntry | None:
        """Pick the next project to work on."""
        if project_filter:
            project = self.registry.next_due()
            if project and project.name != project_filter:
                # Load the specific project
                for p in self.registry.list_backlog():
                    if p.name == project_filter:
                        return p
                return None
            return project
        return self.registry.next_due()

    def _handle_project_complete(self, project: ProjectEntry) -> bool:
        """Handle a project that has all tasks done."""
        print(f"  Project {project.name}: all tasks complete")

        if not self.audit_on_complete:
            self.registry.mark_complete(project.name)
            print(f"  MARKED COMPLETE: {project.name}")
            return True

        # Run audit
        print(f"  Running quality audit...")
        report = audit_project(project.path, project.name)
        self.db.save_audit(report)

        if report.is_clean:
            self.registry.mark_complete(project.name)
            print(f"  AUDIT PASSED: {report.severe_count} severe, {report.moderate_count} moderate")
            print(f"  MARKED COMPLETE: {project.name}")
            return True
        else:
            print(f"  AUDIT FAILED: {report.severe_count} severe, {report.moderate_count} moderate findings")
            for f in report.findings[:5]:
                print(f"    [{f.severity.value}] {f.metric}: {f.value}")

            # Generate fix tasks
            fix_tasks = generate_fix_tasks([f.to_dict() for f in report.findings])
            if fix_tasks:
                print(f"  Generated {len(fix_tasks)} fix tasks")
                project.tasks.extend(fix_tasks)
                project.status = ProjectStatus.FIXING
                self._save_project(project)
                return True
            else:
                # Can't fix, mark complete anyway
                self.registry.mark_complete(project.name)
                print(f"  No fix tasks generated. Marking complete anyway.")
                return True

    def _generate_new_project(self) -> None:
        """Generate a new project when the backlog is empty."""
        # For now, this is a placeholder. In the full implementation,
        # this would compile context and ask the AI to suggest a project.
        print("  Backlog empty. Need to generate new project ideas.")
        print("  Run 'autodev add-project <name> --description <desc>' to seed the backlog.")
        print("  Or wait for AI-generated suggestions (coming soon).")

    # ── Task execution ────────────────────────────────────────────────

    def _execute_task(self, project: ProjectEntry, task: Task) -> ExecResult:
        """Execute a single task safely."""
        project_path = Path(project.path) if project.path else Path.home() / "zion/projects" / project.name

        # Auto-detect language and test command if not set
        if not project.language and project_path.exists():
            project.language = detect_language(project_path)
        if not project.test_command and project_path.exists():
            project.test_command = detect_test_command(project_path, project.language)

        # Route to the right provider
        previous_tier = self._task_tiers.get(task.id)
        routing = self.router.route(
            project=project.name,
            task_title=task.title,
            task_description=task.description,
            language=project.language,
            attempt_number=task.attempt_count + 1,
            previous_tier=previous_tier,
            max_tier=self.max_tier,
        )
        self._task_tiers[task.id] = routing.tier

        print(f"  Router: {routing.display} (score={routing.complexity_score:.1f}) [{routing.reason}]")

        # Build prompt from context
        task_idx = project.tasks.index(task)
        previous = self.db.get_outcomes(project.name, task.id)
        prompt = compile_task_context(project, task_idx, self.db, previous)

        # Add task directive
        prompt += f"\n\n## Directive\nComplete this task: {task.title}\n{task.description}\n"
        if task.attempt_count > 0:
            prompt += f"\nNOTE: This is attempt #{task.attempt_count + 1}. Previous attempts failed."
            if task.outcome:
                prompt += f"\nPrevious outcome: {task.outcome}"

        # Timeout: Rust builds need more time
        timeout = 600 if project.language == "rust" else 300

        # Execute
        import asyncio
        result = asyncio.run(execute_safe(
            project_path=project_path,
            prompt=prompt,
            test_command=project.test_command,
            model=routing.model_string,
            skills=project.skills,
            timeout_s=timeout,
            language=project.language,
        ))

        # Record outcome for circuit breaker
        self.router.record_outcome(routing.tier, result.success)

        return result

    # ── Helpers ───────────────────────────────────────────────────────

    def _save_project(self, project: ProjectEntry) -> None:
        """Save project to both DB and registry."""
        self.db.save_project(project)
        self.registry.update_project(project)

    def status(self) -> dict[str, Any]:
        """Get current loop status."""
        active = self.registry.get_active()
        backlog = self.registry.list_backlog()
        completed = self.registry.list_completed()

        result = {
            "cycle": self.cycle_count,
            "active_project": active.to_dict() if active else None,
            "backlog_count": len(backlog),
            "completed_count": len(completed),
            "completed": completed,
        }

        if active:
            eff = self.reflector.run(active.name)
            result["effectiveness"] = eff

        return result
