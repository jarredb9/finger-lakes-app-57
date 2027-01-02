# Implementation Plan: Harden `conductor-tools` Red Verification, Prompt Contract, Revert Baseline Recovery & Edge Suite Routing

**Specification Reference:** [spec.md](./spec.md)  
**Branch:** `fix/conductor-tools-verification-hardening`  

## Phase 1: Red-Phase Marker Parser, Target Normalization, Shared Bounded Excerpts & Red Diff Aggregation (Strict TDD) [checkpoint: 79e98ea8]

- [x] Task: Write failing unit tests for TS/Deno/ESM/Jest Red-phase markers, `file://` target normalization, shared bounded `stdout`+`stderr` excerpts, and Red diff aggregation (TDD Red phase) [commit: b3c8a49]
    - [x] Add tests in `scripts/conductor-tools/tests/test_supervisor.py` verifying `parse_test_failure_markers()` accepts target-scoped `TS2305` (both `tsc` `TS2305:` and Deno `TS2305 [ERROR]: Module '"file:///.../pkg/auth.ts"' has no exported member 'requireAuth'`), `TS2614`, and `TS2724` (omitting leading `Module`: `'"..."' has no exported member named '...'`) when the referenced module matches an expected Red target.
    - [x] Add tests verifying the all-occurrences fail-closed invariant: `parse_test_failure_markers()` rejects mixed output containing a valid target `TS2305` alongside a non-target `TS2305` or non-exempt `TS2345 [ERROR]:`, and rejects mixed output containing a target-scoped ESM missing-export `SyntaxError` alongside a genuine `SyntaxError: Unexpected token`.
    - [x] Add tests verifying `parse_test_failure_markers()` accepts target-scoped ESM/Deno `--no-check` `SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuth'` when every `SyntaxError` in the output is a target-scoped missing-export error.
    - [x] Add tests verifying `_normalize_module_token()` and `_is_expected_red_target_module()` strip `file://` URIs (with URL decoding), nested quote wrappers, and `work_dir` repo-root absolute prefixes.
    - [x] Add tests verifying `_ASSERTION_PATTERNS` and crash guards accept Deno durations (`(473µs)`, `(473us)`, `(<1ms)`, `(1.2s)`, `(1m2s)`), executed Jest test failures (`FAIL <path>` with `● <suite> › <test>` or `Tests: 1 failed`), and executed-test `TypeError: ... is not a function`, while rejecting Jest `Test suite failed to run` crashes even when `FAIL <path>` or `TypeError` appears.
    - [x] Add tests verifying the shared bounded combined `stdout`+`stderr` excerpt helper (40 lines / 2,000 chars) is included in both `verify_red_task()` (on marker failure) and `_run_checked_command()` / `verify_green_task()` (preserving `stdout` even when `stderr` contains non-empty warnings), and that `verify_red_task()` collects both test/marker failures (including unexpected exit `0`) and all production-diff / `.py` AST violations in a single `SupervisorInvariantError` while preserving exact single-violation text when only one issue occurs.
    - [x] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [x] Task: Implement Red-phase marker parsing, `file://` target normalization, shared bounded combined excerpts, and Red diff aggregation in `supervisor.py` (TDD Green phase) [commit: 924d45b5]
    - [x] Update `_HARD_SYNTAX_OR_NON_TS2307_RES`, `_MISSING_MODULE_RES`, `_SYNTAX_ERROR_PATTERNS`, `_ASSERTION_PATTERNS`, and `parse_test_failure_markers()` in `scripts/conductor-tools/conductor_tools/supervisor.py` to enforce the all-occurrences fail-closed invariant for `TS{2305,2307,2614,2724}` (including Deno `TS#### [ERROR]:` and `TS2724` without `Module`) and target-scoped ESM missing-export `SyntaxError`, support Deno `µs`/`us`/`<1ms`/`s`/`m` durations, and gate Jest `FAIL <path>` and `TypeError: ... is not a function` against `Test suite failed to run` crashes.
    - [x] Update `_normalize_module_token()` and `_is_expected_red_target_module()` in `scripts/conductor-tools/conductor_tools/supervisor.py` to strip `file://` URIs (with `urllib.parse.unquote`), nested quotes, and `work_dir` repo-root prefixes.
    - [x] Add a shared bounded combined `stdout`+`stderr` tail-excerpt helper (40 lines / 2,000 chars) in `scripts/conductor-tools/conductor_tools/supervisor.py`, wire it into both `_run_checked_command()` and `verify_red_task()`, and update `verify_red_task()` to collect test/marker failures alongside all production-diff and `.py` AST violations into one `SupervisorInvariantError`.
    - [x] Execute `npm run test:conductor-tools` and confirm all unit tests pass (Green).
- [x] Task: Conductor - User Manual Verification 'Phase 1: Red-Phase Marker Parser, Target Normalization, Shared Bounded Excerpts & Red Diff Aggregation' (Protocol in workflow.md) [commit: 79e98ea8]

