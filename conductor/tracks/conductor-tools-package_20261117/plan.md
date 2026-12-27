# Implementation Plan: Portable `conductor-tools` Package & `RepoProfile` Seam (Issue #110)

## Phase 1: Package Scaffolding, Core Models & `RepoProfile` Seam [checkpoint: e21660ef]
- [x] Task: Scaffold `scripts/conductor-tools/pyproject.toml` and `conductor_tools/__init__.py` package skeleton (`requires-python >= 3.11`, zero dependencies, console scripts `conductor-prompt` and `conductor-auto`) [exempt: infra] [commit: eb76c831]
    - [x] Create `scripts/conductor-tools/pyproject.toml` with `setuptools.build_meta`, `requires-python = ">=3.11"`, zero runtime dependencies, and `[project.scripts]` entries
    - [x] Create `scripts/conductor-tools/conductor_tools/__init__.py` and `scripts/conductor-tools/tests/__init__.py`
- [x] Task: Write failing unit tests for `models.py` and `profile.py` (TDD Red phase) [commit: dcd7d4b1]
    - [x] Create `scripts/conductor-tools/tests/test_models.py` testing frozen `slots=True` dataclasses (`PromptMode`, `TaskInfo`, `PhaseInfo`, `TrackPlan`, `TaskBlueprint`, `PhaseCheckpointContext`, `VerificationStrategy`, `TurnStreamConfig`, `ReviewResult`) and `ConductorError` exception hierarchy (`PlanInvariantError`, `ProcessExecutionError`, `SupervisorInvariantError`, `GitTreeDirtyError`)
    - [x] Create `scripts/conductor-tools/tests/test_profile.py` testing generic built-in `RepoProfile` defaults (zero Finger Lakes paths, generic `PathRules`, `docs`/`infra`/`scripts` exempt rules, generic verification tokens), `load_repo_profile` `tomllib` parsing, replace-on-key merging, and strict schema validation raising `ConductorError` on unknown sections/keys or invalid types
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_models.py"` and `test_profile.py` and confirm expected failures
- [x] Task: Implement `models.py`, `profile.py`, and Finger Lakes `conductor/profile.toml` (TDD Green phase) [commit: f4b3876b]
    - [x] Implement `scripts/conductor-tools/conductor_tools/models.py` with frozen `slots=True` dataclasses and exception hierarchy
    - [x] Implement `scripts/conductor-tools/conductor_tools/profile.py` with generic built-in defaults, `tomllib` loader, replace-on-key merging, and strict validation
    - [x] Author `conductor/profile.toml` capturing Finger Lakes suites (`integration`, `unit`, `e2e`, `edge_functions`, `python_agent`), domain rules (`ui`, `database`, `backend_tooling`), exempt rules (`ui`, `styling`, `infra`, `scripts`, `types`, `docs`), paths, supervisor (`static_analysis_prefixes`, `default_test_cmd`, `full_suite_keywords`), safety patterns, and model defaults
    - [x] Run `test_models.py` and `test_profile.py` and confirm all Phase 1 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 1: Package Scaffolding, Core Models & RepoProfile Seam' (Protocol in workflow.md) [commit: e21660ef]

### Phase: Review Fixes
- [x] Task: Apply Phase 1 review remediations (`conductor/profile.toml` Red static-analysis parity, positive/finite supervisor timing validation, duplicate `[exempt]` and non-empty string checks) [commit: f680bd45]

