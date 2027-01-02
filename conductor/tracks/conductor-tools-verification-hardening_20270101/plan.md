# Implementation Plan: Harden `conductor-tools` Red Verification, Prompt Contract, Revert Baseline Recovery & Edge Suite Routing

**Specification Reference:** [spec.md](./spec.md)  
**Branch:** `fix/conductor-tools-verification-hardening`  

## Phase 1: Red-Phase Failure Marker Parser, Target Normalization & Diagnostic Excerpts (Strict TDD)

- [ ] Task: Write failing unit tests for TS/Deno/ESM/Jest Red-phase markers, `file://` target normalization, and Red diagnostic excerpts (TDD Red phase)
    - [ ] Add tests in `scripts/conductor-tools/tests/test_supervisor.py` verifying `parse_test_failure_markers()` accepts target-scoped `TS2305` (both `tsc` `TS2305:` and Deno `TS2305 [ERROR]: Module '"file:///.../supabase/functions/_shared/auth.ts"' has no exported member 'requireAuthenticatedUser'`), `TS2614`, and `TS2724` diagnostics when the referenced module matches an expected Red target.
    - [ ] Add tests verifying `parse_test_failure_markers()` rejects `TS2305` / `TS2614` / `TS2724` for non-target modules or test files, and rejects non-missing-export Deno diagnostics (`TS2345 [ERROR]:`, `TS2322 [ERROR]:`, etc.) and genuine JS/TS/Python `SyntaxError` failures.
    - [ ] Add tests verifying `parse_test_failure_markers()` accepts target-scoped ESM/Deno `--no-check` `SyntaxError: The requested module './auth.ts' does not provide an export named 'requireAuthenticatedUser'` only when the referenced module resolves to an expected Red target.
    - [ ] Add tests verifying `_normalize_module_token()` / `_is_expected_red_target_module()` strips `file://` URIs (with URL decoding), nested quotes, and `work_dir` repo-root absolute prefixes.
    - [ ] Add tests verifying `_ASSERTION_PATTERNS` matches Deno duration variants (`(<1ms)`, `(1.2s)`, `(1m2s)`), Jest `FAIL <path>` headers, and target-scoped runtime `TypeError: ... is not a function` failures.
    - [ ] Add tests verifying `verify_red_task()` includes the executed command string and a bounded tail excerpt of failing `stdout`/`stderr` in `SupervisorInvariantError` messages when marker validation fails.
    - [ ] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement Red-phase TS/Deno/ESM/Jest failure marker parsing, `file://` target normalization, and bounded output excerpts in `supervisor.py` (TDD Green phase)
    - [ ] Update `_HARD_SYNTAX_OR_NON_TS2307_RES`, `_MISSING_MODULE_RES`, `_SYNTAX_ERROR_PATTERNS`, and `_ASSERTION_PATTERNS` in `scripts/conductor-tools/conductor_tools/supervisor.py` to support target-scoped `TS2305`, `TS2614`, `TS2724`, `TS2307`, Deno `TS#### [ERROR]:` diagnostics, target-scoped ESM missing-export `SyntaxError`, Deno duration variants, Jest `FAIL <path>`, and runtime missing-function `TypeError` without weakening fail-closed syntax/type rejection.
    - [ ] Update `_normalize_module_token()` and `_is_expected_red_target_module()` in `scripts/conductor-tools/conductor_tools/supervisor.py` to strip `file://` URIs, URL-decoded segments, nested quotes, and `work_dir` repo-root prefixes.
    - [ ] Add a bounded output-excerpt helper in `scripts/conductor-tools/conductor_tools/supervisor.py` and include the failing command + trimmed output tail in `verify_red_task()` `SupervisorInvariantError` messages.
    - [ ] Execute `npm run test:conductor-tools` and confirm all supervisor and package tests pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Red-Phase Failure Marker Parser, Target Normalization & Diagnostic Excerpts' (Protocol in workflow.md)

## Phase 2: Prompt Contract, Smart Revert Baseline Recovery & Aggregated Audit Diagnostics (Strict TDD)

