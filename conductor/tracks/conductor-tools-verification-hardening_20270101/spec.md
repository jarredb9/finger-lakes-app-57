# Specification: Harden `conductor-tools` Red Verification, Prompt Contract, Revert Baseline Recovery & Edge Suite Routing

**Track ID:** `conductor-tools-verification-hardening_20270101`  
**Type:** Bug Fix & Hardening (`bug`)  
**Branch:** `fix/conductor-tools-verification-hardening`  

---

## 1. Overview

`conductor-auto` (`scripts/conductor-tools/`) is the primary unattended coding workflow for this repository. An empirical audit triggered by a Red-phase false negative on Deno Edge Function tests uncovered five systemic failure modes across verification, prompt generation, post-turn auditing, recovery, and suite routing:

1. **Red-phase false negatives & parser gaps:** TypeScript/Deno Red tests importing a not-yet-exported symbol from an existing module fail type-checking with `TS2305` (formatted in Deno as `TS2305 [ERROR]: Module '"file:///..."' has no exported member '...'`), which is not recognized by `parse_test_failure_markers()`. Related gaps affect `TS2614`, `TS2724`, Deno `TS#### [ERROR]:` diagnostics, `file://` absolute URI normalization, target-scoped ESM missing-export `SyntaxError`, Deno duration formats (`(<1ms)`, `(1.2s)`, `(1m2s)`), Jest `FAIL <path>` headers, and runtime missing-function `TypeError` failures.
2. **Prompt ↔ Supervisor contract mismatch on `conductor(plan):` commits:** `build_exec_prompt()` only tells the agent `"and commit plan.md"` (and defers to a Tier 1 blueprint's `Post-Execution` section when present), whereas `audit_git_commit_and_notes()` strictly requires `"conductor(plan)"` in the latest commit touching `plan.md`.
3. **Auto-revert re-run deadlock:** When verification fails after a Tier 2 agent has already committed task code and a plan update, `revert_false_task_completion()` creates a new commit unchecking `[ ]` in `plan.md`, moving `HEAD` past the task commit. Subsequent `conductor:auto` runs capture the revert commit as `base_sha`, causing `audit_git_commit_and_notes()` ancestry checks and Red production-diff checks to fail against the prior task commit.
4. **Blind, short-circuiting repair turns:** `verify_red_task()` discards failing test `stdout`/`stderr` in `SupervisorInvariantError`, and `_run_tier2_verification_and_audit()` aborts on the first invariant failure instead of collecting all independent audit failures for the single bounded `--auto-recover` repair turn.
5. **Untargeted Deno Edge Function runs & cross-suite Jest collision:** `conductor/profile.toml` runs the full `npm run test:functions` suite even for targeted Edge Function tasks, and the `unit` Jest suite lacks an `exclude_prefixes` guard for `supabase/functions/`, allowing Deno `.test.ts` files to match Jest.

---

## 2. Functional Requirements

### FR-1: Red-Phase Failure Marker Parsing & Target Normalization (`scripts/conductor-tools/conductor_tools/supervisor.py`)
- Recognize target-scoped TypeScript/Deno missing-export compiler diagnostics (`TS2305`, `TS2614`, `TS2724`) alongside `TS2307` and Python `ModuleNotFoundError` / `ImportError: cannot import name`.
- Handle both `tsc` (`TS####:`) and Deno (`TS#### [ERROR]:`) diagnostic syntax: permit target-scoped codes in `{2305, 2307, 2614, 2724}` while continuing to fail closed on all other `TS####` compiler errors regardless of whether `[ERROR]` precedes `:`.
- Permit target-scoped ESM / Deno `--no-check` runtime missing-export errors (`SyntaxError: The requested module '<spec>' does not provide an export named '<sym>'`) only when `<spec>` resolves to an expected Red target; continue rejecting all other `SyntaxError` failures.
- Extend `_normalize_module_token()` and `_is_expected_red_target_module()` to strip `file://` URIs (with URL decoding), nested quote wrappers (e.g., `'"file:///..."'`), and `work_dir` repo-root absolute path prefixes so Deno absolute paths match expected relative targets (e.g., `supabase/functions/_shared/auth.ts`).
- Broaden `_ASSERTION_PATTERNS` to recognize Deno duration variants (`(<1ms)`, `(1.2s)`, `(1m2s)`), Jest `^FAIL\s+\S+` suite headers, and runtime missing-function `TypeError` (`is not a function`) failures when scoped appropriately.
- Preserve fail-closed rejection for genuine syntax/type errors, missing modules/exports on non-target or test files, unexpected exit-0 passes, and production code modifications during Red phase.

### FR-2: Unconditional Post-Execution Prompt Contract (`scripts/conductor-tools/conductor_tools/templates.py`)
- Update `build_exec_prompt()` so mandatory post-execution supervisor invariants are emitted unconditionally, even when a Tier 1 blueprint includes its own `Post-Execution` section:
  - Conventional Commit message for the code/test commit.
  - Required git notes fields from `RepoProfile.supervisor.required_note_fields` (`Task:`, `Summary:`, `Files:`, `Rationale:`).
  - Updating `plan.md` to mark the task `[x]` with a single `[commit: <short_sha>]` tag.
  - Committing `plan.md` separately with an explicit `conductor(plan): ...` commit message.

### FR-3: Smart Baseline Recovery for Auto-Revert Re-Runs (`scripts/conductor-tools/conductor_tools/git_scope.py` & `orchestrator.py`)
- Implement `resolve_effective_task_baseline_sha(phase_num, task_num, plan_path, cwd, default_base_sha)` in `git_scope.py` to detect when `HEAD` (or recent commits on the current branch) ends with `conductor(plan): revert unverified completion of Phase <P> Task <T>` for the exact target `(phase_num, task_num)`.
- Without rewriting git history, walk back across the reverted attempt's commits (the revert commit, any preceding plan update for that task, and the reverted task commit if present, bounded safely so prior completed tasks or checkpoint commits are never crossed) to recover the pre-attempt baseline SHA.
- Wire this effective baseline into `dispatch_tier2_execution()` so `verify_red_task()` (production-diff check) and `audit_git_commit_and_notes()` (ancestry and non-baseline checks) succeed cleanly on re-runs.
- Preserve exact `base_sha = HEAD` behavior whenever no matching revert commit is present.

### FR-4: Aggregated Post-Turn Audit Diagnostics & Output Excerpts (`scripts/conductor-tools/conductor_tools/supervisor.py` & `orchestrator.py`)
- Include the failing command string and a bounded tail excerpt (up to 40 lines / 2,000 characters) of combined `stdout`/`stderr` in `verify_red_task()` `SupervisorInvariantError` messages when marker validation fails.
- Refactor `_run_tier2_verification_and_audit()` in `orchestrator.py` to evaluate all independent post-turn audit checks (test verification, `plan.md` `[x]`/`[commit: <sha>]` presence, commit ancestry & Conventional Commit subject, git notes fields, and `conductor(plan)` commit prefix) and raise a single combined `SupervisorInvariantError` listing every violation before dispatching the single bounded repair turn.

### FR-5: Targeted Deno Edge Function Suite Routing (`scripts/conductor-tools/conductor_tools/profile.py`, `strategy.py`, `conductor/profile.toml`)
- Add optional `exclude_prefixes: tuple[str, ...] = ()` to `SuiteConfig` and the TOML loader in `profile.py`, and enforce it inside `_file_matches_suite()` in `strategy.py`.
- Update `conductor/profile.toml` so:
  - `unit` (Jest) sets `exclude_prefixes = ["supabase/functions/"]` so Deno `.test.ts` files never match Jest.
  - `edge_functions` (Deno) sets `path_suffixes = [".test.ts", ".test.js"]`, `targeted_cmd = "deno test --allow-all --config supabase/functions/deno.json {files}"`, `full_cmd = "npm run test:functions"`, and `keywords = ["edge function", "deno", "supabase/functions/"]` so test files run targeted while non-test Edge Function edits and Gate 1 full-suite runs use `npm run test:functions`.

### FR-6: Tooling Documentation Sync (`scripts/conductor-tools/README.md`, `docs/agents/conductor-auto.md`)
- Update both tooling guides to document the expanded Red-phase markers, unconditional `conductor(plan):` prompt contract, smart baseline recovery across revert commits, aggregated repair diagnostics, and targeted Edge Function suite routing.
- Leave root `CHANGELOG.md` untouched (reserved for application/DB/CI changes).

---

## 3. Non-Functional Requirements
- **Zero Runtime Dependencies:** Python 3.11+ stdlib only inside `conductor_tools`; preserve Python 3.6 shim re-exec compatibility.
- **No History Rewriting:** Supervisor must never run `git reset`, `git rebase`, or destructive git operations automatically.
- **Backwards Compatibility:** Preserve all existing `RepoProfile` fields, CLI flags, exit codes (`0`, `1`, `2`), and `__all__` exports.
- **Empirical Verification:** Full unit and integration test suites must pass via `npm run test:agent:all`.

---

## 4. Acceptance Criteria
1. `parse_test_failure_markers()` / `verify_red_task()` passes on Deno `TS2305 [ERROR]: Module '"file:///.../supabase/functions/_shared/auth.ts"' has no exported member 'requireAuthenticatedUser'` when `supabase/functions/_shared/auth.ts` is an expected Red target, and rejects `TS2305` on non-target modules or `TS2345 [ERROR]:` type errors.
2. `parse_test_failure_markers()` accepts target-scoped ESM `SyntaxError: The requested module './auth.ts' does not provide an export named '...'` and rejects genuine JS/TS/Python syntax errors.
3. `verify_red_task()` includes the failing command and a bounded output excerpt in `SupervisorInvariantError` messages.
4. `build_exec_prompt()` explicitly requires `conductor(plan): ...` commits, git notes fields, and single `[commit: <short_sha>]` tags both with and without a Tier 1 `Post-Execution` section.
5. Re-running `dispatch_tier2_execution()` after a `conductor(plan): revert unverified completion of Phase P Task T` commit resolves the pre-attempt baseline SHA and passes Red diff checks and `audit_git_commit_and_notes()` without history rewrites.
6. `_run_tier2_verification_and_audit()` collects simultaneous verification and metadata failures into one structured `SupervisorInvariantError` passed to the repair turn.
7. `infer_verification_strategy()` emits targeted `deno test --allow-all --config supabase/functions/deno.json <files>` for Edge Function test tasks (without matching Jest `unit`), falls back to `npm run test:functions` for non-test Edge Function tasks, and preserves `npm run test:functions` for full-suite/checkpoint runs.
8. `npm run test:agent:all` passes cleanly with zero regressions.

---

## 5. Out of Scope
- Any application, database, or Supabase Edge Function source changes (including `fix/edge-function-auth-134` / Issue `#134`).
- Root `CHANGELOG.md` entries.
- Automatic `git reset` or history-rewriting rollback modes.