## Phase 2: Markdown Parser & Git Workspace Adapter [checkpoint: 0b801cb9]
- [x] Task: Write failing unit tests for `parser.py` (TDD Red phase) [commit: 57650acc]
    - [x] Create `scripts/conductor-tools/tests/test_parser.py` testing `tracks.md` registry parsing, `plan.md` `PhaseInfo`/`TaskInfo` parsing (`Review Fixes`, `[exempt: <category>]`, `[-]` skipped, SHAs, without `.to_dict()` bridges), `TaskBlueprint` separation of `target_files` vs `referenced_test_files` via `PathRules`, full backtick command extraction (`=` / flags / `&&`), post-exec commit extraction, and `phase-N-review.md` severity parsing
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_parser.py"` and confirm expected failures
- [x] Task: Implement `parser.py` (TDD Green phase) [commit: a5c3bccb]
    - [x] Implement `scripts/conductor-tools/conductor_tools/parser.py` absorbing `plan_parser.py` without `.to_dict()` bridges and separating `TaskBlueprint.target_files` / `referenced_test_files` via `PathRules`
    - [x] Run `test_parser.py` and confirm all tests pass
- [x] Task: Write failing unit tests for `git_scope.py` (TDD Red phase) [commit: bdcfe3fd]
    - [x] Create `scripts/conductor-tools/tests/test_git_scope.py` testing `resolve_repo_root` (`-C`/`--repo-root` fast-fail when invalid/missing `conductor/`, `cwd` walk stopping at `.git` boundaries, script-path fallback only when `cwd` is outside any `.git` repo), track root discovery, baseline/end SHA resolution, git diff/status helpers, commit/notes auditing, and `copy_to_clipboard` (`stdout=DEVNULL` + timeout)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_git_scope.py"` and confirm expected failures
- [x] Task: Implement `git_scope.py` (TDD Green phase) [commit: 77c14fe2]
    - [x] Implement `scripts/conductor-tools/conductor_tools/git_scope.py` with git-boundary-guarded `resolve_repo_root`, git inspection/audit adapters, and `copy_to_clipboard` (`stdout=DEVNULL` + timeout)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 2 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 2: Markdown Parser & Git Workspace Adapter' (Protocol in workflow.md) [commit: 0b801cb9]

### Phase: Review Fixes
- [x] Task: Apply Phase 2 review remediations (split subtask backtick spans in `parser.py`, empty root guard / `OSError` wrapping / post-resolution baseline check in `git_scope.py`) [commit: fa9434f7]

## Phase 3: Single-Pass Verification Strategy Engine [checkpoint: 1a4aa2ab]
- [x] Task: Write failing unit tests for `strategy.py` (TDD Red phase) [commit: f3e7a05f]
    - [x] Create `scripts/conductor-tools/tests/test_strategy.py` testing unified `classify_task_mode()` (including `startswith("test(")`), fast-fail `ConductorError` on undeclared `[exempt: <category>]`, Red-mode stripping of `[supervisor].static_analysis_prefixes` (including env-prefixed static-analysis commands and excluding static-analysis `explicit_subtask_cmds` in Red mode), ordered all-matching `[[suites]]` loop with `shlex.quote`-escaped `{files}`, `[type_check].extensions` gating, `full_suite_keywords` handling, single-pass `VerificationStrategy` inference, `PhaseCheckpointContext` collection (excluding `referenced_test_files`), quote-aware `&&` splitting, leading `cd <subdir>` / env-prefix-stripped `safety` and idempotency filtering (preserving `cd <subdir>` + `KEY=VALUE` while blocking env-prefixed `cd`, env-prefixed mutations, and dangling `cd`-only chains), and shared `parse_verification_commands()` (`KEY=VALUE` `env=` extraction, blocked `LD_*`/`DYLD_*`/`BASH_ENV`/`ENV`/`PYTHONINSPECT`, repo-bounded `cd <dir>`, and rejection of unquoted newlines/pipes/redirections/`;`/`||`/env-prefixed `export`/subshells/bare `VAR=val`/unbalanced quotes)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_strategy.py"` and confirm expected failures
- [x] Task: Implement `strategy.py` (TDD Green phase) [commit: f6e91211]
    - [x] Implement `scripts/conductor-tools/conductor_tools/strategy.py` with unified classification, fail-fast undeclared exempt handling, Red static-analysis stripping, data-driven `[[suites]]` loop, `[type_check]` extension gating, single-pass `VerificationStrategy` computation, and shared quote-aware `parse_verification_commands()` / `cd` + env-prefix filtering (and drop redundant `"TEST_TYPE="` from `conductor/profile.toml` `[safety].command_prefixes`)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 3 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 3: Single-Pass Verification Strategy Engine' (Protocol in workflow.md) [commit: 1a4aa2ab]

