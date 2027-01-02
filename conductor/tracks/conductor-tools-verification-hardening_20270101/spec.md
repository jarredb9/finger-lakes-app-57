# Specification: Harden `conductor-tools` Red Verification, Prompt Contract, Revert Baseline Recovery & Edge Suite Routing

**Track ID:** `conductor-tools-verification-hardening_20270101`  
**Type:** Bug Fix & Hardening (`bug`)  
**Branch:** `fix/conductor-tools-verification-hardening`  

---

## 1. Overview

`conductor-auto` (`scripts/conductor-tools/`) is the primary unattended coding workflow for this repository. An empirical audit triggered by a Red-phase false negative on Deno Edge Function tests uncovered five systemic failure modes across verification, prompt generation, post-turn auditing, recovery, and suite routing:

1. **Red-phase false negatives & parser gaps:** TypeScript/Deno Red tests importing a not-yet-exported symbol from an existing module fail type-checking with `TS2305` (formatted in Deno as `TS2305 [ERROR]: Module '"file:///..."' has no exported member '...'`), which is not recognized by `parse_test_failure_markers()`. Related gaps affect `TS2614`, `TS2724` (which omits the leading `Module` keyword), Deno `TS#### [ERROR]:` diagnostics, `file://` absolute URI normalization, target-scoped ESM missing-export `SyntaxError`, Deno 2.9+ duration formats (`(473µs)`, `(473us)`, `(<1ms)`, `(1.2s)`, `(1m2s)`), Jest suite-crash vs. executed-test discrimination, and runtime missing-function `TypeError` failures.
2. **Prompt ↔ Supervisor contract mismatch on `conductor(plan):` commits:** `build_plan_prompt()` does not instruct Tier 1 blueprints to use `conductor(plan): ...` or a single `[commit: <short_sha>]` tag, and `build_exec_prompt()` only tells Tier 2 `"and commit plan.md"` behind an `"Otherwise:"` clause when a blueprint has a `Post-Execution` section, whereas `audit_git_commit_and_notes()` strictly requires `"conductor(plan)"` in the latest commit touching `plan.md`.
3. **Auto-revert re-run deadlock:** When verification fails after a Tier 2 agent has already committed task code and a plan update, `revert_false_task_completion()` creates a new commit unchecking `[ ]` in `plan.md`, moving `HEAD` past the task commit without recording the pre-attempt baseline. Subsequent `conductor:auto` runs capture the revert commit as `base_sha`, causing `audit_git_commit_and_notes()` ancestry checks and Red production-diff checks to fail against the prior task commit.
4. **Blind, short-circuiting repair turns & dropped `stdout`:** `verify_red_task()` discards failing test `stdout`/`stderr` and aborts before checking `is_red_production_violation()`; `_run_checked_command()` uses `res.stderr or res.stdout` with no length bound (causing 1-line `npm warn` output on `stderr` to drop the entire `stdout` failure log); and both `audit_git_commit_and_notes()` and `_run_tier2_verification_and_audit()` short-circuit on the first invariant failure instead of collecting all independent violations for the single bounded `--auto-recover` repair turn.
5. **Untargeted Deno Edge Function runs, `PATH` fragility & cross-suite Jest collision:** `conductor/profile.toml` runs the full `npm run test:functions` suite even for targeted Edge Function test tasks, `deno` lives in `node_modules/.bin/deno` (absent from system `PATH` outside `npm run`), `SuiteConfig.path_suffixes` couples suite ownership with `{files}` targeting (so adding `.test.ts` to `edge_functions` would break non-test Edge Function routing), and the `unit` Jest suite lacks an `exclude_prefixes` guard for `supabase/functions/`, allowing Deno `.test.ts` files to match Jest.

---

## 2. Functional Requirements

