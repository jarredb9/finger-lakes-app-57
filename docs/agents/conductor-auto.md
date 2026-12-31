# Autonomous Multi-Task Track Execution (`conductor-auto.py`)

Unattended multi-task execution runner for Conductor tracks, orchestrating sequential `plan -> exec -> verify -> checkpoint -> review` lifecycles via `agy --print` mode while enforcing TDD Red/Green separation, Conventional Commits, and Git notes.

**Primary Entrypoint:** [`scripts/agent/conductor-auto.py`](../../scripts/agent/conductor-auto.py) (thin Python-3.6-safe CLI shim delegating to `conductor_tools.auto_cli:main`)  
**Prompt Generator:** [`scripts/agent/generate-prompt.py`](../../scripts/agent/generate-prompt.py) (thin Python-3.6-safe CLI shim delegating to `conductor_tools.prompt_cli:main`)  
**Core Package:** [`scripts/conductor-tools/README.md`](../../scripts/conductor-tools/README.md)  
**Repo Profile:** [`conductor/profile.toml`](../../conductor/profile.toml)

---

## 1. Architecture

`conductor-auto` operates as a non-interactive supervisor around `agy` CLI subprocesses using **zero-amnesia print mode** (`agy --mode <mode> --model <model> --dangerously-skip-permissions --output-format stream-json --print-timeout <duration> --print <prompt>`). Every turn starts in a fresh conversation context grounded by on-disk artifacts (`plan.md`, `spec.md`, and `phase-X-task-Y-plan.md`).

### Key Architectural Guarantees
- **In-Process Core Seam:** `orchestrator.py` and `supervisor.py` invoke `conductor_tools.templates` and `conductor_tools.strategy` directly in-process with zero subprocess or `importlib` coupling.
- **Safe `shell=False` Command Parsing:** Verification commands are parsed through `_shell_cmd.parse_verification_commands()` and executed without shell interpolation (`shell=False`), blocking disallowed env overrides and validating working directories.
- **Bounded Workspace & Brain Discovery:** `git_scope.resolve_repo_root()` enforces `.git`-boundary-guarded workspace discovery (supporting `-C` / `--repo-root`), while Gate 2 brain snapshotting honors `--brain-dir` / `CONDUCTOR_BRAIN_DIR` (falling back to `profile.models.default_brain_dir`).
- **Strict `agy` Flag Ordering:** `build_agy_command()` always places `--mode`, `--model`, `--dangerously-skip-permissions`, optional `--effort`, `--output-format`, and `--print-timeout` strictly before `--print <prompt>` so multi-kilobyte prompts never collide with CLI option parsing.
- **Process Group Isolation & Timeouts:** Each `agy` turn runs in its own POSIX process group (`start_new_session=True`) with a configurable wall-clock timeout (default `30m` / `1800.0s` from `conductor/profile.toml`) forwarded to `agy` via `--print-timeout`. On timeout or `SIGINT`, `_terminate_process_group()` sends `SIGTERM` followed by `SIGKILL` (after a 2-second grace window) to the entire process group, preventing orphaned container or subshell processes.
- **Live Streaming, Heartbeats & Dual Logging (`DualLogger`):** Streamed turns use `--output-format stream-json` (`_StreamJsonTracker`) to display real-time session IDs, tool invocations, durations, and live `stderr` notices, paired with a periodic `--heartbeat` status line (default `30s`) during silent intervals. Timestamped runner banners (`log_banner`), status updates (`log_status`), and errors (`log_error`) alongside unredacted turn transcripts (prompt, raw NDJSON stdout, live stderr, exit code) are persisted under `conductor/tracks/<track>/logs/`:
  - `conductor-auto.log` (runner-level banners, status updates, and errors)
  - `phase-<N>-task-<M>-plan.log`
  - `phase-<N>-task-<M>-exec.log`
  - `phase-<N>-task-<M>-recovery.log`
  - `phase-<N>-task-<M>-repair.log`
  - `phase-<N>-checkpoint.log`
  - `phase-<N>-review.log`
  *(Log files are excluded from git tracking via `*.log` in `.gitignore`.)*

