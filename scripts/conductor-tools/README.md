# conductor-tools

Portable, zero-dependency Python package providing the Conductor prompt generator (`conductor-prompt`) and autonomous multi-task execution supervisor (`conductor-auto`).

## Package Overview

| Property | Value |
| --- | --- |
| Distribution | `conductor-tools` (`0.1.0`) |
| Build backend | `setuptools.build_meta` (`setuptools>=61.0`) |
| Python requirement | `>=3.11` (uses stdlib `tomllib`, `enum.StrEnum`, `slots=True` dataclasses) |
| Runtime dependencies | None (stdlib only) |
| Console scripts | `conductor-prompt`, `conductor-auto` |

```text
scripts/conductor-tools/
├── pyproject.toml
├── README.md
├── conductor_tools/
│   ├── __init__.py
│   ├── models.py
│   ├── profile.py
│   ├── parser.py
│   ├── git_scope.py
│   ├── _shell_cmd.py
│   ├── strategy.py
│   ├── templates.py
│   ├── streaming.py
│   ├── process.py
│   ├── supervisor.py
│   ├── orchestrator.py
│   ├── prompt_cli.py
│   └── auto_cli.py
└── tests/
```

---

## Installation & Invocation

### Standalone Installation

Install into an isolated environment with `pipx` or `uv tool`, or editable for local development:

```bash
# Isolated install via pipx
pipx install ./scripts/conductor-tools

# Isolated install via uv tool
uv tool install ./scripts/conductor-tools

# Editable development install
pip install -e ./scripts/conductor-tools
```

After installation, both `conductor-prompt` and `conductor-auto` are available directly on `PATH` and can target any repository containing a `conductor/` directory.

### Repository Shims (RHEL 8 / Python 3.6.8 Compatibility)

In repositories whose default `python3` is older than 3.11 (such as RHEL 8 Python 3.6.8), thin shims in `scripts/agent/` bootstrap the package:

- `scripts/agent/generate-prompt.py` (`npm run conductor:prompt`) -> `conductor_tools.prompt_cli:main`
- `scripts/agent/conductor-auto.py` (`npm run conductor:auto`) -> `conductor_tools.auto_cli:main`

When invoked under Python `< 3.11`, each shim locates `python3.12` or `python3.11` and re-execs via `os.execvp` (guarded by `CONDUCTOR_TOOLS_REEXEC_ATTEMPTED=1`). It then prepends `scripts/conductor-tools` to `sys.path` and calls the package entrypoint.

### `package.json` Script Aliases

| Script | Command |
| --- | --- |
| `npm run conductor:prompt` | `python3 scripts/agent/generate-prompt.py` |
| `npm run conductor:auto` | `python3 scripts/agent/conductor-auto.py` |
| `npm run test:conductor-tools` | `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` |
| `npm run test:agent:all` | Runs `test:conductor-tools`, `scripts/__tests__` integration smoke tests, and `test:agent` |

---

## Repository Discovery

`git_scope.resolve_repo_root()` locates the target repository root containing `conductor/` using a strict 3-step, `.git`-boundary-guarded lookup:

1. **Explicit `-C` / `--repo-root <dir>`:** Must exist and contain `conductor/`. Fails fast with `ConductorError` if missing or invalid.
2. **Ancestor walk from `Path.cwd()`:** Walks upward looking for `conductor/`, stopping immediately if a `.git` boundary is crossed without finding `conductor/`.
3. **Script-path fallback:** Only when `Path.cwd()` is **not** inside any `.git` repository (for example, invocations from `$HOME` or `/tmp`), walks upward from the invoked script path. Never crosses from one git repository into another.

Raises `ConductorError` if no valid `conductor/` root is found.

---

## CLI Reference

### `conductor-prompt` (`conductor_tools.prompt_cli:main`)

Generates token-efficient Tier 1 planning, Tier 2 execution, Gate 1 checkpoint, recovery, and Gate 2 review prompts.

```text
conductor-prompt [options] [args...]
```