### FR-1: Red-Phase Failure Marker Parsing, Target Normalization & Diff Aggregation (`scripts/conductor-tools/conductor_tools/supervisor.py`)
- **Target-scoped TS/Deno missing-export & missing-module codes:** Recognize target-scoped `TS2305`, `TS2614`, `TS2724`, and `TS2307` alongside Python `ModuleNotFoundError` and `ImportError: cannot import name`.
  - Support both `tsc` (`TS####:`) and Deno (`TS#### [ERROR]:`) diagnostic syntax.
  - Support `TS2305` / `TS2614` (`Module '"<spec>"' has no exported member ...`), `TS2724` (omitting `Module`: `'"<spec>"' has no exported member named ...`), and `TS2307` (`Cannot find module '<spec>'`).
- **All-occurrences fail-closed invariant:**
  - Verify that *every* `TS####` diagnostic in the output has a code in `{2305, 2307, 2614, 2724}` referencing an expected Red target; fail closed if any non-exempt `TS####` (e.g., `TS2345 [ERROR]:`, `TS2322:`) or non-target/test-file missing-export error appears alongside a valid target match.
  - Permit target-scoped ESM / Deno `--no-check` runtime missing-export errors (`SyntaxError: The requested module '<spec>' does not provide an export named '<sym>'`) only when `<spec>` resolves to an expected Red target AND *every* `SyntaxError` occurrence in the output matches that target-scoped ESM missing-export pattern; fail closed if any genuine `SyntaxError` appears alongside it.
- **Target path & URI normalization:** Extend `_normalize_module_token()` and `_is_expected_red_target_module()` to strip `file://` URIs (with percent/URL decoding), nested quote wrappers (e.g., `'"file:///..."'`), and `work_dir` repo-root absolute path prefixes so Deno absolute URIs match expected relative targets (e.g., `supabase/functions/_shared/auth.ts`).
- **Runner assertion & failure markers with crash guards:**
  - Recognize Deno 2.9+ test duration variants in `... FAILED (...)`: microseconds (`(473µs)`, `(473us)`), sub-millisecond (`(<1ms)`), milliseconds (`(12ms)`), seconds (`(1.2s)`), and minutes+seconds (`(1m2s)`).
  - Gate Jest `FAIL <path>` markers against suite-load crashes: explicitly reject output containing `Test suite failed to run` unless it matches a target-scoped missing module/export; accept Jest failures only when accompanied by an executed-test failure indicator (e.g., `● ` not followed by `Test suite failed to run`, `Tests: ... failed`, or an assertion marker), never bare `FAIL <path>` on a crashed suite.
  - Accept runtime missing-function `TypeError` (`TypeError: ... is not a function`) only when `Test suite failed to run` is absent (i.e., inside an executed test case rather than a module-load crash).
- **Red production-diff & AST aggregation:** In `verify_red_task()`, always evaluate BOTH test execution/marker checks AND production-diff (`is_red_production_violation`) / changed `.py` AST checks, collecting *all* violating production files and combining all failures into one `SupervisorInvariantError` (preserving exact single-violation text when only one issue occurs).

### FR-2: Unconditional Post-Execution Prompt Contract (`scripts/conductor-tools/conductor_tools/templates.py`)
- Update `build_plan_prompt()` so Tier 1's `Post-Execution` blueprint instructions explicitly require:
  - Standard `git notes add` fields from `RepoProfile.supervisor.required_note_fields` (`Task:`, `Summary:`, `Files:`, `Rationale:`).
  - Marking the task `[x]` in `plan.md` with a single `[commit: <short_sha>]` tag.
  - Committing `plan.md` separately with an explicit `conductor(plan): ...` commit message.
- Update `build_exec_prompt()` so mandatory post-execution supervisor invariants are emitted **unconditionally** as non-optional requirements (never behind an `"Otherwise:"` clause), even when a Tier 1 blueprint includes its own `Post-Execution` section:
  - Conventional Commit message for the code/test commit.
  - Required git notes fields (`Task:`, `Summary:`, `Files:`, `Rationale:`).
  - Updating `plan.md` to mark the task `[x]` with a single `[commit: <short_sha>]` tag.
  - Committing `plan.md` separately with an explicit `conductor(plan): ...` commit message.

