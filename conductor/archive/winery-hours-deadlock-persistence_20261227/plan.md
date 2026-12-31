# Implementation Plan: Winery Operational Hours Deadlock, Client Masks, Persistence & Non-Blocking Enrichment

**Tracking:** Issue [#75](https://github.com/jarredb9/finger-lakes-app-57/issues/75)  
**Specification Reference:** [spec.md](./spec.md)  
**ADR Reference:** [ADR-0015](../../../docs/adr/0015-tri-state-operational-hours-and-non-blocking-enrichment.md)

## Phase 1: Database Schema, JSONB Non-Clobbering & RPC Expansion (Strict TDD) [checkpoint: 21b8fb89]

- [x] Task: Write failing PostgreSQL RPC integration tests for `opening_hours_status` and JSONB non-clobbering (TDD Red phase) [commit: 2659890]
    - [x] Add integration test cases in `lib/services/__tests__/supabase-rpc.integration.test.ts` asserting `bulk_upsert_wineries`:
        - Stores `opening_hours_status = 'available'` when valid `opening_hours` (`periods` or `weekday_text`/`weekdayDescriptions`) are provided.
        - Stores `opening_hours_status = 'unlisted'` when `enrichment_tier = 'enriched'`, `opening_hours` is `null`, and status is `'unlisted'`.
        - Transitions `'unlisted'` → `'available'` when valid hours arrive later, AND transitions `'available'` → `'unlisted'` (clearing stale `opening_hours` to SQL `NULL`) when an authoritative `enriched` `'unlisted'` upsert arrives.
        - Never clobbers existing valid `opening_hours`, `opening_hours_status`, `reviews`, `generative_summary`, or `photo_references` when a `basic` upsert sends `"opening_hours": null` (`'null'::jsonb`), `"opening_hours": {}`, or `"reviews": []`.
        - Never stamps `'available'` onto `'null'::jsonb`, `'{}'::jsonb`, or `{ open_now: true }`-only `opening_hours` payloads.
        - Rejects invalid `opening_hours_status` values via `CHECK` constraint.
    - [x] Add integration test case asserting `get_winery_details_by_id` returns `opening_hours_status` for authenticated callers while preserving `SECURITY INVOKER` isolation and `service_role`-only execution on `bulk_upsert_wineries`.
    - [x] Execute `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts` and confirm expected test failures (Red).
- [x] Task: Implement expand-and-contract `opening_hours_status` migration and hardened RPC updates (TDD Green phase) [commit: 20b0abf]
    - [x] Create local migration `supabase/migrations/20261227180000_add_opening_hours_status.sql` following ADR-0014 and ADR-0007:
        - Add nullable `opening_hours_status text` column (`ADD COLUMN IF NOT EXISTS`).
        - Include preceding idempotent data-reconciliation `UPDATE` statements normalizing existing `'null'::jsonb` / `'{}'::jsonb` / invalid `opening_hours` rows to SQL `NULL` and any invalid `opening_hours_status` values to `NULL` without mutating valid rows.
        - Add idempotent `DO $$ ... pg_constraint ...` `CHECK` constraint (`opening_hours_status IS NULL OR opening_hours_status IN ('available', 'unlisted')`).
    - [x] Update `public.bulk_upsert_wineries(jsonb[])` preserving `SECURITY DEFINER`, `SET search_path TO 'public', 'auth', 'pg_temp'`, and explicit `REVOKE ALL ... FROM PUBLIC, anon, authenticated; GRANT EXECUTE ... TO service_role;`:
        - Strip `'null'::jsonb` to SQL `NULL` on extract across all JSONB columns.
        - Validate `opening_hours` as a JSON object with non-empty `periods`, `weekday_text`, or `weekdayDescriptions` before storing and stamping `'available'`.
        - Clear stale `opening_hours` to `NULL` and set `'unlisted'` on authoritative `enriched` `'unlisted'` upserts; preserve existing hours/status on `basic` upserts.
        - Guard `reviews` so basic-tier empty `'[]'::jsonb` never clobbers existing reviews while `enriched` empty `'[]'::jsonb` is allowed.
    - [x] Update `public.get_winery_details_by_id(integer)` preserving `SECURITY INVOKER`, `SET search_path TO 'public', 'pg_temp'`, and explicit `REVOKE ALL ... FROM PUBLIC, anon; GRANT EXECUTE ... TO authenticated, service_role;` to project `w.opening_hours_status` in `RETURNS TABLE` and `SELECT`.
    - [x] Run `npm run db:lint:migrations`, `npm run db:verify-migrations`, `npm run db:verify-advisor`, `npm run db:reset`, and `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts` and confirm all checks pass (Green).
- [x] Task: Regenerate Supabase database types and expand domain TypeScript interfaces [exempt: types] [commit: e9d0bff]
    - [x] Run `npm run db:gen-types` to update `lib/database.types.ts` with `opening_hours_status`.
    - [x] Export `OpeningHoursStatus = 'available' | 'unlisted'` in `lib/types.ts` and add `opening_hours_status?: OpeningHoursStatus | null` to `Winery` and `WineryDetailsRpc`.
    - [x] Verify cleanly with `npm run type-check` and `npm run db:check-types:local`.
- [x] Task: Conductor - User Manual Verification 'Phase 1: Database Schema, JSONB Non-Clobbering & RPC Expansion' (Protocol in workflow.md) [commit: 21b8fb89]

## Phase 2: Edge Function Auto-Healing, Non-Clobbering Normalization & Non-Blocking Gemini Enrichment (Strict TDD) [checkpoint: 1fdc2d07]

- [x] Task: Write failing Deno unit tests for `shouldEnrich`, `normalizeGooglePlaceV1`, `search-wineries`, and non-blocking `get-winery-details` (TDD Red phase) [commit: 18d9019]
    - [x] Add Deno unit tests in `supabase/functions/get-winery-details/index.test.ts` verifying `shouldEnrich` returns `true` for fresh enriched wineries with `opening_hours: null` (or empty `{}` / `{ open_now: true }`) and `opening_hours_status: null`, returns `false` for fresh enriched wineries with `opening_hours_status: 'unlisted'` (and `true` when stale > 30 days), and returns `false` for fresh enriched wineries with valid `opening_hours` even when `opening_hours_status` is `null`.
    - [x] Add Deno unit tests in `supabase/functions/_shared/normalization.test.ts` verifying `normalizeGooglePlaceV1`:
        - Emits `opening_hours_status: 'available'` when `regularOpeningHours` has valid `periods` or `weekdayDescriptions` (and `null` + `'unlisted'` for `{ open_now: true }` or absent hours when `tier === 'enriched'`).
        - Emits `opening_hours: null`, `opening_hours_status: null`, and `reviews: null` when `tier === 'basic'` without hours/reviews (never falsely stamping `'unlisted'` or empty `'[]'` reviews).
    - [x] Add Deno regression test in `supabase/functions/search-wineries/index.test.ts` verifying basic text searches send `opening_hours: null`, `opening_hours_status: null`, and `reviews: null` to `bulk_upsert_wineries` without stamping `'unlisted'` or empty `'[]'` reviews.
    - [x] Add Deno unit tests in `supabase/functions/get-winery-details/index.test.ts` (stubbing `globalThis.EdgeRuntime = { waitUntil }` to capture and await background promises deterministically) verifying:
        - **(a) Fresh (<30d) auto-heal with valid `generative_summary`:** Skips Gemini completely, persists fresh `opening_hours` / `opening_hours_status` and `last_enriched_at`, and omits `ai_enrichment_pending`.
        - **(b) Missing `generative_summary`:** Persists Google Places data immediately (`opening_hours` / `opening_hours_status`, `last_enriched_at: null`) and returns HTTP `200` with `ai_enrichment_pending: true` before a deferred Gemini promise resolves; background `waitUntil` writes `generative_summary`, `vibe_tags`, `varietals`, and `last_enriched_at` via a targeted `UPDATE` on success, and leaves `last_enriched_at: null` without fallback boilerplate on failure.
        - **(c) Stale (>30d) refresh with existing valid `generative_summary`:** Persists fresh Places data immediately preserving existing `generative_summary` and stamping `last_enriched_at`, returns HTTP `200` with `ai_enrichment_pending: true`, and opportunistically updates AI fields via targeted `UPDATE` in `waitUntil` (without rolling back `last_enriched_at` on failure).
    - [x] Execute `npm run test:functions` and confirm expected test failures (Red).
- [x] Task: Implement Edge Function auto-healing, `opening_hours_status` normalization, and non-blocking Gemini pipeline (TDD Green phase) [commit: 354f937]
    - [x] Add `hasValidOpeningHours` helper and update `shouldEnrich` in `supabase/functions/_shared/enrichment.ts` to auto-heal missing/empty `opening_hours` unless `opening_hours_status === 'unlisted'`.
    - [x] Update `NormalizedWinery` and `normalizeGooglePlaceV1` in `supabase/functions/_shared/normalization.ts` to compute/emit `opening_hours_status` and emit `reviews: null` for unrequested `basic` searches.
    - [x] Refactor `supabase/functions/get-winery-details/index.ts` to implement the 3-path pipeline (fresh auto-heal skip, missing-summary non-blocking `waitUntil` targeted `UPDATE`, stale-refresh non-blocking `waitUntil` targeted `UPDATE`), return transient `ai_enrichment_pending: true` when background work is dispatched, and resolve `globalThis.EdgeRuntime?.waitUntil` safely.
    - [x] Execute `npm run test:functions` and confirm all Deno tests pass (Green).
- [x] Task: Conductor - User Manual Verification 'Phase 2: Edge Function Auto-Healing, Non-Clobbering Normalization & Non-Blocking Gemini Enrichment' (Protocol in workflow.md) [commit: 1fdc2d07]

### Phase: Review Fixes
- [x] Task: Apply review suggestions (sanitize Gemini `vibe_tags` before PostgREST `PATCH`; trim and URL-encode `placeId`) [commit: c3d1e98]

## Phase 3: Client Field Masks, Autocomplete Mapping, Standardizer Guard & Store Resilience (Strict TDD) [checkpoint: f4f7547c]

- [x] Task: Write failing Jest unit tests for client masks, SDK mapping, standardizer merge guard, and `wineryStore` resilience (TDD Red phase) [commit: 3a00c49]
    - [x] Update `lib/__tests__/constants/google-maps.test.ts` to assert `ESSENTIALS_FIELD_MASK` includes `'places.rating'` and `'places.userRatingCount'`, and `ENRICHMENT_FIELD_MASK` includes `'places.regularOpeningHours'`, `'places.websiteUri'`, and `'places.internationalPhoneNumber'`.
    - [x] Add test in `hooks/__tests__/use-places-autocomplete-session.test.ts` asserting `fetchPlaceDetails` requests `'rating'`, `'userRatingCount'`, `'regularOpeningHours'`, `'websiteURI'`, and `'internationalPhoneNumber'` in `place.fetchFields({ fields })`.
    - [x] Update/add tests in `lib/utils/__tests__/places-mapper.test.ts` verifying `mapSdkPlaceToV1Place` extracts `place.websiteURI`, serializes class-based `regularOpeningHours` (prototype getters / `toJSON`) into plain JSON, emits `opening_hours_status: 'available' | 'unlisted'` (and `null` when `hoursRequested: false`), and sets `last_enriched_at: null`.
    - [x] Add tests in `lib/utils/__tests__/winery.test.ts` verifying `standardizeWineryData` preserves/merges `opening_hours_status` without allowing `basic` markers to downgrade resolved status, and prevents incoming `enriched` rows with `opening_hours: null, opening_hours_status: null` from wiping valid cached `openingHours` (while allowing explicit `opening_hours_status: 'unlisted'` to clear stale hours).
    - [x] Add tests in `lib/stores/__tests__/wineryStore.enrichment.test.ts` and `lib/stores/__tests__/wineryStore.test.ts` verifying `ensureWineryDetails`:
        - Triggers auto-healing for deadlocked `openingHours: null, opening_hours_status: null` records.
        - Avoids re-enrichment loops for confirmed `opening_hours_status: 'unlisted'` records and recognizes `periods`-only valid hours.
        - Deduplicates concurrent foreground calls for the same `placeId` and does not prematurely clear another winery's `loadingWineryId`.
        - Tracks 60s in-memory `pendingAiEnrichment` cooldown on `ai_enrichment_pending: true` (suppressing tight `get-winery-details` re-fetches and excluding pending timestamps from `partialize`), and executes bounded DB-only polls via `get_winery_details_by_id` (4s, 10s, 20s) stopping early once `generative_summary` arrives.
    - [x] Add tests in `lib/stores/__tests__/wineryStore.persist.test.ts` verifying `persist.migrate` (`version < 2`) retains enriched/full records with `opening_hours_status: 'unlisted'` while still purging truly corrupt legacy v0/v1 enriched records lacking both hours and `'unlisted'` status (keeping `version: 3`).
    - [x] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/constants/google-maps.test.ts hooks/__tests__/use-places-autocomplete-session.test.ts lib/utils/__tests__/places-mapper.test.ts lib/utils/__tests__/winery.test.ts lib/stores/__tests__/wineryStore.test.ts lib/stores/__tests__/wineryStore.enrichment.test.ts lib/stores/__tests__/wineryStore.persist.test.ts` and confirm expected failures (Red).
- [x] Task: Implement client field masks, SDK serialization/mapping, standardizer merge guard, and `wineryStore` resilience updates (TDD Green phase) [commit: 258b6f8]
    - [x] Update `ESSENTIALS_FIELD_MASK` and `ENRICHMENT_FIELD_MASK` in `lib/constants/google-maps.ts`.
    - [x] Update `fieldMapping` in `hooks/use-places-autocomplete-session.ts` to map `'websiteUri': 'websiteURI'`.
    - [x] Update `mapSdkPlaceToV1Place` in `lib/utils/places-mapper.ts` to read `place.websiteURI`, serialize SDK `regularOpeningHours` to plain JSON, emit `opening_hours_status`, and set `last_enriched_at: null`.
    - [x] Update `standardizeWineryData` in `lib/utils/winery.ts` to propagate/merge `opening_hours_status` and prevent non-`'unlisted'` null hours from wiping cached valid hours.
    - [x] Update `ensureWineryDetails`, foreground in-flight deduplication, `pendingAiEnrichment` cooldown + bounded `get_winery_details_by_id` polling, and `persist.migrate` in `lib/stores/wineryStore.ts`.
    - [x] Execute targeted Jest unit tests and `npm run type-check` and confirm all checks pass (Green).
- [x] Task: Conductor - User Manual Verification 'Phase 3: Client Field Masks, Autocomplete Mapping, Standardizer Guard & Store Resilience' (Protocol in workflow.md) [commit: f4f7547c]

### Phase: Review Fixes
- [x] Task: Apply review suggestions (reactive 60s `pendingAiEnrichment` TTL eviction, synchronous settlement guard for `inFlightForegroundDetails`, and clear `no-nested-ternary` warnings in `places-mapper.ts`) [commit: 40ac8c3]

## Phase 4: UI Schedule & Pending-AI Hardening, E2E Verification & Documentation (Strict TDD) [checkpoint: 550851e6]

- [x] Task: Write failing unit tests and Playwright E2E tests for 24/7 periods, unlisted/partial-hours fallbacks, pending-AI skeleton, and auto-heal transitions (TDD Red phase) [commit: f4e425e]
    - [x] Add unit test in `lib/utils/__tests__/opening-hours.test.ts` asserting `getDailyHoursForDate` returns `"Open 24 hours"` for 24/7 `periods`-only schedules lacking `weekday_text`.
    - [x] Add unit tests in `components/winery/__tests__/winery-info-card.test.tsx` asserting:
        - Confirmed `opening_hours_status: 'unlisted'` wineries and partial `openingHours` objects lacking readable `weekday_text` (e.g., `{ open_now: false }`) render `"Hours Unavailable"` alongside `schedule-fallback-website` when `website` is present.
        - 24/7 `periods`-only schedules render `"Open Now"` and `"Open 24 hours"` without rendering a contradictory website fallback link.
        - Malformed `winery.website` strings lacking a protocol do not throw inside `WineryInfoCard`.
    - [x] Add unit test in `components/winery/__tests__/winery-ai-insights-card.test.tsx` asserting a winery with active `pendingAiEnrichment` renders its loading skeleton rather than `"No AI summaries generated yet."` or `"Service Limited"` (even when `primary_photo_reference` is `null`).
    - [x] Expand `e2e/winery-hours-resilience.spec.ts` (updating `e2e/fixtures/handlers/places.handler.ts` mock payloads as needed) to cover:
        - Confirmed `'unlisted'` enriched winery (Hunt Country Vineyards fixture) displaying `"Hours Unavailable"` + website fallback link without defaulting to `"Closed"` and without triggering redundant `get-winery-details` calls on reopen.
        - Legacy deadlocked enriched winery (`opening_hours: null`, `opening_hours_status: null`) invoking `get-winery-details` auto-healing and transitioning dynamically to `"Open Now"` / weekly hours.
    - [x] Execute `./scripts/containers/run-jest-container.sh lib/utils/__tests__/opening-hours.test.ts components/winery/__tests__/winery-info-card.test.tsx components/winery/__tests__/winery-ai-insights-card.test.tsx` and `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts` and confirm expected failures (Red).
- [x] Task: Harden `opening-hours.ts`, `WineryInfoCard`, and `WineryAIInsightsCard` (TDD Green phase) [commit: 6e95f34]
    - [x] Update `getDailyHoursForDate` in `lib/utils/opening-hours.ts` to return `"Open 24 hours"` for 24/7 `periods`-only schedules.
    - [x] Update `components/winery/winery-info-card.tsx` to preserve `isOpenNow` status authority, require readable daily hours or non-empty `weekday_text` before suppressing `schedule-fallback-website`, and guard `new URL(winery.website)`.
    - [x] Update `components/winery/winery-ai-insights-card.tsx` to read `pendingAiEnrichment` from `wineryStore` and render the loading skeleton while background Gemini enrichment is pending.
    - [x] Update `e2e/fixtures/handlers/places.handler.ts` mock responses to include structured `opening_hours` and `opening_hours_status`.
    - [x] Execute targeted Jest unit tests, `npm run type-check`, and `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts` and confirm all checks pass (Green).
- [x] Task: Record Issue #75 operational hours fix in root changelog and verify ADR-0015 status [exempt: docs] [commit: ab2c90a]
    - [x] Add a concise Keep a Changelog entry under `## [Unreleased]` → `### Fixed` in `CHANGELOG.md` referencing `([#75](https://github.com/jarredb9/finger-lakes-app-57/issues/75))` and `([ADR-0015](docs/adr/0015-tri-state-operational-hours-and-non-blocking-enrichment.md))`.
    - [x] Update `docs/adr/0015-tri-state-operational-hours-and-non-blocking-enrichment.md` frontmatter from `status: proposed` to `status: accepted` upon implementation completion.
    - [x] Verify documentation diff with `git diff --name-only`.
- [x] Task: Conductor - User Manual Verification 'Phase 4: UI Schedule & Pending-AI Hardening, E2E Verification & Documentation' (Protocol in workflow.md) [commit: 550851e6]

### Phase: Review Fixes
- [x] Task: Apply review suggestions (normalize and protocol-guard `WineryInfoCard` website hrefs, trim whitespace-only summaries in `WineryAIInsightsCard`, clear `no-nested-ternary` ESLint warnings, and update `getDailyHoursForDate` JSDoc) [commit: 20e75a0]