**Positional arguments:** `[track] [phase] [task]` or `[phase] [task]`, or `[track] [phase]` under `--review`.

| Flag | Description |
| --- | --- |
| `-C`, `--repo-root <dir>` | Repository root containing `conductor/` (defaults to cwd discovery) |
| `-t`, `--track <name>` | Track name override |
| `-p`, `--phase <int>` | Phase number |
| `-k`, `--task <int>` | Task number |
| `--plan-only`, `--plan` | Emit only the Tier 1 Plan prompt |
| `--exec-only`, `--exec` | Emit only the Tier 2 Implementation prompt |
| `-c`, `--copy` | Copy emitted prompt to clipboard (`stdout=DEVNULL`, 5s timeout) |
| `--copy-plan` | Copy the Plan prompt to clipboard |
| `--copy-exec` | Copy the Exec prompt to clipboard |
| `-r`, `--recovery` | Generate recovery prompt for uncommitted work |
| `-u`, `--unattended` | Generate unattended checkpoint prompt without interactive modal pauses |
| `--skip-plan` | Generate direct execution prompt without requiring a Tier 1 blueprint |
| `--report-path <path>` | Output report path for `--review` mode (defaults to `<track_dir>/phase-<phase>-review.md`) |

**Mutually exclusive mode overrides:**

| Flag | Description |
| --- | --- |
| `--red` | Force Red-phase prompt (warns on `stderr` for `[exempt]` tasks; errors on checkpoint tasks) |
| `--green` | Force Green-phase prompt (warns on `stderr` for `[exempt]` tasks; errors on checkpoint tasks) |
| `--checkpoint` | Select the phase's User Manual Verification checkpoint task |
| `--review` | Generate Gate 2 phase review prompt |

> **Note:** The deprecated `--full` composite TDD flag has been removed and is rejected by `argparse`.

**Examples:**

```bash
conductor-prompt                         # Auto-detect track & next pending task
conductor-prompt 3 1 --plan              # Output only Phase 3 Task 1 Plan prompt
conductor-prompt 3 1 --exec --copy       # Copy Phase 3 Task 1 Exec prompt
conductor-prompt --checkpoint -u         # Unattended Gate 1 checkpoint prompt
conductor-prompt --review                # Gate 2 review prompt for active phase
conductor-prompt -C /path/to/repo -r     # Recovery prompt for another repo
```

---

### `conductor-auto` (`conductor_tools.auto_cli:main`)

Autonomous multi-task supervisor that dispatches Tier 1 planning, Tier 2 execution, Gate 1 checkpoint verification, and Gate 2 review turns with strict post-turn invariants.

```text
conductor-auto [options] [track]
```

**Positional argument:** Optional `track` name or path (defaults to the active track in `conductor/tracks.md`).

| Flag | Description |
| --- | --- |
| `-C`, `--repo-root <dir>` | Repository root containing `conductor/` |
| `--brain-dir <dir>` | Override Antigravity brain directory (env: `CONDUCTOR_BRAIN_DIR`; default: `profile.models.default_brain_dir`, fallback `~/.gemini/antigravity-cli/brain`) |
| `--phase <int>` | Target phase number (`>= 1`) |
| `--task <int>` | Target single task number (`>= 1`). Stops before Gate 1/Gate 2. Raises non-zero `ConductorError` if targeting a checkpoint task—omit `--task` so Gate 1 runs at phase end |
| `--force-plan` | Force Tier 1 planning even when a cached blueprint exists or task is docs-exempt |
| `--skip-plan` | Skip Tier 1 planning and dispatch direct Tier 2 execution |
| `--auto-recover` | Enable bounded recovery/repair turns on dirty tree or verification failure |
| `--dry-run` | Preview planned dispatches without running turns or writing logs |
| `--timeout <duration>` | Per-turn timeout (e.g., `20m`, `120s`, `900`; default from `profile.supervisor.default_timeout_seconds`) |
| `--heartbeat <duration>` | Heartbeat interval (e.g., `15s`, `0` to disable; default from `profile.supervisor.default_heartbeat_interval`) |
| `--model-family <prefix>` | Override model family prefix for all roles (also overrides `[models.roles]`) |
| `--plan-model <model>` | Override Tier 1 planning model |
| `--exec-model <model>` | Override Tier 2 execution model |
| `--repair-model <model>` | Override bounded Tier 2 verification repair model |
| `--checkpoint-model <model>` | Override Gate 1 checkpoint model |
| `--review-model <model>` | Override Gate 2 review model |
| `--no-review` | Skip Gate 2 phase review after Gate 1 checkpoint |
| `--force-review` | Force Gate 2 review even on documentation-only phases |
| `--review-only` | Skip task execution and Gate 1 checkpoint; run only Gate 2 review |

