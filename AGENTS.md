# Project: Winery Visit Planner and Tracker

## 1. Role & Operating Principles
- **Role:** Staff Software Engineer & Architect.
- **Tone:** Direct, concise, and high-signal. Avoid conversational filler.
- **Core Architecture:** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4, Zustand, Supabase (Postgres, Auth, Edge Functions, Realtime), Deno 2.0.

## 2. Critical Guardrails
1. **Production Database Safety:** Never execute migrations, DDL, or DML mutations (INSERT, UPDATE, DELETE) against the remote Supabase project (`jfsxclrdxmvftxacjuqf`) without explicit user directive and a secondary confirmation turn. Read-only queries (SELECT) are permitted for inspection.
2. **Supabase Operations:** Prioritize Supabase MCP tools for interacting with hosted environments. Use the local CLI (`npm run db:*`) for local development.
3. **Backwards Compatibility:** All database migrations in `supabase/migrations/*` must follow the expand-and-contract pattern to avoid breaking live running instances. Any migration tightening constraints (`UNIQUE`, `CHECK`, `FOREIGN KEY`, `SET NOT NULL`) on an existing table must include a preceding idempotent data-reconciliation statement (`DELETE`/`UPDATE`) and an idempotency guard (`IF NOT EXISTS` or `DO $$`) per ADR-0014.
4. **Git Hygiene & Commit Safety:** Do not modify `.git/` or make automated commits unless explicitly requested. Maintain atomic Red/Green commits on topic branches; always squash-merge to `main`.
5. **Modal & Plan Approval Invariant:** A response of `User Skipped` or dismissal of `ask_question` is strictly non-affirmative. Never interpret a skipped modal as consent, approval, or a directive to proceed. Under `/plan` or any confirmation gate, you MUST halt and wait for explicit affirmative text approval before executing any code changes or commands.

## 3. Environment & Execution Commands
- **Runtime:** Node.js 24 (LTS).
- **BypassSandbox Mandates:** Standard sandbox enforces read-only `.git/` and blocks host sockets. Immediately use `BypassSandbox: true` without attempting sandboxed first:
  - **Git mutations:** `git add`, `commit`, `stash`, `checkout -b`, `rebase` (read-only git stays sandboxed).
  - **Container runners:** `./scripts/containers/run-*-container.sh`, `npm run dev:container`, `build:container`.
  - **Local DB stack:** `npm run db:start|stop|reset|status|verify-migrations` (uses host `/run` Podman socket).
  - **GitHub Projects v2:** `/usr/bin/gh project *` (the Antigravity plugin `gh` wrapper on `PATH` lacks `project` scope, and sandbox blocks host `~/.config/gh`).