### FR-3: Deterministic Smart Baseline Recovery for Auto-Revert Re-Runs (`supervisor.py`, `git_scope.py`, `orchestrator.py`)
- **Deterministic revert trailer:** Add optional `base_sha: Optional[str] = None` to `revert_false_task_completion()` in `supervisor.py`. When `base_sha` resolves to a valid commit, append a git trailer `Conductor-Baseline: <full_sha>` to the revert commit body while keeping the exact commit subject line `conductor(plan): revert unverified completion of Phase <P> Task <T>` backwards-compatible.
- **Strict `HEAD`-only baseline resolver:** Implement and export `resolve_effective_task_baseline_sha(phase_num, task_num, plan_path, cwd, default_base_sha)` in `git_scope.py`:
  - Trigger **only when `HEAD` itself** has subject `conductor(plan): revert unverified completion of Phase <P> Task <T>` for the exact target `(phase_num, task_num)` (so any intervening manual commit after a revert remains the clean baseline and is never rewound across).
  - **Primary path (trailer):** Read `Conductor-Baseline: <sha>` from the `HEAD` revert commit body, verify it resolves to an ancestor of `HEAD`, and verify no commit strictly after it contains another completed task's `commit_sha` or `checkpoint_sha` from `plan.md` or a `conductor(checkpoint):` commit.
  - **Legacy fallback (no trailer):** Inspect `git show HEAD -- <plan_path>` to extract the removed `[commit: <reverted_sha>]` tag from the reverted task line:
    - If `<reverted_sha>` resolves to an ancestor of `HEAD` and matches a prior completed task or checkpoint SHA in `plan.md` (zero-task-commit false completion), stop at `<reverted_sha>` itself so prior tasks are never crossed.
    - Otherwise return `<reverted_sha>~1` when valid and safely bounded by prior completed task/checkpoint SHAs.
    - If no removed `[commit: <sha>]` tag is found, walk back strictly across the revert commit and any immediately preceding plan-only commit for that task without crossing prior completed tasks or checkpoints.
  - Return `default_base_sha` unchanged whenever `HEAD` is not a matching revert commit or no safe pre-attempt baseline can be resolved.
- **Orchestrator wiring:** Wire `resolve_effective_task_baseline_sha()` into `dispatch_tier2_execution()` in `orchestrator.py` and pass the effective `base_sha` into `_run_tier2_verification_and_audit()` and `revert_false_task_completion(..., base_sha=base_sha)` so repeated auto-reverts of the same task preserve the original pre-attempt baseline without rewriting git history.

### FR-4: Shared Bounded Output Excerpts & Aggregated Post-Turn Audit Diagnostics (`supervisor.py`, `git_scope.py`, `orchestrator.py`)
- **Shared bounded combined `stdout`+`stderr` excerpt helper (`supervisor.py`):**
  - Combine `stdout` and `stderr` cleanly (never discarding `stdout` when `stderr` has warnings like `npm warn`) and truncate to a bounded tail (up to 40 lines / 2,000 characters).
  - Use this helper in both `verify_red_task()` (including the failing command string + bounded tail excerpt on invalid markers) and `_run_checked_command()` (for Green and Exempt command failures).
- **Aggregated commit/notes audit (`git_scope.py`):**
  - Refactor `audit_git_commit_and_notes()` to evaluate all independent commit/metadata checks once a valid `resolved_sha` is verified (ancestry/non-baseline, Conventional Commit subject, git notes presence & required fields, `plan.md` `[x]`/`<short_sha>` presence, and `conductor(plan)` commit prefix) and raise a single `SupervisorInvariantError` listing every violation.
  - Preserve the exact existing single-violation error string when `len(violations) == 1` for full backwards compatibility.
