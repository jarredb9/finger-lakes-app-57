# Repository Scripts Directory

This directory contains build, test, container, database, CI, and AI agent automation scripts for the Winery Visit Planner & Tracker project.

---

## Directory Organization

```text
scripts/
├── agent-resolve/          # Autonomous issue resolution harness
├── conductor-tools/        # Portable zero-dependency Conductor prompt & auto-runner package
├── agent/                  # Thin Python-3.6-safe CLI shims & session observability
├── ci/                     # CI workflow simulation & telemetry
├── containers/             # Rootless Podman container runners (RHEL 8 / glibc compatibility)
├── db/                     # Supabase database seeding, enrichment, audits, and RPC diagnostics
│   └── users/              # Auth & test user provisioning
├── dev/                    # Workstation & browser developer utilities
└── __tests__/              # Automated test suites for script infrastructure
```

---

## Subdirectory Details

### 1. `containers/` (Container Execution Infrastructure)
Provides isolated rootless container runners to bypass RHEL 8 host glibc limitations (`glibc < 2.29` incompatible with Next.js 16 SWC binaries).
* **`container-common.sh`**: Shared configuration, engine detection (Podman/Docker), SELinux (`:Z`), and Playwright image versioning.
* **`run-jest-container.sh`**: Runs Jest unit/integration tests in an isolated Node container (`npm run test:container`).
* **`run-e2e-container.sh`**: Runs Playwright E2E suites across browsers (`chromium`, `webkit`, `mobile-safari`, `all`).
* **`run-dev-container.sh`**: Boots Next.js Turbopack dev server in a container (`npm run dev:container`).
* **`run-build-container.sh`**: Executes production Next.js builds with native SWC (`npm run build:container`).

### 2. `db/` (Database & Data Operations)
* **`populate-wineries.ts`**: Seeds initial winery data into Supabase (`npm run db:populate`).
* **`enrich-existing-wineries.ts`**: Enriches basic winery rows with Google Places / details.
* **`cleanup-test-data.ts`**: Purges mock records created during automated or manual test runs.
* **`db-audit.sh`**: Comprehensive database safety pipeline (`npm run db:audit`): lints migrations, runs Security Advisor assertions, verifies local TypeScript types, and checks schema drift against remote.
* **`verify-security-advisor.sql`**: PostgreSQL catalog assertion script asserting zero violations for Supabase Security Advisor categories `0007`, `0008`, `0010`, and `0026`–`0029`, verifying public table RLS enforcement, policy completeness, view security invoker semantics, table exposure teardown (`pg_graphql`), revoking anon/public function execution, enforcing the ADR-0007 boundary allowlist (7 `SECURITY DEFINER` RPCs), and confirming 26 user-facing RPCs remain `SECURITY INVOKER`.
* **`verify-security-advisor.ts`**: Automated verification runner (`npm run db:verify-advisor`) orchestrating SQL catalog assertions, warning-level Supabase CLI linting, and HTTP API boundary rejection probes across all 7 security categories.
  * *Future Expansion Roadmap:* Security categories (`0007`, `0008`, `0010`, and `0026`–`0029`) are fully resolved under Issues #87 and #93 (ADR-0007, ADR-0010). Performance categories (`0001_unindexed_foreign_keys`, `0003_auth_rls_initplan`) are cataloged under Tier 4 technical debt.
* **`debug-rpc.ts`**: Ad-hoc diagnostic tool for testing Supabase PostgreSQL RPC responses.
* **`users/create-test-users.js`**: Provisions automated test user accounts into Supabase Auth.
* **`users/create-manual-test-user.js`**: Generates a single test user credential set for manual QA.

### 3. `ci/` (Continuous Integration)
* **`simulate-ci.sh`**: Builds the production bundle and runs Playwright shards locally against a background production server.
* **`ci-step-timer.sh`**: Profiles GitHub Actions run step durations across sharded jobs using the `gh` CLI.