> **Note:** `--unattended` is intentionally **not** exposed on `conductor-auto`; it exists only on `conductor-prompt`.

#### Model Resolution Precedence (`resolve_model_config`)

Each role (`plan`, `exec`, `repair`, `checkpoint`, `review`) resolves its model using 5-tier precedence:

1. `--<role>-model` CLI flag
2. `CONDUCTOR_<ROLE>_MODEL` environment variable
3. `--model-family` / `CONDUCTOR_MODEL_FAMILY` + `profile.models.efforts[role]` (overrides `[models.roles]`)
4. `profile.models.roles[role]` + `profile.models.efforts[role]`
5. `profile.models.family` + `profile.models.efforts[role]` (built-in universal fallback family: `"gemini-helium"`, efforts: `plan="high"`, `exec="high"`, `repair="high"`, `checkpoint="medium"`, `review="xhigh"`)

#### Model & Effort Selection Guide (Which Models to Use When)

`conductor-tools` defaults to **`gemini-helium`** across all roles so the package works out-of-the-box on every Antigravity plan tier (including Free, Google AI Plus, Pro trials, and Workspace Starter Quota). On paid plans (**Google AI Pro / Ultra**, **Team Standard / Premium**, **PAYG**, **Gemini Enterprise**), configure heterogeneous per-role families under `[models.roles]` in `conductor/profile.toml` to maximize accuracy per unit of unified Gemini quota:

| Role | Universal Default (All Plans) | Recommended Paid Heterogeneous Matrix | When to Override |
| --- | --- | --- | --- |
| `plan` *(Tier 1)* | `gemini-helium-high` | `gemini-4-neon-high` | Bump to `gemini-4-neon-xhigh` (`--plan-model`) for complex schema migrations, concurrency, or multi-module architecture. |
| `exec` *(Tier 2)* | `gemini-helium-high` | `gemini-helium-high` | Highest-volume role; Helium is ~2× faster than legacy Hydrogen with >40% fewer output tokens at half Neon's rate. |
| `repair` *(`--auto-recover`)* | `gemini-helium-high` | `gemini-4-neon-high` | Only runs when `exec` fails a supervisor gate; escalating to Neon avoids paying frontier cost on clean turns. |
| `checkpoint` *(Gate 1)* | `gemini-helium-medium` | `gemini-helium-medium` | Self-contained mechanical checklist; never spend Neon/Carbon quota here. |
| `review` *(Gate 2)* | `gemini-helium-xhigh` | `gemini-4-carbon-medium` | Carbon `medium` gives Carbon's stronger security/invariant auditing at only ~25–33% above Neon `high` while staying safely under `30m` timeouts. Override to `gemini-4-carbon-high` (with `--timeout 45m` for >2,000-line diffs) on security/RLS/DB/auth phases, or `gemini-4-neon-high` on fast UI/tooling phases. |

> **Legacy note:** `gemini-4-hydrogen` is superseded by `gemini-helium` at the same price tier and should not be used for new configurations. Note that `gemini-4-carbon` supports `low`, `medium`, and `high` (no `xhigh`).

**Examples:**

```bash
conductor-auto --dry-run                          # Preview active track plan
conductor-auto --phase 4 --task 2 --auto-recover  # Run single task with repair retry
conductor-auto --review-only                      # Run only Gate 2 review
conductor-auto -C /path/to/repo --timeout 25m     # Supervise an external repository
```