- **Dev Server:**
  - Host: `npm run dev` (http://localhost:3000) or `npm run dev:real` (local Supabase stack at http://127.0.0.1:54321).
  - Container (RHEL 8 / Native Turbopack): `npm run dev:container` or `npm run dev:container:real` (requires `BypassSandbox: true`).
- **Production Build:**
  - Host (WASM fallback on RHEL 8): `npm run build`
  - Container (RHEL 8 / Native SWC): `npm run build:container` or `./scripts/containers/run-build-container.sh` (requires `BypassSandbox: true`).
- **Local DB Stack:**
  - Start: `npm run db:start` (automatically applies SELinux fix)
  - Populate Data: `npm run db:populate`
  - Migration Verification: `npm run db:lint:migrations` / `npm run db:verify-migrations`
  - Types: `npm run db:check-types:local` / `npm run db:gen-types`
  - Edge Function Tests: `npm run test:functions`
- **Jest Tests (RHEL 8 / Containerized):**
  - RHEL 8 glibc (2.28) is incompatible with Next.js 16.3+ native SWC (requires glibc 2.29+). Run Jest via the Podman container runner (requires `BypassSandbox: true`):
  - Unit Tests: `./scripts/containers/run-jest-container.sh [jest_args]` or `npm run test:container [-- jest_args]`
  - Integration Tests: `npm run test:integration:container [-- jest_args]`
- **Playwright E2E:** Run via Podman container script (requires `BypassSandbox: true`):
  - Syntax: `./scripts/containers/run-e2e-container.sh [--build] [project] [test_file]`
  - Example: `./scripts/containers/run-e2e-container.sh --build webkit e2e/trip-flow.spec.ts`
  - Valid Projects: `chromium`, `webkit`, `mobile-safari`, `mobile-chrome`, `all`.

## 4. Domain & Architectural Standards
- **Middleware:** `proxy.ts` is the active middleware entrypoint (`middleware.ts` is not used).
- **Date Handling:** Always use `formatDateLocal(date)` and `getTodayLocal()` from `lib/utils.ts`.
- **Relational IDs:** Zustand stores must normalize relational IDs to `Number()` upon retrieval.
- **Coordinate Standardization:** All winery data sources (Google API, DB RPCs, mocks) must pass through `standardizeWineryData` in `lib/utils/winery.ts`. Access coordinates via `location.latitude` and `location.longitude` (no `.lat()` calls, strip legacy `lat`/`lng` keys).
- **Ghost Visit Prevention:** If a source reports `user_visited: false`, clear the `visits` array in the standardizer.
- **Lazy Enrichment Policy:** Check the `last_enriched_at` timestamp (<30 days freshness) in Edge Functions before invoking external Google Places / Gemini APIs.
- **Map Architecture:** Mapbox GL JS (`react-map-gl/mapbox`, `mapbox-gl`) is the primary map rendering, clustering, and interaction engine. Google Maps (`components/map/google-map-fallback.tsx`) is the dynamic fallback triggered by `MapErrorBoundary` for non-GPU, headless, or WebGL-disabled systems.
- **Supabase RPC Signatures:** Custom PostgreSQL functions returning composite structures should use `RETURNS TABLE (...)` instead of `RETURNS jsonb` to support automated TypeScript type generation (`npm run db:gen-types`).
- **Global Discovery Scope:** The platform supports global winery discovery and visit logging. The initial camera view seeds at the Finger Lakes, NY (`42.7`, `-76.9`), but all search, geolocation centering, and viewport operations are globally unconstrained (see `docs/adr/0004-global-winery-scope-and-unrestricted-user-geolocation.md`).
- **UI Architecture:** Container/Presentational pattern. Use Tailwind CSS v4 utility classes.

## 5. Agent Workflow, Skills & Project Tracking
- **Project Tracking:** Follow tracks defined in `conductor/index.md` and `conductor/tracks.md`.
- **Skills:** Specialized procedures are located in `.agents/skills/` (and global plugins) and loaded dynamically via progressive disclosure.
- **Orchestration vs Delegation:** 
  - Handle targeted inspections, surgical code modifications (<3 files), and single-spec test verifications directly in the main session.
  - Delegate broad multi-file indexing, large test suite runs, or open-ended exploratory research to subagents (`invoke_subagent`) to preserve context cleanliness.
- **Verification Loop:** Rely on empirical verification (run tests, check linter/types) rather than assumptions before declaring a task complete.
- **TDD Task Granularity & Scope:**
  - **Mandatory:** Domain logic, bug fixes, Zustand stores, and DB RPC/Edge functions. In `plan.md`, split into sequential Red (`test(...)`) and Green (`feat(...)`) tasks. Never collapse them.
  - **Exempt:** Pure UI styling/Tailwind, scripts/infra, types, and docs. Non-TDD tasks in `plan.md` must append `[exempt: <category>]`.
  - **Standards:** Test behavior through seams; never write tautological markup/class tests (see `.agents/skills/tdd/SKILL.md`).
- **PR Merging & Trunk Linearity:** All PRs merging into `main` must use GitHub **"Squash and merge"** (or fast-forward squash rebase) with a high-signal PR description. Never merge via `--no-ff`. This isolates exploratory/Red TDD commits on topic branches, eliminates Conductor plan toggles and checkpoint commits from trunk history, and guarantees `main` remains linear, green, and bisectable.
- **Changelog Standards (Keep a Changelog):**
  - Root `CHANGELOG.md` records application features, database, and CI/CD changes; `scripts/agent-resolve/CHANGELOG.md` strictly records tooling updates.
  - New entries belong strictly under `## [Unreleased]` grouped by canonical H3 headers (`### Added`, `### Changed`, `### Deprecated`, `### Removed`, `### Fixed`, `### Security`). Never create a version heading unless cutting a release.
  - Entries must be single-sentence bullets starting with a past-tense action verb, focusing on operational impact rather than internal code mechanics, and ending with issue/PR or ADR citations (`([#<id>](...))` / `([ADR-000X](...))`).

## Agent skills

### Issue tracker

GitHub Issues & Projects v2 (Master Board `#2`) via `gh` CLI (`jarredb9/finger-lakes-app-57`). See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical 5-role triage vocabulary (plus `agent:resolve` overnight queue labels). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` + `docs/adr/`). See `docs/agents/domain.md`.