### Phase: Review Fixes
- [x] Task: Apply Phase 3 review remediations (strip Red-mode chained subtask static analysis via `strip_static_analysis_segments`, clean `[exempt]`/SHA on `mode_override` commit messages, check `&&` segments in `_should_append_type_check`, infer repo root when `cwd=None`) [commit: 98e3c6e5]

## Phase 4: Prompt Templates & `conductor-prompt` CLI [checkpoint: cd652a44]
- [x] Task: Write failing unit tests for `templates.py` (TDD Red phase) [commit: 84751aa8]
    - [x] Create `scripts/conductor-tools/tests/test_templates.py` testing Plan (including verification-command shell constraints in `Execution Verification Protocol`), Red, Green, Exempt, Checkpoint (interactive & `--unattended`), Recovery, and Gate 2 Review prompt rendering (`build_review_prompt`) driven by `RepoProfile`, plus `generate_turn_prompt()` in-process helper and removal of composite TDD branch
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_templates.py"` and confirm expected failures
- [x] Task: Implement `templates.py` (TDD Green phase) [commit: c43bbdcc]
    - [x] Implement `scripts/conductor-tools/conductor_tools/templates.py` with pure Python prompt builders (including `build_review_prompt` and Tier 1 verification command formatting rules) driven by `RepoProfile` and in-process `generate_turn_prompt()`
    - [x] Run `test_templates.py` and confirm all tests pass
- [x] Task: Write failing unit tests for `prompt_cli.py` (TDD Red phase) [commit: c76d3b9d]
    - [x] Create `scripts/conductor-tools/tests/test_prompt_cli.py` testing `conductor-prompt` CLI flags (`-C`/`--repo-root`, `--plan`, `--exec`, `--checkpoint`, `--unattended`, `--recovery`, `--review` with optional `[track] [phase]` and `--report-path`, `--copy`), explicit `--red`/`--green` overrides (warning on `[exempt]`, error on checkpoint), rejection of removed `--full` flag, single-pass strategy execution, and synthetic-repo execution without `conductor/profile.toml`
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_prompt_cli.py"` and confirm expected failures
- [x] Task: Implement `prompt_cli.py` (TDD Green phase) [commit: a63b94d6]
    - [x] Implement `scripts/conductor-tools/conductor_tools/prompt_cli.py` supporting `-C`/`--repo-root`, `--review`, mode overrides, and all prompt modes (without `--full`)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 4 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 4: Prompt Templates & conductor-prompt CLI' (Protocol in workflow.md) [commit: cd652a44]

## Phase 5: Streaming Telemetry, Subprocess Adapter & Model Matrix [checkpoint: 9a94674a]
- [x] Task: Write failing unit tests for `streaming.py` (TDD Red phase) [commit: cc5a557a]
    - [x] Create `scripts/conductor-tools/tests/test_streaming.py` testing `DualLogger`, `_StreamJsonTracker`, `_TurnOutputSink`, NDJSON `conversation_id` extraction, and brain directory snapshotting with `CONDUCTOR_BRAIN_DIR` override (reusing `models.TurnStreamConfig` without redeclaring models)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_streaming.py"` and confirm expected failures
- [x] Task: Implement `streaming.py` (TDD Green phase) [commit: 5c8d9a1a]
    - [x] Implement `scripts/conductor-tools/conductor_tools/streaming.py` with configurable `brain_dir`, importing `TurnStreamConfig` from `conductor_tools.models` and keeping the module focused strictly on dual-stream logging, NDJSON event tracking, and brain snapshotting
    - [x] Run `test_streaming.py` and confirm all tests pass
