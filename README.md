# AutoDev

Autonomous development loop. Build -> audit -> fix -> advance. Never stop.

AutoDev is a Python CLI that manages a portfolio of software projects autonomously. It picks projects from a backlog, breaks them into tasks via roadmap files, executes each task through an AI agent with keep-or-revert safety, runs quality audits, and iterates until the project passes. Then it moves to the next one.

**~3,600 lines source, ~1,300 lines tests, 105 tests. No Pydantic, no ORM -- plain dataclasses + SQLite.**

## Quick Start

```bash
# Install
cd ~/zion/projects/autodev
pip install -e . --break-system-packages

# Add a project to the backlog
autodev add-project geometry_os --path ~/zion/projects/geometry_os/geometry_os --language rust --approve

# Run one cycle
autodev once

# Run continuously
autodev run

# Check what's happening
autodev status
autodev list
```

## How It Works

```
pick_project() -> generate_roadmap() -> next_task() -> execute_safe() -> log_outcome()
     |                                        |
     |                                        v
     |                              success? -> mark done
     |                              fail?    -> retry (max 3) or skip
     v
  project complete? -> audit_project() -> clean? -> mark_complete() -> pick next
                                          findings? -> generate_fix_tasks() -> back to tasks
```

The loop never stops. When it finishes a project, it picks the next one. The reflector analyzes outcome history and feeds insights back into future decisions.

## Architecture

```
autodev/
  orchestrator.py   State machine: pick project -> do tasks -> audit -> next
  executor.py       Keep-or-revert safety (snapshot git, run agent, revert if broken)
  outcome.py        Parse agent output into structured data (file changes, test results)
  quality.py        Language-aware quality audit (Rust: clippy, Python: overengineered, Go: go vet)
  planner.py        Reads roadmap.yaml / ROADMAP.md, auto-detects language and test commands
  reflector.py      Self-improvement engine (stuck detection, effectiveness scoring, patterns)
  context.py        Compiles context for AI decisions (project structure, git history, past outcomes)
  registry.py       YAML-backed project backlog (projects.yaml)
  db.py             SQLite persistence (outcomes, audits, meta) -- 4 tables
  models.py         Data structures (ProjectEntry, Task, AuditReport, EffectivenessScore)
  router.py         Provider escalation (ollama -> zai -> gemini -> claude)
  cli.py            CLI interface (argparse subcommands)
```

### Module Details

**orchestrator.py** (337 lines) -- The main loop. `run()` cycles forever (or until `max_cycles`). Each cycle: pick project, get next task, execute, log outcome, audit when complete. Tracks tier escalation per task and enforces `max_task_attempts` (default 3).

**executor.py** (213 lines) -- `execute_safe()` snapshots git HEAD, runs the AI agent via subprocess, runs tests, and reverts if tests fail. Returns an `ExecResult` with outcome, commits, and revert status. Parses test output for cargo test, pytest, and go test formats.

**outcome.py** (214 lines) -- Extracts structured data from raw agent output: `FileChange` records, `TestResult` (passing/failing counts), errors, duration. The `to_feedback()` method generates context for retry attempts.

**quality.py** (362 lines) -- Runs language-specific audits:
- Rust: `cargo clippy`, `.unwrap()` count, undocumented `pub fn`, file sizes, test ratio
- Python: overengineered.py integration, LOC counts
- Go: `go vet`, `go test`, file sizes
- All: test ratio check, file size thresholds (>800 lines = MODERATE)