### Phase: Review Fixes
- [x] Task: Apply review suggestions [commit: 9f87267]

## Phase 2: Unconditional Prompt Contract & Aggregated Post-Turn Audit (Strict TDD)

- [x] Task: Write failing unit tests for unconditional `conductor(plan):` prompts and aggregated commit/turn audit diagnostics (TDD Red phase) [commit: 198283c]
    - [x] Add tests in `scripts/conductor-tools/tests/test_templates.py` verifying `build_plan_prompt()` instructs Tier 1 blueprints to include `conductor(plan): ...`, single `[commit: <short_sha>]`, and required git notes fields, and verifying `build_exec_prompt()` emits those mandatory supervisor invariants unconditionally (not behind `"Otherwise:"`) both when a Tier 1 blueprint has a `Post-Execution` section and when it does not.
    - [x] Add tests in `scripts/conductor-tools/tests/test_git_scope.py` verifying `audit_git_commit_and_notes()` collects multiple simultaneous commit/metadata violations (e.g., bad Conventional Commit subject + missing git notes + missing `conductor(plan)` prefix) into one structured `SupervisorInvariantError` while preserving exact single-violation text when only one violation occurs.
    - [x] Add tests in `scripts/conductor-tools/tests/test_orchestrator.py` verifying `_run_tier2_verification_and_audit()` collects simultaneous verification failures and commit/plan audit failures into one `SupervisorInvariantError` passed to the single bounded repair turn, skips commit-dependent and `_assert_plan_commit()` checks when `plan.md` lacks `[x]`/`[commit: <sha>]`, and propagates `ProcessExecutionError` immediately.
    - [x] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement unconditional prompt contract in `templates.py` and aggregated audit diagnostics in `git_scope.py` and `orchestrator.py` (TDD Green phase)
    - [ ] Update `build_plan_prompt()` and `build_exec_prompt()` in `scripts/conductor-tools/conductor_tools/templates.py` so Tier 1 and Tier 2 prompts unconditionally specify Conventional Commit format, required git notes fields, single `[commit: <short_sha>]` tags, and separate `conductor(plan): ...` plan commits.
    - [ ] Refactor `audit_git_commit_and_notes()` in `scripts/conductor-tools/conductor_tools/git_scope.py` to aggregate all independent post-SHA checks into one `SupervisorInvariantError` while preserving exact single-violation messages.
    - [ ] Refactor `_run_tier2_verification_and_audit()` in `scripts/conductor-tools/conductor_tools/orchestrator.py` to aggregate `verify_task_execution()` and commit/plan audit `SupervisorInvariantError`s into one structured error for the single bounded repair turn, skipping commit-dependent checks when `task.commit_sha` is absent and letting `ProcessExecutionError` propagate immediately.
    - [ ] Execute `npm run test:conductor-tools` and confirm all unit tests pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 2: Unconditional Prompt Contract & Aggregated Post-Turn Audit' (Protocol in workflow.md)

## Phase 3: Deterministic Revert Baseline Recovery (Strict TDD)

- [ ] Task: Write failing unit tests for `Conductor-Baseline:` revert trailers, `HEAD`-only `resolve_effective_task_baseline_sha()`, legacy revert-diff fallback, and orchestrator re-run recovery (TDD Red phase)
    - [ ] Add tests in `scripts/conductor-tools/tests/test_supervisor.py` verifying `revert_false_task_completion(..., base_sha=...)` embeds a `Conductor-Baseline: <full_sha>` git trailer in the revert commit body while keeping the exact `conductor(plan): revert unverified completion of Phase <P> Task <T>` subject line unchanged (and omits the trailer cleanly when `base_sha` is `None`).
    - [ ] Add tests in `scripts/conductor-tools/tests/test_git_scope.py` verifying `resolve_effective_task_baseline_sha()`:
        - Returns `default_base_sha` unchanged when `HEAD` is not a matching revert commit (including when a manual commit was made *after* a revert commit).
        - Reads and validates the `Conductor-Baseline:` trailer on `HEAD`, including across multi-commit failed attempts and back-to-back auto-reverts of the same task.
        - Falls back for legacy revert commits (no trailer) by parsing the removed `[commit: <reverted_sha>]` from `git show HEAD -- <plan_path>`, returning `<reverted_sha>~1` normally and stopping at `<reverted_sha>` itself when `<reverted_sha>` belongs to a prior completed task or checkpoint commit (never crossing prior completed tasks or `conductor(checkpoint):` commits).
    - [ ] Add tests in `scripts/conductor-tools/tests/test_orchestrator.py` verifying `dispatch_tier2_execution()` resolves the effective baseline via `resolve_effective_task_baseline_sha()`, passes `base_sha` to `revert_false_task_completion()`, and passes Red diff checks and `audit_git_commit_and_notes()` cleanly on re-runs after single or repeated auto-reverts without rewriting git history.
    - [ ] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement `Conductor-Baseline:` revert trailers, `resolve_effective_task_baseline_sha()`, and orchestrator baseline wiring (TDD Green phase)
    - [ ] Update `revert_false_task_completion()` in `scripts/conductor-tools/conductor_tools/supervisor.py` to accept optional `base_sha: Optional[str] = None` and append a `Conductor-Baseline: <full_sha>` trailer to the revert commit body when valid.
    - [ ] Implement and export `resolve_effective_task_baseline_sha()` in `scripts/conductor-tools/conductor_tools/git_scope.py` with strict `HEAD`-only matching, validated `Conductor-Baseline:` trailer resolution, legacy revert-diff `[commit: <sha>]` fallback, and prior-task/checkpoint boundary guards.
    - [ ] Wire `resolve_effective_task_baseline_sha()` and `revert_false_task_completion(..., base_sha=base_sha)` into `dispatch_tier2_execution()` in `scripts/conductor-tools/conductor_tools/orchestrator.py`.
    - [ ] Execute `npm run test:conductor-tools` and confirm all unit tests pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 3: Deterministic Revert Baseline Recovery' (Protocol in workflow.md)