- [x] Task: Write failing unit tests for `process.py` (TDD Red phase) [commit: 6e2af837]
    - [x] Create `scripts/conductor-tools/tests/test_process.py` testing `build_agy_command` flag ordering, `run_agy_turn`, `_drain_stdout_select`, removal of dead `proc.stdin.write` path, process-group SIGTERM/SIGKILL termination, `parse_timeout`, `format_resume_command`, and 4-tier `resolve_model_config` (`--<role>-model` > `CONDUCTOR_<ROLE>_MODEL` > `--model-family`/`CONDUCTOR_MODEL_FAMILY` + `efforts` > `profile.models`)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_process.py"` and confirm expected failures
- [x] Task: Implement `process.py` (TDD Green phase) [commit: ecc7c8fc]
    - [x] Implement `scripts/conductor-tools/conductor_tools/process.py` without dead `proc.stdin.write` code and with 4-tier `resolve_model_config`, delegating all stream/NDJSON tracking to `conductor_tools.streaming` with zero duplicated stream-decoding logic
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 5 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 5: Streaming Telemetry, Subprocess Adapter & Model Matrix' (Protocol in workflow.md) [commit: 9a94674a]

### Phase: Review Fixes
- [x] Task: Apply Phase 5 review remediations (reap SIGKILLed children and close non-streaming pipes on abort, split NDJSON strictly on LF in `_drain_stdout_select`, join `stderr_thread` in `finally`, wrap `Popen` `OSError` in `ProcessExecutionError`, quiet timeout test stdout) [commit: 77aa2901]

## Phase 6: Post-Turn Supervisor Verification Gates [checkpoint: 2dbabfd8]
- [x] Task: Write failing unit tests for `supervisor.py` (TDD Red phase) [commit: 62c422dd]
    - [x] Create `scripts/conductor-tools/tests/test_supervisor.py` testing `check_plan_cache` and `assert_post_plan_invariants` (rejecting whitespace-only/empty blueprints via `parse_task_blueprint` and invalid verification command syntax via `strategy.parse_verification_commands(..., check_cd_exists=False)`), `parse_test_failure_markers` (including `RepoProfile.paths`-driven target-scoped `ModuleNotFoundError` / symbol-miss `ImportError: cannot import name ...` / `Cannot find module` / `TS2307` acceptance and `work_dir` dotted-package fallback vs rejection of untargeted/test-module imports and non-loader unittest `ERROR:` tracebacks), `verify_red_task` (including `ast.parse` syntax checks on changed `.py` test files and `expected_targets` extraction via `TaskBlueprint` + `RepoProfile.paths`), `verify_green_task`, `verify_exempt_task` (failing fast on undeclared exempt category), shared `strategy.parse_verification_commands(..., check_cd_exists=True)` execution (`KEY=VALUE` `env=` merging, repo-bounded `cd <dir>`, wrapping `(OSError, ValueError)` as `SupervisorInvariantError`), `revert_false_task_completion` (public cross-module helper replacing legacy `_revert_false_task_completion`), `verify_task_execution` driven by `RepoProfile` and in-process `strategy` (zero subprocess/importlib calls), and thin delegation smoke checks for `audit_git_commit_and_notes` / `verify_checkpoint_commit_and_notes` (without duplicating the 15+ git-audit failure-mode tests already in `test_git_scope.py`)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_supervisor.py"` and confirm expected failures
- [x] Task: Implement `supervisor.py` (TDD Green phase) [commit: 2f5e6e6c]
    - [x] Implement `scripts/conductor-tools/conductor_tools/supervisor.py` using `RepoProfile` (`RepoProfile.paths` for `expected_targets` / dotted-package fallback, zero hardcoded repo root dirs) and in-process `strategy` APIs; **delegate/re-export** `audit_git_commit_and_notes`, `verify_checkpoint_commit_and_notes`, `check_working_tree_cleanliness`, `normalize_repo_path`, `is_ephemeral_supervisor_path`, and `is_supervisor_log_path` from `conductor_tools.git_scope`, reuse `is_metadata_path` / `is_test_file` from `conductor_tools.parser`, and reuse `parse_verification_commands` / `is_static_analysis_cmd` / `is_type_check_cmd` from `conductor_tools.strategy` with zero duplicate git-audit or path-normalization implementations
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 6 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 6: Post-Turn Supervisor Verification Gates' (Protocol in workflow.md) [commit: 2dbabfd8]