**planner.py** (335 lines) -- Reads tasks from four sources in priority order: (1) roadmap.yaml, (2) ROADMAP.md, (3) roadmap_builder package, (4) project structure analysis. Auto-detects language from Cargo.toml/go.mod/*.py and test command from project type.

**reflector.py** (157 lines) -- Detects behavioral patterns: stuck (same task failing 3+ times), low_success (<30% success rate over 5+ outcomes), retry_loop. Computes effectiveness scores per project.

**context.py** (181 lines) -- Assembles execution context: project header, task details, file structure, recent git log, previous outcomes, audit findings.

**registry.py** (209 lines) -- Reads/writes `projects.yaml`. Manages active/backlog/completed project lists. Handles approval workflow (proposed -> approved -> active -> complete).

**db.py** (239 lines) -- SQLite with WAL mode. Four tables: `projects` (JSON blob), `outcomes` (per-task execution results), `audits` (quality gate reports), `meta` (key-value config). All access through the DB class, no raw SQL elsewhere.

**models.py** (216 lines) -- Plain dataclasses with `to_dict()`/`from_dict()` serialization. Key models: `ProjectEntry`, `Task`, `AuditReport`, `AuditFinding`, `EffectivenessScore`. Enums: `ProjectStatus`, `TaskStatus`, `OutcomeStatus`, `Severity`.

**router.py** (336 lines) -- Four-tier provider escalation based on task complexity scoring. Starts at the cheapest tier that can handle the task, escalates on failure. Circuit breaker skips providers that are down. Tracks success rates per provider per project.

**cli.py** (295 lines) -- argparse-based CLI with subcommands: run, once, status, list, add-project, approve, remove-project, audit, reflect, context.

## CLI Reference

### Running the Loop

```bash
autodev run                          # Continuous loop (Ctrl+C to stop)
autodev run --max-cycles 5           # Stop after 5 cycles
autodev run --project geometry_os    # Only work on one project
autodev run --delay 10               # 10 second delay between cycles
autodev run --max-tier gemini        # Cap provider escalation at gemini
autodev once                         # Single cycle (useful for testing)
autodev once --project geometry_os   # Single cycle for one project
```

Note: `run_once` is one *cycle*, not one task. The first cycle on a new project generates the roadmap (returns True). You need a second call to execute the first task.

### Managing Projects

```bash
# Add a project (needs --approve to enter the active backlog)
autodev add-project geometry_os --path ~/zion/projects/geometry_os/geometry_os --approve
autodev add-project my_tool --description "A cool tool" --priority 2 --language rust

# Approve a proposed project
autodev approve geometry_os

# Remove a project from the backlog
autodev remove-project geometry_os

# List all projects
autodev list
autodev list --all    # include completed projects
```

### Inspection

```bash
autodev status                        # Show current loop state
autodev status --json                 # Machine-readable output
autodev audit geometry_os             # Run quality gate on a project
autodev reflect geometry_os           # Self-improvement analysis
autodev context geometry_os           # Show compiled context for AI decisions
```

## Configuration

### projects.yaml

The backlog lives in `~/zion/projects/autodev/projects.yaml`:

```yaml
active: geometry_os           # currently active project (null if none)
backlog:
  - name: geometry_os
    path: /home/jericho/zion/projects/geometry_os/geometry_os
    description: OS construction kit in Rust
    status: approved           # proposed | approved | active | auditing | fixing | complete | blocked | paused
    priority: 1                # lower = higher priority
    language: rust             # auto-detected if omitted
    test_command: cargo test 2>&1
    build_command: ""
    skills:                    # injected into agent context
      - rust-safe-edits
    tasks:                     # populated from roadmap
      - id: p33.d7.t1
        title: "Add hypervisor command to shell.asm"
        description: "..."
        status: pending        # pending | in_progress | done | failed | skipped
        attempt_count: 0
        max_attempts: 3
        files_changed: []
        outcome: ""
completed:
  - carry_forward
```

### Roadmap Format (roadmap.yaml)

Planner reads Geometry OS style roadmaps with nested phases -> deliverables -> tasks:

```yaml
phases:
  - id: phase-33
    status: planned            # "complete" phases are skipped
    deliverables:
      - name: qemu.rs module
        status: todo           # "done" deliverables are skipped
        tasks:
          - id: p33.d1.t1
            title: Create QemuBridge struct
            status: todo
            description: |
              Create struct with Child process, stdin/stdout pipes.
            acceptance_criteria:
              - "Compiles without errors"
            scope_files: ["src/qemu.rs"]
            scope_lines: 60
```

Also reads `ROADMAP.md` checkbox format: `- [ ] Task name`

### Provider Tiers

| Tier | Provider | Model | Use When |
|------|----------|-------|----------|
| 0 | ollama (local) | qwen3.5-27b | Simple tasks, free |
| 1 | zai (cloud API) | glm-5.1 | Moderate complexity |
| 2 | gemini (OAuth) | gemini-2.5-pro | Hard tasks |
| 3 | claude (OAuth) | claude-sonnet-4 | Hardest tasks, final escalation |

Complexity is scored from task title/description keywords (shader, compiler, refactor, etc.). Tasks start at the cheapest viable tier and escalate on failure.

### Database

SQLite at `~/zion/projects/autodev/data/autodev.db` with WAL mode. Four tables:

- **projects** -- serialized ProjectEntry JSON blobs, keyed by name
- **outcomes** -- per-task execution history (status, test counts, errors, duration)
- **audits** -- quality gate reports per project
- **meta** -- key-value config store

## Quality Gate

When a project is marked complete, the quality gate runs:

### Rust

1. `cargo clippy --all-targets` -- errors = SEVERE, >10 warnings = MODERATE
2. `.unwrap()` count in src/ -- >20 = MODERATE
3. Undocumented `pub fn` -- >30 = LOW
4. File size -- >800 lines = MODERATE, >500 = LOW
5. Test ratio -- 0 test LOC with >100 code LOC = MODERATE

### Python

1. Runs overengineered.py if available
2. LOC counts (code vs test)

### Go

1. `go vet` findings
2. `go test` results
3. File size checks

### Universal

- Test ratio check (code LOC vs test LOC)
- File size thresholds

**Clean** = no SEVERE findings. If findings exist, fix tasks are generated and the loop continues.

## Salvaged From

- **AIPM v4** -- loop structure, outcome parsing, keep-or-revert executor, project registry
- **geo-forge v3** -- reflector (pattern detection, effectiveness scoring)
- **carry_forward** -- chain continuation concepts
- **overengineered** -- quality auditing (used via quality.py)
- **roadmap_builder** -- task generation (planned integration via planner.py)
- **prompt_generator** -- context compilation concepts (used in context.py)

## When to Use AutoDev vs chain + carry_forward

| Factor | autodev | chain + carry_forward |
|--------|---------|----------------------|
| Multiple projects | Yes -- backlog rotation | No -- single project |
| Quality gate | Yes -- audit + fix loop | No -- just tests pass/fail |
| Structured outcomes | SQLite, reflector patterns | Text log, carry_forward DB |
| Task retry with memory | Yes -- feeds previous outcome | No -- revert and move on |
| Battle-tested on Geometry OS | No | Yes -- 28+ phases shipped |
| Decision circuit breaker | No | Yes -- thrash/hallucination/stall detection |
| Complexity | 11 modules, ~2400 LOC | 1 script + carry_forward |

**Use autodev when:** running a portfolio of projects, or when the quality gate (clippy/overengineered audit loop) matters more than speed.

**Use chain + carry_forward when:** single project deep dive, especially Geometry OS where it's proven.

The two systems can work together: chain uses carry_forward as its decision engine; autodev uses carry_forward-style outcome tracking internally.

## Dependencies

- Python >= 3.10
- pyyaml >= 6.0 (only external dependency)
- Optional: overengineered.py for Python quality audits
- Optional: roadmap_builder for project structure analysis

## Bugs Fixed (2026-04-13)

Found during first end-to-end run against Geometry OS:

1. **from_dict() dict mutation** -- `ProjectEntry.from_dict()`, `Task.from_dict()`, `AuditFinding.from_dict()` all mutated their input dict. Since `registry._load()` returns the same dict objects iterated twice (ACTIVE check then APPROVED check), the first pass would pop tasks, leaving 0 tasks for the second pass. Fix: `d = dict(d)` shallow copy at top of each `from_dict`.

2. **async execute_safe called synchronously** -- `orchestrator._execute_task()` called `execute_safe()` (async) without `await`. Returned coroutine object, crashed on `.success` attribute access. Fix: `result = asyncio.run(execute_safe(...))`.

3. **pyproject.toml build-backend** -- Was `setuptools.backends._legacy:_Backend` (doesn't exist). Fix: `setuptools.build_meta`.

4. **pyproject.toml package discovery** -- Flat layout with `data/` dir causes setuptools to refuse build. Fix: `[tool.setuptools.packages.find] include = ["autodev*"]`.

## Pitfalls

- `run_once` is one cycle, not one task. First cycle generates the roadmap. Second cycle executes the first task.
- Roadmap status sync -- autodev reads roadmap.yaml task statuses literally. If tasks say `todo` but code already implements them, the agent produces NO CHANGE and wastes 3 retry cycles. Always sync roadmap statuses against code before running.
- Install requires `pip install -e . --break-system-packages` on system Python.
- Rust builds need 600s timeout (vs 300s default). Auto-detected for Rust projects.
- `_read_roadmap_yaml` returns `None` (no file) vs `[]` (all complete) -- callers must handle both.
- No git history in the autodev project itself -- cannot verify claims via git log, must read source.
- `list.append()` takes one arg -- use `list.extend([a, b])` for multiple items.