---

## Configuration: `conductor/profile.toml`

Repository-specific rules live in `conductor/profile.toml` under the discovered `repo_root`. When the file is absent, `load_repo_profile()` returns generic, repo-agnostic built-in `RepoProfile()` defaults.

### Merge Semantics

- **Replace-on-key:** Scalar and table fields override defaults. Lists and collection sections (`[[suites]]`, `[domains.*]`, `[exempt.*]`, `[paths].*`, `[safety].*`, `[supervisor].*`) **replace** the built-in default when declared.
- **Per-role dict merge exception:** `[models.roles]` and `[models.efforts]` merge per role key (`plan`, `exec`, `repair`, `checkpoint`, `review`) onto built-in defaults.

### Strict Validation

`load_repo_profile()` fails fast with `ConductorError` on:

- Unknown top-level sections or unknown keys within any section
- Missing required fields (`suites[].name`, `suites[].full_cmd`)
- Invalid types (including `bool` passed where `int` or `float` is expected)
- Empty strings where non-empty values are required
- Non-positive or non-finite values for supervisor timings (`default_timeout_seconds`, `default_heartbeat_interval`)
- Invalid regular expressions in `ephemeral_patterns`, `log_patterns`, `review_severity_pattern`, or `mutating_cmd_patterns`
- Duplicate `[exempt.<category>]` keys after lowercase normalization

### Schema Reference (All 9 Sections)

#### 1. `[planning]` (`PlanningProfile`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `tracks_dir` | `str` | `"conductor/tracks"` | Non-empty |
| `archive_dir` | `str` | `"conductor/archive"` | Non-empty |
| `tracks_registry` | `str` | `"conductor/tracks.md"` | Non-empty |
| `style_guide_guardrail` | `str \| None` | `None` | Optional guardrail text injected into prompts |
| `guardrail_extensions` | `list[str]` | `[]` | File extensions triggering the guardrail |

#### 2. `[type_check]` (`TypeCheckProfile`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `cmd` | `str \| None` | `None` | Type-check command |
| `extensions` | `list[str]` | `[]` | Gate execution when target/changed files match |
| `check_tokens` | `list[str]` | `["type-check", "check-types"]` | Tokens identifying type-check commands |

#### 3. `[[suites]]` (`tuple[SuiteConfig, ...]`, default `[]`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `name` | `str` | **required** | Non-empty suite identifier |
| `full_cmd` | `str` | **required** | Non-empty full-suite command |
| `targeted_cmd` | `str \| None` | `None` | Supports `{files}` substituted with `shlex.quote`-escaped paths |
| `path_prefixes` | `list[str]` | `[]` | Path prefixes matching this suite |
| `path_suffixes` | `list[str]` | `[]` | Path suffixes matching this suite |
| `exclude_suffixes` | `list[str]` | `[]` | Path suffixes excluded from this suite |
| `keywords` | `list[str]` | `[]` | Task keywords matching this suite |
| `include_in_full_suite` | `bool` | `false` | Include when a full regression sweep is requested |
| `is_python` | `bool` | `false` | Marks Python suites for AST/module handling |

#### 4. `[domains.<name>]` (`dict[str, DomainRule]`, default `{}`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `path_prefixes` | `list[str]` | `[]` | Path prefixes matching domain |
| `exact_paths` | `list[str]` | `[]` | Exact paths matching domain |
| `path_substrings` | `list[str]` | `[]` | Substrings matching domain |
| `keywords` | `list[str]` | `[]` | Task keywords matching domain |
| `fallback_cmds` | `list[str]` | `[]` | Fallback verification commands |
| `manual_verification_prompt` | `str \| None` | `None` | Custom checkpoint guidance |
| `priority` | `int` | `0` | Tie-break priority |

#### 5. `[exempt.<category>]` (`dict[str, ExemptRule]`)