### Phase: Review Fixes
- [x] Task: Apply Phase 6 review remediations (gate `verify_task_execution` type-check by `[type_check].extensions` with single blueprint parse, include command `stderr`/`stdout` in `_run_checked_command` errors, prune vendor/VCS dirs in `_is_expected_red_target_module`, pass `test_cmds` cleanly to `verify_green_task` + guard checkpoints, phase-scope `revert_false_task_completion` with all SHA formats, restore `re.IGNORECASE` failure markers) [commit: 311de0d7]

## Phase 7: Turn Orchestrator & `conductor-auto` CLI [checkpoint: b3ad5c64]
- [x] Task: Write failing unit tests for `orchestrator.py` (TDD Red phase) [commit: 22e7023a]
    - [x] Create `scripts/conductor-tools/tests/test_orchestrator.py` testing `dispatch_tier1_planning`, `dispatch_tier2_execution` (including 1 bounded `--auto-recover` verification repair turn logging to `logs/phase-<P>-task-<T>-repair.log` with `PromptMode.RECOVERY` context, post-repair `check_working_tree_cleanliness`, `ProcessExecutionError` propagation without `[x]` revert on non-zero repair exit, and calling `supervisor.revert_false_task_completion` on persistent `SupervisorInvariantError`), `dispatch_recovery_turn`, `dispatch_verification_repair_turn`, `dispatch_gate1_checkpoint`, `dispatch_gate2_review`, and skip-gate predicates via in-process `templates.generate_turn_prompt()`
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_orchestrator.py"` and confirm expected failures
- [x] Task: Implement `orchestrator.py` (TDD Green phase) [commit: 27fff200]
    - [x] Implement `scripts/conductor-tools/conductor_tools/orchestrator.py` using in-process `templates.generate_turn_prompt()`, `process.run_agy_turn()`, `supervisor`, and `git_scope` (including bounded verification repair, post-repair cleanliness check, and `supervisor.revert_false_task_completion` rollback) with zero inline prompt templates or duplicated git/verification logic
    - [x] Run `test_orchestrator.py` and confirm all tests pass
- [x] Task: Write failing unit tests for `auto_cli.py` (TDD Red phase) [commit: 8a055fee]
    - [x] Create `scripts/conductor-tools/tests/test_auto_cli.py` testing `conductor-auto` CLI flags (`-C`/`--repo-root`, `--dry-run`, `--force-plan`, `--skip-plan`, `--timeout`, `--heartbeat`, `--no-review`, `--force-review`, `--review-only`, `--auto-recover`, `--brain-dir`, model flags), erroring cleanly on `--task <checkpoint_num>`, and synthetic-repo `--dry-run` without `conductor/profile.toml` (verifying 1:1 behavioral parity across all 179 legacy test methods from `test_conductor_auto.py` / `test_generate_prompt.py`)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_auto_cli.py"` and confirm expected failures
