"""
AutoDev CLI -- command-line interface.

Usage:
    autodev run [--max-cycles N] [--project NAME]
    autodev once [--project NAME]
    autodev status
    autodev add-project NAME [--description DESC] [--path PATH] [--priority N]
    autodev list
    autodev audit PROJECT_NAME
    autodev reflect PROJECT_NAME
    autodev context PROJECT_NAME
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .orchestrator import Orchestrator
from .models import ProjectEntry, ProjectStatus
from .registry import Registry
from .quality import audit_project
from .reflector import Reflector
from .db import DB
from .context import compile_task_context


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autodev",
        description="Autonomous development loop -- build, audit, fix, advance",
    )
    sub = parser.add_subparsers(dest="command", help="Available commands")

    # run
    p_run = sub.add_parser("run", help="Run the autonomous loop")
    p_run.add_argument("--max-cycles", type=int, default=0, help="Max cycles (0=unlimited)")
    p_run.add_argument("--project", type=str, default=None, help="Only work on this project")
    p_run.add_argument("--delay", type=float, default=5.0, help="Delay between cycles (seconds)")
    p_run.add_argument("--db", type=str, default=None, help="Database path")
    p_run.add_argument("--registry", type=str, default=None, help="Registry YAML path")
    p_run.add_argument("--max-tier", type=str, default="claude",
                       choices=["ollama", "zai", "gemini", "claude"],
                       help="Highest provider tier to escalate to")

    # once
    p_once = sub.add_parser("once", help="Run a single cycle")
    p_once.add_argument("--project", type=str, default=None, help="Only work on this project")
    p_once.add_argument("--db", type=str, default=None)
    p_once.add_argument("--registry", type=str, default=None)
    p_once.add_argument("--max-tier", type=str, default="claude",
                        choices=["ollama", "zai", "gemini", "claude"],
                        help="Highest provider tier to escalate to")

    # status
    p_status = sub.add_parser("status", help="Show loop status")
    p_status.add_argument("--db", type=str, default=None)
    p_status.add_argument("--registry", type=str, default=None)
    p_status.add_argument("--json", action="store_true", help="JSON output")

    # list
    p_list = sub.add_parser("list", help="List projects")
    p_list.add_argument("--registry", type=str, default=None)
    p_list.add_argument("--all", action="store_true", help="Show completed too")

    # add-project
    p_add = sub.add_parser("add-project", help="Add a project to the backlog")
    p_add.add_argument("name", type=str, help="Project name")
    p_add.add_argument("--description", "-d", type=str, default="", help="Description")
    p_add.add_argument("--path", "-p", type=str, default="", help="Project path")
    p_add.add_argument("--priority", type=int, default=5, help="Priority (1=highest)")
    p_add.add_argument("--language", type=str, default="", help="Primary language")
    p_add.add_argument("--test-command", type=str, default="", help="Test command")
    p_add.add_argument("--skills", type=str, nargs="*", default=[], help="Hermes skills")
    p_add.add_argument("--approve", action="store_true", help="Approve immediately")
    p_add.add_argument("--registry", type=str, default=None, help="Registry YAML path")

    # remove-project
    p_rm = sub.add_parser("remove-project", help="Remove a project from backlog")
    p_rm.add_argument("name", type=str)
    p_rm.add_argument("--registry", type=str, default=None)

    # approve
    p_ap = sub.add_parser("approve", help="Approve a proposed project")
    p_ap.add_argument("name", type=str)
    p_ap.add_argument("--registry", type=str, default=None)

    # audit
    p_audit = sub.add_parser("audit", help="Run quality audit on a project")
    p_audit.add_argument("name", type=str, help="Project name or path")
    p_audit.add_argument("--json", action="store_true")

    # reflect
    p_ref = sub.add_parser("reflect", help="Run reflector on a project")
    p_ref.add_argument("name", type=str)
    p_ref.add_argument("--db", type=str, default=None)

    # context
    p_ctx = sub.add_parser("context", help="Show compiled context for a project")
    p_ctx.add_argument("name", type=str)
    p_ctx.add_argument("--db", type=str, default=None)

    # route
    p_route = sub.add_parser("route", help="Test provider routing for a task")
    p_route.add_argument("title", type=str, help="Task title")
    p_route.add_argument("--description", "-d", type=str, default="", help="Task description")
    p_route.add_argument("--language", "-l", type=str, default="", help="Project language")
    p_route.add_argument("--attempt", type=int, default=1, help="Attempt number")
    p_route.add_argument("--max-tier", type=str, default="claude",
                         choices=["ollama", "zai", "gemini", "claude"])
    p_route.add_argument("--db", type=str, default=None)

    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 0

    # Dispatch
    if args.command == "run":
        from .router import Tier
        max_tier = Tier[getattr(args, 'max_tier', 'claude').upper()]
        orch = Orchestrator(
            db_path=args.db,
            registry_path=args.registry,
            cycle_delay=args.delay,
            max_tier=max_tier,
        )
        orch.run(max_cycles=args.max_cycles, project_filter=args.project)

    elif args.command == "once":
        from .router import Tier
        max_tier = Tier[getattr(args, 'max_tier', 'claude').upper()]
        orch = Orchestrator(db_path=args.db, registry_path=args.registry, max_tier=max_tier)
        did_work = orch.run_once(project_filter=args.project)
        return 0 if did_work else 1

    elif args.command == "status":
        orch = Orchestrator(db_path=getattr(args, 'db', None), registry_path=getattr(args, 'registry', None))
        status = orch.status()
        if getattr(args, 'json', False):
            print(json.dumps(status, indent=2, default=str))
        else:
            print("AUTODEV STATUS")
            print(f"  Cycle: {status['cycle']}")
            if status["active_project"]:
                p = status["active_project"]
                print(f"  Active: {p['name']} ({p.get('progress_pct', 0)}%)")
            else:
                print("  Active: none")
            print(f"  Backlog: {status['backlog_count']} projects")
            print(f"  Completed: {status['completed_count']}")
            if "effectiveness" in status:
                eff = status["effectiveness"]
                print(f"  Effectiveness: {eff['effectiveness_score']}")
                for s in eff.get("suggestions", []):
                    print(f"    - {s}")

    elif args.command == "list":
        reg = Registry(getattr(args, 'registry', None))
        backlog = reg.list_backlog()
        if backlog:
            print("BACKLOG:")
            for p in sorted(backlog, key=lambda x: x.priority):
                bar = "█" * int(p.progress_pct / 5) + "░" * (20 - int(p.progress_pct / 5))
                print(f"  [{p.status.value:8s}] {p.priority:2d} {p.name:25s} {bar} {p.progress_pct:5.1f}%")
                if p.description:
                    print(f"             {p.description[:70]}")
        else:
            print("Backlog is empty. Use 'autodev add-project' to seed it.")

        if getattr(args, 'all', False):
            completed = reg.list_completed()
            if completed:
                print(f"\nCOMPLETED: {', '.join(completed)}")

    elif args.command == "add-project":
        reg = Registry(getattr(args, 'registry', None))
        status = ProjectStatus.APPROVED if args.approve else ProjectStatus.PROPOSED
        project = ProjectEntry(
            name=args.name,
            path=args.path or f"~/zion/projects/{args.name}",
            description=args.description,
            status=status,
            priority=args.priority,
            language=args.language,
            test_command=args.test_command,
            skills=args.skills or [],
        )
        reg.add_project(project)
        print(f"Added {args.name} [{status.value}] priority={args.priority}")

    elif args.command == "remove-project":
        reg = Registry(getattr(args, 'registry', None))
        if reg.remove_project(args.name):
            print(f"Removed {args.name}")
        else:
            print(f"Project {args.name} not found in backlog")
            return 1

    elif args.command == "approve":
        reg = Registry(getattr(args, 'registry', None))
        backlog = reg.list_backlog()
        for p in backlog:
            if p.name == args.name:
                p.status = ProjectStatus.APPROVED
                reg.update_project(p)
                print(f"Approved {args.name}")
                return 0
        print(f"Project {args.name} not found")
        return 1

    elif args.command == "audit":
        # Can take a project name or a path
        path = Path(args.name)
        if not path.exists():
            # Try as project name
            reg = Registry()
            for p in reg.list_backlog():
                if p.name == args.name:
                    path = Path(p.path).expanduser()
                    break
            if not path.exists():
                print(f"Path not found: {args.name}")
                return 1

        report = audit_project(path, path.name)
        if getattr(args, 'json', False):
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(f"AUDIT: {report.project}")
            print(f"  LOC: {report.loc_total} total, {report.loc_code} code, {report.loc_test} test")
            if report.findings:
                for f in report.findings:
                    print(f"  [{f.severity.value:8s}] {f.metric}: {f.value}")
                    if f.suggestion:
                        print(f"             {f.suggestion}")
            else:
                print("  No findings. Clean.")

    elif args.command == "reflect":
        db = DB(getattr(args, 'db', None))
        ref = Reflector(db)
        result = ref.run(args.name)
        print(f"REFLECT: {args.name}")
        print(f"  Effectiveness: {result['effectiveness_score']}")
        if result["patterns"]:
            print("  Patterns:")
            for p in result["patterns"]:
                print(f"    [{p['type']}] {p['desc']}")
        if result["suggestions"]:
            print("  Suggestions:")
            for s in result["suggestions"]:
                print(f"    - {s}")

    elif args.command == "context":
        db = DB(getattr(args, 'db', None))
        reg = Registry()
        for p in reg.list_backlog():
            if p.name == args.name:
                print(compile_task_context(p, 0, db))
                return 0
        print(f"Project {args.name} not found")

    elif args.command == "route":
        from .router import Router, Tier, TIER_DISPLAY
        db = DB(getattr(args, 'db', None))
        router = Router(db)
        max_tier = Tier[getattr(args, 'max_tier', 'claude').upper()]
        routing = router.route(
            project="cli-test",
            task_title=args.title,
            task_description=getattr(args, 'description', ''),
            language=getattr(args, 'language', ''),
            attempt_number=getattr(args, 'attempt', 1),
            max_tier=max_tier,
        )
        print(f"ROUTING DECISION")
        print(f"  Tier: {routing.tier.name} ({TIER_DISPLAY[routing.tier]})")
        print(f"  Provider: {routing.provider}")
        print(f"  Model: {routing.model}")
        print(f"  Model string: {routing.model_string}")
        print(f"  Complexity: {routing.complexity_score:.1f}")
        print(f"  Reason: {routing.reason}")
        if routing.escalated_from is not None:
            print(f"  Escalated from: {TIER_DISPLAY[routing.escalated_from]}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
