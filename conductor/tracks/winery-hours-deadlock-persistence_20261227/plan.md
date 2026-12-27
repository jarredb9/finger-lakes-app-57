# Implementation Plan: Winery Operational Hours Deadlock, Client Masks, Persistence & Non-Blocking Enrichment

**Tracking:** Issue [#75](https://github.com/jarredb9/finger-lakes-app-57/issues/75)  
**Specification Reference:** [spec.md](./spec.md)  

## Phase 1: Database Schema & RPC Expansion for `opening_hours_status` (Strict TDD)

- [ ] Task: Write failing PostgreSQL RPC integration tests for `opening_hours_status` (TDD Red phase)
    - [ ] Add integration test cases in `lib/services/__tests__/supabase-rpc.integration.test.ts` asserting `bulk_upsert_wineries` stores `opening_hours_status = 'available'` when valid `opening_hours` are provided, stores `opening_hours_status = 'unlisted'` when `opening_hours` is `null` and status is `'unlisted'`, transitions `'unlisted'` to `'available'` when hours arrive later, and rejects invalid status values via `CHECK` constraint.
    - [ ] Add integration test case asserting `get_winery_details_by_id` returns `opening_hours_status` for authenticated callers while preserving `SECURITY INVOKER` isolation.
    - [ ] Execute `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts` and confirm expected test failures (Red).
- [ ] Task: Implement expand-and-contract `opening_hours_status` migration and RPC updates (TDD Green phase)
    - [ ] Create local migration `supabase/migrations/20261227180000_add_opening_hours_status.sql` following ADR-0014: add nullable `opening_hours_status text` column (`ADD COLUMN IF NOT EXISTS`), include preceding idempotent data-reconciliation `UPDATE` for any invalid values without mutating deadlocked rows, and add idempotent `DO $$` `CHECK` constraint (`opening_hours_status IS NULL OR opening_hours_status IN ('available', 'unlisted')`).
    - [ ] Update `public.bulk_upsert_wineries(jsonb[])` preserving `SECURITY DEFINER`, `SET search_path TO 'public', 'auth', 'pg_temp'`, and `service_role`-only grants to persist and reconcile `opening_hours_status` (`'available'` on non-null `EXCLUDED.opening_hours`, `'unlisted'` when existing `opening_hours IS NULL` and `EXCLUDED.opening_hours_status = 'unlisted'`, else `COALESCE`).
    - [ ] Update `public.get_winery_details_by_id(integer)` preserving `SECURITY INVOKER`, `SET search_path TO 'public', 'pg_temp'`, and existing grants to project `w.opening_hours_status` in `RETURNS TABLE` and `SELECT`.
    - [ ] Run `npm run db:lint:migrations`, `npm run db:verify-migrations`, `npm run db:reset`, and `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts` and confirm all checks pass (Green).
- [ ] Task: Regenerate Supabase database types and expand domain TypeScript interfaces [exempt: types]
    - [ ] Run `npm run db:gen-types` to update `lib/database.types.ts` with `opening_hours_status`.
    - [ ] Export `OpeningHoursStatus = 'available' | 'unlisted'` in `lib/types.ts` and add `opening_hours_status?: OpeningHoursStatus | null` to `Winery` and `WineryDetailsRpc`.
    - [ ] Verify cleanly with `npm run type-check` and `npm run db:check-types:local`.
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Database Schema & RPC Expansion for opening_hours_status' (Protocol in workflow.md)

## Phase 2: Edge Function Auto-Healing, Unlisted Status & Non-Blocking Gemini Enrichment (Strict TDD)

- [ ] Task: Write failing Deno unit tests for `shouldEnrich`, `normalizeGooglePlaceV1`, and non-blocking `get-winery-details` (TDD Red phase)
    - [ ] Add Deno unit tests in `supabase/functions/get-winery-details/index.test.ts` verifying `shouldEnrich` returns `true` for fresh enriched wineries with `opening_hours: null` (or empty `{}`) and `opening_hours_status: null`, returns `false` for fresh enriched wineries with `opening_hours_status: 'unlisted'` (and `true` when stale > 30 days), and returns `false` for fresh enriched wineries with valid `opening_hours` even when `opening_hours_status` is `null`.
    - [ ] Add Deno unit tests in `supabase/functions/_shared/normalization.test.ts` verifying `normalizeGooglePlaceV1` emits `opening_hours_status: 'available'` when `regularOpeningHours` has valid `periods` or `weekdayDescriptions`, emits `opening_hours: null` and `opening_hours_status: 'unlisted'` when `tier === 'enriched'` without hours, and emits `opening_hours_status: null` when `tier === 'basic'` without hours.
    - [ ] Add Deno unit tests in `supabase/functions/get-winery-details/index.test.ts` verifying: (a) existing valid `generative_summary` skips Gemini completely while persisting fresh `opening_hours` and `last_enriched_at`; (b) missing `generative_summary` persists Google Places data immediately (`opening_hours` / `opening_hours_status`, `last_enriched_at: null`) and returns HTTP `200` before a deferred Gemini promise resolves, dispatching background AI enrichment via `EdgeRuntime.waitUntil`; and (c) background Gemini success writes `generative_summary` + `last_enriched_at`, while failure leaves `last_enriched_at: null` without fallback boilerplate.
    - [ ] Execute `npm run test:functions` and confirm expected test failures (Red).
- [ ] Task: Implement Edge Function auto-healing, `opening_hours_status` normalization, and non-blocking Gemini pipeline (TDD Green phase)
    - [ ] Add `hasValidOpeningHours` helper and update `shouldEnrich` in `supabase/functions/_shared/enrichment.ts` to auto-heal missing/empty `opening_hours` unless `opening_hours_status === 'unlisted'`.
    - [ ] Update `NormalizedWinery` and `normalizeGooglePlaceV1` in `supabase/functions/_shared/normalization.ts` to compute and emit `opening_hours_status`.
    - [ ] Refactor `supabase/functions/get-winery-details/index.ts` to skip Gemini when a valid `generative_summary` already exists, persist and return Google Places hours immediately when missing a summary, and run missing-summary Gemini enrichment asynchronously via `EdgeRuntime.waitUntil` (with safe fallback/test seam).
    - [ ] Execute `npm run test:functions` and confirm all Deno tests pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 2: Edge Function Auto-Healing, Unlisted Status & Non-Blocking Gemini Enrichment' (Protocol in workflow.md)

## Phase 3: Client Field Masks, Autocomplete Mapping & Store Persistence Invariants (Strict TDD)

- [ ] Task: Write failing Jest unit tests for client masks, SDK mapping, standardizer, and `wineryStore` persistence/revalidation (TDD Red phase)
    - [ ] Update `lib/__tests__/constants/google-maps.test.ts` to assert `ENRICHMENT_FIELD_MASK` includes `'places.regularOpeningHours'`, `'places.websiteUri'`, and `'places.internationalPhoneNumber'`.
    - [ ] Add test in `hooks/__tests__/use-places-autocomplete-session.test.ts` asserting `fetchPlaceDetails` requests `'regularOpeningHours'`, `'websiteURI'`, and `'internationalPhoneNumber'` in `place.fetchFields({ fields })`.
    - [ ] Add tests in `lib/utils/__tests__/places-mapper.test.ts` verifying `mapSdkPlaceToV1Place` extracts `place.websiteURI`, emits `opening_hours_status: 'available'` when `regularOpeningHours` is valid, and emits `opening_hours: null, opening_hours_status: 'unlisted'` when an enriched SDK place has no opening hours.
    - [ ] Add tests in `lib/utils/__tests__/winery.test.ts` verifying `standardizeWineryData` preserves/merges `opening_hours_status` without allowing basic markers to downgrade resolved status.
    - [ ] Add tests in `lib/stores/__tests__/wineryStore.enrichment.test.ts` and `lib/stores/__tests__/wineryStore.test.ts` verifying `ensureWineryDetails` triggers auto-healing for deadlocked `openingHours: null, opening_hours_status: null` records, avoids re-enrichment loops for `opening_hours_status: 'unlisted'` records, recognizes `periods`-only valid hours, and avoids tight re-fetch loops while background Gemini enrichment is pending.
    - [ ] Add tests in `lib/stores/__tests__/wineryStore.persist.test.ts` verifying `persist.migrate` (`version < 2`) retains enriched/full records with `opening_hours_status: 'unlisted'` while still purging truly corrupt legacy v0/v1 enriched records lacking both hours and `'unlisted'` status.
    - [ ] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/constants/google-maps.test.ts hooks/__tests__/use-places-autocomplete-session.test.ts lib/utils/__tests__/places-mapper.test.ts lib/utils/__tests__/winery.test.ts lib/stores/__tests__/wineryStore.test.ts lib/stores/__tests__/wineryStore.enrichment.test.ts lib/stores/__tests__/wineryStore.persist.test.ts` and confirm expected failures (Red).
- [ ] Task: Implement client field masks, SDK mapping, standardizer merge, and `wineryStore` persistence/revalidation updates (TDD Green phase)
    - [ ] Update `ENRICHMENT_FIELD_MASK` in `lib/constants/google-maps.ts` with `'places.regularOpeningHours'`, `'places.websiteUri'`, and `'places.internationalPhoneNumber'`.
    - [ ] Update `fieldMapping` in `hooks/use-places-autocomplete-session.ts` to map `'websiteUri': 'websiteURI'`.
    - [ ] Update `mapSdkPlaceToV1Place` in `lib/utils/places-mapper.ts` to read `place.websiteURI` and emit `opening_hours_status`.
    - [ ] Update `standardizeWineryData` in `lib/utils/winery.ts` to propagate and merge `opening_hours_status`.
    - [ ] Update `ensureWineryDetails` and `persist.migrate` in `lib/stores/wineryStore.ts` to recognize `opening_hours_status === 'unlisted'` and `periods`-only hours, prevent background-Gemini re-fetch loops, and stop purging confirmed unlisted records.
    - [ ] Execute targeted Jest unit tests and `npm run type-check` and confirm all checks pass (Green).
- [ ] Task: Conductor - User Manual Verification 'Phase 3: Client Field Masks, Autocomplete Mapping & Store Persistence Invariants' (Protocol in workflow.md)

## Phase 4: UI Schedule Fallback Hardening, E2E Verification & Documentation (Strict TDD)

- [ ] Task: Write failing component unit tests and Playwright E2E tests for unlisted and partial-hours fallbacks (TDD Red phase)
    - [ ] Add unit tests in `components/winery/__tests__/winery-info-card.test.tsx` asserting confirmed `opening_hours_status: 'unlisted'` wineries and partial `openingHours` objects lacking readable `weekday_text` (e.g., `{ open_now: false }`) render `"Hours Unavailable"` alongside the direct `schedule-fallback-website` link when `website` is present.
    - [ ] Add Playwright E2E test in `e2e/winery-hours-resilience.spec.ts` covering a confirmed unlisted enriched winery (Hunt Country Vineyards fixture: `enrichment_tier: 'enriched'`, `opening_hours: null`, `opening_hours_status: 'unlisted'`, `website` set) displaying `"Hours Unavailable"` + website fallback link without defaulting to `"Closed"`.
    - [ ] Execute `./scripts/containers/run-jest-container.sh components/winery/__tests__/winery-info-card.test.tsx` and `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts` and confirm expected failures (Red).
- [ ] Task: Harden `WineryInfoCard` schedule fallback condition for unreadable/unlisted hours (TDD Green phase)
    - [ ] Update `components/winery/winery-info-card.tsx` so schedule rendering requires non-empty `weekday_text` (or resolvable daily hours), falling back to the `"Visit website for hours →"` link (`data-testid="schedule-fallback-website"`) whenever `!isLoading && winery.website` and no readable schedule exists.
    - [ ] Execute `./scripts/containers/run-jest-container.sh components/winery/__tests__/winery-info-card.test.tsx`, `npm run type-check`, and `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts` and confirm all checks pass (Green).
- [ ] Task: Record Issue #75 operational hours fix in root changelog [exempt: docs]
    - [ ] Add a concise Keep a Changelog entry under `## [Unreleased]` → `### Fixed` in `CHANGELOG.md` referencing `([#75](https://github.com/jarredb9/finger-lakes-app-57/issues/75))`.
    - [ ] Verify documentation diff with `git diff --name-only`.
- [ ] Task: Conductor - User Manual Verification 'Phase 4: UI Schedule Fallback Hardening, E2E Verification & Documentation' (Protocol in workflow.md)