- [x] Task: Implement `auto_cli.py` (TDD Green phase) [commit: a1d39a24]
    - [x] Implement `scripts/conductor-tools/conductor_tools/auto_cli.py` with `-C`/`--repo-root`, `--brain-dir`, non-zero error on `--task <checkpoint_num>`, and full CLI parity (without `--unattended`), delegating turn execution to `orchestrator`, model config to `process.resolve_model_config`, and workspace/track resolution to `git_scope` / `parser` 
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` and confirm all Phase 7 tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 7: Turn Orchestrator & conductor-auto CLI' (Protocol in workflow.md) [commit: b3ad5c64]

### Phase: Review Fixes
- [x] Task: Apply Phase 7 review remediations (preserve direct/shadowed track paths in `auto_cli.py`, guard `dispatch_gate2_review` against stale append-log `conversation_id` via `start_offset`, forward `profile.models.default_brain_dir`, route repair notice via `DualLogger` and quiet test stderr) [commit: 818260a1]

## Phase 8: Module Compaction, Seam Deepening & Helper Deduplication [checkpoint: 7675a235]
- [x] Task: Compact `profile.py` with table-driven TOML section loaders to eliminate vertical ternary boilerplate (TDD Green phase) [commit: 0eb2f874]
    - [x] Refactor `scripts/conductor-tools/conductor_tools/profile.py` by replacing the repetitive per-field `if "key" in raw else defaults.key` ternary blocks across `_parse_planning`, `_parse_type_check`, `_parse_suites`, `_parse_domains`, `_parse_exempt`, `_parse_paths`, `_parse_supervisor`, `_parse_safety`, and `_parse_models` with table-driven field-extraction helpers (preserving 100% public interface, readable formatting/type annotations, and validation error parity)
    - [x] Run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools -p "test_profile.py"` and confirm all tests pass