### 4. `agent-resolve/` (Autonomous Issue Resolver)
A modular Python package and CLI harness that plans, executes failing tests (Red), and patches application code (Green) against triaged GitHub issues within [.github/workflows/agent-resolve.yml](file:///home/byrnesjd4821/Git/finger-lakes-app-57/.github/workflows/agent-resolve.yml).

```text
scripts/agent-resolve/
├── pyproject.toml              # PEP 621 packaging metadata & console entrypoint
├── agent-resolve.py            # Backward-compatible thin executable CLI shim
├── agent_resolve/              # Decomposed core modular package
│   ├── config.py, models.py, tracker.py, exceptions.py, environment.py
│   ├── verification.py, patch_engine.py, vcs.py, llm.py, context.py
│   ├── diagnostics.py, stages/, pipeline.py, cli.py
└── tests/                      # Modular unit and integration test suites
```

* **Complete 4-Stage Pipeline**:
  * **Stage 0: Diagnostic Exploration (`stage_0_diagnose`)**: Autonomous read-only exploration loop (`grep_search`, `find_files`, `read_file_snippet`) producing structured `DiagnosticResult`.
  * **Stage 1: Architectural Blueprint (`stage_1_plan`)**: Grounded planning producing `task-plan.md`, explicit target files, and conventional commit scope informed by diagnostics.
  * **Stage 2: Red Phase Tests (`stage_2_red`)**: Generates compiling stubs (`TS6133`-compliant) and failing tests (`validate_jest_red_phase`), with **Tier 3 Blueprint Invalidation** fallback if test authoring hits an unrecoverable architectural impasse.
  * **Stage 3: Green Phase Implementation (`stage_3_green`)**: Two-tier fuzzy search/replace patching, iterative test feedback, and mandatory full regression gate (`npm test` and `npm run type-check`).
* **Developer Testing Workflows**:
  * `npm run test:agent`: Runs modular unit and integration test suites in `scripts/agent-resolve/tests/`.
  * `npm run test:agent:all`: Runs portable `conductor-tools` tests (`npm run test:conductor-tools`), repository script tests (`scripts/__tests__`), and modular `agent-resolve` tests (`npm run test:agent`) in sequence.
  * CLI shim direct invocation: `python3.12 scripts/agent-resolve/agent-resolve.py --help` or console script `agent-resolve`.

### 5. `conductor-tools/` (Portable Conductor Automation Package)
Zero-dependency Python (`>= 3.11`) package providing deterministic prompt generation and unattended multi-task track execution, configured declaratively via `conductor/profile.toml`. See [`scripts/conductor-tools/README.md`](./conductor-tools/README.md) for full CLI usage, profile schema, and standalone installation (`pipx` / `uv tool`).

```text
scripts/conductor-tools/
├── pyproject.toml              # PEP 621 metadata & conductor-prompt / conductor-auto entrypoints
├── README.md                   # CLI guide, profile schema, glossary & design rationale
├── conductor_tools/            # Core modular package (models, profile, parser, strategy,
│                               # _shell_cmd, templates, git_scope, streaming, process,
│                               # supervisor, orchestrator, prompt_cli, auto_cli)
└── tests/                      # Self-contained synthetic-fixture unit tests
```

* **`npm run test:conductor-tools`**: Runs `python3.12 -m unittest discover -s scripts/conductor-tools/tests -t scripts/conductor-tools`.

### 6. `agent/` (CLI Shims & Session Observability)
* **`generate-prompt.py`**: Thin Python-3.6-safe executable shim (`os.execvp`) delegating to `conductor_tools.prompt_cli:main` (`npm run conductor:prompt`).
* **`conductor-auto.py`**: Thin Python-3.6-safe executable shim (`os.execvp`) delegating to `conductor_tools.auto_cli:main` (`npm run conductor:auto`).
* **`inspect-session.mjs` / `inspect-session.sh`**: CLI session inspector for Antigravity-CLI transcript logs (`npm run session:inspect`).

### 7. `dev/` (Workstation Utilities)
* **`chrome-webgl.sh`**: Launches Google Chrome with SwiftShader software WebGL flags for testing map render fallback modes on headless or non-GPU machines.

### 8. `__tests__/` (Script Unit & Regression Tests)
* **`run-container.test.sh`**: Verifies CLI argument parsing, zero-argument safety, and volume masking regression tests across container runners.
* **`test_patch_engine.py`**: Unit tests for the search/replace patch engine and safe path traversal resolution.
* **`test_generate_prompt.py`**: Repo integration smoke suite verifying the `generate-prompt.py` shim re-exec and CLI contract against live `conductor/profile.toml`.
* **`test_conductor_auto.py`**: Repo integration smoke suite verifying the `conductor-auto.py` shim re-exec, `--dry-run` / CLI contract against live `conductor/profile.toml`, and `agy` CLI contract.

---

## Primary Invocations

All scripts should be invoked via their domain paths or their `package.json` script hooks:
* Container runners: `npm run test:container`, `npm run dev:container`, `npm run build:container` or `./scripts/containers/run-*.sh`
* Database operations: `npm run db:populate`, `npm run db:audit` or `npx tsx scripts/db/<script>.ts`
* AI & Conductor tools: `npm run conductor:prompt`, `npm run conductor:auto`, `npm run test:conductor-tools`, `npm run session:inspect`, or `python3 scripts/agent/<script>.py`