- **Aggregated turn audit (`orchestrator.py`):**
  - Refactor `_run_tier2_verification_and_audit()` to catch `SupervisorInvariantError` from `verify_task_execution()`, still inspect `plan.md` for `[x]`/`[commit: <sha>]`, run `audit_git_commit_and_notes()` when `task.commit_sha` is present, and raise one combined `SupervisorInvariantError` listing every violation before dispatching the single bounded repair turn.
  - When `plan.md` lacks a marked `[x]` with `[commit: <sha>]`, report that missing completion alongside any verification failure and skip commit-dependent and `_assert_plan_commit()` checks.
  - Let non-`SupervisorInvariantError` exceptions (e.g., `ProcessExecutionError`) propagate immediately.

### FR-5: Targeted Deno Edge Function Suite Routing & Portable Test Boundary (`profile.py`, `strategy.py`, `conductor/profile.toml`, `scripts/__tests__/`)
- **`SuiteConfig` schema extensions (`profile.py`):** Add optional `exclude_prefixes: tuple[str, ...] = ()` and `targeted_suffixes: tuple[str, ...] = ()` to `SuiteConfig` and strict TOML validation (`_as_str_tuple`).
- **Suite ownership vs. `{files}` targeting (`strategy.py`):**
  - Enforce `suite.exclude_prefixes` inside `_file_matches_suite()`.
  - Update `_build_suite_commands()` so when a suite matches files and `suite.targeted_suffixes` is non-empty:
    - If one or more matched files satisfy `suite.targeted_suffixes`, substitute **only** those `targeted_suffixes`-matching files into `targeted_cmd`'s `{files}` placeholder (never passing non-test source files to `deno test`).
    - If the suite owns matched files (e.g., only `supabase/functions/_shared/auth.ts`) with *zero* `targeted_suffixes` matches, emit `suite.full_cmd` deterministically (even when `desc_lower == ""`, such as Gate 1 Checkpoint Tier 3).
    - If `include_full_suite and suite.include_in_full_suite`, continue emitting `suite.full_cmd`.
- **Host repository configuration (`conductor/profile.toml`):**
  - `unit` (Jest): set `exclude_prefixes = ["supabase/functions/"]` so Deno `.test.ts` files never match Jest.
  - `edge_functions` (Deno): keep `path_prefixes = ["supabase/functions/"]`, set `targeted_suffixes = [".test.ts", ".test.js"]`, `targeted_cmd = "npx --no-install deno test --allow-all --config supabase/functions/deno.json {files}"` (portable whether invoked via `npm run` or direct CLI without `node_modules/.bin` on `PATH`), `full_cmd = "npm run test:functions"`, and `keywords = ["edge function", "deno", "supabase/functions/"]`.
  - Keep `[type_check]` unchanged (`tsconfig.json` excludes `supabase/`).
- **Portable vs. host-repo test split:** Keep `scripts/conductor-tools/tests/` strictly repo-agnostic (synthetic TOML / `SuiteConfig` fixtures complying with `FORBIDDEN_REPO_TOKENS`); place live `conductor/profile.toml` Edge Function routing assertions in `scripts/__tests__/test_generate_prompt.py`.

### FR-6: Tooling Documentation Sync (`scripts/conductor-tools/README.md`, `docs/agents/conductor-auto.md`)
- Update both tooling guides to document:
  - Expanded Red-phase markers, all-occurrences fail-closed invariant, Jest crash guard, and shared bounded combined-output excerpts.
  - Unconditional `conductor(plan):` prompt contract in Tier 1 and Tier 2 prompts.
  - Deterministic `Conductor-Baseline:` revert trailers and `HEAD`-only smart baseline recovery.
  - Aggregated post-turn audit diagnostics for single bounded repair turns.
  - `SuiteConfig.exclude_prefixes`, `SuiteConfig.targeted_suffixes`, and targeted `npx --no-install deno test` Edge Function routing.
- Leave root `CHANGELOG.md` untouched (reserved for application/DB/CI changes).

---