---

## 2. Execution Flow

For a target track (defaults to the active track in `conductor/tracks.md`) and phase (defaults to the first incomplete phase):

```
Active Phase Tasks ([ ] / [~])
   │
   ├─► [Tier 1: Planning] (skipped if cached, --skip-plan, or [exempt: docs]; overridden by --force-plan)
   │      └─ Post-Plan Audit: non-empty TaskBlueprint + valid verification syntax + 0 modified files
   │
   ├─► [Tier 2: Execution] (in-process `templates.generate_turn_prompt()`, `agy --mode auto`)
   │      ├─ Cleanliness Check (optional single `--auto-recover` turn if dirty)
   │      ├─ Active Verification (Red dual-check | Green test + type-check | Exempt check)
   │      │    └─ On `SupervisorInvariantError`: bounded repair turn (`--auto-recover`) + cleanliness check,
   │      │       or `supervisor.revert_false_task_completion` rollback if still failing / disabled
   │      └─ Git & Plan Audit (Conventional Commit, Git notes, `[x] [commit: <sha>]`, `conductor(plan)`)
   │
   ▼ (All tasks before checkpoint complete; omitted when `--task <N>` is set)
[Gate 1: Phase Checkpoint] (`--checkpoint --unattended`, `DEFAULT_CHECKPOINT_MODEL`)
   │  └─ Verifies clean tree, `conductor(checkpoint)` commit, Git notes, `[checkpoint: <sha>]`
   │
   ▼ (Skipped if `--no-review` or docs-only phase without `--force-review`)
[Gate 2: Phase Review] (`/conductor:review`, `DEFAULT_REVIEW_MODEL`)
   │  ├─ Saves `conductor/tracks/<track>/phase-<N>-review.md` & captures conversation ID
   │  ├─ Critical/High findings ──► Exit 2 + prints findings & `agy --conversation <id>` command
   │  ├─ Medium/Low findings    ──► Exit 0 + prints suggestions & `agy --conversation <id>` command
   │  └─ Clean (no findings)    ──► Exit 0 (halts at phase boundary before Phase N+1)
```

### 2.1 Two-Tier Task Loop (`Plan -> Exec`)
1. **Tier 1 (Planning):** Checks `should_skip_tier1_plan()` and `check_plan_cache()` for `phase-<N>-task-<M>-plan.md`. Both `check_plan_cache()` and `assert_post_plan_invariants()` validate a non-empty parsed `TaskBlueprint` and check `verification_commands` syntax via `parse_verification_commands(..., check_cd_exists=False)`, while confirming `git status --porcelain` contains zero modified production, test, or manifest files (`PlanInvariantError` halts immediately before execution).
2. **Tier 2 (Execution):** Captures the pre-task `HEAD` SHA, builds the prompt in-process via `templates.generate_turn_prompt()` (passing `skip_plan=True` when Tier 1 was bypassed), and invokes `agy --mode auto`.

### 2.2 Post-Execution Supervisor Gate
Immediately after Tier 2 completes, `supervisor` independently audits the repository state:
1. **Working Tree Cleanliness:** Runs `git status --porcelain`. If uncommitted files remain:
   - With `--auto-recover`: dispatches one recovery turn via `templates.generate_turn_prompt()`, then re-checks cleanliness.
   - Without `--auto-recover` (or if still dirty): raises `GitTreeDirtyError` and exits with code `1`.