Category keys are normalized to lowercase; duplicates after normalization raise `ConductorError`. Built-in defaults: `docs`, `infra`, `scripts`.

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `commands` | `list[str]` | `[]` | Verification commands for this exempt category |
| `commit_prefix` | `str` | `"chore"` | Non-empty Conventional Commit prefix |
| `instruction` | `str` | `""` | Prompt instruction line |
| `diff_extensions` | `list[str]` | `[]` | Optional allowed diff extensions |
| `require_non_empty_diff` | `bool` | `false` | Fail verification if diff is empty |

#### 6. `[paths]` (`PathRules`)

| Key | Type | Default |
| --- | --- | --- |
| `test_dirs` | `list[str]` | `["tests", "test", "__tests__"]` |
| `test_suffixes` | `list[str]` | `[".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx", "_test.py", "_test.go"]` |
| `test_prefixes` | `list[str]` | `["test_"]` |
| `metadata_prefixes` | `list[str]` | `["conductor/", ".conductor/", ".gemini/", ".claude/", ".agents/"]` |
| `code_prefixes` | `list[str]` | `["src/", "lib/", "scripts/", "tests/", "test/"]` |
| `code_extensions` | `list[str]` | `[".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".sql", ".css", ".html"]` |
| `manifest_files` | `list[str]` | `["pyproject.toml", "package.json", "tsconfig.json", "Cargo.toml", "go.mod"]` |
| `ephemeral_patterns` | `list[str]` | Regex matching `phase-N-task-M-plan.md`, `phase-N-review.md`, `logs/**` under `conductor/(tracks\|archive)/<track>/` |
| `log_patterns` | `list[str]` | Regex matching `logs/**` under `conductor/(tracks\|archive)/<track>/` |

#### 7. `[supervisor]` (`SupervisorProfile`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `static_analysis_prefixes` | `list[str]` | `["eslint", "tsc", "ruff", "mypy"]` | Stripped in Red mode |
| `default_test_cmd` | `str` | `"pytest"` | Non-empty |
| `full_suite_keywords` | `list[str]` | 8 built-in keywords (`"full automated"`, `"full test suite"`, `"full regression"`, `"regression test execution"`, `"regression verification"`, `"type verification"`, `"quality gates"`, `"repository-wide verification"`) | Triggers full-suite runs |
| `conventional_commit_types` | `list[str]` | `["feat", "fix", "test", "refactor", "perf", "style", "chore", "docs", "types", "conductor"]` | Allowed commit types |
| `required_note_fields` | `list[str]` | `["Task:", "Summary:", "Files:", "Rationale:"]` | Required git note headers |
| `review_severity_pattern` | `str` | `'^###\s+\[?(Critical\|High)(?:\]\|(?=$\|[\s:]))'` | Compilable regex for blocking findings |
| `default_timeout_seconds` | `float` | `1800.0` | Finite, `> 0` |
| `default_heartbeat_interval` | `float` | `30.0` | Finite, `> 0` |

#### 8. `[safety]` (`SafetyProfile`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `command_prefixes` | `list[str]` | `["npm ", "npx ", "node ", "pytest ", "python3", "python ", "cargo ", "go "]` | Allowed command prefixes |
| `allowed_verification_tokens` | `list[str]` | `["pytest", "python3 -m unittest", "python -m unittest", "npm test", "npm run test", "npm run lint", "npm run build", "cargo test", "go test"]` | Allowed verification tokens |
| `mutating_cmd_patterns` | `list[str]` | `[]` | Compilable regexes for blocked commands |
| `mutating_git_prefixes` | `list[str]` | `["git add", "git commit", "git notes", "git push", "git checkout", "git reset", "rm "]` | Blocked git/destructive prefixes |

#### 9. `[models]` (`ModelsProfile`)

| Key | Type | Default | Notes |
| --- | --- | --- | --- |
| `family` | `str` | `"gemini-helium"` | Non-empty fallback family for roles not listed in `[models.roles]` |
| `roles` | `dict[str, str]` | `{}` | Optional per-role family overrides (`plan`, `exec`, `repair`, `checkpoint`, `review`) |
| `efforts` | `dict[str, str]` | `{ plan = "high", exec = "high", repair = "high", checkpoint = "medium", review = "xhigh" }` | Merged per role key |
| `default_brain_dir` | `str` | `"~/.gemini/antigravity-cli/brain"` | Non-empty |