- [x] Task: Extract internal `_shell_cmd.py` seam from `strategy.py` to separate shell command parsing from strategy inference (TDD Green phase) [commit: b0d52afd]
    - [x] Extract `ParsedCommand`, `ENV_ASSIGNMENT_RE`, `BLOCKED_ENV_VARS`, `split_unquoted_and_chains`, `has_leading_env_assignment`, `strip_leading_env_assignments`, `is_cd_segment`, `strip_trailing_cd_segments`, `parse_verification_commands`, `is_executable_subtask_cmd`, `filter_idempotent_verification_cmd`, `is_static_analysis_cmd`, `strip_static_analysis_segments`, and `is_type_check_cmd` into `scripts/conductor-tools/conductor_tools/_shell_cmd.py` and re-export them in `strategy.py` (`__all__`), leaving `strategy.py` focused solely on task classification, verification strategy inference, and checkpoint context collection while keeping all existing `conductor_tools.strategy` imports backwards-compatible
    - [x] Add direct seam import assertions in `scripts/conductor-tools/tests/test_strategy.py` and run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` to confirm all tests pass
- [x] Task: Deduplicate shared path normalization, task-annotation stripping, and repo-root inference helpers across `parser.py`, `git_scope.py`, `strategy.py`, and `templates.py` (TDD Green phase) [commit: 4acf42ea]
    - [x] Consolidate duplicate path normalization (`parser._normalize_path` and `git_scope.normalize_repo_path`), task-description tag/SHA stripping (`parser` inline regexes and `strategy._strip_exempt_and_sha` into `parser.strip_task_annotations`), and track-to-repo-root ancestor inference (`strategy._default_work_dir` and `templates._infer_repo_root` into `git_scope.infer_repo_root_from_track`), updating callers in `parser.py`, `git_scope.py`, `strategy.py`, and `templates.py`
    - [x] Add unit test assertions in `test_parser.py` and `test_git_scope.py` for `strip_task_annotations` and `infer_repo_root_from_track`, and run `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools` to confirm all tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 8: Module Compaction, Seam Deepening & Helper Deduplication' (Protocol in workflow.md) [commit: 7675a235]

## Phase 9: Python-3.6-Safe CLI Shims, `plan_parser.py` Removal & Integration Smoke Suites [checkpoint: e56f79a8]
- [x] Task: Write failing repo integration smoke tests in `scripts/__tests__/test_generate_prompt.py` and `scripts/__tests__/test_conductor_auto.py` (TDD Red phase) [commit: a55b97ea]
    - [x] Refactor `scripts/__tests__/test_generate_prompt.py` into a concise repo integration smoke suite testing Python 3.6.8 `os.execvp` shim re-exec, CLI flags/output against live `conductor/profile.toml`, and rejection of `--full`
    - [x] Refactor `scripts/__tests__/test_conductor_auto.py` into a concise repo integration smoke suite testing Python 3.6.8 `os.execvp` shim re-exec, `--dry-run` / CLI contract against live `conductor/profile.toml`, `TestAgyCliContract` (host `agy` check), and removal of `scripts/agent/plan_parser.py` and `scripts/agent/shell_cmd_parser.py`
    - [x] Confirm smoke tests fail against legacy monolithic scripts before shim replacement
- [x] Task: Convert `generate-prompt.py` & `conductor-auto.py` to Python-3.6-safe shims and delete `plan_parser.py` (TDD Green phase) [commit: b702d191]
    - [x] Replace `scripts/agent/generate-prompt.py` with a thin Python-3.6-safe executable shim (`os.execvp` to `python3.12`/`python3.11`, bootstrapping `scripts/conductor-tools` onto `sys.path`, calling `conductor_tools.prompt_cli:main`, no `_ShimModuleProxy`)
    - [x] Replace `scripts/agent/conductor-auto.py` with a thin Python-3.6-safe executable shim (`os.execvp` to `python3.12`/`python3.11`, bootstrapping `scripts/conductor-tools` onto `sys.path`, calling `conductor_tools.auto_cli:main`, no `_ShimModuleProxy`)
    - [x] Delete `scripts/agent/plan_parser.py` and `scripts/agent/shell_cmd_parser.py`
    - [x] Verify both `python3` (3.6.8 re-exec) and `python3.12` CLI invocations and run integration smoke tests
- [x] Task: Update `package.json` scripts (`conductor:prompt`, `conductor:auto`, `test:conductor-tools`, `test:agent:all`) [exempt: infra] [commit: 121c8971]
    - [x] Keep `"conductor:prompt": "python3 scripts/agent/generate-prompt.py"`, add `"conductor:auto": "python3 scripts/agent/conductor-auto.py"` and `"test:conductor-tools": "python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools"`, and include `test:conductor-tools` in `test:agent:all`
    - [x] Run `npm run test:agent:all` and confirm all portable, integration smoke, and `agent-resolve` tests pass
- [x] Task: Conductor - User Manual Verification 'Phase 9: Python-3.6-Safe CLI Shims, plan_parser.py Removal & Integration Smoke Suites' (Protocol in workflow.md) [commit: e56f79a8]

## Phase 10: Documentation Synchronization [checkpoint: e9388813]
- [x] Task: Create `scripts/conductor-tools/README.md` with CLI guide, `conductor/profile.toml` schema reference, canonical glossary, and design rationale [exempt: docs] [commit: 89ad3146]
    - [x] Document `conductor-prompt` and `conductor-auto` CLI usage, `-C`/`--repo-root`, `--review`, `CONDUCTOR_BRAIN_DIR`/`--brain-dir`, and standalone installation (`pipx`/`uv tool`)
    - [x] Document all 9 `conductor/profile.toml` sections (replace-on-key merge rules & strict validation), canonical tooling glossary, and pre-computation/zero-amnesia design rationale
- [x] Task: Synchronize existing project documentation and remove stale `plan_parser.py` / `--full` references [exempt: docs] [commit: 6c9b83f2]
    - [x] Update `scripts/README.md`, `docs/agents/conductor-auto.md`, `conductor/workflow.md`, and `conductor/docs/implement-prompt.md`
    - [x] Update `scripts/agent/CHANGELOG.md` under `## [Unreleased]`
    - [x] Verify zero stale references to `plan_parser.py` or `--full` across docs and confirm root `CONTEXT.md` is untouched
- [x] Task: Conductor - User Manual Verification 'Phase 10: Documentation Synchronization' (Protocol in workflow.md) [commit: e9388813]

### Phase: Review Fixes
- [x] Task: Apply Phase 9-10 review suggestions (fix `review_severity_pattern` pipe character in `scripts/conductor-tools/README.md`, update Section 6 in-process prompt call in `docs/agents/conductor-auto.md`, clarify `--review` label in `conductor/docs/implement-prompt.md`, add `streaming` to `scripts/README.md`) [commit: 8925c006]
- [x] Task: Apply review suggestions bc1c375