## Phase 4: Targeted Edge Function Suite Routing, Live-Profile Smoke Tests & Tooling Docs

- [ ] Task: Write failing unit and live-profile smoke tests for `SuiteConfig.exclude_prefixes`, `SuiteConfig.targeted_suffixes`, and targeted Deno Edge Function routing (TDD Red phase)
    - [ ] Add repo-agnostic tests in `scripts/conductor-tools/tests/test_profile.py` covering TOML parsing, defaults, and strict type validation for optional `exclude_prefixes` and `targeted_suffixes` on `[[suites]]` (preserving `FORBIDDEN_REPO_TOKENS` portability).
    - [ ] Add repo-agnostic tests in `scripts/conductor-tools/tests/test_strategy.py` verifying `_file_matches_suite()` honors `exclude_prefixes` and `_build_suite_commands()` / `infer_verification_strategy()` emits `targeted_cmd` with only `targeted_suffixes`-matching files for test-only and mixed source+test file lists, falls back deterministically to `full_cmd` for non-test-only owned files (even when `desc_lower == ""` in Checkpoint Tier 3), and preserves `full_cmd` under `include_full_suite`.
    - [ ] Add live-profile integration tests in `scripts/__tests__/test_generate_prompt.py` verifying `conductor/profile.toml` configures `unit.exclude_prefixes = ("supabase/functions/",)` and `edge_functions` with `targeted_suffixes = (".test.ts", ".test.js")` and `targeted_cmd = "npx --no-install deno test --allow-all --config supabase/functions/deno.json {files}"`, routing Edge Function test and mixed tasks to targeted `npx --no-install deno test` (without Jest `unit`) and non-test-only Edge Function tasks to `npm run test:functions`.
    - [ ] Execute `npm run test:agent:all` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement `exclude_prefixes` and `targeted_suffixes` in `profile.py` and `strategy.py`, and update `conductor/profile.toml` (TDD Green phase)
    - [ ] Add optional `exclude_prefixes: tuple[str, ...] = ()` and `targeted_suffixes: tuple[str, ...] = ()` to `SuiteConfig` and `_SUITE_SCHEMA` in `scripts/conductor-tools/conductor_tools/profile.py`.
    - [ ] Enforce `suite.exclude_prefixes` in `_file_matches_suite()` and `suite.targeted_suffixes` filtering/fallback in `_build_suite_commands()` in `scripts/conductor-tools/conductor_tools/strategy.py`.
    - [ ] Update `conductor/profile.toml` so `unit` sets `exclude_prefixes = ["supabase/functions/"]` and `edge_functions` keeps `path_prefixes = ["supabase/functions/"]` while setting `targeted_suffixes = [".test.ts", ".test.js"]`, `targeted_cmd = "npx --no-install deno test --allow-all --config supabase/functions/deno.json {files}"`, `full_cmd = "npm run test:functions"`, and `keywords = ["edge function", "deno", "supabase/functions/"]`.
    - [ ] Execute `npm run test:agent:all` and confirm all portable unit tests, live-profile smoke tests, and `agent-resolve` tests pass (Green).
- [ ] Task: Document hardened Red verification markers, unconditional `conductor(plan):` contract, deterministic revert baseline recovery, aggregated repair diagnostics, and targeted Edge Function suite routing in tooling docs [exempt: docs]
    - [ ] Update `scripts/conductor-tools/README.md` and `docs/agents/conductor-auto.md` to accurately document all five improvements (including `Conductor-Baseline:` trailers, `exclude_prefixes`, `targeted_suffixes`, and `npx --no-install deno test`) while keeping root `CHANGELOG.md` unchanged.
    - [ ] Verify documentation diff with `git diff --name-only`.
- [ ] Task: Conductor - User Manual Verification 'Phase 4: Targeted Edge Function Suite Routing, Live-Profile Smoke Tests & Tooling Docs' (Protocol in workflow.md)