- [ ] Task: Write failing unit tests for unconditional `conductor(plan):` prompt contract, smart revert baseline recovery, and aggregated post-turn audit diagnostics (TDD Red phase)
    - [ ] Add tests in `scripts/conductor-tools/tests/test_templates.py` verifying `build_exec_prompt()` explicitly requires `conductor(plan): ...` plan commits, required git notes fields, and single `[commit: <short_sha>]` tags both when a Tier 1 blueprint has a `Post-Execution` section and when it does not.
    - [ ] Add tests in `scripts/conductor-tools/tests/test_git_scope.py` verifying `resolve_effective_task_baseline_sha()` returns `HEAD` unchanged when no matching revert commit exists, walks back cleanly across `conductor(plan): revert unverified completion of Phase <P> Task <T>` (plus the reverted attempt's plan/task commits) to recover the pre-attempt baseline SHA without rewriting git history, and refuses to cross prior completed tasks or checkpoint commits.
    - [ ] Add tests in `scripts/conductor-tools/tests/test_orchestrator.py` verifying `dispatch_tier2_execution()` uses `resolve_effective_task_baseline_sha()` so re-running a previously auto-reverted task passes both Red production-diff verification and `audit_git_commit_and_notes()` ancestry checks.
    - [ ] Add tests in `scripts/conductor-tools/tests/test_orchestrator.py` verifying `_run_tier2_verification_and_audit()` collects multiple simultaneous failures (e.g., failing Red/Green check + missing `conductor(plan)` prefix + missing git notes) into one structured `SupervisorInvariantError` passed to the single bounded repair turn.
    - [ ] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement unconditional `conductor(plan):` prompt contract, smart revert baseline recovery, and aggregated post-turn audit diagnostics (TDD Green phase)
    - [ ] Update `build_exec_prompt()` in `scripts/conductor-tools/conductor_tools/templates.py` to always emit the mandatory post-execution contract (`conductor(plan): ...` commit prefix, Conventional Commit format, required git notes fields, single `[commit: <short_sha>]` tag) even when a Tier 1 blueprint provides a `Post-Execution` section.
    - [ ] Implement and export `resolve_effective_task_baseline_sha()` in `scripts/conductor-tools/conductor_tools/git_scope.py` to recover the pre-attempt baseline SHA across matching `conductor(plan): revert unverified completion of Phase <P> Task <T>` commits safely without history rewrites.
    - [ ] Wire `resolve_effective_task_baseline_sha()` into `dispatch_tier2_execution()` and refactor `_run_tier2_verification_and_audit()` in `scripts/conductor-tools/conductor_tools/orchestrator.py` to aggregate all independent post-turn audit failures into a single structured `SupervisorInvariantError`.
    - [ ] Execute `npm run test:conductor-tools` and confirm all tests pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 2: Prompt Contract, Smart Revert Baseline Recovery & Aggregated Audit Diagnostics' (Protocol in workflow.md)

## Phase 3: Targeted Edge Function Suite Routing & Tooling Documentation

- [ ] Task: Write failing unit tests for `SuiteConfig.exclude_prefixes` and targeted Deno Edge Function verification routing (TDD Red phase)
    - [ ] Add tests in `scripts/conductor-tools/tests/test_profile.py` covering parsing/validation of optional `exclude_prefixes` on `[[suites]]` and verifying `conductor/profile.toml` configures `edge_functions` with targeted `deno test --allow-all --config supabase/functions/deno.json {files}` and `unit` with `exclude_prefixes = ("supabase/functions/",)`.
    - [ ] Add tests in `scripts/conductor-tools/tests/test_strategy.py` verifying Edge Function test files under `supabase/functions/` emit targeted `deno test --allow-all --config supabase/functions/deno.json <files>` (without triggering Jest `unit`), non-test Edge Function targets fall back to `npm run test:functions`, and Gate 1 / full-suite runs preserve `npm run test:functions`.
    - [ ] Execute `npm run test:conductor-tools` and confirm the new tests fail as expected (Red).
- [ ] Task: Implement `SuiteConfig.exclude_prefixes` and targeted Deno Edge Function routing in `profile.py`, `strategy.py`, and `conductor/profile.toml` (TDD Green phase)
    - [ ] Add optional `exclude_prefixes: tuple[str, ...] = ()` to `SuiteConfig` and TOML loader in `scripts/conductor-tools/conductor_tools/profile.py`.
    - [ ] Enforce `suite.exclude_prefixes` inside `_file_matches_suite()` in `scripts/conductor-tools/conductor_tools/strategy.py`.
    - [ ] Update `conductor/profile.toml` so `unit` sets `exclude_prefixes = ["supabase/functions/"]` and `edge_functions` sets `path_suffixes = [".test.ts", ".test.js"]`, `targeted_cmd = "deno test --allow-all --config supabase/functions/deno.json {files}"`, `full_cmd = "npm run test:functions"`, and `keywords = ["edge function", "deno", "supabase/functions/"]`.
    - [ ] Execute `npm run test:agent:all` and confirm all unit and integration smoke tests pass (Green).
- [ ] Task: Document hardened Red verification markers, unconditional `conductor(plan):` contract, smart baseline recovery, aggregated repair diagnostics, and targeted Edge Function suite routing in tooling docs [exempt: docs]
    - [ ] Update `scripts/conductor-tools/README.md` and `docs/agents/conductor-auto.md` to reflect all five improvements accurately while keeping root `CHANGELOG.md` unchanged.
    - [ ] Verify documentation diff with `git diff --name-only`.
- [ ] Task: Conductor - User Manual Verification 'Phase 3: Targeted Edge Function Suite Routing & Tooling Documentation' (Protocol in workflow.md)
