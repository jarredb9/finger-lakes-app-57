# Changelog

All notable changes to the Winery Visit Planner and Tracker are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> [!NOTE]
> Tooling release notes for `agent-resolve` are maintained separately in [scripts/agent-resolve/CHANGELOG.md](scripts/agent-resolve/CHANGELOG.md).
> Tooling release notes for `conductor-agent` are maintained separately in [scripts/agent/CHANGELOG.md](scripts/agent/CHANGELOG.md).

## [Unreleased] (v3.7.1)

### Added
* Added contract-aware mock testing, wire-format contract tests, and a preflight credential verification script for Google Gemini AI enrichment to prevent silent fallback regressions ([#159](https://github.com/jarredb9/finger-lakes-app-57/issues/159)).
* Added database maintenance utility to reset stale enrichment timestamps and clear fallback boilerplate summaries ([#159](https://github.com/jarredb9/finger-lakes-app-57/issues/159)).
* Implemented three-layer migration verification architecture encompassing static reconciliation linting, two-phase adversarial migration replay, and remote transactional pre-flight rollback to prevent data-dependent migration failures in CI and production deployments ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Added automated CI/CD verification gates (lint, type-check, Edge Function tests, integration suite, and Security Advisor) along with automated production deployment for the social notification function ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Added exponential backoff retry logic to container image pulls in runner utilities to prevent build failures during transient network drops ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Expanded Security Advisor verification harness to assert zero violations across categories 0007 (RLS disabled with policy), 0008 (RLS enabled no policy), and 0010 (SECURITY DEFINER view) ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Added portable environment wrapper script `scripts/bin/db-docker-env.sh` and template `.env.local.example` to standardize local Supabase CLI database operations across macOS, Ubuntu, and container hosts ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Planned extraction of `scripts/agent-resolve/` into a standalone contract-based runner repository ([#85](https://github.com/jarredb9/finger-lakes-app-57/issues/85), [ADR-0013](docs/adr/0013-extract-agent-resolve-to-standalone-engine.md)).
* Added automated Security Advisor verification harness and catalog assertions to verify zero linter warnings and enforce security invoker RPC boundaries in the database audit pipeline ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Added security regression test coverage asserting unauthenticated access rejection, catalog write denial, composite idempotency isolation, and profile email redaction ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Added Podman compatibility shim translating Docker Go template syntax for Supabase CLI v3 container operations on RHEL 8.

### Changed
* Harmonized remote migration pre-flight verification across CI/CD and local test runners to fail fast before long-running E2E shards and exercise composite rollback scripts locally against dirty data ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Hardened remote database migration pre-flight and static reconciliation linter by enforcing 1-to-1 constraint reconciliation, supporting unnamed constraints, handling single-line dollar quotes, querying applied migrations via native `pg.Client`, and sanitizing connection string SSL parameters ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Centralized database verification environment helpers, eliminated tautological test assertions, and hardened adversarial migration seed fixtures ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Enforced end-to-end static type safety across Supabase client factories by binding the generic Database schema to eliminate untyped table and RPC queries ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Decoupled profile email addresses from SECURITY INVOKER database RPCs and trip member queries to prevent PostgREST column privilege errors ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Enforced input boundary validations on coordinates, ratings, and website protocols within canonical winery upsert mutations ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Standardized pull request integration in `AGENTS.md` and GitHub repository settings to mandate "Squash and merge" for trunk history linearity, bisectability, and TDD isolation ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Abstracted host SELinux restorecon invocations and Podman socket detection out of `package.json` into portable container wrapper utilities ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Configured container runners to isolate HOME to `/tmp` to prevent browser runtime cache leaks into repository root ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Partitioned Dependabot npm updates into distinct `prod-dependencies` and `dev-dependencies` groups to isolate runtime package updates from test and linter tooling changes ([#117](https://github.com/jarredb9/finger-lakes-app-57/pull/117)).
* Synchronized container runner image and debug PWA workflow to Playwright `v1.64.1-noble` to align with `@playwright/test` 1.64.1 and resolve browser binary launch failures during containerized E2E runs ([#117](https://github.com/jarredb9/finger-lakes-app-57/pull/117), [ADR-0009](docs/adr/0009-container-runner-playwright-coupling.md)).
* Excluded `@playwright/test` from automated Dependabot npm batch updates to prevent runner container image skew and maintain atomic browser binary parity across local and CI environments ([#117](https://github.com/jarredb9/finger-lakes-app-57/pull/117), [ADR-0009](docs/adr/0009-container-runner-playwright-coupling.md)).
* Upgraded GitHub Actions to native Node 24 releases across CI/CD, agent-resolve, and debug-pwa workflows to eliminate runner deprecation warnings and align artifact handling ([#114](https://github.com/jarredb9/finger-lakes-app-57/issues/114)).
* Unblocked secretless Dependabot CI workflows by extracting local Supabase keys from running CLI containers and supplying mock map tokens for build and E2E test runs ([#114](https://github.com/jarredb9/finger-lakes-app-57/issues/114)).
* Hardened Dependabot configuration to bundle npm minor and patch updates while ignoring routine semver-major updates, and consolidated GitHub Actions version updates into a single monthly group ([#114](https://github.com/jarredb9/finger-lakes-app-57/issues/114)).
* Upgraded Supabase CLI toolchain to v3.0.0 and setup-cli GitHub Action to v3, standardizing remote targeting with `--remote` and `--yes` flags while modernizing local configuration and deprecating legacy `--local`/`--linked` options.
* Converted 26 user-facing database RPCs to `SECURITY INVOKER` to defer authorization to caller Row-Level Security policies while restricting `SECURITY DEFINER` strictly to an allowlist of 7 boundary functions ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Enforced catalog immutability for canonical wineries by requiring all catalog writes to route through `ensure_winery` with null-backfill resolution and revoking direct table mutations from regular users ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Scoped visit and trip idempotency keys by composite `(user_id, idempotency_key)` constraints to eliminate cross-tenant key exhaustion and prevent record snooping ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Regenerated database TypeScript definitions following RPC pruning and schema hardening to maintain static compilation parity ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87)).

### Removed
* Removed unused speculative adversarial test user constants from database migration verification scripts ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Removed untyped module declaration shims for `react-map-gl/mapbox` to enforce concrete upstream library types across map components ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Untracked accidental debug artifacts including Playwright CLI session snapshots, git commit messages, and local MCP configuration files from Git tracking ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Removed the unused `pg_graphql` extension and pruned `graphql_public` from local and CI PostgREST schema configurations to eliminate public table exposure ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Pruned 10 deprecated RPCs along with legacy follow table fallback queries from database schemas and client service integrations ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).

### Fixed
* Resolved missing and deadlocked winery operational hours by introducing tri-state `opening_hours_status` persistence with non-clobbering JSONB merges, lazy auto-healing for legacy records, non-blocking background Gemini enrichment, hardened client field masks and cache guards, and resilient 24/7 and website-fallback schedule displays ([#75](https://github.com/jarredb9/finger-lakes-app-57/issues/75), [ADR-0015](docs/adr/0015-tri-state-operational-hours-and-non-blocking-enrichment.md)).
* Healed poisoned `false` amenity flags in Standalone Mode IndexedDB caches via a `version: 3` store migration and normalized omitted Google Places amenity attributes to explicit `null` ([#73](https://github.com/jarredb9/finger-lakes-app-57/issues/73)).
* Resolved Gemini AI Insights enrichment failures by updating model endpoints to active 2026 models and dispatching API keys via the `x-goog-api-key` header to eliminate authorization rejection and fallback boilerplate persistence ([#159](https://github.com/jarredb9/finger-lakes-app-57/issues/159)).
* Fixed Google Maps places autocomplete mock contract in secretless CI to resolve E2E trip creation dialog timeout across Chromium, Firefox, and WebKit runners ([#149](https://github.com/jarredb9/finger-lakes-app-57/pull/149), [#155](https://github.com/jarredb9/finger-lakes-app-57/pull/155)).
* Guarded Google Maps fallback against live SDK network loading and unauthenticated crashes during secretless Dependabot CI and WebKit service worker test runs ([#149](https://github.com/jarredb9/finger-lakes-app-57/pull/149), [#127](https://github.com/jarredb9/finger-lakes-app-57/pull/127)).
* Eliminated hardcoded Finger Lakes Riesling fallback for global wineries without varietals in favor of an honest empty state indicator ([#153](https://github.com/jarredb9/finger-lakes-app-57/pull/153), [#131](https://github.com/jarredb9/finger-lakes-app-57/issues/131), [ADR-0004](docs/adr/0004-global-winery-scope-and-unrestricted-user-geolocation.md)).
* Resolved remote transactional migration pre-flight failures caused by PostgreSQL extended query protocol prepared statement limitations by switching execution to direct Simple Query Protocol via `pg` ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Fixed Supabase CLI query output parsing in the two-phase adversarial migration replay runner to support plain JSON arrays and Unicode ASCII tables across CI and headless runners ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0014](docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)).
* Resolved unique constraint violations during migration rollout by deduplicating legacy reciprocal friendships and invalid self-friendships before creating `idx_friends_unique_pair` ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Resolved pointer capture runtime exceptions in Server Component boundaries by applying the client directive to `pointer-capture-patch.ts` ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Prevented unhandled activity ledger webhook notification dispatch failures from aborting visit and wishlist database transactions ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Sanitized generative fallback summaries in Edge Functions to avoid copying raw review text into public records and eliminate regional assumptions on global wineries ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0004](docs/adr/0004-global-winery-scope-and-unrestricted-user-geolocation.md)).
* Corrected live deployment badge and overview link in `README.md` to reference the public production application URL rather than private project management settings ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Resolved WCAG 2.1 Label-in-Name accessibility violations in the mobile interactive bottom sheet by incorporating the visible title into the accessible name and enabling keyboard activation ([#117](https://github.com/jarredb9/finger-lakes-app-57/pull/117)).
* Prevented ephemeral port collisions and container bind failures during CI database startup by reserving the Supabase port range in the Linux kernel on GitHub Actions runners ([#113](https://github.com/jarredb9/finger-lakes-app-57/pull/113)).

### Security
* Hardened social notification webhook authorization and privacy by enforcing constant-time Bearer secret validation, verifying activity ownership and privacy against `public.activity_ledger`, omitting recipient UUIDs from HTTP responses, and explicitly configuring gateway JWT handling for in-handler secret checks ([#150](https://github.com/jarredb9/finger-lakes-app-57/issues/150)).
* Hardened `public.friends` Row-Level Security policies and constraints to require bilateral consent, blocking direct unilateral friendship acceptance via PostgREST ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Locked down `visit-photos` object storage bucket to private access with size limits, MIME type filtering, and visibility-checked RLS policies backed by a visits photo GIN index ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Revoked direct table column privileges on `profiles.email` and `profiles.id` from authenticated users, enforcing profile email resolution through Supabase Auth ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Enforced mutual friendship consent for trip collaborator additions and granted non-owner members autonomous self-deletion rights on `trip_members` ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Enforced caller JWT verification and authentication on winery search and details Edge Functions alongside shared bearer secret authorization on social notifications ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93)).
* Isolated private visit reviews and non-AI-consenting users from Edge Function LLM enrichment prompts to protect user privacy ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Appended `pg_temp` to `search_path` across all `SECURITY DEFINER` functions to eliminate search path hijacking vectors ([#93](https://github.com/jarredb9/finger-lakes-app-57/issues/93), [ADR-0010](docs/adr/0010-direct-table-rls-privilege-revocation-and-private-storage.md)).
* Remediated transitive moderate-severity denial-of-service and filesystem traversal vulnerabilities via glob and minimatch package overrides while formally accepting unpatched devDependency deepmerge under a moderate audit threshold ([ADR-0008](docs/adr/0008-transitive-audit-exception-policy.md)).
* Revoked all schema, table, sequence, and function execution privileges from `anon` and `PUBLIC` to enforce zero unauthenticated visibility into catalog and user data ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Redacted user email addresses for non-friend viewers in profile lookups and locked down trigger function execution to privileged service roles ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Added explicit `TO authenticated` qualifiers and missing `FOR UPDATE` Row-Level Security policies across user collections ([#87](https://github.com/jarredb9/finger-lakes-app-57/issues/87), [ADR-0007](docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md)).
* Patched high-severity denial-of-service memory exhaustion vulnerability (CVE-2023-54404 / GHSA-mrhx-c7xc-m3w5) by upgrading Zod and Serwist toolchains to v4.6.7 ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Restricted production secrets (`SUPABASE_DB_URL`, `SUPABASE_ACCESS_TOKEN`, `VERCEL_TOKEN`) strictly to GitHub Actions `Production` deployment environments, removing exposure to pull request builds ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Added localhost hostname verification to database administration scripts to prevent execution against remote environments without `--allow-remote` ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Relocated production environment files outside mounted container runner trees and enforced `0600` permissions on local secrets ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Hardened Playwright container runner by replacing shell `eval` with positional array forwarding ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Parameterized GitHub Actions workflow inputs with regex validation to prevent expression injection ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).
* Enforced high- and critical-severity dependency audit gate in the CI/CD pipeline and configured automated weekly Dependabot version updates ([#97](https://github.com/jarredb9/finger-lakes-app-57/issues/97)).

## [3.7.0] - 2026-10-23

### Added
* Multi-provider trip navigation scheme supporting Apple Maps, Google Maps, and Waze with accessible Radix dropdown selection ([#63](https://github.com/jarredb9/finger-lakes-app-57/issues/63), [#70](https://github.com/jarredb9/finger-lakes-app-57/pull/70), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Containerized iOS PWA standalone mode emulation and Playwright WebKit test fixtures ([#71](https://github.com/jarredb9/finger-lakes-app-57/issues/71), [#72](https://github.com/jarredb9/finger-lakes-app-57/pull/72), [ADR-0006](docs/adr/0006-containerized-ios-pwa-emulation-testing.md)).
* Client-side full visit history evaluation with on-demand complete dataset fetching, multi-column sorting (Date, Rating, Winery Name), in-memory filtering, and responsive pagination in `VisitHistoryModal` ([ADR-0003](docs/adr/0003-client-side-visit-history-evaluation.md)).
* Haversine distance calculation and dynamic `FloatingSearchAreaButton` rendered when viewport center shifts >5 km from last searched bounds ([#44](https://github.com/jarredb9/finger-lakes-app-57/issues/44), [ADR-0004](docs/adr/0004-global-winery-scope-and-unrestricted-user-geolocation.md)).
* Tri-state operational status model (`Open Now`, `Closed`, and `Hours Unavailable`) with animated skeleton loading pills during pending enrichment ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* On-demand Places API enrichment triggered when opening details for database-persisted wineries lacking operational hours ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* Dismissible selected wineries badge list (`SelectedWineriesList`) in `TripForm` ([#57](https://github.com/jarredb9/finger-lakes-app-57/issues/57)).
* Formally established global winery discovery scope and unrestricted user geolocation policy ([ADR-0004](docs/adr/0004-global-winery-scope-and-unrestricted-user-geolocation.md)).

### Changed
* Standardized trip navigation actions in `useTripActions` to canonical `handleTripNavigation(provider)` ([#71](https://github.com/jarredb9/finger-lakes-app-57/issues/71), [#72](https://github.com/jarredb9/finger-lakes-app-57/pull/72)).
* Switched trip navigation launching to synchronous window opening within the user gesture event loop to eliminate WebKit popup blocker suppression on iOS PWAs ([#63](https://github.com/jarredb9/finger-lakes-app-57/issues/63), [#70](https://github.com/jarredb9/finger-lakes-app-57/pull/70)).
* Refactored `use-winery-filter` to derive sidebar lists from the unified map winery collection filtered by active viewport bounds and category filters ([#44](https://github.com/jarredb9/finger-lakes-app-57/issues/44)).
* Decoupled top-level layout loading from winery detail enrichment, permitting cached data to render immediately with field-level loading indicators ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* Upgraded Zustand persistence schema to version 2 with selective migration purging stale enriched records while preserving map markers ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* Expanded `public.get_map_markers` RPC and Places API field masks to ingest ratings, review counts, and amenities under Places Basic SKU ([#44](https://github.com/jarredb9/finger-lakes-app-57/issues/44)).
* Refactored `TripForm` winery selection to declarative React Hook Form field bindings ([#57](https://github.com/jarredb9/finger-lakes-app-57/issues/57)).
* Preserved session-backed modal state (`_PWA_ACTIVE_WINERY_ID`) across PWA updates to restore active modals seamlessly ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* Delegated offline `'create_trip'` sync queue actions directly to `TripService.createTrip` for online/offline parity ([#57](https://github.com/jarredb9/finger-lakes-app-57/issues/57)).

### Deprecated
* `handleExportToMaps` in `useTripActions` and trip card components in favor of `handleTripNavigation` ([#71](https://github.com/jarredb9/finger-lakes-app-57/issues/71), [#72](https://github.com/jarredb9/finger-lakes-app-57/pull/72)).

### Fixed
* Fixed false-closed winery status badges and runtime crashes caused by partial weekday hours arrays ([#56](https://github.com/jarredb9/finger-lakes-app-57/issues/56)).
* Fixed automatic wishlist entry clearing when logging a visit, and repaired boolean precedence in `standardizeWineryData` ([#54](https://github.com/jarredb9/finger-lakes-app-57/issues/54), [ADR-0001](docs/adr/0001-wishlist-cleared-on-visit.md)).
* Fixed null coordinate persistence during multi-stop trip creation by coalescing latitude and longitude keys across RPCs and client services ([#57](https://github.com/jarredb9/finger-lakes-app-57/issues/57)).
* Fixed navigation popup blocking in WebKit standalone mode by eliminating asynchronous geolocation callback hops ([#63](https://github.com/jarredb9/finger-lakes-app-57/issues/63), [#70](https://github.com/jarredb9/finger-lakes-app-57/pull/70)).
* Fixed mobile install banner display leaks when running in standalone mode ([#71](https://github.com/jarredb9/finger-lakes-app-57/issues/71), [#72](https://github.com/jarredb9/finger-lakes-app-57/pull/72)).
* Fixed trip count desynchronization and flickering to "0 Wineries" on newly created trip cards ([#57](https://github.com/jarredb9/finger-lakes-app-57/issues/57)).
* Fixed ghost visit persistence when data sources report unvisited status ([#44](https://github.com/jarredb9/finger-lakes-app-57/issues/44)).
* Fixed double-firing navigation export defect when clicking the navigation dropdown trigger button ([#63](https://github.com/jarredb9/finger-lakes-app-57/issues/63), [#70](https://github.com/jarredb9/finger-lakes-app-57/pull/70)).

### Security
* Enforced `search_path = public, pg_temp` and caller authorization check (`p_user_id = auth.uid()`) on `public.get_map_markers` RPC ([#44](https://github.com/jarredb9/finger-lakes-app-57/issues/44)).

## [3.6.0] - 2026-09-28

### Added
* Nominal branded types (`GooglePlaceId`, `WineryDbId`) and runtime constructors (`toGooglePlaceId`, `toWineryDbId`) with development warnings and non-throwing fallbacks ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Zero-assertion structural boundary parsers for opening hours, parking options, and accessibility attributes in `winery.ts` ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Offline photo reconstitution, preview URLs, and AES-GCM sync queue payload encryption in `visitStore` ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Rootless Podman container runner scripts (`run-jest-container.sh`, `run-e2e-container.sh`) for isolated execution on RHEL 8 hosts ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* `AuthenticatedModalHost` with dynamic code-splitting and idle prefetching for heavy modal component trees ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* App Router error boundary (`app/error.tsx`) and typed Server Actions (`app/actions/auth.ts`) consuming React 19 `useActionState` ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* IndexedDB Dead Letter Queue (DLQ) with 7-day retention for unrecoverable sync payloads ([#43](https://github.com/jarredb9/finger-lakes-app-57/pull/43)).
* Covering btree indexes across relational tables (`visits`, `trip_wineries`, `trip_members`, `wineries`) and composite index on `activity_ledger` ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).

### Changed
* Decomposed monolithic `tripStore` and `visitStore` into modular Zustand 5 slices under 300 LOC each ([#43](https://github.com/jarredb9/finger-lakes-app-57/pull/43)).
* Consolidated winery caching into canonical `wineryStore`, normalizing visit relationships to 3NF in `visitStore` ([#43](https://github.com/jarredb9/finger-lakes-app-57/pull/43)).
* Migrated winery search endpoint (`/api/wineries`) to Google Places API (New) V1 with field masking ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).
* Inlined `is_visible_to_viewer` RLS policy function into the PostgreSQL query planner (`LANGUAGE sql STABLE`) ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).
* Rewrote `get_map_markers` RPC to set-based hash joins, eliminating N+1 scalar subqueries ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).
* Gated `@serwist/next` to production builds to unblock Turbopack development ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* Extracted Mapbox GL stylesheet from root layout directly into `MapView` ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* Upgraded `@playwright/test` to 1.63 and container base images to Ubuntu 24.04 noble ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Configured Jest worker memory limits (`workerIdleMemoryLimit: 512MB`) and eliminated `jest.resetModules()` anti-patterns ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Decomposed E2E test helpers and mock route managers into domain-specific modules under `e2e/fixtures/` and `e2e/helpers/` ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Parameterized activity ledger webhook notifications using Supabase Vault without hardcoded secrets ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).

### Removed
* Redundant `wineryDataStore.ts` in favor of consolidated `wineryStore` ([#43](https://github.com/jarredb9/finger-lakes-app-57/pull/43)).
* Unused dependencies (`@dnd-kit/core`, `@dnd-kit/sortable`, `recharts`, `react-resizable-panels`, `input-otp`, `sonner`) and unreferenced Radix UI primitives ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* Orphaned `update-gemini-summary` Edge Function and `tr_visits_gemini_summary` database trigger ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).
* Legacy CommonJS `node-fetch@2` polyfill, standardizing on Node 24 native Fetch ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).

### Fixed
* Eliminated runtime exceptions from malformed opening hours, invalid place IDs, and NaN review dates ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Enforced input key allowlisting on trip mutations to prevent unpermitted fields from polluting stores or sync payloads ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Fixed sync queue stalls by routing unrecoverable privacy mutations directly to the Dead Letter Queue ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Prevented MapView unmounting during pan/search errors, using non-destructive floating overlays ([#53](https://github.com/jarredb9/finger-lakes-app-57/issues/53)).
* Eliminated flaky test timeouts and `{ force: true }` clicks across the Playwright E2E suite ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Fixed session cookie forwarding in Server Component auth helpers ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).
* Prevented optimistic store corruption and sync payload empty object enqueueing during network failures ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).
* Preserved session cookies across `/login` redirects in `proxy.ts` ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).
* Fixed StrictMode memory leaks by properly cleaning up Google Maps fallback listeners on teardown ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).

### Security
* Revoked direct table `UPDATE` privileges on `public.wineries` from `anon` and `authenticated` roles, removing overly permissive RLS policies ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).
* Restricted `public.bulk_upsert_wineries` RPC execution strictly to `service_role` ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).
* Pinned `search_path = public, pg_temp` on `get_map_markers` RPC and enforced caller authorization ([#42](https://github.com/jarredb9/finger-lakes-app-57/pull/42)).
* Enforced secret scrubbing for API keys, PATs, and Bearer tokens across logging and error reporting ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39)).
* Restricted internal auth confirmation endpoints (`app/api/auth/confirm-user`) to non-production environments with required secret headers ([#40](https://github.com/jarredb9/finger-lakes-app-57/pull/40)).
* Restricted Supabase Auth routes to `NetworkOnly` in Service Worker and purged auth caches on logout ([#39](https://github.com/jarredb9/finger-lakes-app-57/issues/39), [#36](https://github.com/jarredb9/finger-lakes-app-57/issues/36)).

## [3.5.0] - 2026-08-28

### Added
* Universal Google Maps Street View launcher using native Universal URLs for mobile app deep-linking and browser tabs.
* Accessible combobox keyboard navigation (ArrowDown/ArrowUp, Enter, Escape) in winery and place search inputs.
* Unified user profile dropdown menu (`UserNav`) across desktop sidebar and mobile header with direct navigation to Settings, Terms, Privacy, and PWA controls.
* Reusable combobox keyboard hook (`useComboboxKeyboard`) and presentational `PlaceAutocompleteSuggestionsList`.
* Presentational `MapSearchBar`, `MapFilterToggles`, and `MapLegendPopover` components.
* Dedicated `ExploreTabContent` and `HistoryTabContent` components to prevent full sidebar re-renders on map camera movement.
* `MobileNavBar` component isolating social badge subscriptions.

### Changed
* Decomposed `PlaceAutocomplete` to compose pure Places SDK normalizers and presentation components.
* Refactored `MapControls` into a container consuming `useWineryMapContext` and `useTripStore`, eliminating prop drilling.
* Streamlined `AppSidebar` into a lightweight layout orchestrator (<80 LOC).
* Extracted Mapbox layer configurations into `mapbox-layers.ts` and encapsulated fallback logic in `GoogleMapAdapter` and `GoogleMapFallback`.
* Updated Playwright test scripts and selectors for Mobile Safari and Mobile Chrome execution targets.

### Fixed
* Fixed `releasePointerCapture` DOM exceptions during synthetic touch event simulation.
* Fixed DOM `removeChild` errors in DatePicker during calendar selections and trip creation.
* Standardized date formatting with `formatDateLocal` across map filter toggles and trip selectors.
* Fixed false-positive review keyword matches in `WineryQnA` using strict regex word boundaries.

## [3.4.0] - 2026-08-25

### Added
* Reactive `useLayoutTier` hook classifying viewports into mobile (<768px), tablet (768px–1023px), and desktop (≥1024px).
* Tablet floating overlay drawer (`TabletFloatingDrawer`) preserving full-screen map canvas with collapsible pill mode.
* `TabletWinerySheet` responsive winery detail presentation for tablet viewports.
* Multi-viewport Playwright E2E test suite (`e2e/responsive-layout.spec.ts`) validating layout shifts across mobile, tablet, and desktop.

### Changed
* Standardized interactive touch targets across map controls to meet WCAG 2.5.5 minimum 44×44px sizing.
* Orchestrated `AppShell` rendering per layout tier with strict `data-state` contracts.

## [3.3.0] - 2026-08-24

### Changed
* Upgraded runtime environment and CI workflows to Node.js 24 LTS.
* Hardened asynchronous session token resolution tests under Node 24 microtask scheduling.
* Enhanced Playwright visual tests with animation suppression and font-loading readiness guards.
* Refactored trip sharing, deep linking, and sync E2E test flows with atomic state injection and CORS preflight handling.

## [3.2.0] - 2026-07-30

### Added
* Dedicated presentational components for winery details: `DesktopWineryModal`, `MobileWineryDrawer`, `WineryImage`, `AttributeStatus`, `WineryInfoCard`, `WineryAmenitiesList`, `WineryAiInsightsCard`, `HeroPhotoCarousel`, and `PhotoLightboxModal`.

### Changed
* Decomposed monolithic `winery-modal.tsx` and `WineryDetails.tsx` into modular subcomponents and the `use-winery-modal-state` hook.
* Streamlined `winery-modal.tsx` into a lightweight container and `WineryDetails.tsx` into a view-mode switcher.

### Fixed
* Fixed photo caching store mutation loop and stabilized Embla photo carousel initialization.
* Prevented photo carousel index reset during active slide transitions.
* Fixed ghost click bleed-through when dismissing photo lightbox in mobile drawer view.
* Fixed range slider thumb styling across WebKit and Firefox.
* Hid redundant scrollbars in `WineryInfoCard` on mobile viewports.
* Removed duplicate AI tasting notes banner from varietals tab when AI features are enabled.

## [3.1.0] - 2026-07-29

### Added
* Apple Maps-style multi-snap mobile drawer (`Peek`, `Half`, `Full`) with live operational status badges and gesture dismissal.
* Hero photo carousel with full-screen lightbox preview in winery modal.
* Real-time weather and outdoor tasting conditions widget (`WineryWeatherWidget`).
* Varietals and tasting profile tab with interactive flavor profile sliders (Dry ↔ Sweet, Light ↔ Full Body).
* Vibe and specialty badges horizontal scroller (e.g., Dog Friendly, EV Charging).
* User preference toggle in `/settings` to enable or disable AI features (defaulted to OFF).
* Varietal data extraction from review summaries in `update-gemini-summary` Edge Function.
* Database migrations adding `varietals` and `vibe_tags` to `wineries` and `ai_enabled` to `profiles`.

### Changed
* Refactored `winery-modal` and test suites to support multi-snap drawer states and AI toggle preferences.

### Security
* Updated dependencies and resolved `npm audit` security vulnerabilities.

## [3.0.0] - 2026-07-16

### Added
* Mapbox GL JS vector map rendering via `react-map-gl` with custom marker clustering.
* Floating map style switcher toggling between Outdoors and Streets basemaps.
* Immersive full-screen Google Street View integration accessible from winery details.
* "Powered by Google" floating attribution badge for Places API compliance.
* Offline vector tile and asset caching rules in Service Worker with storage quota management.

### Changed
* **Breaking Change:** Migrated primary map rendering engine from Google Maps JavaScript API (`@vis.gl/react-google-maps`) to Mapbox GL JS.
* **Breaking Change:** Required `NEXT_PUBLIC_MAPBOX_ACCESS_TOKEN` environment variable for map rendering.
* Refactored `mapStore`, `use-winery-map`, and `use-winery-filter` to consume Mapbox camera states and serializable bounding boxes.

### Removed
* Removed `@vis.gl/react-google-maps` and `@googlemaps/markerclusterer` packages.
* Deleted legacy `GoogleMapsProvider` and `generic-marker-clusterer` components.

---

## Archive

For earlier releases, see the archived changelogs:
* [Version 2.x Releases (v2.0.0 – v2.13.3)](docs/changelogs/CHANGELOG-v2.md)
* [agent-resolve Tooling Releases](scripts/agent-resolve/CHANGELOG.md)

[Unreleased]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.7.0...HEAD
[3.7.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.6.0...v3.7.0
[3.6.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.5.0...v3.6.0
[3.5.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.4.0...v3.5.0
[3.4.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.3.0...v3.4.0
[3.3.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.1.0...v3.2.0
[3.1.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v3.0.0...v3.1.0
[3.0.0]: https://github.com/jarredb9/finger-lakes-app-57/compare/v2.13.3...v3.0.0