2. **Active Task-Type Verification (`verify_task_execution`):**
   - Verification commands are parsed via `supervisor.parse_verification_commands(..., check_cd_exists=True)`, wrapping `(OSError, ValueError)` as `SupervisorInvariantError`.
   - **Red Task (`verify_red_task`):** Runs `ast.parse` syntax checks on changed `.py` test files, executes the inferred test command, and enforces a **dual check**:
     - Exits non-zero.
     - Matches assertion failure markers (`expect(`, `Expected:`, `Received:`, `AssertionError`, `FAIL:`, `FAILED (failures=`, `assert `) and rejects syntax, import, or TypeScript compiler errors — except target-scoped missing-module errors (`ModuleNotFoundError`, symbol-miss `ImportError`, `TS2307`) permitted under `RepoProfile.paths` for greenfield Red tasks.
     - Zero production files modified between pre-task `HEAD` and `HEAD`.
   - **Green Task (`verify_green_task`):** Runs the inferred test command(s) and `npm run type-check` (omitted for Python-only tasks), asserting exit code `0`.
   - **Exempt Task (`verify_exempt_task`):** Categories and verification commands are declaratively configured in `conductor/profile.toml` (`[exempt.*]`); undeclared categories fail fast in both `strategy.py` and `supervisor.py`:
     - `[exempt: ui]` / `[exempt: styling]`: `npm run build` (exit `0`)
     - `[exempt: infra]` / `[exempt: scripts]`: `npm run lint` (exit `0`)
     - `[exempt: types]`: `npm run type-check` (exit `0`)
     - `[exempt: docs]`: `git diff --name-only <base> HEAD` asserts at least one modified file, all modified files are `.md`/`.markdown`, and all are non-empty.
   - **Bounded Repair & Rollback:** On `SupervisorInvariantError`, if `--auto-recover` is enabled, `orchestrator` dispatches a single bounded repair turn logged to `logs/phase-<N>-task-<M>-repair.log` followed by a post-repair `check_working_tree_cleanliness` check. If verification still fails or `--auto-recover` is disabled, `supervisor.revert_false_task_completion()` rolls back false task completion markers before exiting non-zero.
3. **Git Commit, Notes & Plan Audit (`audit_git_commit_and_notes`):** Verifies a new commit exists beyond baseline `HEAD`, matches Conventional Commit syntax, has `git notes` containing `Task:`, `Summary:`, `Files:`, and `Rationale:`, `plan.md` marks the task `[x]` with `[commit: <7-char-sha>]`, and a `conductor(plan)` commit updated `plan.md`.

### 2.3 Phase Boundary Gates (Gate 1 & Gate 2)
When running a full phase (without `--task`), stopping at the checkpoint task—or re-running a phase where all non-checkpoint tasks are `[x]` and no `[checkpoint: <sha>]` exists yet—triggers two gates and always halts before Phase `N+1`:
- **Gate 1 (Checkpoint):** Dispatches checkpoint execution in-process via `templates.generate_turn_prompt()` with unattended mode enabled. Automated test suites act as the authoritative gate (interactive `ask_question` pauses are skipped and manual steps are logged into the checkpoint Git note). Verifies a clean tree, `conductor(checkpoint): Checkpoint end of Phase <N>` commit, attached Git notes, `[checkpoint: <sha>]` in `plan.md`, and `conductor(plan)` commit. *(Note: `--unattended` is intentionally not exposed as a CLI flag on `conductor-auto`.)*
- **Gate 2 (Review & Remediation Handshake):** Snapshots `~/.gemini/antigravity-cli/brain/` before invoking `/conductor:review <track>` with unattended overrides (auto-confirming Phase `N` scope, accepting Iterative Review Mode if >300 lines, and saving `phase-<N>-review.md` without auto-applying fixes). Captures the newly created conversation ID from NDJSON turn logs (falling back to newest `transcript.jsonl` mtime) and evaluates H3 headings against `REVIEW_SEVERITY_PATTERN` (`^###\s+\[?(Critical|High)(?:\]|(?=$|[\s:]))`) as well as non-blocking `Medium`/`Low` findings (`^###\s+\[?(Medium|Low)(?:\]|(?=$|[\s:]))`). For any finding (`Critical`/`High` exiting `2`, or `Medium`/`Low` exiting `0`), prints the matched headings and the exact interactive resume command:
  ```bash
  agy --conversation <conv-id> "Apply the review suggestions from phase-<N>-review.md"
  ```
  Pass `--review-only` (optionally with `--phase <N>`, defaulting to the latest checkpointed phase) to skip task execution and Gate 1 and re-run Gate 2 directly after applying review fixes (cannot be combined with `--no-review`).