### Minimal Starter `conductor/profile.toml`

```toml
[type_check]
cmd = "mypy src/"
extensions = [".py"]

[[suites]]
name = "unit"
full_cmd = "pytest"
targeted_cmd = "pytest {files}"
path_prefixes = ["src/", "tests/"]
path_suffixes = [".py"]
include_in_full_suite = true
is_python = true

[exempt.docs]
commands = ["git diff --name-only"]
commit_prefix = "docs"
instruction = "- Verify documentation changes with git diff --name-only (Docs exempt task)."
diff_extensions = [".md", ".markdown"]
require_non_empty_diff = true
```

---

## Canonical Tooling Glossary

> **Domain boundary:** These definitions describe the `conductor-tools` automation layer only. A host repository's root `GLOSSARY.md` remains strictly scoped to its product domain.

- **`TrackPlan` / `PhaseInfo` / `TaskInfo`:** Frozen `slots=True` dataclasses produced by `parser.py` representing a parsed `plan.md`, its phases (including `Review Fixes`), and individual tasks (status, `[exempt: <category>]` tag, commit SHA, and subtasks).
- **`TaskBlueprint`:** Structured view of a Tier 1 `phase-N-task-M-plan.md` separating production `target_files` from `referenced_test_files` via `RepoProfile.paths`, alongside extracted verification commands and post-execution metadata.
- **`PhaseCheckpointContext`:** Aggregated context for a phase's Gate 1 checkpoint prompt, summarizing completed task changes, touched files (excluding `referenced_test_files`), and verification commands.
- **`PromptMode`:** `StrEnum` identifying prompt generation mode (`PLAN`, `RED`, `GREEN`, `EXEMPT`, `CHECKPOINT`, `RECOVERY`, `REVIEW`).
- **`RepoProfile`:** Immutable configuration aggregate loaded from `conductor/profile.toml` (or generic built-in defaults) that parameterizes all repository-specific behavior.
- **`VerificationStrategy`:** Single-pass output of `strategy.py` containing classified `PromptMode`, ordered verification commands, optional type-check command, commit prefix, and Red/Green rules.
- **`Supervisor Gate`:** Post-turn invariant verification enforced by `supervisor.py` before advancing to the next task or phase (clean working tree, commit/note audit, Red failure checks, Green/exempt command checks, Gate 1 checkpoint audit, Gate 2 review severity parsing).
- **`ConductorError` Hierarchy:** Base exception raised for recoverable CLI/configuration failures, with subclasses:
  - `PlanInvariantError` — Invalid track plan or Tier 1 blueprint structure/commands.
  - `ProcessExecutionError` — Subprocess launch failure, timeout, or non-zero agent turn exit.
  - `SupervisorInvariantError` — Failed post-turn verification, commit/note audit, or test purity check.
  - `GitTreeDirtyError` — Unexpected uncommitted changes left behind after a turn.

---

## Design Rationale

### Pre-Computation & Zero-Amnesia Workflow
Tier 1 (`PLAN`) produces a compact, exact blueprint (`phase-N-task-M-plan.md`) containing target paths, types/signatures, behavioral logic, and verification commands. Tier 2 (`RED`, `GREEN`, `EXEMPT`) executes in a fresh session seeded with that blueprint instead of re-reading the entire repository or carrying stale conversation history.

### Single-Pass Strategy & In-Process Seam
`strategy.classify_task_mode()` is the single source of truth for Red/Green/Exempt/Checkpoint classification (including `startswith("test(")`). Undeclared `[exempt: <category>]` categories fail fast in both `strategy.py` and `supervisor.py`. `VerificationStrategy` is computed once per CLI invocation, and `orchestrator.py` / `supervisor.py` call `templates` and `strategy` directly in-process—eliminating subprocess spawning and `importlib` dynamic loading.