## 3. Non-Functional Requirements
- **Zero Runtime Dependencies:** Python 3.11+ stdlib only inside `conductor_tools`; preserve Python 3.6 shim re-exec compatibility.
- **Strict Package Portability:** Zero Finger Lakes / host-repo tokens in `scripts/conductor-tools/conductor_tools/` or `scripts/conductor-tools/tests/`.
- **No History Rewriting:** Supervisor must never run `git reset`, `git rebase`, or destructive git operations automatically.
- **Backwards Compatibility:** Preserve all existing `RepoProfile` fields, CLI flags, exit codes (`0`, `1`, `2`), single-violation error text, revert commit subject format, and `__all__` exports.
- **Empirical Verification:** Full unit and integration test suites must pass via `npm run test:agent:all`.

---

## 4. Acceptance Criteria
1. `parse_test_failure_markers()` / `verify_red_task()` passes on Deno `TS2305 [ERROR]: Module '"file:///.../supabase/functions/_shared/auth.ts"' has no exported member 'requireAuthenticatedUser'`, `TS2614`, and `TS2724` (without leading `Module`) when the referenced module matches an expected Red target, and fails closed when any non-target `TS2305`/`TS2614`/`TS2724` or non-exempt `TS#### [ERROR]:` appears alongside it.
2. `parse_test_failure_markers()` accepts target-scoped ESM `SyntaxError: The requested module './auth.ts' does not provide an export named '...'` only when every `SyntaxError` in the output is a target-scoped missing-export error, rejects genuine `SyntaxError`s, accepts Deno `(473µs)`/`(<1ms)`/`(1.2s)`/`(1m2s)` durations, and rejects Jest `Test suite failed to run` crashes even when `FAIL <path>` or `TypeError` appears.
3. Both `verify_red_task()` and `_run_checked_command()` include the failing command and a bounded combined `stdout`+`stderr` tail excerpt (never dropping `stdout` when `stderr` has warnings), and `verify_red_task()` collects both test failures and all production-diff / `.py` AST violations in one `SupervisorInvariantError`.
4. Both `build_plan_prompt()` and `build_exec_prompt()` explicitly require `conductor(plan): ...` commits, git notes fields, and single `[commit: <short_sha>]` tags unconditionally (both with and without a Tier 1 `Post-Execution` section).
5. `revert_false_task_completion()` embeds a `Conductor-Baseline: <full_sha>` trailer when `base_sha` is supplied; `resolve_effective_task_baseline_sha()` triggers only when `HEAD` is the matching revert commit, resolves the trailer (or legacy revert-diff `[commit: <sha>]` bounded by prior completed task/checkpoint SHAs), never crosses prior tasks or manual post-revert commits, and unblocks `dispatch_tier2_execution()` re-runs across single or repeated auto-reverts without rewriting git history.
6. `audit_git_commit_and_notes()` and `_run_tier2_verification_and_audit()` collect simultaneous verification and metadata failures into one structured `SupervisorInvariantError` passed to the single bounded repair turn, preserve exact single-violation text when only one issue occurs, skip commit-dependent checks when `plan.md` lacks a `[x]`/`[commit: <sha>]`, and let `ProcessExecutionError` propagate immediately.
7. `infer_verification_strategy()` emits targeted `npx --no-install deno test --allow-all --config supabase/functions/deno.json <test_files>` for Edge Function test tasks and mixed source+test tasks (without matching Jest `unit`), emits `npm run test:functions` for non-test-only Edge Function tasks (including Checkpoint Tier 3 with empty `desc_lower`), and preserves `npm run test:functions` for full-suite runs.
8. `npm run test:agent:all` passes cleanly with zero regressions and `FORBIDDEN_REPO_TOKENS` remains green.

---

## 5. Out of Scope
- Any application, database, or Supabase Edge Function source changes (including `fix/edge-function-auth-134` / Issue `#134`).
- Changes to `[type_check]` in `conductor/profile.toml` or `tsconfig.json`.
- Root `CHANGELOG.md` entries.
- Automatic `git reset` or history-rewriting rollback modes.