---

## 3. CLI Reference

```bash
npm run conductor:auto -- [track] [flags]
# or directly via shim / standalone console entrypoint:
python3 scripts/agent/conductor-auto.py [track] [flags]
conductor-auto [track] [flags]
```

| Flag / Argument | Default | Description |
| --- | --- | --- |
| `track` *(positional)* | Active track in `conductor/tracks.md` | Track name under `conductor/tracks/` (or `conductor/archive/`) or path to track directory. |
| `-C`, `--repo-root <dir>` | Auto-discovered `.git` root | Target repository root directory (`.git`-boundary-guarded via `git_scope.resolve_repo_root`). |
| `--brain-dir <dir>` | `CONDUCTOR_BRAIN_DIR` or `~/.gemini/antigravity-cli/brain` | Directory containing conversation brain transcripts for Gate 2 snapshotting. |
| `--phase <N>` | First incomplete phase | Target a specific phase number. |
| `--task <N>` | All pending tasks in phase | Execute only task `N` (Tier 1 + Tier 2) and exit without running Gate 1 or Gate 2. Passing a checkpoint task number raises a non-zero `ConductorError` instructing you to omit `--task` so Gate 1 runs at phase end. |
| `--skip-plan` | `false` | Skip Tier 1 planning for all selected tasks and execute directly from `plan.md` and `spec.md`. |
| `--force-plan` | `false` | Force Tier 1 planning even if `phase-X-task-Y-plan.md` is cached or the task is `[exempt: docs]` (overrides `--skip-plan`). |
| `--no-review` | `false` | Skip Gate 2 `/conductor:review` at the phase boundary (overrides `--force-review`). |
| `--force-review` | `false` | Force Gate 2 `/conductor:review` even on documentation-only phases. |
| `--review-only` | `false` | Skip task execution and Gate 1 checkpoint; run Gate 2 review directly on `--phase` or the latest checkpointed phase (incompatible with `--no-review`). |
| `--auto-recover` | `false` | Dispatch a single recovery turn if Tier 2 leaves dirty uncommitted changes, or a bounded repair turn (`logs/phase-<N>-task-<M>-repair.log`) on `SupervisorInvariantError`. |
| `--timeout <duration>` | `30m` (`1800.0s` in `conductor/profile.toml`) | Per-turn subprocess timeout (`30m`, `900s`, `900`, `1h`). |
| `--heartbeat <duration>` | `30s` | Heartbeat interval during silent `agy` turns (`30s`, `1m`, `0` to disable). |
| `--model-family <family>` | `gemini-helium` | Base model family composed with `profile.models.efforts` (overrides `[models.roles]` when passed). |
| `--plan-model <model>` | `gemini-4-neon-high` | Override model for Tier 1 planning turns (`conductor/profile.toml` default; package fallback `gemini-helium-high`). |
| `--exec-model <model>` | `gemini-helium-high` | Override model for Tier 2 execution and dirty-tree recovery turns. |
| `--repair-model <model>` | `gemini-4-neon-high` | Override model for bounded Tier 2 verification repair turns (`conductor/profile.toml` default; package fallback `gemini-helium-high`). |
| `--checkpoint-model <model>` | `gemini-helium-medium` | Override model for Gate 1 checkpoint turns. |
| `--review-model <model>` | `gemini-4-carbon-medium` | Override model for Gate 2 review turns (`conductor/profile.toml` default; package fallback `gemini-helium-xhigh`). |
| `--dry-run` | `false` | Parse `plan.md` and print planned turns, models, and gate decisions without invoking `agy`. |

---

## 4. Exit Codes