### Ordered Multi-Suite & Extension-Gated Type-Checking
All matching `[[suites]]` run in declared order (deduplicated). `[type_check].cmd` runs only when `target_files` is empty or any target, referenced, or changed file matches `[type_check].extensions`.

### Red-Phase Purity & Target-Scoped Failure Verification
Red mode strips commands matching `[supervisor].static_analysis_prefixes` (including env-prefixed and chained segments). `verify_red_task` runs `ast.parse` on changed `.py` test files, rejects modifications to production files, and accepts `ModuleNotFoundError`, symbol-miss `ImportError`, and `TS2307` only when resolved against planned non-test `expected_targets` derived from `RepoProfile.paths`.

### Safe `shell=False` Verification Command Parsing
Shared `_shell_cmd.parse_verification_commands` parses unquoted `&&` chains, `KEY=VALUE` environment overrides (blocking loader-hijack variables `LD_*`, `DYLD_*`, `BASH_ENV`, `ENV`, `PYTHONINSPECT`), and repo-bounded `cd <dir>` segments. It rejects unquoted newlines, `;`, `|`, `||`, `>`, `<`, `&`, `$(...)`, backticks, `export`, bare `VAR=val`, and unbalanced quotes. Tier 1 planning validates with `check_cd_exists=False`; Tier 2 supervisor gates enforce `check_cd_exists=True`.

### Bounded `--auto-recover` & False-Completion Rollback
When `SupervisorInvariantError` occurs, `--auto-recover` dispatches at most one bounded repair turn (`logs/phase-<P>-task-<T>-repair.log`), re-checks working tree cleanliness, and re-verifies. If any `SupervisorInvariantError` persists (or `--auto-recover` is disabled), `supervisor.revert_false_task_completion` strips `[x]` and `[commit: <sha>]` from `plan.md` in a `conductor(plan): revert unverified completion ...` commit before halting.

---

## Architecture & Module Map

| Module | Responsibility |
| --- | --- |
| `conductor_tools/__init__.py` | Package marker and metadata export |
| `conductor_tools/models.py` | Frozen `slots=True` domain dataclasses, `PromptMode`, and `ConductorError` hierarchy |
| `conductor_tools/profile.py` | `RepoProfile` schema, generic defaults, and strict `tomllib` loader |
| `conductor_tools/parser.py` | `tracks.md`, `plan.md`, `TaskBlueprint`, and `phase-N-review.md` parsing |
| `conductor_tools/git_scope.py` | Boundary-guarded `resolve_repo_root`, git diff/commit/notes adapters, clipboard helper |
| `conductor_tools/_shell_cmd.py` | Safe `shell=False` verification command parsing, env/cd guards, static-analysis stripping |
| `conductor_tools/strategy.py` | Task classification, single-pass `VerificationStrategy` inference, checkpoint context |
| `conductor_tools/templates.py` | Pure-Python prompt builders and in-process `generate_turn_prompt()` helper |
| `conductor_tools/streaming.py` | `DualLogger`, NDJSON event tracking, and brain directory snapshotting |
| `conductor_tools/process.py` | `agy` subprocess runner, `--effort` support, timeout/process-group control, 5-tier `resolve_model_config` |
| `conductor_tools/supervisor.py` | Post-turn verification gates, Red/Green/Exempt checks, rollback helper |
| `conductor_tools/orchestrator.py` | Turn dispatch lifecycle (Tier 1, Tier 2, repair/recovery, Gate 1, Gate 2) |
| `conductor_tools/prompt_cli.py` | `conductor-prompt` argument parsing and routing |
| `conductor_tools/auto_cli.py` | `conductor-auto` argument parsing and phase execution loop |

---

## Development & Verification

Run the self-contained unit test suite (zero external dependencies):

```bash
python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools
```

Run the full agent tooling suite (portable unit tests, repo integration smoke tests, and `agent-resolve` tests):

```bash
npm run test:agent:all
```