| Exit Code | Meaning | Behavior / Next Step |
| --- | --- | --- |
| `0` | **Clean Success** | Single `--task` completed, or phase passed Gate 1 and Gate 2 (review clean, skipped, or only non-blocking `Medium`/`Low` suggestions—which still print the interactive `agy --conversation <conv-id>` resume command). |
| `1` | **Failure / Invariant Violation** | Invalid arguments/track, turn timeout or non-zero `agy` exit, `PlanInvariantError`, `GitTreeDirtyError`, failed Red/Green/Exempt verification, or missing commit/Git notes. Workspace is preserved for inspection. |
| `2` | **Review Blocked (`Critical`/`High`)** | Gate 1 passed, but `phase-<N>-review.md` contains `Critical` or `High` findings. Resume interactively using the printed `agy --conversation <conv-id>` command. |

---

## 5. Heterogeneous Model Matrix, Effort Selection & Unified Quota

### 5.1 Repository Model Matrix (`conductor/profile.toml`)
Model configuration is declared in [`conductor/profile.toml`](../../conductor/profile.toml) under `[models]`, `[models.roles]`, and `[models.efforts]`:

```toml
[models]
family = "gemini-helium"
default_brain_dir = "~/.gemini/antigravity-cli/brain"

[models.roles]
plan = "gemini-4-neon"        # -> gemini-4-neon-high
exec = "gemini-helium"        # -> gemini-helium-high
repair = "gemini-4-neon"      # -> gemini-4-neon-high
checkpoint = "gemini-helium"  # -> gemini-helium-medium
review = "gemini-4-carbon"    # -> gemini-4-carbon-medium

[models.efforts]
plan = "high"
exec = "high"
repair = "high"
checkpoint = "medium"
review = "medium"
```

`process.resolve_model_config()` resolves each role (`plan`, `exec`, `repair`, `checkpoint`, `review`) using **5-tier precedence** (highest to lowest):
1. **Per-role CLI flag:** `--<role>-model` (`--plan-model`, `--exec-model`, `--repair-model`, `--checkpoint-model`, `--review-model`)
2. **Per-role environment variable:** `CONDUCTOR_<ROLE>_MODEL` (`CONDUCTOR_PLAN_MODEL`, `CONDUCTOR_EXEC_MODEL`, `CONDUCTOR_REPAIR_MODEL`, `CONDUCTOR_CHECKPOINT_MODEL`, `CONDUCTOR_REVIEW_MODEL`)
3. **Explicit family override + profile effort:** `--model-family` / `CONDUCTOR_MODEL_FAMILY` + `profile.models.efforts[role]` *(overrides `[models.roles]` across all roles)*
4. **Profile per-role family + effort:** `profile.models.roles[role]` + `profile.models.efforts[role]`
5. **Profile/built-in fallback family + effort:** `profile.models.family` (package fallback `gemini-helium`) + `profile.models.efforts[role]` (package fallback efforts: `plan=high`, `exec=high`, `repair=high`, `checkpoint=medium`, `review=xhigh`)

### 5.2 Which Models & Effort Levels to Use When

Antigravity draws from a **unified shared Gemini quota pool** weighted proportionally by API token cost (input / output+thinking per 1M tokens: **Helium** \$1.50/\$7.50, **Neon** \$3.00/\$15.00, **Carbon** \$4.00/\$20.00). Internal thinking tokens bill at the output rate, so matching model tier and effort to turn leverage maximizes accuracy per quota unit:

| Scenario / Role | Recommended Model & Effort | Rationale & Trade-Offs |
| --- | --- | --- |
| **Tier 1 `plan` (standard tasks)** | `gemini-4-neon-high` | Highest-leverage turn: Tier 2 treats `phase-N-task-M-plan.md` as authoritative. Neon catches interface/edge-case issues early while staying concise. |
| **Tier 1 `plan` (complex migrations / concurrency / architecture)** | `--plan-model gemini-4-neon-xhigh` | Extra reasoning budget for intricate cross-module invariants before implementation begins. |
| **Tier 2 `exec` (Red / Green / Exempt)** | `gemini-helium-high` | Highest-volume role. Helium supersedes legacy Hydrogen (~2× faster, >40% fewer output tokens, 54% fewer repeat reads) at half Neon's cost, backed by local test loops and supervisor gates. |
| **Bounded `repair` (`--auto-recover`)** | `gemini-4-neon-high` | Escalates *only* when Helium fails a post-turn supervisor gate—matching Antigravity Orchestrator's safety net without spending frontier quota on clean turns. |
| **Gate 1 `checkpoint`** | `gemini-helium-medium` | Prompt is fully self-contained with pre-computed git ranges, commands, and verbatim commit/note formats. Never spend Neon/Carbon quota on mechanical checkpointing. |
| **Gate 2 `review` (default phase audit)** | `gemini-4-carbon-medium` | Carbon's default tier delivers Carbon's stronger security/invariant bug-catching (~25–33% more quota than `Neon high`, ~\$0.80–\$1.15 equiv./phase) while staying safely within the `30m` timeout. |
| **Gate 2 `review` (security / RLS / DB migrations / auth / concurrency)** | `--review-model gemini-4-carbon-high` | Maximum audit thoroughness (~2× `Neon high` cost, ~1.7× slower). Pair with `--timeout 45m` on large (>2,000-line) phases to avoid Iterative Review timeouts. |
| **Gate 2 `review` (fast UI / tooling / tight quota)** | `--review-model gemini-4-neon-high` | Fastest frontier review at ~half the quota burn of `Carbon high`; avoids `Neon xhigh`, which often spends nearly as much thinking-token quota as `Carbon high`. |
| **Free / Plus / Pro Trial / Quota-Conservation Mode** | `--model-family gemini-helium` | Forces every role onto Helium (`plan=high`, `exec=high`, `repair=high`, `checkpoint=medium`, `review=medium`/`xhigh`). Note: `gemini-4-carbon` does not support `xhigh`, so keep `review` at `high` or `medium` when overriding `--model-family gemini-4-carbon`. |

```bash
# High-risk security / RLS / database phase review (maximum Carbon depth + extended timeout)
npm run conductor:auto -- --review-model gemini-4-carbon-high --timeout 45m

# Fast / quota-lean UI or tooling phase review
npm run conductor:auto -- --review-model gemini-4-neon-high

# Force all roles onto Helium (all-plan / maximum quota conservation)
CONDUCTOR_MODEL_FAMILY=gemini-helium npm run conductor:auto -- --dry-run
```

---

## 6. `[exempt: docs]` Tier 1 & Gate 2 Fast-Path

Tasks tagged `[exempt: docs]` in `plan.md` follow a streamlined fast-path that avoids redundant planning and code-review turns:

1. **Tier 1 Skip (`should_skip_tier1_plan`):** Skips generating `phase-<N>-task-<M>-plan.md` unless `--force-plan` is passed.
2. **Direct-Execution Blueprint Inlining:** When no on-disk task plan exists for an `[exempt: docs]` or `--skip-plan` task, `orchestrator` invokes `templates.generate_turn_prompt(..., skip_plan=True)` in-process. `build_exec_prompt()` references `plan.md` and `spec.md` directly as authoritative and inlines the task description and subtasks into `1. Scope & Blueprint:`.
3. **Tier 2 Verification:** `verify_exempt_task("docs", ...)` runs `git diff --name-only <base> HEAD` and verifies that at least one file changed, every modified file is `.md`/`.markdown`, and every file is non-empty (no `--allow-empty` commit fallback is permitted for docs tasks).
4. **Gate 1 Docs-Only Fallback:** When all active (non-checkpoint, non-skipped) tasks in a phase are `[exempt: docs]`, `collect_phase_checkpoint_context()` defaults the phase verification commands to `["git diff --name-only"]`.
5. **Gate 2 Skip (`is_docs_only_phase` / `should_skip_gate2_review`):** When all active tasks in a phase are `[exempt: docs]`, Gate 2 `/conductor:review` is automatically skipped at the phase boundary unless `--force-review` is specified.
